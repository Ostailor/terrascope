"""Materialize the 20 model × holdout rankings once per verified snapshot."""

import hashlib
from typing import get_args
from zipfile import ZipFile

import numpy as np

from app.models import (
    PRIMARY,
    BlindCell,
    BlindComparison,
    BlindOutline,
    BlindRegion,
    BlindRegionSummary,
    BlindSite,
    BlindSummary,
    BufferPreview,
    Coordinates,
    ModelKey,
    PooledBlindResults,
)
from app.storage.analysis import MineralAnalysis, _boundary
from app.storage.geometry import _longitude_extent
from app.storage.source import Snapshot

REGIONS = {
    "chile": "Chile",
    "peru": "Peru",
    "tethyan_belt": "Tethyan Belt",
    "indonesia_sw_pacific": "Indonesia / SW Pacific",
    "sw_usa": "SW USA",
}
BUDGETS = (1, 5, 10, 20)
MODELS = get_args(ModelKey)
TARGETS = {
    "site": "sites",
    "deposit": "deposits",
    "cell": "positive_cells",
    "deposit_cell": "deposit_cells",
}
NOTE = (
    "Each region and its 150 km buffer were excluded before training. Rank uses clipped "
    "regional land area. The pooled benchmark sums hits at each region's own budget. "
    "Deposit status indicates reported grade and tonnage. Scores are relative, "
    "and uncertainty comes from the bias-aware PU ensemble only."
)


def _pool(regions: list[BlindRegionSummary]) -> PooledBlindResults:
    totals = {
        field: sum(getattr(region.test, field) for region in regions)
        for field in ("cells", "land_area_km2", *TARGETS.values())
    }
    capture = {}
    for budget in BUDGETS:
        points = [r.capture[str(budget)] for r in regions]
        result = {
            "area_pct": budget,
            "ranked_cells": sum(pt.ranked_cells for pt in points),
            "realized_area_pct": sum(
                pt.realized_area_pct * r.land_area_km2
                for r, pt in zip(regions, points, strict=True)
            )
            / totals["land_area_km2"],
        }
        for name, denominator in TARGETS.items():
            hits = sum(getattr(pt, f"{name}_hits") for pt in points)
            recall = hits / totals[denominator]
            result[f"{name}_hits"] = hits
            result[f"{name}_recall"] = recall
            result[f"{name}_lift"] = recall / (budget / 100)
        capture[str(budget)] = result
    return PooledBlindResults(**totals, capture=capture)


def _buffer(archive, region, record, test, grid):
    """Use the exact complement of Phase 3's hash-verified train/test row lists."""
    masks = np.ones(len(grid["h3_index"]), dtype=bool)
    for part in ("train", "test"):
        payload = archive.read(f"blind/{region}/{part}.u32")
        if (
            hashlib.sha256(payload).hexdigest()
            != record["audit"][part + "_rows_sha256"]
        ):
            raise ValueError(f"{region} has mismatched {part} indices")
        rows = np.frombuffer(payload, dtype="<u4")
        if (
            len(rows) != record[part]["cells"]
            or np.any(rows >= len(masks))
            or np.any(rows[1:] <= rows[:-1])
            or not masks[rows].all()
        ):
            raise ValueError(f"{region} split indices are invalid")
        if part == "test" and not np.array_equal(rows, test):
            raise ValueError(f"{region} split differs from the holdout mask")
        masks[rows] = False
    cells = [
        BlindOutline(h3_index=k, boundary=_boundary(k)) for k in grid["h3_index"][masks]
    ]
    sites = int(grid["site_count"][masks].sum())
    if len(cells) != record["buffer"]["cells"] or sites != record["buffer"]["sites"]:
        raise ValueError(f"{region} buffer counts inconsistent")
    return BufferPreview(
        buffer_cell_count=len(cells), buffer_site_count=sites, cells=cells
    )


def _rank(region_rows, scores, area):
    # Region rows preserve ascending H3 key order. Stable sorting resolves score ties.
    order = region_rows[np.argsort(-scores[region_rows], kind="stable")]
    cumulative = np.cumsum(area[order], dtype=np.float64)
    top_pct = cumulative * 100.0 / cumulative[-1]
    top_pct[-1] = 100.0
    return order, top_pct


def _ranked_records(analysis, data, rows, selected, area, boundaries, key):
    """Compute one model's ranks from its held-out scores, then inherit them at each site."""
    grid = analysis.data
    keys = grid["h3_index"][selected]
    scores = data["blind_score" if key == PRIMARY else "score_" + key]
    order, pct = _rank(rows, scores, area)
    if key == PRIMARY and not np.array_equal(pct, data["top_area_pct"][order]):
        raise ValueError("Failed to reproduce primary ranking")
    cells: list[BlindCell] = []
    sites: list[BlindSite] = []
    for rank, (i, p) in enumerate(zip(order, pct, strict=True), start=1):
        item = dict(
            blind_rank=rank,
            blind_score=scores[i],
            top_area_pct=p,
            blind_area_percentile=100 - p,
            **{f"in_top_{k}pct": p <= k for k in BUDGETS},
        )
        cell = keys[i]
        cells.append(
            BlindCell(
                **item,
                h3_index=cell,
                boundary=boundaries[i],
                lat=grid["lat"][selected[i]],
                lon=grid["lon"][selected[i]],
                land_area_km2=area[i],
                site_count=data["site_count"][i],
                deposit_count=data["deposit_count"][i],
                blind_uncertainty_std=data["blind_uncertainty_std"][i],
            )
        )
        for site in analysis.sites.get(cell, ()):
            sites.append(BlindSite(**item, h3_r4=cell, **site.model_dump()))
    sites.sort(key=lambda s: (s.top_area_pct, s.blind_rank, s.deposit_id))
    return cells, sites


class BlindChallenge:
    """A per-mineral cache. Never substitute global ranks, scores or uncertainties."""

    def __init__(self, source: Snapshot, analysis: MineralAnalysis):
        directory = source.directory
        mineral = analysis.mineral
        model = analysis.model_metadata
        parquet = directory / f"blind_predictions_{mineral}.parquet"
        metrics = directory / f"blind_metrics_{mineral}.json"
        archive_path = directory / f"models_{mineral}.zip"
        for path in (parquet, metrics, archive_path):
            source.verify(path, model["artifacts_sha256"][path.name])
        archive_path = source.sidecar(archive_path.name)
        snapshot = source.metadata(metrics)
        if (
            snapshot["mineral_id"] != mineral
            or snapshot["primary_model"] != PRIMARY
            or snapshot["spatial"]["buffer_km"] != 150.0
            or snapshot["spatial"] != model["spatial"]
            or snapshot["regions"].keys() != REGIONS.keys()
        ):
            raise ValueError("Wrong blind evaluation snapshot")

        grid = analysis.data
        selected = np.flatnonzero(np.isin(grid["holdout_region"], list(REGIONS)))
        keys = grid["h3_index"][selected]
        data = source.load(parquet.name, keys, mineral)
        for field in (
            "holdout_region",
            "site_count",
            "deposit_count",
            "y_site",
            "y_deposit",
        ):
            if not np.array_equal(data[field], grid[field][selected]):
                raise ValueError(f"Blind {field} does not match the grid")
        area = grid["land_area_km2"][selected]
        boundaries = [_boundary(key) for key in keys]
        scopes = {
            key: dict(
                mineral_id=mineral,
                model=key,
                buffer_km=snapshot["spatial"]["buffer_km"],
                method_note=NOTE,
            )
            for key in MODELS
        }
        self.regions: dict[ModelKey, dict[str, BlindRegion]] = {
            key: {} for key in MODELS
        }
        summaries = {key: [] for key in MODELS}
        with ZipFile(archive_path) as archive:
            for region, label in REGIONS.items():
                record = snapshot["regions"][region]
                audit = {k: v for k, v in record.items() if k != "site_recovery"}
                if audit != model["lro"][region]:
                    raise ValueError(f"Blind metrics mismatch for {region}")
                rows = np.flatnonzero(data["holdout_region"] == region)
                ids = selected[rows]
                preview = _buffer(archive, region, record, ids, grid)
                west, east, lon = _longitude_extent(grid["lon"][ids].tolist())
                lat = grid["lat"][ids]
                comparison = {
                    key: BlindComparison.model_validate(record["ablation"][key])
                    for key in MODELS
                }
                for key in MODELS:
                    active = comparison[key]
                    summary = BlindRegionSummary(
                        region_id=region,
                        label=label,
                        centroid=Coordinates(lat=lat.mean(), lon=lon),
                        bbox=(west, lat.min(), east, lat.max()),
                        train=record["train"],
                        buffer=record["buffer"],
                        test=record["test"],
                        land_area_km2=record["test"]["land_area_km2"],
                        **active.model_dump(exclude={"curve"}),
                    )
                    summaries[key].append(summary)
                    cells, sites = _ranked_records(
                        analysis, data, rows, selected, area, boundaries, key
                    )
                    if len(sites) != summary.test.sites:
                        raise ValueError(
                            f"{region} has mismatched held-out observations"
                        )
                    self.regions[key][region] = BlindRegion(
                        **scopes[key],
                        **summary.model_dump(),
                        curve=active.curve,
                        model_comparison=comparison,
                        buffer_preview=preview,
                        cells=cells,
                        sites=sites,
                    )
        self.summaries = {
            key: BlindSummary(**scopes[key], regions=rows, pooled=_pool(rows))
            for key, rows in summaries.items()
        }
