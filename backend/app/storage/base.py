from abc import ABC, abstractmethod
from pathlib import Path

from app.models import (
    BlindRegion,
    BlindSummary,
    CellComparison,
    Coordinates,
    Deposit,
    DepositCollection,
    Health,
    LayerCatalog,
    LonLat,
    ModelBenchmarks,
    ModelKey,
    OutsideGrid,
    PointAnalysis,
    PolygonAnalysis,
    Region,
    SimilarityFilters,
    SimilaritySearchResult,
)


class InvalidRegion(ValueError):
    """Report a user-correctable region error without exposing storage internals."""


class AnalysisUnavailable(LookupError):
    """The observations are loaded but no mineral model has been published yet."""


class DataStore(ABC):
    """One store per app lifespan. Reads may run on concurrent request threads."""

    @property
    @abstractmethod
    def minerals(self) -> list[str]: ...

    @abstractmethod
    def health(self) -> Health: ...

    @abstractmethod
    def list_deposits(
        self,
        mineral_id: str,
        *,
        max_year: int | None = None,
        region: str | None = None,
        status: str | None = None,
    ) -> DepositCollection:
        """Return matching sites and summary. A year cutoff excludes undated sites."""

    @abstractmethod
    def get_deposit(self, mineral_id: str, deposit_id: str) -> Deposit | None: ...

    @abstractmethod
    def regions(self, mineral_id: str) -> list[Region]: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def layer_catalog(self, mineral_id: str) -> LayerCatalog: ...

    @abstractmethod
    def raster(self, mineral_id: str, layer_id: str) -> Path | None: ...

    @abstractmethod
    def tectonics(self) -> bytes: ...

    @abstractmethod
    def analyze_point(
        self, mineral_id: str, coords: Coordinates, model: ModelKey
    ) -> PointAnalysis | OutsideGrid: ...

    @abstractmethod
    def analyze_polygon(
        self, mineral_id: str, coordinates: list[LonLat], model: ModelKey
    ) -> PolygonAnalysis: ...

    @abstractmethod
    def blind_summary(self, mineral_id: str, model: ModelKey) -> BlindSummary: ...

    @abstractmethod
    def blind_region(
        self, mineral_id: str, region_id: str, model: ModelKey
    ) -> BlindRegion | None: ...

    @abstractmethod
    def similar_cell(
        self, mineral_id: str, h3_index: str, filters: SimilarityFilters
    ) -> SimilaritySearchResult | None: ...

    @abstractmethod
    def similar_deposit(
        self, mineral_id: str, deposit_id: str, filters: SimilarityFilters
    ) -> SimilaritySearchResult | None: ...

    @abstractmethod
    def compare_cells(
        self, mineral_id: str, source_h3: str, target_h3: str
    ) -> CellComparison | None: ...

    @abstractmethod
    def model_benchmarks(self, mineral_id: str) -> ModelBenchmarks: ...
