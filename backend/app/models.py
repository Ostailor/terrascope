"""Mineral-scoped observation and response contracts shared by storage adapters."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, computed_field


class ArtifactReadiness(BaseModel):
    """A flag is true only if the artifact loaded for every active mineral."""

    deposits: bool
    predictions: bool
    shap: bool
    blind: bool
    faiss: bool
    layers: bool


class Health(BaseModel):
    backend: str
    minerals: list[str]
    deposit_count: int
    snapshot_version: str
    artifacts: ArtifactReadiness
    database_ready: bool = True

    @computed_field
    @property
    def ready(self) -> bool:
        return (
            self.database_ready
            and bool(self.minerals)
            and self.deposit_count > 0
            and bool(self.snapshot_version)
            and all(self.artifacts.model_dump().values())
        )

    @computed_field
    @property
    def status(self) -> Literal["ok", "not_ready"]:
        return "ok" if self.ready else "not_ready"


class Coordinates(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class DepositPoint(Coordinates):
    deposit_id: str
    mineral_id: str
    name: str
    country: str
    region: str
    status: str | None
    tonnage_mt: float | None
    cu_grade_pct: float | None
    contained_cu_kt: float | None
    discovery_year: int | None


class Deposit(DepositPoint):
    h3_r4: str
    deposit_type: str | None
    age_ma: float | None
    source: str


class DepositStats(BaseModel):
    total_deposits: int
    countries: int
    median_tonnage_mt: float | None
    median_cu_grade_pct: float | None
    min_year: int | None
    max_year: int | None


class DepositCollection(BaseModel):
    mineral_id: str
    deposits: list[DepositPoint]
    stats: DepositStats


class Region(BaseModel):
    mineral_id: str
    region: str
    count: int
    centroid: Coordinates
    bbox: tuple[float, float, float, float] = Field(
        description="West, south, east, north. West > east crosses the antimeridian."
    )


ModelKey = Literal[
    "xgb_pu_bias_aware", "xgb_pu_unweighted", "xgb_naive", "logistic_baseline"
]
PRIMARY: ModelKey = "xgb_pu_bias_aware"
Tier = Literal["Very High", "High", "Moderate", "Low"]
UncertaintyTier = Literal["High", "Moderate", "Low"]
LonLat = tuple[
    Annotated[float, Field(ge=-180, le=180, strict=True)],
    Annotated[float, Field(ge=-90, le=90, strict=True)],
]


class LegendStop(BaseModel):
    value: float
    color: str
    label: str


class Layer(BaseModel):
    id: str
    mode: Literal["predictions", "uncertainty", "geology"]
    sublayer: str
    title: str
    description: str
    legend_stops: list[LegendStop]
    unit: str
    model_key: ModelKey | None = None
    url: str


class ModelMetrics(BaseModel):
    roc_auc: float
    average_precision: float
    site_recall_top_10: float
    deposit_recall_top_10: float


class ModelSummary(BaseModel):
    primary_model: ModelKey
    folds: int
    bags_per_split: int
    cell_count: int
    models: dict[ModelKey, ModelMetrics]
    disclaimer: str


class LayerCatalog(BaseModel):
    mineral_id: str
    layers: list[Layer]
    model_summary: ModelSummary


class DomainSHAP(BaseModel):
    domain: str
    label: str
    shap_value: float


class Driver(BaseModel):
    feature: str
    label: str
    domain: str
    value: float | str | None
    unit: str
    shap_value: float
    direction: Literal["positive", "negative"]


class Explanation(BaseModel):
    mineral_id: str
    model: ModelKey
    shap_model: ModelKey = PRIMARY
    uncertainty_model: ModelKey = PRIMARY
    domain_shap: list[DomainSHAP]
    top_features: list[Driver]


class CellOutline(BaseModel):
    h3_index: str
    boundary: list[LonLat]
    prospectivity_percentile: float


class TargetCell(CellOutline, Coordinates):
    prospectivity_score: float
    prospectivity_tier: Tier
    site_count: int


class OutsideGrid(Coordinates):
    mineral_id: str
    h3_index: str
    on_land: Literal[False] = False


class PointProfile(BaseModel):
    country_name: str | None
    continent: str | None
    holdout_region: str | None
    land_area_km2: float
    exploration_propensity: float
    uncertainty_score: float
    uncertainty_tier: UncertaintyTier
    uncertainty_ensemble_std: float
    uncertainty_data_gap: float
    cov_geology: float
    cov_lithology: float
    cov_geologic_age: float
    cov_magnetic: float
    cov_gravity: float
    geo_dominant_lith: str | None
    geo_dominant_rock_class: str | None
    geo_age_min_ma: float | None
    geo_age_max_ma: float | None
    geo_age_mid_ma: float | None
    geo_frac_igneous: float | None
    geo_frac_plutonic: float | None
    geo_frac_volcanic: float | None
    tect_dist_convergent_km: float
    tect_dist_orogen_km: float
    tect_in_orogen: int
    tect_plate_code: str | None
    topo_elev_mean_m: float
    topo_relief_m: float
    geophys_mag_std_nt: float | None
    geophys_grav_bouguer_mean_mgal: float | None
    shap_base_value: float
    mean_oob_margin: float


class CountryAnalogSummary(BaseModel):
    country_name: str
    count: int
    mean_similarity: float


class CompactAnalog(Coordinates):
    h3_index: str
    country_name: str | None
    top_site_name: str | None
    cosine_similarity: float
    distance_km: float


class SimilarEnvironments(BaseModel):
    top_countries: list[CountryAnalogSummary]
    top_analogs: list[CompactAnalog]


class PointAnalysis(Explanation, TargetCell, PointProfile):
    similar_environments: SimilarEnvironments | None = None
    on_land: Literal[True] = True
    model_scores: dict[ModelKey, float]
    model_percentiles: dict[ModelKey, float]
    known_sites: list[DepositPoint]
    neighboring_site_count: int


class PolygonRequest(BaseModel, extra="forbid"):
    mineral: str = Field(default="copper", min_length=1, max_length=64)
    model: ModelKey = PRIMARY
    coordinates: list[LonLat] = Field(min_length=3, max_length=512)


class TierStats(BaseModel):
    cell_count: int
    area_pct: float


class MeanCoverage(BaseModel):
    geology: float
    magnetic: float
    gravity: float


class CountryCount(BaseModel):
    country_name: str
    cell_count: int


class PolygonAnalysis(Explanation):
    cell_count: int
    total_land_area_km2: float
    countries: list[CountryCount]
    mean_prospectivity_score: float
    max_prospectivity_score: float
    area_weighted_percentile: float
    p90_percentile: float
    tier_breakdown: dict[Tier, TierStats]
    mean_uncertainty_score: float
    uncertainty_tier_breakdown: dict[UncertaintyTier, TierStats]
    mean_coverage: MeanCoverage
    known_site_count: int
    known_deposit_count: int
    unexplored_high_potential_cells: int
    top_target_cells: list[TargetCell]
    cells: list[CellOutline]
    cells_truncated: bool


class BlindCounts(BaseModel):
    cells: int
    sites: int
    deposits: int
    positive_cells: int
    deposit_cells: int
    land_area_km2: float


class BlindCurvePoint(BaseModel):
    area_pct: int
    realized_area_pct: float
    site_recall: float
    deposit_recall: float
    cell_recall: float
    deposit_cell_recall: float


class BlindCapture(BlindCurvePoint):
    ranked_cells: int
    site_hits: int
    deposit_hits: int
    cell_hits: int
    deposit_cell_hits: int
    site_lift: float
    deposit_lift: float
    cell_lift: float
    deposit_cell_lift: float


class PooledBlindResults(BlindCounts):
    capture: dict[str, BlindCapture]


class BlindMetrics(BaseModel):
    roc_auc: float
    average_precision: float
    deposit_roc_auc: float
    deposit_average_precision: float
    capture: dict[str, BlindCapture]


class BlindComparison(BlindMetrics):
    curve: list[BlindCurvePoint] = Field(min_length=101, max_length=101)


class BlindRegionSummary(BlindMetrics):
    region_id: str
    label: str
    centroid: Coordinates
    bbox: tuple[float, float, float, float] = Field(
        description="West, south, east, north. West > east crosses the antimeridian."
    )
    train: BlindCounts
    buffer: BlindCounts
    test: BlindCounts
    land_area_km2: float


class BlindScope(BaseModel):
    mineral_id: str
    model: ModelKey
    buffer_km: float
    uncertainty_model: ModelKey = PRIMARY
    method_note: str


class BlindSummary(BlindScope):
    regions: list[BlindRegionSummary]
    pooled: PooledBlindResults


class BlindRanking(BaseModel):
    blind_score: float
    blind_rank: int
    top_area_pct: float
    blind_area_percentile: float
    in_top_1pct: bool
    in_top_5pct: bool
    in_top_10pct: bool
    in_top_20pct: bool


class BlindOutline(BaseModel):
    h3_index: str
    boundary: list[LonLat]


class BlindCell(BlindRanking, BlindOutline, Coordinates):
    land_area_km2: float
    blind_uncertainty_std: float = Field(
        description="Primary bias-aware ensemble disagreement, regardless of selected ranking model."
    )
    site_count: int
    deposit_count: int


class BlindSite(BlindRanking, DepositPoint):
    h3_r4: str


class BufferPreview(BaseModel):
    buffer_cell_count: int
    buffer_site_count: int
    cells: list[BlindOutline]


class BlindRegion(BlindScope, BlindRegionSummary):
    curve: list[BlindCurvePoint] = Field(min_length=101, max_length=101)
    model_comparison: dict[ModelKey, BlindComparison]
    cells: list[BlindCell]
    sites: list[BlindSite]
    buffer_preview: BufferPreview


class SimilarityFilters(BaseModel):
    k: int = Field(default=12, ge=1, le=50)
    min_distance_km: float = Field(default=500.0, ge=0, le=15000)
    exclude_same_country: bool = False
    only_unexplored: bool = False
    only_known_sites: bool = False


class SimilarCell(TargetCell):
    country_name: str | None
    continent: str | None
    holdout_region: str | None
    deposit_count: int
    top_site_name: str | None
    unexplored: bool
    uncertainty_tier: UncertaintyTier
    geo_dominant_lith: str | None
    geo_age_mid_ma: float | None
    tect_dist_convergent_km: float | None
    topo_elev_mean_m: float | None


class CellSummary(SimilarCell):
    known_sites: list[DepositPoint]


class MatchingTrait(BaseModel):
    feature: str
    label: str
    unit: str
    query_value: float
    analog_value: float


class SimilarityMeasures(BaseModel):
    cosine_similarity: float
    similarity_percentile: float = Field(
        description="Percentage of global cells with equal or lower similarity to the source."
    )
    distance_km: float


class Analog(SimilarCell, SimilarityMeasures):
    rank: int
    matching_traits: list[MatchingTrait]


class SimilaritySearchResult(BaseModel):
    mineral_id: str
    query_cell: CellSummary
    query_deposit: Deposit | None
    filters: SimilarityFilters
    analogs: list[Analog]
    similar_countries: list[CountryAnalogSummary]


class DomainProfile(BaseModel):
    domain: str
    label: str
    source: float | None
    target: float | None
    agreement_score: float | None


class ComparisonMetric(BaseModel):
    feature: str
    label: str
    unit: str
    source: float | None
    target: float | None
    delta: float | None = Field(
        description="Target minus source in the original physical units."
    )


class ComparisonSHAP(BaseModel):
    domain: str
    label: str
    source: float
    target: float


class CellComparison(SimilarityMeasures):
    mineral_id: str
    source: CellSummary
    target: CellSummary
    domain_profile: list[DomainProfile]
    metrics: list[ComparisonMetric]
    shap_comparison: list[ComparisonSHAP]


class ValidationBenchmark(BaseModel):
    global_cv: dict[str, BlindMetrics]
    lro: dict[str, dict[str, BlindMetrics]]


class PrecisionBenchmark(BaseModel):
    precision_at_10: float
    lift: float
    hits: int


class CoherenceBenchmark(BaseModel):
    min_distance_km: float
    query_count: int
    pearson: dict[str, float]


class RetrievalBenchmark(BaseModel):
    query_count: int
    k: int
    min_distance_km: float
    base_rate: float
    contrastive: PrecisionBenchmark
    raw_geo: PrecisionBenchmark
    coherence: CoherenceBenchmark


class ModelBenchmarks(BaseModel):
    mineral_id: str
    benchmark: ValidationBenchmark
    retrieval: RetrievalBenchmark
