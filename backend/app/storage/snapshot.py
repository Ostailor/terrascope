"""Serve one immutable numerical snapshot through either storage adapter."""

from pathlib import Path

from app.models import (
    ArtifactReadiness,
    BlindRegion,
    BlindSummary,
    CellComparison,
    Coordinates,
    Health,
    LayerCatalog,
    LonLat,
    ModelBenchmarks,
    ModelKey,
    OutsideGrid,
    PointAnalysis,
    PolygonAnalysis,
    SimilarityFilters,
    SimilaritySearchResult,
)
from app.storage.analysis import LandGrid, MineralAnalysis
from app.storage.base import AnalysisUnavailable, DataStore
from app.storage.blind import BlindChallenge
from app.storage.similarity import GeologySearch
from app.storage.source import Snapshot

PROCESSED_DIR = Path(__file__).resolve().parents[3] / "data" / "processed"


class SnapshotStore(DataStore):
    """Both readers use identical serving algorithms once the source has been validated."""

    def _initialize(
        self,
        source: Snapshot,
        *,
        backend: str,
        counts: dict[str, int],
        intersection=None,
    ) -> None:
        grid = LandGrid(source, intersection)
        self._analyses = {
            mineral: MineralAnalysis(source, grid, mineral)
            for mineral in sorted(counts)
            if f"processed/predictions_{mineral}.parquet" in source.artifacts
        }
        self._blind = {
            mineral: BlindChallenge(source, analysis)
            for mineral, analysis in self._analyses.items()
        }
        self._similarity = {
            mineral: GeologySearch(source, analysis)
            for mineral, analysis in self._analyses.items()
            if f"provenance/embeddings_{mineral}.json" in source.artifacts
        }
        self._boundaries = source.sidecar("tectonic_boundaries.geojson").read_bytes()
        self._health = Health(
            backend=backend,
            minerals=sorted(counts),
            deposit_count=sum(counts.values()),
            snapshot_version=source.version,
            artifacts=ArtifactReadiness(
                deposits=bool(counts) and all(v > 0 for v in counts.values()),
                predictions=self._analyses.keys() == counts.keys(),
                shap=self._analyses.keys() == counts.keys(),
                blind=self._blind.keys() == counts.keys(),
                faiss=self._similarity.keys() == counts.keys(),
                layers=bool(self._boundaries)
                and self._analyses.keys() == counts.keys()
                and all(item.paths for item in self._analyses.values()),
            ),
        )

    @property
    def minerals(self) -> list[str]:
        return self._health.minerals

    def _analysis(self, mineral_id: str) -> MineralAnalysis:
        if mineral_id not in self._analyses:
            raise AnalysisUnavailable("No model available for this mineral.")
        return self._analyses[mineral_id]

    def layer_catalog(self, mineral_id: str) -> LayerCatalog:
        return self._analysis(mineral_id).catalog

    def raster(self, mineral_id: str, layer_id: str) -> Path | None:
        return self._analysis(mineral_id).paths.get(layer_id)

    def tectonics(self) -> bytes:
        return self._boundaries

    def analyze_point(
        self, mineral_id: str, coords: Coordinates, model: ModelKey
    ) -> PointAnalysis | OutsideGrid:
        point = self._analysis(mineral_id).point(coords, model)
        if point.on_land and mineral_id in self._similarity:
            point.similar_environments = self._similarity[mineral_id].environments(
                point.h3_index
            )
        return point

    def analyze_polygon(
        self, mineral_id: str, coordinates: list[LonLat], model: ModelKey
    ) -> PolygonAnalysis:
        return self._analysis(mineral_id).polygon(coordinates, model)

    def _challenge(self, mineral_id: str) -> BlindChallenge:
        if mineral_id not in self._blind:
            raise AnalysisUnavailable("No blind challenge available for this mineral.")
        return self._blind[mineral_id]

    def blind_summary(self, mineral_id: str, model: ModelKey) -> BlindSummary:
        return self._challenge(mineral_id).summaries[model]

    def blind_region(
        self, mineral_id: str, region_id: str, model: ModelKey
    ) -> BlindRegion | None:
        return self._challenge(mineral_id).regions[model].get(region_id)

    def _search(self, mineral_id: str) -> GeologySearch:
        if mineral_id not in self._similarity:
            raise AnalysisUnavailable(
                "No embedding snapshot available for this mineral."
            )
        return self._similarity[mineral_id]

    def similar_cell(
        self, mineral_id: str, h3_index: str, filters: SimilarityFilters
    ) -> SimilaritySearchResult | None:
        return self._search(mineral_id).search(h3_index, filters)

    def similar_deposit(
        self, mineral_id: str, deposit_id: str, filters: SimilarityFilters
    ) -> SimilaritySearchResult | None:
        deposit = self.get_deposit(mineral_id, deposit_id)
        if deposit is None:
            return None
        return self._search(mineral_id).search(deposit.h3_r4, filters, deposit)

    def compare_cells(
        self, mineral_id: str, source_h3: str, target_h3: str
    ) -> CellComparison | None:
        return self._search(mineral_id).compare(source_h3, target_h3)

    def model_benchmarks(self, mineral_id: str) -> ModelBenchmarks:
        return self._search(mineral_id).benchmarks
