"""TerraScope Phase 3. Run from the root with uv run --project pipeline pipeline/train_copper.py."""

import json
import platform
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from importlib.metadata import version

import pyarrow as pa
import pyarrow.parquet as pq

from features.common import PROCESSED, PROVENANCE, save_json, save_parquet, sha256, utc
from ml import features, metrics, spatial
from ml.engine import CONFIG, PRIMARY
from ml.evaluation import blind_cv, counts, global_cv

MINERAL = "copper"
ROOT = Path(__file__).resolve().parent


def load_inputs(mineral):
    paths = [
        PROCESSED / name
        for name in (
            "grid_h3_r4.parquet",
            "features_h3_r4.parquet",
            f"deposits_{mineral}.parquet",
        )
    ]
    sources = [
        PROVENANCE / name for name in ("features_h3_r4.json", f"usgs_{mineral}.json")
    ]
    geo, usgs = [json.loads(p.read_text()) for p in sources]
    expected = [geo["grid_sha256"], geo["features_sha256"], usgs["parquet_sha256"]]
    hashes = {p.name: sha256(p) for p in paths + sources}
    if [hashes[p.name] for p in paths] != expected:
        raise ValueError(
            "Inputs differ from published provenance. Rebuild the upstream snapshots."
        )
    grid, attributes, sites = [pq.read_table(p).to_pandas() for p in paths]
    if (
        not grid.h3_index.equals(attributes.h3_index)
        or not grid.h3_index.is_monotonic_increasing
    ):
        raise ValueError("Feature order differs from canonical grid")
    if not sites.mineral_id.eq(mineral).all():
        raise ValueError("Unexpected mineral in observation table")
    if (
        not ((grid.land_area_km2 > 0) & (grid.land_area_km2 <= grid.area_km2)).all()
        or abs(grid.land_area_km2.sum() - geo["land_area_km2"]) > 0.001
    ):
        raise ValueError("Invalid clipped areas or denominator")
    mask = spatial.buffers(grid)
    frame = spatial.label_cells(grid, sites).join(attributes.drop(columns="h3_index"))
    frame["mineral_id"] = mineral
    return frame, sites, mask, hashes


def parquet(frame, path):
    table = pa.Table.from_pandas(frame, preserve_index=False).replace_schema_metadata(
        None
    )
    for i, field in enumerate(table.schema):
        if pa.types.is_large_string(field.type):
            table = table.set_column(i, field.name, table.column(i).cast(pa.string()))
    save_parquet(table, path)


def train(mineral=MINERAL):
    frame, sites, buffers, inputs = load_inputs(mineral)
    print(
        f"Validated {len(frame):,} cells, {frame.y_site.sum():,} observed and {frame.y_deposit.sum():,} deposit cells.",
        flush=True,
    )
    provenance = PROVENANCE / f"model_xgb_{mineral}.json"
    with TemporaryDirectory(dir=PROCESSED) as directory:
        stage = Path(directory)
        with ZipFile(stage / f"models_{mineral}.zip", "w") as archive:
            predictions, shap, cv = global_cv(frame, buffers, archive)
            blind, regions = blind_cv(frame, sites, buffers, archive)
        for name, table in (
            ("predictions", predictions),
            ("shap", shap),
            ("blind_predictions", blind),
        ):
            parquet(table, stage / f"{name}_{mineral}.parquet")
        save_json(features.METADATA, stage / "feature_metadata.json")
        save_json(
            {
                "mineral_id": mineral,
                "primary_model": PRIMARY,
                "method": metrics.METHOD,
                "spatial": spatial.METHOD,
                "regions": regions,
            },
            stage / f"blind_metrics_{mineral}.json",
        )
        paths = sorted(stage.iterdir())
        hashes = {p.name: sha256(p) for p in paths}
        code = [
            ROOT / "train_copper.py",
            ROOT / "uv.lock",
            ROOT / "features/common.py",
            ROOT / "features/diagnostics.py",
            *sorted((ROOT / "ml").glob("*.py")),
        ]
        manifest = {
            "version": 1,
            "mineral_id": mineral,
            "primary_model": PRIMARY,
            "built_at": utc(),
            "inputs_sha256": inputs,
            "artifacts_sha256": hashes,
            "code_sha256": {str(p.relative_to(ROOT)): sha256(p) for p in code},
            "environment": {
                "python": platform.python_version(),
                "platform": platform.platform(),
                **{
                    lib: version(lib)
                    for lib in ("xgboost", "scikit-learn", "numpy", "pandas", "pyarrow")
                },
            },
            "feature_version": features.VERSION,
            "X_geo": features.GEO_FEATURES,
            "X_bias": features.BIAS_FEATURES,
            "categorical_vocabulary": features.CATEGORIES,
            "domains": features.DOMAINS,
            "encoding": "Fold-local fixed-vocabulary dummies, numeric predictors first, then categorical groups in contract order. Unknowns remain missing.",
            "bias_exclusion": "bias_unconsolidated_cover aliases geo_frac_unconsolidated. Only the physical feature enters modeling.",
            "configuration": CONFIG,
            "spatial": spatial.METHOD,
            "metrics": metrics.METHOD,
            "population": counts(frame),
            "global_cv": cv,
            "lro": {
                r: {k: v for k, v in info.items() if k != "site_recovery"}
                for r, info in regions.items()
            },
            "archive": "Primary boosters in UBJSON. Each .u32 contains ordered little-endian uint32 row positions in the sorted grid. "
            "train/test files are sets for each split. Each bag has its own actual training row list.",
            "explanation": "Exact pred_contribs, grouped back to source features and averaged over the same eight held-out boosters. "
            "Base plus contributions equals mean_oob_margin. Score is mean of probabilities.",
        }
        save_json(manifest, stage / provenance.name)
        for path in paths:
            path.replace(PROCESSED / path.name)
        (stage / provenance.name).replace(provenance)
    print(
        f"Published {len(predictions):,} global and {len(blind):,} LRO rows. Maximum SHAP residual {cv['max_abs_shap_error']:.3g}."
    )
    for name, score in cv["ablation"].items():
        print(
            f"{name:24s} ROC {score['roc_auc']:.4f} AP {score['average_precision']:.4f} site capture@10 {score['capture']['10']['site_recall']:.1%}"
        )


if __name__ == "__main__":
    train()
