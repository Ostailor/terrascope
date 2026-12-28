"""Run independent feature stages, then publish a verified, mineral-neutral grid join."""

import argparse
import importlib
import json
from pathlib import Path

import pyarrow.parquet as pq

from features.common import (
    PROCESSED,
    PROVENANCE,
    RAW,
    reset_sources,
    save_json,
    save_parquet,
    sha256,
    sources,
)

STAGES = ("tectonics", "accessibility", "topography", "magnetic", "gravity", "geology")
RASTERS = {"topography", "magnetic", "gravity"}
CACHE = RAW / "feature_stages"
GRID = PROCESSED / "grid_h3_r4.parquet"
BOUNDARIES = PROCESSED / "tectonic_boundaries.geojson"


def fingerprint(stage, grid_hash):
    """Invalidate on grid, code or dependency changes, independently per modality."""
    module = Path(__file__).resolve().parent
    names = ["build_features.py", "build_grid.py", "uv.lock", "features/common.py"]
    if stage in RASTERS:
        names += [
            "features/raster.py",
            "features/gravity.py" if stage == "gravity" else "features/noaa.py",
        ]
    else:
        names.append(f"features/{stage}.py")
        if stage in ("accessibility", "tectonics"):
            names.append("features/distance.py")
    return {
        "grid_sha256": grid_hash,
        "code": {n: sha256(module / n) for n in sorted(set(names))},
    }


def aligned(grid, table, name):
    if not table["h3_index"].equals(grid["h3_index"]):
        raise ValueError(
            f"{name} must return exactly one row per grid cell, in canonical order"
        )


def run_stage(stage, grid, grid_hash, force):
    cache = CACHE / f"{stage}.parquet"
    meta = cache.with_suffix(".json")
    inputs = fingerprint(stage, grid_hash)
    if not force and cache.exists() and meta.exists():
        entry = json.loads(meta.read_text())
        if (
            entry["inputs"] == inputs
            and entry["sha256"] == sha256(cache)
            and (
                stage != "tectonics"
                or (
                    BOUNDARIES.exists()
                    and entry["boundaries_sha256"] == sha256(BOUNDARIES)
                )
            )
            and all(
                (RAW / s["filename"]).exists()
                and sha256(RAW / s["filename"]) == s["sha256"]
                for s in entry["sources"]
            )
        ):
            table = pq.read_table(cache)
            aligned(grid, table, stage)
            print(f"{stage}: verified cache", flush=True)
            return table, entry
    reset_sources()
    print(f"{stage}: building", flush=True)
    if stage in RASTERS:
        from features.raster import build

        table, method = build(grid, stage)
    else:
        module = importlib.import_module(f"features.{stage}")
        table = module.build(grid)
        method = module.METHOD
    aligned(grid, table, stage)
    if not sources():
        raise ValueError(f"{stage} did not register any sources")
    save_parquet(table, cache)
    entry = {
        "inputs": inputs,
        "method": method,
        "sources": sources(),
        "sha256": sha256(cache),
    }
    if stage == "tectonics":
        entry["boundaries_sha256"] = sha256(BOUNDARIES)
    save_json(entry, meta)
    print(
        f"{stage}: {table.num_rows:,} cells, {len(sources())} source files", flush=True
    )
    return table, entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--only",
        nargs="+",
        choices=STAGES,
        help="Build selected caches without publishing",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Recompute stage(s) from verified raw files",
    )
    parser.add_argument(
        "--mineral", default="copper", help="Observation snapshot for diagnostics only"
    )
    args = parser.parse_args()
    CACHE.mkdir(exist_ok=True)
    grid = pq.read_table(GRID)
    digest = sha256(GRID)
    if not grid.num_rows or grid["h3_index"].to_pylist() != sorted(
        set(grid["h3_index"].to_pylist())
    ):
        raise ValueError("Grid is empty, duplicated or unordered")
    features = grid.select(["h3_index"])
    metadata = {}
    for stage in args.only or STAGES:
        table, metadata[stage] = run_stage(stage, grid, digest, args.force)
        for name in table.column_names:
            if name != "h3_index":
                if name in features.column_names or name in grid.column_names:
                    raise ValueError(f"Duplicate column {name}")
                features = features.append_column(name, table[name])
    if args.only:
        return
    from features.diagnostics import report

    grid_metadata = json.loads((RAW / "grid_metadata.json").read_text())
    if grid_metadata["grid_sha256"] != digest or sha256(GRID) != digest:
        raise ValueError(
            "Grid changed during run or provenance does not match. Rerun build_grid.py."
        )
    # The only step allowed to open observations is the read-only audit below.
    manifest = report(grid, features, grid_metadata, metadata, args.mineral)
    manifest["code_sha256"]["features/diagnostics.py"] = sha256(
        Path(__file__).parent / "features/diagnostics.py"
    )
    output = PROCESSED / "features_h3_r4.parquet"
    save_parquet(features, output)
    manifest["features_sha256"] = sha256(output)
    save_json(manifest, PROVENANCE / "features_h3_r4.json")
    print(f"Published {features.num_rows:,} × {features.num_columns} to {output}")


if __name__ == "__main__":
    main()
