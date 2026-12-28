"""Fold-local preprocessing, observation weighting and paired PU experiments."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from ml.features import BIAS_FEATURES, GEO_FEATURES, collapse, encode

SEED = 73129
N_FOLDS = 5
BAGS = 8
RATIO = 6
INNER_FOLDS = 3
PROPENSITY_CLIP = (5.0, 150.0)
PRIMARY = "xgb_pu_bias_aware"
UNWEIGHTED = "xgb_pu_unweighted"
MODELS = ("logistic_baseline", "xgb_naive", UNWEIGHTED, PRIMARY)
LOGISTIC = dict(solver="lbfgs", max_iter=1000, tol=1e-7)
TREE = dict(
    objective="binary:logistic",
    tree_method="hist",
    n_estimators=96,
    max_depth=4,
    min_child_weight=6,
    learning_rate=0.07,
    subsample=0.85,
    colsample_bytree=0.8,
    reg_alpha=0.2,
    reg_lambda=4.0,
    max_bin=256,
    n_jobs=1,
)
GAP = {
    "cov_geology": 0.2,
    "cov_lithology": 0.2,
    "cov_geologic_age": 0.2,
    "cov_magnetic": 0.2,
    "cov_gravity": 0.2,
}
CONFIG = {
    "seed": SEED,
    "folds": N_FOLDS,
    "bags_per_split": BAGS,
    "inner_folds": INNER_FOLDS,
    "unlabeled_per_positive": RATIO,
    "xgb_classifier": TREE,
    "logistic": {**LOGISTIC, "penalty": "L2", "regularization_strength": 1.0},
    "bagging": "All positive training cells and 6x as many unlabeled training cells sampled uniformly "
    "without replacement per bag. Same samples and tree seeds for both PU variants.",
    "reference": "Mordelet & Vert, https://arxiv.org/abs/1010.0772 (bagging principle adapted to XGBoost)",
    "logistic_preprocessing": "Training median then training standardization. Bias inputs get log1p except absolute latitude.",
    "weighting": "Clip inverse predicted probability of an observed site on training positives, normalize "
    "to positive mean one, leave unlabeled weights at one. This is an observation proxy.",
    "inverse_propensity_clip": PROPENSITY_CLIP,
    "uncertainty": {
        "coverage_weights": GAP,
        "formula": "0.6 * min(std / 0.10, 1) + 0.4 * data_gap",
        "tier_cutoffs": [0.2, 0.4],
        "bag_std_ddof": 0,
    },
    "prospectivity_tier_cutoffs": [60, 85, 95],
}


def row_bytes(frame):
    """Index positions refer to the immutable, sorted grid bound by its file hash."""
    return np.asarray(frame.index, dtype="<u4").tobytes()


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


def write_member(archive: ZipFile, name: str, data: bytes):
    # Fixed ZIP metadata makes the trained-model archive byte-reproducible.
    archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED, compresslevel=6)


def logistic():
    return make_pipeline(
        SimpleImputer(strategy="median", keep_empty_features=True),
        StandardScaler(),
        LogisticRegression(**LOGISTIC),
    )


def bias_matrix(frame):
    x = frame.loc[:, list(BIAS_FEATURES)].to_numpy(dtype=np.float64, copy=True)
    for i, name in enumerate(BIAS_FEATURES):
        if name != "bias_abs_lat":
            x[:, i] = np.log1p(x[:, i])
    return x


def propensity(train, test):
    y = train.y_site.to_numpy()
    x = bias_matrix(train)
    model = logistic().fit(x, y)
    prob = model.predict_proba(x[y == 1])[:, 1]
    weights = np.clip(1.0 / prob, *PROPENSITY_CLIP)
    weights /= weights.mean()
    imputer, scale, lr = model.steps
    audit = {
        "train_medians": imputer[1].statistics_.tolist(),
        "train_means": scale[1].mean_.tolist(),
        "train_scales": scale[1].scale_.tolist(),
        "coefficients": lr[1].coef_[0].tolist(),
        "intercept": float(lr[1].intercept_[0]),
        "positive_weight_quantiles_0_25_50_75_100": np.quantile(
            weights, [0, 0.25, 0.5, 0.75, 1]
        ).tolist(),
        "positive_mean_weight": float(weights.mean()),
    }
    return (
        model.predict_proba(bias_matrix(test))[:, 1].astype("float32"),
        weights,
        audit,
    )


def sample(y, seed):
    positive = np.flatnonzero(y == 1)
    background = np.random.default_rng(seed).choice(
        np.flatnonzero(y == 0), RATIO * len(positive), replace=False
    )
    return np.concatenate([positive, background])


@dataclass
class SplitResult:
    scores: dict[str, np.ndarray]
    propensity: np.ndarray
    std: np.ndarray
    audit: dict
    margin: np.ndarray | None = None
    base: np.ndarray | None = None
    shap: np.ndarray | None = None


def fit_split(
    train: pd.DataFrame,
    test: pd.DataFrame,
    seed: int,
    name: str,
    *,
    archive: ZipFile | None = None,
    explain=False,
    inner=False,
) -> SplitResult:
    """Predict only test rows. Do not pass validation labels or eval_set to any estimator."""
    if (
        not train.index.is_unique
        or not test.index.is_unique
        or not train.index.intersection(test.index).empty
    ):
        raise ValueError("Repeated or overlapping train/test rows")
    x, z, names = encode(
        train.loc[:, list(GEO_FEATURES)], test.loc[:, list(GEO_FEATURES)]
    )
    if set(names) != set(GEO_FEATURES) or len(names) != x.shape[1]:
        raise ValueError("Encoding outside the geological feature contract")
    y = train.y_site.to_numpy(dtype=np.int8)
    observed, weights, fit = propensity(train, test)
    audit = {
        "seed": seed,
        "train_cells": len(train),
        "test_cells": len(test),
        "positive_training_cells": int(y.sum()),
        "train_rows_sha256": digest(row_bytes(train)),
        "test_rows_sha256": digest(row_bytes(test)),
        "propensity": fit,
        "bags": [],
    }
    if archive is not None:
        for split, frame in (("train", train), ("test", test)):
            write_member(archive, f"{name}/{split}.u32", row_bytes(frame))
    scores = {}
    if not inner:
        scores["logistic_baseline"] = (
            logistic()
            .fit(x.astype(float), y)
            .predict_proba(z.astype(float))[:, 1]
            .astype("float32")
        )
        naive = xgb.XGBClassifier(random_state=seed, **TREE).fit(x, y)
        scores["xgb_naive"] = naive.predict_proba(z)[:, 1]

    def fit_bag(bag_seed):
        rows = sample(y, bag_seed)
        xb, yb = x[rows], y[rows]
        w = np.ones(len(rows), dtype=np.float32)
        w[: len(weights)] = weights
        model = xgb.XGBClassifier(random_state=bag_seed, **TREE).fit(
            xb, yb, sample_weight=w
        )
        booster = model.get_booster()
        score = model.predict_proba(z)[:, 1]
        if inner:
            return score
        control = xgb.XGBClassifier(random_state=bag_seed, **TREE).fit(xb, yb)
        payload = bytes(booster.save_raw(raw_format="ubj"))
        shap = margin = None
        if explain:
            matrix = xgb.DMatrix(z, nthread=1)
            margin = booster.predict(matrix, output_margin=True)
            shap = booster.predict(matrix, pred_contribs=True, approx_contribs=False)
        return (
            score,
            control.predict_proba(z)[:, 1],
            payload,
            row_bytes(train.iloc[rows]),
            margin,
            shap,
        )

    seeds = [seed + i + 1 for i in range(BAGS)]
    probabilities, controls = [], []
    margins = np.zeros(len(test))
    contributions = np.zeros((len(test), len(names) + 1))
    with ThreadPoolExecutor(max_workers=4) as workers:
        for bag_seed, result in zip(seeds, workers.map(fit_bag, seeds), strict=True):
            if inner:
                probabilities.append(result)
                audit["bags"].append({"seed": bag_seed})
                continue
            score, control, payload, rows, margin, shap = result
            probabilities.append(score)
            controls.append(control)
            prefix = f"{name}/bag-{bag_seed}"
            audit["bags"].append(
                {
                    "seed": bag_seed,
                    "prefix": prefix,
                    "train_rows_sha256": digest(rows),
                    "booster_sha256": digest(payload),
                }
            )
            if archive is not None:
                write_member(archive, prefix + ".ubj", payload)
                write_member(archive, prefix + ".u32", rows)
            if explain:
                contributions += shap
                margins += margin

    scores[PRIMARY] = np.mean(probabilities, axis=0, dtype=float).astype("float32")
    if controls:
        scores[UNWEIGHTED] = np.mean(controls, axis=0, dtype=float).astype("float32")
    split = SplitResult(
        scores,
        observed,
        np.std(probabilities, axis=0, dtype=float).astype("float32"),
        audit,
    )
    if explain:
        split.margin = (margins / BAGS).astype("float32")
        split.base = (contributions[:, -1] / BAGS).astype("float32")
        split.shap = (collapse(contributions[:, :-1] / BAGS, names)).astype("float32")
        err = np.max(
            np.abs(split.shap.sum(axis=1, dtype=float) + split.base - split.margin)
        )
        if err > 1e-4 or not np.isfinite(err):
            raise ValueError(f"TreeSHAP margin additivity failed: {err}")
        audit["max_abs_shap_error"] = float(err)
    return split


def uncertainty(frame, std):
    gap = sum(w * (1.0 - frame[k].to_numpy(dtype=float)) for k, w in GAP.items())
    value = (0.60 * np.minimum(std.astype(float) / 0.10, 1.0) + 0.40 * gap).astype(
        "float32"
    )
    if not np.all(np.isfinite(value) & (value >= 0) & (value <= 1)):
        raise ValueError("Invalid uncertainty inputs")
    tier = np.select(
        [value >= 0.40, value >= 0.20], ["High", "Moderate"], default="Low"
    )
    return gap.astype("float32"), value, tier
