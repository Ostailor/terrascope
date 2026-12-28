"""Clipped-land capture curves and cell discrimination for spatial holdouts."""

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score

BUDGETS = (1, 5, 10, 20)
TARGETS = {
    "site": "site_count",
    "deposit": "deposit_count",
    "cell": "y_site",
    "deposit_cell": "y_deposit",
}
METHOD = {
    "order": "Within each evaluation set sort by descending score, then ascending H3 key. Rank starts at 1.",
    "area": "Top area percentage includes the entire ranked cell and every preceding cell, "
    "weighted by clipped land_area_km2. Percentile equals 100 minus this percentage.",
    "capture": "Include the longest whole-cell prefix fitting each land budget. "
    "Realized area can fall short of the budget. Lift divides recall by the requested budget fraction.",
    "targets": TARGETS,
    "deposit": "Phase 1 grade-and-tonnage status 'deposit' is a proxy for a documented resource. "
    "Economic viability is unverified.",
    "classification": "ROC AUC and average precision (non-interpolated PR AUC) compare positive "
    "cells with all remaining cells, treating unlabeled as background for evaluation only. "
    "Primary metrics count each cell equally. Secondary area_weighted metrics use clipped land. "
    "Both group score ties. Undefined metrics are null.",
}


def _order(frame: pd.DataFrame, score: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return sorted row positions and cumulative percentages in ranked order."""
    values = np.asarray(score, dtype=np.float64)
    if values.shape != (len(frame),) or not len(frame) or not np.isfinite(values).all():
        raise ValueError("Expected a finite score for every cell of a nonempty frame")
    if frame.h3_index.isna().any() or not frame.h3_index.is_unique:
        raise ValueError("Expected distinct H3 cell keys")
    area = frame.land_area_km2.to_numpy(dtype=np.float64)
    if not np.isfinite(area).all() or (area <= 0).any():
        raise ValueError("All cells need finite positive clipped land areas")
    order = np.lexsort((frame.h3_index.to_numpy(), -values))
    cumulative = np.cumsum(area[order], dtype=np.float64)
    # Scale before dividing so exact integer budget boundaries stay inclusive.
    pct = cumulative * 100.0 / cumulative[-1]
    pct[-1] = 100.0
    return order, pct


def ranking(frame: pd.DataFrame, score: np.ndarray) -> pd.DataFrame:
    """Keep the original index and row order, including non-consecutive subsets."""
    order, cumulative = _order(frame, score)
    positions = np.empty(len(frame), dtype=np.int32)
    positions[order] = np.arange(len(frame))
    pct = cumulative[positions]
    return pd.DataFrame(
        {
            "rank": positions + 1,
            "area_pct": pct,
            "percentile": 100.0 - pct,
            **{f"in_top_{k}pct": pct <= k for k in BUDGETS},
        },
        index=frame.index,
    )


def _auc(frame: pd.DataFrame, score: np.ndarray) -> dict:
    output = {}
    for target, prefix in (("y_site", ""), ("y_deposit", "deposit_")):
        y = frame[target].to_numpy()
        defined = np.unique(y).size == 2
        for label, weight in (
            ("", None),
            ("area_weighted_", frame.land_area_km2.to_numpy()),
        ):
            key = label + prefix
            output[key + "roc_auc"] = (
                float(roc_auc_score(y, score, sample_weight=weight))
                if defined
                else None
            )
            output[key + "average_precision"] = (
                float(average_precision_score(y, score, sample_weight=weight))
                if defined
                else None
            )
    return output


def evaluate(frame: pd.DataFrame, score: np.ndarray) -> dict:
    """Score one complete evaluation population with the same budgets for all models."""
    order, cumulative = _order(frame, score)
    weights = frame[list(TARGETS.values())].to_numpy(dtype=np.int64)
    if (weights < 0).any() or not np.array_equal(weights[:, :2] > 0, weights[:, 2:]):
        raise ValueError("Inconsistent cell indicators and site counts")
    if (weights[:, 1] > weights[:, 0]).any():
        raise ValueError("Deposits must be a subset of USGS sites")

    # Leading zeros handle budgets smaller than the very first cell.
    prefix = np.vstack(
        [np.zeros(len(TARGETS), dtype=np.int64), weights[order].cumsum(axis=0)]
    )
    totals = prefix[-1]
    realized = np.r_[0.0, cumulative]
    stop = cumulative.searchsorted(np.arange(101), side="right")
    curve = []
    capture = {}
    for k, count in enumerate(stop):
        row = {"area_pct": k, "realized_area_pct": float(realized[count])}
        for j, name in enumerate(TARGETS):
            row[name + "_recall"] = (
                float(prefix[count, j] / totals[j]) if totals[j] else None
            )
        curve.append(row)
        if k in BUDGETS:
            point = {**row, "ranked_cells": int(count)}
            for j, name in enumerate(TARGETS):
                point[name + "_hits"] = int(prefix[count, j])
                recall = row[name + "_recall"]
                point[name + "_lift"] = (
                    recall / (k / 100) if recall is not None else None
                )
            capture[str(k)] = point
    return {
        **_auc(frame, score),
        "cell_count": len(frame),
        "land_area_km2": float(frame.land_area_km2.sum()),
        "denominators": {name: int(totals[j]) for j, name in enumerate(TARGETS)},
        "capture": capture,
        "curve": curve,
    }


def site_recovery(
    frame: pd.DataFrame, score: np.ndarray, sites: pd.DataFrame
) -> list[dict]:
    """Each site inherits its held-out cell's rank, independent of its country label."""
    ranked = ranking(frame, score).rename(
        columns={
            "rank": "blind_rank",
            "area_pct": "top_area_pct",
            "percentile": "blind_area_percentile",
        }
    )
    ranked["h3_index"] = frame.h3_index.to_numpy()
    ranked["holdout_region"] = frame.holdout_region.to_numpy()
    ranked["blind_score"] = np.asarray(score)
    columns = ["mineral_id", "deposit_id", "name", "country", "status", "h3_r4"]
    recovered = (
        sites[columns]
        .rename(columns={"h3_r4": "h3_index"})
        .merge(ranked, on="h3_index", how="inner", validate="many_to_one")
    )
    if (
        len(recovered) != frame.site_count.sum()
        or recovered.deposit_id.duplicated().any()
    ):
        raise ValueError("Site identities and held-out counts disagree")
    recovered = recovered.sort_values(["blind_rank", "deposit_id"])
    return recovered.astype(object).where(recovered.notna(), None).to_dict("records")
