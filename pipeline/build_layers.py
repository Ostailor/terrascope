"""Bake the Phase 4 Cesium globe overlays from the published geographic and model snapshots."""

import argparse
import json
import re
import warnings
from pathlib import Path
from tempfile import TemporaryDirectory

import geopandas as gpd
import h3.api.basic_int as h3
import numpy as np
import pandas as pd
import rasterio
from rasterio.errors import NotGeoreferencedWarning
from rasterio.features import rasterize
from rasterio.transform import from_bounds

from features.common import PROCESSED, PROVENANCE, fetch, save_json, sha256, utc
from ml.metrics import ranking

WIDTH, HEIGHT = 3600, 1800
BOUNDS = (-180, -90, 180, 90)
OUTPUT = PROCESSED / "layers"

# Physical values, sRGB, opacity byte, display label. Transparency leaves imagery
# visible at the low end without confusing a real low value with a null.
PROSPECTIVITY = (
    (0, "#301936", 20, "Low"),
    (35, "#6C193E", 48, "35"),
    (60, "#B12543", 113, "Moderate"),
    (75, "#E43A2C", 172, "75"),
    (85, "#FF691C", 225, "High"),
    (95, "#FFAC24", 252, "Very High"),
    (99, "#FFDF60", 255, "99"),
    (100, "#FFFBD2", 255, "100"),
)
MODELS = {
    "weighted_pu": ("xgb_pu_bias_aware", "Bias-Aware PU · Primary"),
    "pu": ("xgb_pu_unweighted", "Unweighted PU"),
    "naive": ("xgb_naive", "Naive XGBoost"),
    "logistic": ("logistic_baseline", "Logistic Baseline"),
}
UNCERTAINTY = {
    "combined": (
        "uncertainty_score",
        "Combined Uncertainty",
        "score",
        "60% normalized disagreement across eight PU bags and 40% data coverage gap.",
        (0, 0.10, 0.20, 0.40, 0.60, 1),
    ),
    "epistemic": (
        "uncertainty_ensemble_std",
        "Model Disagreement (Std)",
        "σ",
        "Standard deviation of the eight held-out primary bag scores.",
        (0, 0.005, 0.015, 0.035, 0.06, 0.10),
    ),
    "data_gap": (
        "uncertainty_data_gap",
        "Data Coverage Gap",
        "fraction",
        "Mean missing fraction for bedrock, lithology, age, magnetic and gravity data.",
        (0, 0.05, 0.12, 0.20, 0.45, 1),
    ),
}
AGE = (
    (0, "#FFF4B1", 228, "0 Ma"),
    (66, "#F6D568", 240, "66 Ma"),
    (100, "#87CF71", 240, "100 Ma"),
    (200, "#28B4A1", 244, "200 Ma"),
    (252, "#4593CD", 244, "252 Ma"),
    (539, "#916AC2", 244, "539 Ma"),
    (1000, "#D85B89", 248, "1 Ga"),
    (4000, "#991E52", 250, "4 Ga"),
)
IGNEOUS = (
    (0, "#162C44", 96, "0%"),
    (25, "#205E79", 177, "25%"),
    (50, "#11A69E", 224, "50%"),
    (75, "#80DEC2", 240, "75%"),
    (100, "#FFF195", 255, "100%"),
)
ROCK_FALLBACK = {
    "sedimentary": "#E6BD71",
    "plutonic": "#FB7980",
    "volcanic": "#B269BF",
    "metamorphic": "#6ABC9C",
    "unconsolidated": "#FDE7A1",
}


def _inputs(mineral):
    model_path = PROVENANCE / f"model_xgb_{mineral}.json"
    feature_path = PROVENANCE / "features_h3_r4.json"
    model, features = (
        json.loads(path.read_text()) for path in (model_path, feature_path)
    )
    filenames = [
        "grid_h3_r4.parquet",
        "features_h3_r4.parquet",
        f"predictions_{mineral}.parquet",
    ]
    pins = {**model["inputs_sha256"], **model["artifacts_sha256"]}
    paths = [PROCESSED / name for name in filenames] + [feature_path]
    hashes = {path.name: sha256(path) for path in paths}
    for name, digest in hashes.items():
        if digest != pins[name]:
            raise ValueError(
                f"Model provenance mismatch for {name}. Rebuild the model first."
            )
    hashes[model_path.name] = sha256(model_path)
    grid, geology, predictions = (pd.read_parquet(path) for path in paths[:3])
    if not grid.h3_index.is_unique or any(
        not grid.h3_index.equals(other.h3_index) for other in (geology, predictions)
    ):
        raise ValueError("Layer inputs must share the canonical ordered H3 key")
    if not predictions.mineral_id.eq(mineral).all():
        raise ValueError("Wrong prediction mineral")
    return grid, geology, predictions, features["sources"]["grid"], hashes


def _footprint(grid, sources):
    """Assign land pixels by their true H3 center, with 3×3 coastline alpha sampling."""
    shapes = []
    for name in ("land", "minor_islands"):
        raw = next(r for r in sources if r["filename"].endswith(f"10m_{name}.zip"))
        path = fetch(raw["filename"], raw["url"], citation=raw["citation"])
        if sha256(path) != raw["sha256"]:
            raise ValueError(f"{name} changed since the grid build")
        shapes.extend(gpd.read_file(f"zip://{path}", columns=[]).geometry)
    mask = rasterize(
        shapes,
        out_shape=(3 * HEIGHT, 3 * WIDTH),
        transform=from_bounds(*BOUNDS, 3 * WIDTH, 3 * HEIGHT),
        dtype="uint8",
        default_value=1,
    )
    # A pixel whose center lies offshore must always stay fully transparent.
    centers = mask[1::3, 1::3]
    centers[HEIGHT * 5 // 6 :] = 0
    y, x = np.nonzero(centers)
    coverage = mask.reshape(HEIGHT, 3, WIDTH, 3).sum(axis=(1, 3), dtype=np.uint8)[y, x]
    rows = {int(key, 16): i for i, key in enumerate(grid.h3_index)}
    lat = 90 - (y + 0.5) * 180 / HEIGHT
    lon = (x + 0.5) * 360 / WIDTH - 180
    ids = np.fromiter(
        (rows.get(h3.latlng_to_cell(a, b, 4), -1) for a, b in zip(lat, lon)),
        dtype=np.int32,
        count=len(y),
    )
    valid = ids >= 0
    return y[valid], x[valid], ids[valid], coverage[valid]


def _ramp(values, stops, *, log=False):
    """Map values to one RGBA color per cell. Preserve missing values as transparent."""
    x = np.asarray(values, dtype=np.float64)
    valid = np.isfinite(x)
    colors = np.zeros((len(x), 4), dtype=np.uint8)
    points = np.array([s[0] for s in stops], dtype=float)
    if log:
        points = np.log1p(points)
    rgba = np.array([[*bytes.fromhex(h[1:]), a] for _, h, a, _ in stops])
    for channel in range(4):
        colors[valid, channel] = np.rint(np.interp(x[valid], points, rgba[:, channel]))
    return colors


def _maps(grid, geology, predictions):
    for key, (model, title) in MODELS.items():
        field = "prospectivity_score" if key == "weighted_pu" else "score_" + model
        pct = ranking(grid, predictions[field].to_numpy()).percentile.to_numpy(
            dtype=np.float32
        )
        if key == "weighted_pu" and not np.array_equal(
            pct, predictions.prospectivity_percentile
        ):
            raise ValueError("Primary percentile differs from the model snapshot")
        yield (
            "predictions",
            key,
            title,
            model,
            field,
            "percentile",
            "Out-of-block relative prospectivity, ranked by clipped global land area.",
            PROSPECTIVITY,
            _ramp(pct, PROSPECTIVITY),
        )

    for key, (field, title, unit, description, points) in UNCERTAINTY.items():
        colors = ("#314663", "#52578F", "#844BD1", "#DE40AE", "#FF7466", "#FFD66B")
        stops = tuple(
            (v, c, a, str(v))
            for v, c, a in zip(
                points, colors, (88, 155, 199, 233, 250, 255), strict=True
            )
        )
        yield (
            "uncertainty",
            key,
            title,
            None,
            field,
            unit,
            description,
            stops,
            _ramp(predictions[field], stops),
        )

    rgba = np.zeros((len(grid), 4), dtype=np.uint8)
    palette = geology.geo_map_color_hex.fillna(
        geology.geo_dominant_rock_class.map(ROCK_FALLBACK)
    )
    for i, color in enumerate(palette):
        if pd.notna(color):
            rgba[i] = [*bytes.fromhex(color[1:]), 255]
    # These represent example legend colors, not a universal lithology-to-color key.
    samples = tuple(
        (i, h, 255, h) for i, h in enumerate(palette.value_counts().index[:6])
    )
    yield (
        "geology",
        "lithology",
        "Lithology (Macrostrat)",
        None,
        "geo_map_color_hex",
        "map units",
        "Dominant map-unit colors from Macrostrat. Color meanings vary by source map.",
        samples,
        rgba,
    )
    yield (
        "geology",
        "age",
        "Geological Age (Ma)",
        None,
        "geo_age_log_ma",
        "Ma",
        "Mapped rock age on a logarithmic scale, from younger to older units.",
        AGE,
        _ramp(geology.geo_age_log_ma, AGE, log=True),
    )
    yield (
        "geology",
        "igneous",
        "Igneous Fraction",
        None,
        "geo_frac_igneous",
        "%",
        "Plutonic and volcanic share of classified surface geology.",
        IGNEOUS,
        _ramp(100 * geology.geo_frac_igneous, IGNEOUS),
    )


def _write(path, rgba, footprint):
    y, x, ids, coverage = footprint
    image = np.zeros((HEIGHT, WIDTH, 4), dtype=np.uint8)
    pixels = rgba[ids]
    pixels[:, 3] = (pixels[:, 3].astype(np.uint16) * coverage + 4) // 9
    image[y, x] = pixels
    # PNG carries no separate georeferencing. The manifest supplies the global extent.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
        with rasterio.open(
            path,
            "w",
            driver="PNG",
            width=WIDTH,
            height=HEIGHT,
            count=4,
            dtype="uint8",
            zlevel=6,
        ) as dst:
            dst.write(np.moveaxis(image, -1, 0))
    return int(np.count_nonzero(pixels[:, 3]))


def build(mineral="copper"):
    if not re.fullmatch("[a-z][a-z0-9_]*", mineral):
        raise ValueError("Invalid mineral ID")
    grid, geology, predictions, sources, hashes = _inputs(mineral)
    print("Assigning land pixels to canonical H3 cells…", flush=True)
    footprint = _footprint(grid, sources)
    manifest = {
        "version": 1,
        "mineral_id": mineral,
        "built_at": utc(),
        "width": WIDTH,
        "height": HEIGHT,
        "bounds": list(BOUNDS),
        "format": "RGBA8",
        "crs": "EPSG:4326",
        "resolution": 4,
        "grid_cells": len(grid),
        "sampled_cells": len(np.unique(footprint[2])),
        "inputs_sha256": hashes,
        "code_sha256": {
            p.name: sha256(p)
            for p in (
                Path(__file__),
                Path(__file__).parent / "ml/metrics.py",
                Path(__file__).parent / "uv.lock",
            )
        },
        "land_sources": [
            s
            for s in sources
            if s["filename"].endswith(("10m_land.zip", "10m_minor_islands.zip"))
        ],
        "method": "North-up equirectangular. H3 R4 at each pixel center, intersected with Natural Earth land and minor islands north of 60°S. Coastline alpha uses 3×3 land support. Values outside the grid and null measurements are transparent. Some small coastal fragments have no pixel center at this scale.",
        "prospectivity": "Phase 3 clipped-land cumulative percentiles, ties broken by ascending H3 key.",
        "palette": "Linear interpolation of sRGB and alpha by stop value. Age uses log1p(Ma). Lithology uses the published map-unit color with class fallback. Its stops are examples only.",
        "rock_fallback": ROCK_FALLBACK,
        "layers": [],
    }
    OUTPUT.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=OUTPUT) as tmp:
        for mode, key, title, model, field, unit, desc, stops, rgba in _maps(
            grid, geology, predictions
        ):
            stem = {
                "predictions": mineral + "_prospectivity",
                "uncertainty": mineral + "_uncertainty",
                "geology": "geology",
            }[mode]
            layer_id = f"{stem}_{key}"
            path = Path(tmp) / f"{layer_id}.png"
            visible = _write(path, rgba, footprint)
            manifest["layers"].append(
                {
                    "id": layer_id,
                    "filename": path.name,
                    "mode": mode,
                    "sublayer": key,
                    "title": title,
                    "description": desc,
                    "legend_stops": [
                        {"value": v, "color": c, "label": s} for v, c, _, s in stops
                    ],
                    "alpha_stops": [a for _, _, a, _ in stops],
                    "unit": unit,
                    "model_key": model,
                    "field": field,
                    "sha256": sha256(path),
                    "bytes": path.stat().st_size,
                    "visible_pixels": visible,
                    "valid_cells": int(np.count_nonzero(rgba[:, 3])),
                }
            )
            print(
                f"{path.name}  {visible:,} pixels  {path.stat().st_size:,} bytes",
                flush=True,
            )
        for layer in manifest["layers"]:
            filename = layer["filename"]
            (Path(tmp) / filename).replace(OUTPUT / filename)
        save_json(manifest, PROVENANCE / f"layers_{mineral}.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mineral", default="copper")
    build(parser.parse_args().mineral)
