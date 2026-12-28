"""Exact geology retrieval and post-training audits on unduplicated H3 cells."""

import faiss
import numpy as np
import pandas as pd

from ml.features import GEO_FEATURES, encode
from ml.spatial import RADIUS_KM

COHERENCE_FIELDS = (
    "tect_dist_convergent_km",
    "geo_frac_igneous",
    "topo_elev_mean_m",
    "geophys_grav_bouguer_mean_mgal",
)
LANDMARKS = ("Escondida", "Grasberg", "Bingham Canyon")
K = 10
ANALOG_DISTANCE = 500.0
COHERENCE_DISTANCE = 1500.0


def make_index(z: np.ndarray) -> faiss.IndexFlatIP:
    """Preserve row IDs and use the *same* normalized float32 values as Parquet."""
    vectors = np.ascontiguousarray(z, dtype=np.float32)
    if vectors.ndim != 2 or not len(vectors) or not np.isfinite(vectors).all():
        raise ValueError("Expected a finite 2D embedding matrix")
    if np.max(np.abs(np.linalg.norm(vectors, axis=1) - 1)) >= 1e-4:
        raise ValueError("Embedding vectors must be unit length")
    index = faiss.IndexFlatIP(vectors.shape[1])
    index.add(vectors)
    return index


def standardized_geo(frame: pd.DataFrame) -> np.ndarray:
    """Label-free scalar baseline with the identical geological field vocabulary."""
    geo = frame.loc[:, list(GEO_FEATURES)]
    features, _, _ = encode(geo, geo.iloc[:0])
    x = features.astype(np.float64)
    medians = np.nanmedian(x, axis=0)
    x = np.where(np.isfinite(x), x, medians)
    std = x.std(axis=0)
    x = (x - x.mean(axis=0)) / np.where(std > 0, std, 1)
    return np.ascontiguousarray(
        x / np.linalg.norm(x, axis=1, keepdims=True), dtype=np.float32
    )


def _xyz(frame):
    """Only the audit uses geography, after model fitting and vector creation."""
    lat, lon = np.radians(frame[["lat", "lon"]].to_numpy(dtype=np.float64)).T
    return np.column_stack(
        (np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat))
    )


def distant_neighbors(index, xyz, rows, k, min_km):
    """Expand a sorted exact prefix for queries that lose neighbors to distance filtering.

    Chord distance on the H3 authalic sphere is monotonic in great-circle distance.
    Retry a tied cutoff so ascending H3 order resolves ties across the entire pool.
    """
    vectors = index.reconstruct_n(0, index.ntotal)
    limit = 2 * np.sin(min_km / (2 * RADIUS_KM))
    found = np.empty((len(rows), k), dtype=np.int64)
    unresolved = np.arange(len(rows))
    prefix = min(max(32, 2 * k), index.ntotal)
    while len(unresolved):
        # Bound peak memory even for strongly clustered geological environments.
        batch = min(2048, max(1, 131072 // prefix))
        retry = []
        for start in range(0, len(unresolved), batch):
            part = unresolved[start : start + batch]
            source = rows[part]
            scores, ids = index.search(vectors[source], prefix)
            delta = xyz[ids] - xyz[source, None, :]
            valid = np.einsum("ijk,ijk->ij", delta, delta) > limit**2
            for i, pos in enumerate(part):
                candidates = np.flatnonzero(valid[i])
                if len(candidates) < k or (
                    prefix < index.ntotal
                    and scores[i, candidates[k - 1]] == scores[i, -1]
                ):
                    retry.append(pos)
                    continue
                order = np.lexsort((ids[i, candidates], -scores[i, candidates]))
                found[pos] = ids[i, candidates[order[:k]]]
        if prefix == index.ntotal and retry:
            raise ValueError("Not enough distant neighbors for the audit")
        unresolved = np.asarray(retry, dtype=np.int64)
        prefix = min(index.ntotal, prefix * 4)
    return found


def _precision(index, xyz, present):
    rows = np.flatnonzero(present)
    neighbors = distant_neighbors(index, xyz, rows, K, ANALOG_DISTANCE)
    hits = int(present[neighbors].sum())
    rate = hits / neighbors.size
    return {"hits": hits, "precision_at_10": rate, "lift": rate / float(present.mean())}


def _coherence(index, frame, xyz):
    nearest = distant_neighbors(
        index, xyz, np.arange(len(frame)), 1, COHERENCE_DISTANCE
    )[:, 0]
    correlations, valid_pairs = {}, {}
    for field in COHERENCE_FIELDS:
        values = frame[field].to_numpy(dtype=np.float64)
        other = values[nearest]
        valid = np.isfinite(values) & np.isfinite(other)
        correlations[field] = float(np.corrcoef(values[valid], other[valid])[0, 1])
        valid_pairs[field] = int(valid.sum())
    continents = frame.continent.fillna("").to_numpy()
    distinct = (
        (continents != "")
        & (continents[nearest] != "")
        & (continents != continents[nearest])
    )
    return {
        "min_distance_km": COHERENCE_DISTANCE,
        "query_count": len(nearest),
        "pearson": correlations,
        "valid_pairs": valid_pairs,
        "different_continent_pairs": int(distinct.sum()),
    }


def _spots(index, frame, sites, xyz):
    top_site = (
        sites.sort_values(
            ["contained_cu_kt", "tonnage_mt", "deposit_id"],
            ascending=[False, False, True],
            na_position="last",
        )
        .drop_duplicates("h3_r4")
        .set_index("h3_r4")
        .name.to_dict()
    )
    keys = pd.Index(frame.h3_index)
    rows = [
        keys.get_loc(sites.loc[sites.name == name, "h3_r4"].item())
        for name in LANDMARKS
    ]
    scores, ids = index.search(index.reconstruct_n(0, index.ntotal)[rows], index.ntotal)
    by_distance, different_continent = {}, {}
    for name, i, values, candidates in zip(LANDMARKS, rows, scores, ids, strict=True):
        original = frame.iloc[i]
        d = np.linalg.norm(xyz[candidates] - xyz[i], axis=1)
        distances = RADIUS_KM * 2 * np.arcsin(np.minimum(1, d / 2))
        order = np.lexsort((candidates, -values))

        def summarize(pos):
            target = frame.iloc[candidates[pos]]
            return {
                "h3_index": target.h3_index,
                "lat": float(target.lat),
                "lon": float(target.lon),
                "country_name": None
                if pd.isna(target.country_name)
                else target.country_name,
                "continent": None if pd.isna(target.continent) else target.continent,
                "cosine_similarity": float(values[pos]),
                "distance_km": float(distances[pos]),
                "site_count": int(target.site_count),
                "top_site_name": top_site.get(target.h3_index),
            }

        distant = order[distances[order] > COHERENCE_DISTANCE]
        other = frame.continent.notna() & frame.continent.ne(original.continent)
        overseas = distant[other.to_numpy(dtype=bool)[candidates[distant]]]
        by_distance[name] = [summarize(j) for j in distant[:5]]
        different_continent[name] = [summarize(j) for j in overseas[:5]]
    return by_distance, different_continent


def raw_audit(frame: pd.DataFrame, sites: pd.DataFrame) -> dict:
    """Compare distant matches of the standardized, 37-attribute control."""
    previous = faiss.omp_get_max_threads()
    try:
        faiss.omp_set_num_threads(4)
        index = make_index(standardized_geo(frame))
        xyz = _xyz(frame)
        spots, other = _spots(index, frame, sites, xyz)
        return {
            "coherence": _coherence(index, frame, xyz),
            "spots": spots,
            "spots_other_continent": other,
        }
    finally:
        faiss.omp_set_num_threads(previous)


def audit(index, frame: pd.DataFrame, sites: pd.DataFrame) -> dict:
    """Use observations only as a retrieval outcome, never as inputs to the encoder."""
    if (
        index.ntotal != len(frame)
        or not frame.h3_index.is_monotonic_increasing
        or not frame.h3_index.is_unique
    ):
        raise ValueError("Expected one embedding per ordered grid row")
    present = frame.y_site.to_numpy(dtype=bool)
    xyz = _xyz(frame)
    previous = faiss.omp_get_max_threads()
    try:
        faiss.omp_set_num_threads(4)
        learned = _precision(index, xyz, present)
        raw = _precision(make_index(standardized_geo(frame)), xyz, present)
        coherence = _coherence(index, frame, xyz)
        spots, other = _spots(index, frame, sites, xyz)
    finally:
        faiss.omp_set_num_threads(previous)
    print(
        f"Precision@10 beyond {ANALOG_DISTANCE:g} km: contrastive {learned['precision_at_10']:.2%} "
        f"({learned['lift']:.2f}x), standardized X_geo {raw['precision_at_10']:.2%} ({raw['lift']:.2f}x)."
    )
    print("Distant nearest-neighbor Pearson r:", coherence["pearson"])
    for group, checks in (
        ("beyond 1,500 km", spots),
        ("beyond 1,500 km on another continent", other),
    ):
        for name, entries in checks.items():
            print(f"{name} · top analogs {group}")
            for r in entries:
                print(
                    f"  {r['country_name'] or 'Unassigned'} {r['h3_index']} "
                    f"{r['lat']:.4f}, {r['lon']:.4f} · {r['distance_km']:,.0f} km · "
                    f"cosine {r['cosine_similarity']:.5f} · {r['top_site_name'] or 'no recorded site'}"
                )
    return {
        "query_count": int(present.sum()),
        "k": K,
        "min_distance_km": ANALOG_DISTANCE,
        "base_rate": float(present.mean()),
        "contrastive": learned,
        "raw_geo": raw,
        "coherence": coherence,
        "spots": spots,
        "spots_other_continent": other,
        "method": {
            "precision": "For every cell with one or more USGS sites, count occupied cells among ten "
            "closest cosine matches strictly farther than 500 km. Divide by all query-neighbor "
            "pairs. Lift is relative to global cell prevalence, not conditional prevalence.",
            "raw_geo": "Same 37 physical predictors, Phase 3 fixed one-hot encoding (51 columns), "
            "global median imputation and population z-scores, row L2 normalization.",
            "coherence": "One nearest neighbor per land cell beyond 1,500 km. Pearson correlations "
            "use all directed pairs with finite measurements for that feature.",
            "distance": "Great-circle distance between H3 centers on the authalic sphere. The distance "
            "threshold alone does not require a different country or continent. "
            "spots_other_continent additionally requires different mapped continents.",
            "limitation": "Self-supervised global index audit. Observed occupancy reflects discovery "
            "and reporting bias. This is not an out-of-region prediction test.",
        },
    }
