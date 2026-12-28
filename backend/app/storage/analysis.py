"""Read-only cell index and in-memory summaries over aligned mineral snapshots."""

from collections import Counter, defaultdict
from typing import get_args

import h3
import numpy as np
import shapely

from app.models import (
    PRIMARY,
    CellOutline,
    Coordinates,
    CountryCount,
    DepositPoint,
    DomainSHAP,
    Driver,
    LonLat,
    ModelKey,
    OutsideGrid,
    PointAnalysis,
    PointProfile,
    PolygonAnalysis,
    TargetCell,
    TierStats,
)
from app.storage.base import InvalidRegion
from app.storage.catalog import catalog
from app.storage.source import Snapshot

MAX_REGION_CELLS = 5000
MAX_RENDER_CELLS = 1000
TIERS = ("Very High", "High", "Moderate", "Low")
UNCERTAINTY_TIERS = ("High", "Moderate", "Low")


def _boundary(cell: str) -> list[LonLat]:
    return [(lon, lat) for lat, lon in h3.cell_to_boundary(cell)]


def _percentile(scores, area):
    # Input is in ascending H3 order, so a stable sort implements Phase 3's tie policy.
    order = np.argsort(-scores, kind="stable")
    cumulative = np.cumsum(area[order], dtype=np.float64)
    result = np.empty(len(order), dtype=np.float64)
    result[order] = 100 - cumulative * 100 / cumulative[-1]
    result[order[-1]] = 0
    return result


def _tier(percentile):
    return np.select(
        [percentile >= 95, percentile >= 85, percentile >= 60], TIERS[:3], default="Low"
    )


def _breakdown(values, weights, levels):
    result = {}
    for tier in levels:
        mask = values == tier
        result[tier] = TierStats(
            area_pct=100 * weights[mask].sum(), cell_count=mask.sum()
        )
    return result


def _weighted(values, weights):
    """Mean for numeric fields, area mode for categoricals. Exclude missing support."""
    if values.dtype.kind == "O":
        totals = Counter()
        for value, weight in zip(values, weights, strict=True):
            if value is not None:
                totals[value] += weight
        return totals.most_common(1)[0][0] if totals else None
    valid = np.isfinite(values)
    return (
        float(np.average(values[valid], weights=weights[valid]))
        if valid.any()
        else None
    )


class LandGrid:
    """Index polygon footprints once across minerals, including both sides of the dateline."""

    def __init__(self, source: Snapshot, intersection=None):
        self.data = source.load("grid_h3_r4.parquet")
        self.keys = self.data["h3_index"]
        if not len(self.keys) or len(set(self.keys)) != len(self.keys):
            raise ValueError("Expected distinct canonical H3 cells")
        self.data.update(source.load("features_h3_r4.parquet", self.keys))
        self.lookup = {key: i for i, key in enumerate(self.keys)}
        self.intersection = intersection
        if intersection is not None:
            return
        shapes = []
        for cell in self.keys:
            ring = _boundary(cell)
            if max(x for x, _ in ring) - min(x for x, _ in ring) > 180:
                # Use equivalent short arcs in [0,360] and [-360,0] instead of a line across Earth.
                east = shapely.Polygon([(x % 360, y) for x, y in ring])
                west = shapely.Polygon([(x % 360 - 360, y) for x, y in ring])
                shape = shapely.MultiPolygon([east, west])
            else:
                shape = shapely.Polygon(ring)
            shapes.append(shape)
        self.tree = shapely.STRtree(shapes)

    def intersect(self, coordinates: list[LonLat]) -> np.ndarray:
        if len(set(coordinates)) < 3:
            raise InvalidRegion("Choose at least three distinct vertices.")
        if np.ptp([x for x, _ in coordinates]) > 180:
            raise InvalidRegion(
                "Split regions crossing the antimeridian or spanning over 180° into smaller polygons."
            )
        polygon = shapely.Polygon(coordinates)
        if not polygon.is_valid or polygon.area <= 1e-12:
            raise InvalidRegion(
                "Draw a region with nonzero area and no crossing edges."
            )
        if self.intersection is None:
            cells = self.tree.query(polygon, predicate="intersects")
        else:
            cells = np.asarray(
                [self.lookup[key] for key in self.intersection(polygon)], dtype=np.int64
            )
        if not len(cells):
            raise InvalidRegion("No mapped land cells intersect this region.")
        if len(cells) > MAX_REGION_CELLS:
            raise InvalidRegion(
                "Choose a smaller region. The limit is 5,000 H3 land cells."
            )
        return np.sort(cells)


class MineralAnalysis:
    def __init__(self, source: Snapshot, grid: LandGrid, mineral: str):
        directory = source.directory
        self.grid = grid
        self.mineral = mineral
        provenance = directory.parent / "provenance"
        model = source.metadata(provenance / f"model_xgb_{mineral}.json")
        if model["mineral_id"] != mineral or model["primary_model"] != PRIMARY:
            raise ValueError("Wrong model snapshot")
        for name in (
            "grid_h3_r4.parquet",
            "features_h3_r4.parquet",
            f"deposits_{mineral}.parquet",
        ):
            source.verify(directory / name, model["inputs_sha256"][name])
        for name in (
            f"predictions_{mineral}.parquet",
            f"shap_{mineral}.parquet",
            "feature_metadata.json",
        ):
            source.verify(directory / name, model["artifacts_sha256"][name])
        self.model_metadata = model
        # JSONB does not preserve object order. Use the declared domain and
        # predictor orders for stable tie-breaking in both adapters.
        self.domains = {
            k: model["domains"][k]
            for k in (
                "tectonics",
                "geology",
                "age",
                "topography",
                "magnetics",
                "gravity",
            )
        }
        metadata = source.metadata(directory / "feature_metadata.json")
        self.metadata = {name: metadata[name] for name in model["X_geo"]}
        self.catalog, self.paths = catalog(
            directory,
            mineral,
            model,
            source.metadata(provenance / f"layers_{mineral}.json"),
        )
        data = grid.data.copy()
        for table in ("predictions", "shap"):
            data.update(source.load(f"{table}_{mineral}.parquet", grid.keys, mineral))
        self.data = data
        self.scores = {}
        self.percentiles = {}
        self.tiers = {}
        for key in get_args(ModelKey):
            scores = data["prospectivity_score" if key == PRIMARY else "score_" + key]
            self.scores[key] = scores
            pct = (
                data["prospectivity_percentile"]
                if key == PRIMARY
                else _percentile(scores, data["land_area_km2"])
            )
            self.percentiles[key] = pct
            self.tiers[key] = _tier(pct)
        self.sites = defaultdict(list)
        fields = DepositPoint.model_fields
        for cell, *row in source.site_rows(mineral):
            self.sites[cell].append(DepositPoint(**dict(zip(fields, row, strict=True))))

    def _explain(self, indices, weights):
        d = self.data
        domains = [
            DomainSHAP(
                domain=k, label=v, shap_value=weights @ d["shap_domain_" + k][indices]
            )
            for k, v in self.domains.items()
        ]
        domains.sort(key=lambda s: -abs(s.shap_value))
        contributions = {
            k: float(weights @ d["shap_" + k][indices]) for k in self.metadata
        }
        drivers = []
        for k in sorted(contributions, key=lambda k: -abs(contributions[k]))[:6]:
            value = contributions[k]
            drivers.append(
                Driver(
                    feature=k,
                    **self.metadata[k],
                    value=_weighted(d[k][indices], weights),
                    shap_value=value,
                    direction="positive" if value >= 0 else "negative",
                )
            )
        return {"domain_shap": domains, "top_features": drivers}

    def _outline(self, i, model):
        cell = self.grid.keys[i]
        return CellOutline(
            h3_index=cell,
            boundary=_boundary(cell),
            prospectivity_percentile=self.percentiles[model][i],
        )

    def _target(self, i, model):
        return TargetCell(
            **self._outline(i, model).model_dump(),
            lat=self.data["lat"][i],
            lon=self.data["lon"][i],
            site_count=self.data["site_count"][i],
            prospectivity_score=self.scores[model][i],
            prospectivity_tier=self.tiers[model][i],
        )

    def point(
        self, coords: Coordinates, model: ModelKey
    ) -> PointAnalysis | OutsideGrid:
        cell = h3.latlng_to_cell(coords.lat, coords.lon, 4)
        i = self.grid.lookup.get(cell)
        if i is None:
            return OutsideGrid(
                mineral_id=self.mineral, h3_index=cell, **coords.model_dump()
            )
        profile = {}
        for key in PointProfile.model_fields:
            value = self.data[key][i]
            profile[key] = (
                None if isinstance(value, np.floating) and np.isnan(value) else value
            )
        return PointAnalysis(
            mineral_id=self.mineral,
            model=model,
            **self._target(i, model).model_dump(),
            **profile,
            **self._explain([i], np.ones(1)),
            model_scores={k: v[i] for k, v in self.scores.items()},
            model_percentiles={k: v[i] for k, v in self.percentiles.items()},
            known_sites=self.sites.get(cell, []),
            neighboring_site_count=sum(
                len(self.sites.get(k, ())) for k in h3.grid_disk(cell, 1) if k != cell
            ),
        )

    def polygon(self, coordinates: list[LonLat], model: ModelKey) -> PolygonAnalysis:
        """Analyze whole intersected cells. Weight regional summaries by clipped land area."""
        indices = self.grid.intersect(coordinates)
        d = self.data
        scores = self.scores[model][indices]
        pct = self.percentiles[model][indices]
        area = d["land_area_km2"][indices]
        weights = area / area.sum()
        ranked = indices[np.argsort(-scores, kind="stable")]
        country_counts = Counter(c for c in d["country_name"][indices] if c is not None)
        return PolygonAnalysis(
            mineral_id=self.mineral,
            model=model,
            cell_count=len(indices),
            total_land_area_km2=area.sum(),
            countries=[
                CountryCount(country_name=k, cell_count=v)
                for k, v in country_counts.most_common(10)
            ],
            mean_prospectivity_score=weights @ scores,
            max_prospectivity_score=scores.max(),
            area_weighted_percentile=weights @ pct,
            p90_percentile=np.percentile(pct, 90),
            tier_breakdown=_breakdown(self.tiers[model][indices], weights, TIERS),
            mean_uncertainty_score=weights @ d["uncertainty_score"][indices],
            uncertainty_tier_breakdown=_breakdown(
                d["uncertainty_tier"][indices], weights, UNCERTAINTY_TIERS
            ),
            mean_coverage={
                k: weights @ d["cov_" + k][indices]
                for k in ("geology", "magnetic", "gravity")
            },
            known_site_count=d["site_count"][indices].sum(),
            known_deposit_count=d["deposit_count"][indices].sum(),
            unexplored_high_potential_cells=np.count_nonzero(
                (pct >= 85) & (d["site_count"][indices] == 0)
            ),
            **self._explain(indices, weights),
            top_target_cells=[self._target(i, model) for i in ranked[:8]],
            cells=[self._outline(i, model) for i in ranked[:MAX_RENDER_CELLS]],
            cells_truncated=len(indices) > MAX_RENDER_CELLS,
        )
