"""Spatial experiments. No regional metric is passed back into a training routine."""

from zipfile import ZipFile

import numpy as np
import pandas as pd

from ml import metrics, spatial
from ml.engine import (
    SEED,
    INNER_FOLDS,
    N_FOLDS,
    MODELS,
    PRIMARY,
    fit_split,
    uncertainty,
)
from ml.features import DOMAINS, GEO_FEATURES, METADATA

LABELS = ["site_count", "deposit_count", "y_site", "y_deposit"]


def counts(frame):
    return {
        "cells": len(frame),
        "sites": int(frame.site_count.sum()),
        "deposits": int(frame.deposit_count.sum()),
        "positive_cells": int(frame.y_site.sum()),
        "deposit_cells": int(frame.y_deposit.sum()),
        "land_area_km2": float(frame.land_area_km2.sum()),
    }


def validate_ratio(eligible, seed):
    """Evaluate the prespecified 6:1 ratio without any outer test, LRO or buffer cell."""
    inner = spatial.folds(eligible, seed, INNER_FOLDS)
    splits = []
    pooled = np.full(len(eligible), np.nan, dtype=np.float32)
    for fold in range(INNER_FOLDS):
        val = inner == fold
        train, test = eligible[~val], eligible[val]
        if set(train.spatial_block_id) & set(test.spatial_block_id):
            raise ValueError("Shared inner validation block")
        fitted = fit_split(
            train, test, seed + 100 * (fold + 1), f"inner_{fold}", inner=True
        )
        pooled[val] = fitted.scores[PRIMARY]
        splits.append(fitted.audit)
    return {
        "fold_seed": seed,
        "splits": splits,
        "metrics": metrics.evaluate(eligible, pooled),
    }


def global_cv(frame, buffers, archive: ZipFile):
    fold_id = spatial.folds(frame, SEED, N_FOLDS)
    eligible = frame.holdout_region.isna().to_numpy() & ~np.logical_or.reduce(
        list(buffers.values())
    )
    audit, inner_metrics = {}, {}
    scores = {name: np.full(len(frame), np.nan, dtype=np.float32) for name in MODELS}
    shap = np.full((len(frame), len(GEO_FEATURES)), np.nan, dtype=np.float32)
    base, margin, std, prop = np.full((4, len(frame)), np.nan, dtype=np.float32)
    for fold in range(N_FOLDS):
        print(
            f"Global spatial fold {fold + 1}/{N_FOLDS}, inner validation and exact SHAP",
            flush=True,
        )
        val = fold_id == fold
        train, test = frame[~val], frame[val]
        blocks = sorted(test.spatial_block_id.unique().tolist())
        if set(train.spatial_block_id).intersection(blocks):
            raise ValueError("Shared outer test block")
        name = f"global/{fold}"
        seed = SEED + 1000 * (fold + 1)
        inner_metrics[name] = validate_ratio(frame[eligible & ~val], seed + 100)
        result = fit_split(train, test, seed, name, archive=archive, explain=True)
        for model in MODELS:
            scores[model][val] = result.scores[model]
        shap[val], base[val], margin[val] = result.shap, result.base, result.margin
        std[val], prop[val] = result.std, result.propensity
        audit[name] = {
            **result.audit,
            "test_blocks": blocks,
            "train": counts(train),
            "test": counts(test),
            "metrics": {m: metrics.evaluate(test, s) for m, s in result.scores.items()},
        }

    for vector in [*scores.values(), shap, base, margin, std, prop]:
        if not np.isfinite(vector).all():
            raise ValueError("Missing or infinite out-of-block result")
    geo = frame[["h3_index", "mineral_id"]]
    pred = frame[["h3_index", "mineral_id", *LABELS]].copy()
    pred["spatial_fold"] = fold_id
    pred["exploration_propensity"] = prop
    pred["prospectivity_score"] = scores[PRIMARY]
    pred["mean_oob_margin"] = margin
    for model in MODELS:
        if model != PRIMARY:
            pred["score_" + model] = scores[model]
    pct = metrics.ranking(frame, scores[PRIMARY]).percentile.to_numpy(dtype=np.float32)
    pred["prospectivity_percentile"] = pct
    pred["prospectivity_tier"] = np.select(
        [pct >= 95, pct >= 85, pct >= 60],
        ["Very High", "High", "Moderate"],
        default="Low",
    )
    pred["uncertainty_ensemble_std"] = std
    (
        pred["uncertainty_data_gap"],
        pred["uncertainty_score"],
        pred["uncertainty_tier"],
    ) = uncertainty(frame, std)
    explanations = geo.copy()
    explanations["shap_base_value"] = base
    for key, domain in DOMAINS.items():
        positions = [
            i for i, f in enumerate(GEO_FEATURES) if METADATA[f]["domain"] == domain
        ]
        explanations["shap_domain_" + key] = (
            shap[:, positions].sum(axis=1, dtype=float).astype("float32")
        )
    for i, feature in enumerate(GEO_FEATURES):
        explanations["shap_" + feature] = shap[:, i]
    importance = [
        {
            "feature": feature,
            "mean_abs_shap": float(np.abs(shap[:, i]).mean(dtype=float)),
        }
        for i, feature in enumerate(GEO_FEATURES)
    ]
    importance.sort(key=lambda d: -d["mean_abs_shap"])
    summary = {
        "folds": audit,
        "nested_validation": {
            "method": "3 inner grouped folds per global training set. All five LRO masks and "
            "their buffers excluded. Evaluate fixed 6:1 with 8 bags. No model selection.",
            "results": inner_metrics,
        },
        "ablation": {
            model: metrics.evaluate(frame, score) for model, score in scores.items()
        },
        "global_shap_importance": importance,
        "max_abs_shap_error": max(x["max_abs_shap_error"] for x in audit.values()),
        "uncertainty_tier_counts": pred.uncertainty_tier.value_counts().to_dict(),
        "prospectivity_tier_counts": pred.prospectivity_tier.value_counts().to_dict(),
    }
    return pred, explanations, summary


def blind_cv(frame, sites, buffers, archive: ZipFile):
    regions, tables = {}, []
    for i, region in enumerate(spatial.REGIONS):
        print(f"Blind region {region}", flush=True)
        held = frame.holdout_region.eq(region).to_numpy(dtype=bool, na_value=False)
        buffer = buffers[region]
        train = frame[~(held | buffer)]
        test = frame[held]
        result = fit_split(
            train, test, SEED + 10000 + 1000 * i, f"blind/{region}", archive=archive
        )
        score = result.scores[PRIMARY]
        rank = metrics.ranking(test, score)
        table = test[["h3_index", "mineral_id", "holdout_region", *LABELS]].copy()
        table["blind_score"] = score
        table["blind_area_percentile"] = rank.percentile
        table["top_area_pct"] = rank.area_pct
        table["blind_rank"] = rank["rank"]
        table["blind_uncertainty_std"] = result.std
        table["exploration_propensity"] = result.propensity
        for budget in metrics.BUDGETS:
            col = f"in_top_{budget}pct"
            table[col] = rank[col]
        for model in MODELS:
            if model != PRIMARY:
                table["score_" + model] = result.scores[model]
        tables.append(table)
        regions[region] = {
            "train": counts(train),
            "buffer": counts(frame[buffer]),
            "test": counts(test),
            "audit": result.audit,
            "ablation": {m: metrics.evaluate(test, result.scores[m]) for m in MODELS},
            "site_recovery": metrics.site_recovery(test, score, sites),
        }
    blind = pd.concat(tables).sort_index()
    if not blind.index.equals(frame[frame.holdout_region.notna()].index):
        raise ValueError("Blind prediction alignment failed")
    return blind, regions
