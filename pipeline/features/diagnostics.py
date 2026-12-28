"""Post-build observation audit. No grid selection, fold design or feature fitting here."""

import json
import re

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from scipy.stats import mannwhitneyu, wilcoxon

from features.common import PROCESSED, PROVENANCE, RAW, sha256, utc

REGIONS = ("chile", "peru", "indonesia_sw_pacific", "sw_usa", "tethyan_belt")
SIGNALS = (
    "tect_dist_convergent_km",
    "tect_in_orogen",
    "topo_elev_mean_m",
    "topo_relief_m",
    "geo_frac_igneous",
    "geophys_grav_bouguer_mean_mgal",
    "geophys_mag_std_nt",
)


def _stats(values):
    valid = values.dropna().to_numpy(dtype=np.float64)
    return {
        "n": len(valid),
        "mean": float(valid.mean()) if len(valid) else None,
        "median": float(np.median(valid)) if len(valid) else None,
    }


def _signal(data, present, deposits):
    """One vote per cell. Also disclose how the result changes conditional on region."""
    groups = {
        "usgs_cells": data[present],
        "all_land": data,
        "other_land": data[~present],
        "deposit_status_only": data[deposits],
    }
    comparison = {
        key: {name: _stats(group[key]) for name, group in groups.items()}
        for key in SIGNALS
    }
    dist = data.tect_dist_convergent_km.astype("float64")
    rank = mannwhitneyu(dist[present], dist[~present], alternative="less")
    # A separate sensitivity analysis conditions out between-block geography.
    medians = dist.groupby([data.spatial_block_id, present]).median().unstack().dropna()
    paired = medians[True] - medians[False]
    sensitivity = wilcoxon(paired, alternative="less") if (paired != 0).any() else None
    return {
        "population": "One vote per distinct H3 cell. USGS includes prospects. Deposit-only subset "
        "uses the Phase 1 inferred status. All land includes known cells. Other land "
        "is unlabeled, not barren. Nulls omitted per feature.",
        "comparison": comparison,
        "convergent_distance_check": {
            "test": "One-sided Mann-Whitney U, known USGS vs all other cells (known closer).",
            "u": float(rank.statistic),
            "p": float(rank.pvalue),
            "probability_known_closer_half_ties": 1
            - float(rank.statistic) / (int(present.sum()) * int((~present).sum())),
            "within_block_sensitivity": {
                "test": "One-sided paired Wilcoxon on median distance differences, one vote per "
                "H3 R1 block containing both groups (known minus other).",
                "blocks": len(paired),
                "median_difference_km": float(paired.median()) if len(paired) else None,
                "p": float(sensitivity.pvalue) if sensitivity else None,
            },
            "warning": "Global ranks ignore spatial autocorrelation and discovery bias. "
            "These checks describe association only and do not measure out-of-region skill.",
        },
    }


def _coverage(frame):
    flags = frame.filter(regex="^cov_").astype("float64")
    return {
        "non_null_pct": (frame.notna().mean() * 100).round(6).to_dict(),
        "coverage_flags": {
            name: {
                "cells_positive": int((values > 0).sum()),
                "positive_pct": round(float((values > 0).mean() * 100), 6),
                "mean_fraction": round(float(values.mean()), 8),
                "cells_full": int((values == 1).sum()),
            }
            for name, values in flags.items()
        },
    }


def _observations(mineral):
    if not re.fullmatch(r"[a-z][a-z0-9_]*", mineral):
        raise ValueError("Invalid mineral key")
    path = PROCESSED / f"deposits_{mineral}.parquet"
    usgs = json.loads((PROVENANCE / f"usgs_{mineral}.json").read_text())
    if sha256(path) != usgs["parquet_sha256"]:
        raise ValueError(f"USGS {mineral} snapshot differs from its provenance")
    records = pq.read_table(path).to_pandas()
    if not records.mineral_id.eq(mineral).all():
        raise ValueError("Mismatched observation mineral")
    raw = [
        {
            "filename": entry["filename"],
            "url": entry["source_url"],
            "citation": entry["doi"],
            "downloaded_at": entry["downloaded_at"],
            "sha256": entry["sha256"],
        }
        for entry in (usgs, usgs["discovery_source"])
    ]
    return records, {
        "mineral_id": mineral,
        "filename": path.name,
        "sha256": usgs["parquet_sha256"],
        "sources": raw,
        "role": "Post-build diagnostic reference only",
    }


def report(grid: pa.Table, features: pa.Table, grid_meta, stages, mineral):
    data = grid.to_pandas().join(features.drop(["h3_index"]).to_pandas())
    sites, reference = _observations(mineral)
    joined = sites.merge(
        data[["h3_index", "holdout_region"]],
        how="left",
        left_on="h3_r4",
        right_on="h3_index",
        validate="many_to_one",
    )
    missed = joined.loc[
        joined.h3_index.isna(), ["deposit_id", "name", "country", "lat", "lon", "h3_r4"]
    ]
    present = data.h3_index.isin(sites.h3_r4)
    deposits = data.h3_index.isin(sites.loc[sites.status == "deposit", "h3_r4"])
    if not present.any() or present.all():
        raise ValueError("Need both observed and unobserved cells for diagnostics")

    def counts(subset, rows):
        return {
            "cell_count": len(subset),
            "whole_cell_area_km2": float(subset.area_km2.sum()),
            "clipped_land_area_km2": float(subset.land_area_km2.sum()),
            "usgs_site_count": len(rows),
            "usgs_cell_count": int(rows.h3_r4.nunique()),
            "status_counts": rows.status.fillna("unclassified")
            .value_counts()
            .to_dict(),
        }

    regions = {}
    coverage = {"global": _coverage(data)}
    for region in REGIONS:
        subset = data[data.holdout_region == region]
        regions[region] = counts(subset, joined[joined.holdout_region == region])
        coverage[region] = _coverage(subset)
    signal = _signal(data, present, deposits)
    observed = counts(data, joined[joined.h3_index.notna()])
    inputs = {
        group: entry["sources"]
        for group, entry in {"grid": grid_meta, **stages}.items()
    }
    for source in inputs["grid"]:
        if sha256(RAW / source["filename"]) != source["sha256"]:
            raise ValueError(
                f"Changed grid source {source['filename']}. Rerun build_grid.py"
            )
    boundaries = PROCESSED / "tectonic_boundaries.geojson"
    info = {
        "version": 1,
        "built_at": utc(),
        "h3_resolution": 4,
        "grid_sha256": grid_meta["grid_sha256"],
        "land_area_km2": grid_meta["land_area_km2"],
        "spatial_block_count": int(data.spatial_block_id.nunique()),
        **observed,
        "holdout_regions": regions,
        "observations": {
            **reference,
            "total": len(sites),
            "joined": len(sites) - len(missed),
            "join_pct": 100 * (len(sites) - len(missed)) / len(sites),
            "misses": missed.to_dict("records"),
        },
        "sources": inputs,
        "methods": {
            group: entry["method"]
            for group, entry in {"grid": grid_meta, **stages}.items()
        },
        "stage_sha256": {k: v["sha256"] for k, v in stages.items()},
        "code_sha256": {
            path: digest
            for stage in stages.values()
            for path, digest in stage["inputs"]["code"].items()
        },
        "schema": {
            name: {col.name: str(col.type) for col in table.schema}
            for name, table in (("grid", grid), ("features", features))
        },
        "tectonic_boundaries": {
            "bytes": boundaries.stat().st_size,
            "sha256": sha256(boundaries),
            "features": len(json.loads(boundaries.read_bytes())["features"]),
        },
        "coverage": coverage,
        "geological_signal": signal,
    }
    print(
        f"Grid {len(data):,} cells. Joined {len(sites) - len(missed):,}/{len(sites):,} {mineral} sites."
    )
    for region, summary in regions.items():
        print(
            f"  {region}: {summary['cell_count']:,} cells, {summary['usgs_site_count']} USGS sites"
        )
    print("Mean on distinct known cells vs all land:")
    for key, values in signal["comparison"].items():
        print(
            f"  {key}: {values['usgs_cells']['mean']} vs {values['all_land']['mean']}"
        )
    return info
