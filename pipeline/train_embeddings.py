"""Train the label-free geology index and audit a separate neural copper model."""

from importlib.metadata import distribution
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from features.common import PROCESSED, PROVENANCE, save_json, save_parquet, sha256, utc
from ml import features, metrics, spatial
from ml.engine import SEED, digest
from ml.patches import load_patches
from train_copper import load_inputs, parquet

ROOT = Path(__file__).resolve().parent
MINERAL = "copper"
NN = "multimodal_nn"


def reference_snapshot(mineral, inputs):
    path = PROVENANCE / f"model_xgb_{mineral}.json"
    reference = json.loads(path.read_text())
    if inputs != reference["inputs_sha256"] or reference["X_geo"] != list(
        features.GEO_FEATURES
    ):
        raise ValueError(
            "Current data or predictors differ from the Phase 3 experiment"
        )
    inputs[path.name] = sha256(path)
    for filename in [
        f"models_{mineral}.zip",
        f"predictions_{mineral}.parquet",
        f"blind_predictions_{mineral}.parquet",
        f"blind_metrics_{mineral}.json",
    ]:
        inputs[filename] = sha256(PROCESSED / filename)
        if inputs[filename] != reference["artifacts_sha256"][filename]:
            raise ValueError(f"Phase 3 artifact mismatch: {filename}")
    return reference


def archived_rows(archive, name, part, audit, mask):
    """Check split identity independently of the split-generation implementation."""
    payload = archive.read(f"{name}/{part}.u32")
    rows = np.frombuffer(payload, dtype="<u4")
    if digest(payload) != audit[part + "_rows_sha256"] or not np.array_equal(
        rows, np.flatnonzero(mask)
    ):
        raise ValueError(f"Not the Phase 3 split: {name}/{part}")
    return rows


def benchmark(frame, patches, buffers, reference, stage, mineral):
    from ml import neural

    assignment = spatial.folds(frame, SEED)
    prior = pq.read_table(
        PROCESSED / f"predictions_{mineral}.parquet",
        columns=["h3_index", "spatial_fold"],
    )
    if not np.array_equal(
        prior["spatial_fold"].to_numpy(), assignment
    ) or not np.array_equal(prior["h3_index"].to_numpy(), frame.h3_index):
        raise ValueError("Published spatial folds or cell order changed")
    global_scores = np.full(len(frame), np.nan, dtype=np.float32)
    blind_scores = np.full_like(global_scores, np.nan)
    audits = {}
    blind_metrics = {}
    plan = []
    for i in range(5):
        name = f"global/{i}"
        plan.append(
            (
                name,
                assignment != i,
                assignment == i,
                reference["global_cv"]["folds"][name],
            )
        )
    for region in spatial.REGIONS:
        held = frame.holdout_region.eq(region).to_numpy(dtype=bool, na_value=False)
        plan.append(
            (
                f"blind/{region}",
                ~(held | buffers[region]),
                held,
                reference["lro"][region]["audit"],
            )
        )
    with ZipFile(PROCESSED / f"models_{mineral}.zip") as archive:
        for name, train, test, audit in plan:
            training = archived_rows(archive, name, "train", audit, train)
            evaluation = archived_rows(archive, name, "test", audit, test)
            print(
                f"Fitting {name}: {len(training):,} train, {len(evaluation):,} test",
                flush=True,
            )
            # Bias covariates and observed labels enter the training loss only.
            columns = [*features.GEO_FEATURES, *features.BIAS_FEATURES]
            prob, details = neural.fit_supervised(
                frame.loc[training, columns + ["y_site"]],
                frame.loc[evaluation, columns],
                patches,
                audit["seed"],
            )
            if prob.shape != (len(evaluation),) or not np.all(
                (0 <= prob) & (prob <= 1)
            ):
                raise ValueError(f"Invalid probabilities in {name}")
            scores = global_scores if name.startswith("global/") else blind_scores
            if np.isfinite(scores[evaluation]).any():
                raise ValueError("Overlapping test rows")
            scores[evaluation] = prob
            report = metrics.evaluate(frame.iloc[evaluation], scores[evaluation])
            audits[name] = {
                "seed": audit["seed"],
                "training": details,
                "train_rows_sha256": audit["train_rows_sha256"],
                "test_rows_sha256": audit["test_rows_sha256"],
                "metrics": report,
            }
            if name.startswith("blind/"):
                region = name.split("/")[1]
                blind_metrics[region] = {
                    **reference["lro"][region]["ablation"],
                    NN: report,
                }
            print(
                f"  ROC {report['roc_auc']:.4f} AP {report['average_precision']:.4f}",
                flush=True,
            )
    if not np.isfinite(global_scores).all() or not np.array_equal(
        np.isfinite(blind_scores), frame.holdout_region.notna()
    ):
        raise ValueError("Incorrect neural prediction coverage")
    output = frame[["h3_index", "mineral_id", "holdout_region"]].copy()
    output["spatial_fold"] = assignment
    output["multimodal_score"] = global_scores
    output["blind_score"] = blind_scores
    parquet(output, stage / f"multimodal_predictions_{mineral}.parquet")
    return audits, {
        "global_cv": {
            **reference["global_cv"]["ablation"],
            NN: metrics.evaluate(frame, global_scores),
        },
        "lro": blind_metrics,
    }


def publish_vectors(stage, keys, vectors):
    import faiss
    from ml import retrieval

    if vectors.dtype != np.float32 or vectors.shape != (len(keys), 64):
        raise ValueError("Expected one float32 64-vector per canonical cell")
    if (
        not np.isfinite(vectors).all()
        or np.any(vectors < 0)
        or np.max(np.abs(np.linalg.norm(vectors, axis=1) - 1)) >= 1e-4
    ):
        raise ValueError("Invalid embedding values or norms")
    values = pa.FixedSizeListArray.from_arrays(
        pa.array(vectors.ravel(), type=pa.float32()), 64
    )
    table = pa.table(
        {"h3_index": pa.array(keys, type=pa.string()), "embedding": values}
    )
    save_parquet(table, stage / "embeddings_h3_r4.parquet")
    path = stage / "faiss_geology_h3_r4.index"
    faiss.write_index(retrieval.make_index(vectors), str(path))
    index = faiss.read_index(str(path))
    if not isinstance(index, faiss.IndexFlatIP) or not np.array_equal(
        index.reconstruct_n(0, index.ntotal), vectors
    ):
        raise ValueError("Index serialization changed vector rows")
    return index


def environment():
    result = {"python": platform.python_version(), "system": platform.platform()}
    for name in ("torch", "faiss-cpu", "numpy", "pyarrow", "scikit-learn", "rasterio"):
        pkg = distribution(name)
        wheel = pkg.read_text("WHEEL") or ""
        result[name] = {
            "version": pkg.version,
            "wheel_tags": [s[5:] for s in wheel.splitlines() if s.startswith("Tag: ")],
        }
    return result


def _learn(frame, buffers, reference, stage, mineral):
    from ml import neural

    patches, patch_meta = load_patches(frame[["h3_index", "lat", "lon"]])
    print(f"Verified {patches.shape} native raster patches", flush=True)
    geo = frame.loc[:, list(neural.SURFACE_FEATURES)].copy()
    vectors, encoder = neural.fit_contrastive(geo, patches)
    splits, results = benchmark(frame, patches, buffers, reference, stage, mineral)
    return vectors, encoder, patch_meta, splits, results


def compare_representations(mineral, inputs, audit, stage, frame, sites):
    """Keep the first experiment immutable across repeat builds of this release."""
    from ml import retrieval

    origin = PROVENANCE / "history" / f"embeddings_{mineral}_v1.json"
    previous = json.loads(origin.read_bytes())
    if previous["version"] != 1 or previous["mineral_id"] != mineral:
        raise ValueError("Expected Phase 6 retrieval provenance")
    paired = all(
        inputs[name] == previous["inputs_sha256"][name]
        for name in (
            "grid_h3_r4.parquet",
            "features_h3_r4.parquet",
            f"deposits_{mineral}.parquet",
        )
    )
    # Measure the same four correlations for the raw control as for the learned spaces.
    baseline = retrieval.raw_audit(frame, sites)
    return {
        "phase6_manifest": str(origin.relative_to(PROVENANCE)),
        "phase6_sha256": sha256(origin),
        "same_geographic_feature_and_observation_inputs": paired,
        "supervised_parquet_identical": sha256(
            stage / f"multimodal_predictions_{mineral}.parquet"
        )
        == previous["artifacts_sha256"][f"multimodal_predictions_{mineral}.parquet"],
        "phase6_overlapping": previous["retrieval"],
        "phase7_disjoint": audit,
        "standardized_physical": {**audit["raw_geo"], **baseline},
    }


def train(mineral=MINERAL):
    from ml import retrieval

    frame, sites, buffers, inputs = load_inputs(mineral)
    reference = reference_snapshot(mineral, inputs)
    with TemporaryDirectory(prefix=".stage-", dir=PROCESSED) as tmp:
        stage = Path(tmp)
        # The macOS PyTorch and FAISS wheels ship different OpenMP runtimes.
        # Spawn a clean interpreter for training, never load both in one process.
        with ProcessPoolExecutor(
            max_workers=1, mp_context=get_context("spawn")
        ) as pool:
            vectors, encoder, patch_meta, splits, results = pool.submit(
                _learn, frame, buffers, reference, stage, mineral
            ).result()
        index = publish_vectors(stage, frame.h3_index, vectors)
        print(f"IndexFlatIP: {index.ntotal:,} x {index.d}", flush=True)
        audit = retrieval.audit(index, frame, sites)
        code = [
            Path(__file__),
            ROOT / "train_copper.py",
            ROOT / "uv.lock",
            ROOT / "features/common.py",
            *sorted((ROOT / "ml").glob("*.py")),
        ]
        paths = sorted(stage.iterdir())
        manifest = {
            "version": 2,
            "comparison": compare_representations(
                mineral, inputs, audit, stage, frame, sites
            ),
            "built_at": utc(),
            "mineral_id": mineral,
            "inputs_sha256": inputs,
            "artifacts_sha256": {p.name: sha256(p) for p in paths},
            "code_sha256": {str(p.relative_to(ROOT)): sha256(p) for p in code},
            "environment": environment(),
            "patches": patch_meta,
            "X_geo": features.GEO_FEATURES,
            "categories": features.CATEGORIES,
            "index": {
                "type": "IndexFlatIP",
                "dimension": index.d,
                "rows": index.ntotal,
                "key": "h3_index",
                "order": "ascending canonical grid",
                "metric": "cosine (unit L2)",
            },
            "contrastive": encoder,
            "supervised": {
                "splits": splits,
                "spatial": reference["spatial"],
                "evaluation": metrics.METHOD,
                "weighting": reference["configuration"]["weighting"],
                "X_bias_loss_only": features.BIAS_FEATURES,
            },
            "benchmark": results,
            "retrieval": audit,
        }
        target = PROVENANCE / f"embeddings_{mineral}.json"
        save_json(manifest, stage / target.name)
        for path in paths:
            path.replace(PROCESSED / path.name)
        (stage / target.name).replace(target)
        print(f"Published {target}", flush=True)


if __name__ == "__main__":
    train()
