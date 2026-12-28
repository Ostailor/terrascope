"""Exact FAISS retrieval and descriptive comparisons on the canonical grid."""

from collections import defaultdict

import faiss
import numpy as np

from app.models import (
    Analog,
    CellComparison,
    CellSummary,
    CompactAnalog,
    ComparisonMetric,
    ComparisonSHAP,
    CountryAnalogSummary,
    Deposit,
    DomainProfile,
    MatchingTrait,
    ModelBenchmarks,
    SimilarEnvironments,
    SimilarityFilters,
    SimilaritySearchResult,
)
from app.storage.analysis import MineralAnalysis, _boundary
from app.storage.source import Snapshot

RADIUS_KM = 6371.007180918475
DIMENSION = 64
COUNTRY_POOL = 50
DEFAULT_FILTERS = SimilarityFilters(k=3)
DOMAINS = {
    "tectonics": "Tectonics",
    "geology": "Rock composition",
    "age": "Geological age",
    "topography": "Topography",
    "magnetics": "Magnetics",
    "gravity": "Gravity",
}
# Descriptive physical similarities only. These do not attribute the neural score.
METRICS = (
    ("tect_dist_convergent_km", "Convergent distance", "km", "tectonics"),
    ("tect_dist_orogen_km", "Orogen distance", "km", "tectonics"),
    ("geo_frac_igneous", "Igneous fraction", "fraction", "geology"),
    ("geo_frac_plutonic", "Plutonic fraction", "fraction", "geology"),
    ("geo_age_mid_ma", "Geological age", "Ma", "age"),
    ("topo_elev_mean_m", "Mean elevation", "m", "topography"),
    ("topo_relief_m", "Terrain relief", "m", "topography"),
    ("geophys_mag_std_nt", "Magnetic SD", "nT", "magnetics"),
    ("geophys_grav_bouguer_mean_mgal", "Bouguer gravity", "mGal", "gravity"),
)


def _number(value):
    return float(value) if np.isfinite(value) else None


def _percentiles(values, reverse):
    """Empirical mid-percentile in the observed global population, preserving nulls."""
    observed = np.isfinite(values)
    unique, counts = np.unique(values[observed], return_counts=True)
    result = np.full(len(values), np.nan)
    if unique.size:
        ranks = 100 * (counts.cumsum() - 0.5 * counts) / counts.sum()
        result[observed] = ranks[np.searchsorted(unique, values[observed])]
        if reverse:
            result[observed] = 100 - result[observed]
    return result


def _profiles(values):
    return np.column_stack(
        [
            _percentiles(values[:, j], domain == "tectonics")
            for j, (*_, domain) in enumerate(METRICS)
        ]
    )


def _mean(values):
    valid = values[np.isfinite(values)]
    return float(valid.mean()) if len(valid) else None


def _country_summary(names, scores):
    buckets = defaultdict(list)
    for country, score in zip(names, scores, strict=True):
        if country:
            buckets[country].append(float(score))
    leaders = sorted(buckets, key=lambda c: (-len(buckets[c]), -sum(buckets[c]), c))[:6]
    return [
        CountryAnalogSummary(
            country_name=c,
            count=len(buckets[c]),
            mean_similarity=sum(buckets[c]) / len(buckets[c]),
        )
        for c in leaders
    ]


def _read_index(source: Snapshot, keys, pins):
    """Check physical Parquet order and every stored vector against the FAISS file."""
    directory = source.directory
    vectors_path = directory / "embeddings_h3_r4.parquet"
    index_path = directory / "faiss_geology_h3_r4.index"
    for path in (vectors_path, index_path):
        source.verify(path, pins[path.name])
    index = faiss.read_index(str(source.sidecar(index_path.name)))
    if (
        not isinstance(index, faiss.IndexFlatIP)
        or index.d != DIMENSION
        or index.ntotal != len(keys)
    ):
        raise ValueError("Unexpected FAISS type, dimension or row count")
    vectors = index.reconstruct_n(0, index.ntotal)
    source.check_vectors(keys, vectors)
    if not np.all(np.abs(np.linalg.norm(vectors, axis=1) - 1) < 1e-4):
        raise ValueError("FAISS embeddings must have finite unit L2 norm")
    return index


class GeologySearch:
    """Keep retrieval separate from mineral-specific observation and model summaries."""

    def __init__(self, source: Snapshot, analysis: MineralAnalysis):
        directory = source.directory
        mineral = analysis.mineral
        provenance = directory.parent / "provenance"
        meta = source.metadata(provenance / f"embeddings_{mineral}.json")
        self.benchmarks = ModelBenchmarks.model_validate(meta)
        if self.benchmarks.mineral_id != mineral:
            raise ValueError("Unexpected mineral in embedding provenance")
        # These three inputs have already been hashed by MineralAnalysis.
        for name in (
            "grid_h3_r4.parquet",
            "features_h3_r4.parquet",
            f"deposits_{mineral}.parquet",
        ):
            if (
                meta["inputs_sha256"][name]
                != analysis.model_metadata["inputs_sha256"][name]
            ):
                raise ValueError(f"Embedding input snapshot mismatch: {name}")
        model_file = provenance / f"model_xgb_{mineral}.json"
        source.verify(model_file, meta["inputs_sha256"][model_file.name])
        self.index = _read_index(source, analysis.grid.keys, meta["artifacts_sha256"])
        self.analysis = analysis
        data = analysis.data
        self.data = data
        self.known = data["site_count"] > 0
        self.names = data["country_name"]
        self.top = {
            key: max(
                records,
                key=lambda site: (site.contained_cu_kt or 0, site.tonnage_mt or 0),
            ).name
            for key, records in analysis.sites.items()
        }
        self.lat, self.lon = np.radians(data["lat"]), np.radians(data["lon"])
        self.cos_lat = np.cos(self.lat)
        self.physical = np.column_stack([data[name] for name, *_ in METRICS]).astype(
            float
        )
        self.ranks = _profiles(self.physical)

    def _cell(self, i):
        d = self.data
        key = d["h3_index"][i]
        return dict(
            h3_index=key,
            lat=d["lat"][i],
            lon=d["lon"][i],
            country_name=self.names[i],
            continent=d["continent"][i],
            holdout_region=d["holdout_region"][i],
            prospectivity_score=d["prospectivity_score"][i],
            prospectivity_percentile=d["prospectivity_percentile"][i],
            prospectivity_tier=d["prospectivity_tier"][i],
            uncertainty_tier=d["uncertainty_tier"][i],
            site_count=d["site_count"][i],
            deposit_count=d["deposit_count"][i],
            top_site_name=self.top.get(key),
            unexplored=not self.known[i],
            geo_dominant_lith=d["geo_dominant_lith"][i],
            geo_age_mid_ma=_number(d["geo_age_mid_ma"][i]),
            tect_dist_convergent_km=_number(d["tect_dist_convergent_km"][i]),
            topo_elev_mean_m=_number(d["topo_elev_mean_m"][i]),
            boundary=_boundary(key),
        )

    def _summary(self, i):
        return CellSummary(
            **self._cell(i),
            known_sites=self.analysis.sites.get(self.data["h3_index"][i], []),
        )

    def _distance(self, i, others):
        a = (
            np.sin((self.lat[others] - self.lat[i]) / 2) ** 2
            + self.cos_lat[i]
            * self.cos_lat[others]
            * np.sin((self.lon[others] - self.lon[i]) / 2) ** 2
        )
        return 2 * RADIUS_KM * np.arcsin(np.clip(np.sqrt(a), 0, 1))

    def _neighbors(self, i, filters):
        """Take an exact prefix, expanding through the cutoff tie if filtering drops hits."""
        query = self.index.reconstruct(i)[None, :]
        total = self.index.ntotal
        # Known sites occupy under 2% of the grid. A linear range search followed by
        # partial selection is faster than a huge ordered FAISS heap for sparse filters.
        limit = (
            total
            if filters.only_known_sites or filters.min_distance_km > 5000
            else min(256, total)
        )
        while True:
            if limit == total:
                _, scores, ids = self.index.range_search(query, -np.inf)
            else:
                scores, ids = (x[0] for x in self.index.search(query, limit))
            scores = np.clip(scores, -1, 1)
            eligible = ids != i
            if filters.only_unexplored:
                eligible &= ~self.known[ids]
            if filters.only_known_sites:
                eligible &= self.known[ids]
            if filters.exclude_same_country and self.names[i] is not None:
                eligible &= self.names[ids] != self.names[i]
            positions = np.flatnonzero(eligible)
            km = self._distance(i, ids[positions])
            keep = np.flatnonzero(km >= filters.min_distance_km)
            matches = positions[keep]
            if len(matches) >= COUNTRY_POOL:
                candidate_scores = scores[matches]
                cutoff = np.partition(candidate_scores, -COUNTRY_POOL)[-COUNTRY_POOL]
                if limit == total or cutoff > scores[-1]:
                    keep = keep[candidate_scores >= cutoff]
                    break
            if limit == total:
                break
            limit = min(total, limit * 4) if limit < 1024 else total

        # Resolve equal cosine values in ascending H3 (row) order.
        pos = positions[keep]
        order = np.lexsort((ids[pos], -scores[pos]))[:COUNTRY_POOL]
        pos = pos[order]
        hits, values = ids[pos], scores[pos]
        # Global unfiltered inclusive CDF. All omitted cells have lower scores.
        pct = (
            100.0
            * (
                total
                - len(scores)
                + np.searchsorted(np.sort(scores), values, side="right")
            )
            / total
        )
        countries = _country_summary(self.names[hits], values)
        found = zip(hits, values, pct, km[keep[order]], strict=True)
        return list(found)[: filters.k], countries

    def _traits(self, i, j):
        gaps = np.abs(self.ranks[i] - self.ranks[j])
        traits = []
        for position in np.argsort(gaps, kind="stable")[:3]:
            if not np.isfinite(gaps[position]):
                break
            field, label, unit, _ = METRICS[position]
            traits.append(
                MatchingTrait(
                    feature=field,
                    label=label,
                    unit=unit,
                    query_value=self.physical[i, position],
                    analog_value=self.physical[j, position],
                )
            )
        return traits

    def environments(self, h3_index: str):
        matches, countries = self._neighbors(
            self.analysis.grid.lookup[h3_index], DEFAULT_FILTERS
        )
        d = self.data
        return SimilarEnvironments(
            top_countries=countries,
            top_analogs=[
                CompactAnalog(
                    h3_index=d["h3_index"][j],
                    lat=d["lat"][j],
                    lon=d["lon"][j],
                    country_name=self.names[j],
                    top_site_name=self.top.get(d["h3_index"][j]),
                    cosine_similarity=score,
                    distance_km=km,
                )
                for j, score, _, km in matches
            ],
        )

    def search(
        self, h3_index: str, filters: SimilarityFilters, deposit: Deposit | None = None
    ):
        i = self.analysis.grid.lookup.get(h3_index)
        if i is None:
            return None
        matches, countries = self._neighbors(i, filters)
        results = [
            Analog(
                **self._cell(j),
                rank=n,
                distance_km=km,
                cosine_similarity=score,
                similarity_percentile=pct,
                matching_traits=self._traits(i, j),
            )
            for n, (j, score, pct, km) in enumerate(matches, 1)
        ]
        return SimilaritySearchResult(
            mineral_id=self.analysis.mineral,
            query_cell=self._summary(i),
            query_deposit=deposit,
            filters=filters,
            analogs=results,
            similar_countries=countries,
        )

    def compare(self, source: str, target: str):
        i = self.analysis.grid.lookup.get(source)
        j = self.analysis.grid.lookup.get(target)
        if i is None or j is None:
            return None
        _, scores, indices = self.index.range_search(
            self.index.reconstruct(i)[None, :], -np.inf
        )
        scores = np.clip(scores, -1, 1)
        score = scores[indices == j][0]
        percentile = 100.0 * np.count_nonzero(scores <= score) / len(scores)
        metrics = []
        for k, (name, label, unit, domain) in enumerate(METRICS):
            a, b = self.physical[i, k], self.physical[j, k]
            metrics.append(
                ComparisonMetric(
                    feature=name,
                    label=label,
                    unit=unit,
                    source=_number(a),
                    target=_number(b),
                    delta=_number(b - a),
                )
            )
        profile = []
        shap = []
        for domain, label in DOMAINS.items():
            cols = [k for k, v in enumerate(METRICS) if v[-1] == domain]
            a, b = self.ranks[i, cols], self.ranks[j, cols]
            gap = _mean(np.abs(a - b))
            profile.append(
                DomainProfile(
                    domain=domain,
                    label=label,
                    source=_mean(a),
                    target=_mean(b),
                    agreement_score=None if gap is None else 100 - gap,
                )
            )
            values = self.data["shap_domain_" + domain]
            shap.append(
                ComparisonSHAP(
                    domain=domain, label=label, source=values[i], target=values[j]
                )
            )
        return CellComparison(
            mineral_id=self.analysis.mineral,
            source=self._summary(i),
            target=self._summary(j),
            cosine_similarity=float(np.clip(score, -1, 1)),
            similarity_percentile=percentile,
            distance_km=self._distance(i, j),
            domain_profile=profile,
            metrics=metrics,
            shap_comparison=shap,
        )
