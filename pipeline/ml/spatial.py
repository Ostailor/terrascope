"""Observed-cell labels, whole-block spatial folds and geographic LRO buffers."""

import numpy as np
import pandas as pd
from sklearn.neighbors import BallTree

from features.diagnostics import REGIONS

RADIUS_KM = 6371.007180918475
BUFFER_KM = 150.0
METHOD = {
    "version": 1,
    "labels": (
        "One positive per occupied R4 cell, retaining all site counts. y_deposit "
        "uses the Phase 1 inferred status 'deposit'. Zero denotes unlabeled land."
    ),
    "folds": (
        "Allocate whole H3 R1 blocks by decreasing number of positive cells, "
        "breaking equal-count ties by seeded permutation. Assign to the fold "
        "with fewest positives, then fewest cells. Balance empty blocks by cell count."
    ),
    "buffer_km": BUFFER_KM,
    "radius_km": RADIUS_KM,
    "buffer": (
        "For each geographic holdout, exclude all additional land cells with center "
        "at most 150 km from any held-out center on the H3 authalic sphere."
    ),
}


def label_cells(grid: pd.DataFrame, sites: pd.DataFrame) -> pd.DataFrame:
    """Join one mineral's observations to canonical cells without changing the grid."""
    keys = grid["h3_index"]
    if keys.isna().any() or not keys.is_unique:
        raise ValueError("Expected unique, non-null grid keys")
    if sites["mineral_id"].isna().any() or sites["mineral_id"].nunique() != 1:
        raise ValueError("Pass the observation snapshot for one mineral")
    if not sites["deposit_id"].is_unique or sites["deposit_id"].isna().any():
        raise ValueError("Duplicate or missing observation ID")
    if not sites["h3_r4"].isin(keys).all():
        raise ValueError(
            "Unmatched H3 observation. Review the land-mask audit before training."
        )

    labeled = grid.copy()
    deposits = sites.loc[sites["status"].eq("deposit")]
    for name, rows in (("site", sites), ("deposit", deposits)):
        counts = keys.map(rows.groupby("h3_r4").size()).fillna(0).astype("int32")
        labeled[f"{name}_count"] = counts
        labeled[f"y_{name}"] = (counts > 0).astype("int8")
    return labeled


def folds(frame: pd.DataFrame, seed: int, n_splits: int = 5) -> np.ndarray:
    """Assign only the supplied cells, including when called on an inner training set."""
    blocks = frame["spatial_block_id"]
    if blocks.isna().any() or not frame["y_site"].isin([0, 1]).all():
        raise ValueError("Invalid spatial block or positive-cell flag")
    groups = frame.groupby("spatial_block_id", sort=True)["y_site"].agg(["sum", "size"])
    positives = groups["sum"].to_numpy(dtype=np.int64)
    sizes = groups["size"].to_numpy(dtype=np.int64)
    if not 2 <= n_splits <= min(128, np.count_nonzero(positives)):
        raise ValueError("Each fold needs its own positive spatial block")

    # Shuffle equal-count blocks independently of input row order. Use whole
    # positive-free blocks to balance final sizes without altering stratification.
    order = np.random.default_rng(seed).permutation(len(groups))
    order = order[np.argsort(-positives[order], stable=True)]
    assignment = np.empty(len(groups), dtype=np.int8)
    loads = np.zeros(n_splits, dtype=np.int64)
    rows = np.zeros(n_splits, dtype=np.int64)
    for i in order:
        if positives[i]:
            k = np.lexsort((rows, loads))[0]
        else:
            k = rows.argmin()
        assignment[i] = k
        loads[k] += positives[i]
        rows[k] += sizes[i]
    return assignment[groups.index.get_indexer(blocks)]


def buffers(frame: pd.DataFrame) -> dict[str, np.ndarray]:
    """Non-region exclusion masks, aligned with frame order and independent of labels."""
    xy = frame[["lat", "lon"]].to_numpy(dtype=np.float64)
    if not (np.abs(xy) <= [90, 180]).all():
        raise ValueError("Invalid H3 centers")
    centers = np.deg2rad(xy)
    result = {}
    for region in REGIONS:
        held = frame["holdout_region"].eq(region).to_numpy(dtype=bool, na_value=False)
        if not held.any():
            raise ValueError(f"Missing canonical holdout {region}")
        tree = BallTree(centers[held], metric="haversine")
        hits = tree.query_radius(centers, r=BUFFER_KM / RADIUS_KM, count_only=True)
        result[region] = (hits > 0) & ~held
    return result
