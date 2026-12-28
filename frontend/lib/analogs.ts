import type { Coordinate, Tier, UncertaintyTier, Model } from "./analysis";
import type { Site, Detail } from "./data";

export type SimilarityFilters = {
  k: number;
  min_distance_km: number;
  exclude_same_country: boolean;
  only_unexplored: boolean;
  only_known_sites: boolean;
};
export type CountryAnalogSummary = { country_name: string; count: number; mean_similarity: number };
export type MatchingTrait = {
  feature: string;
  label: string;
  unit: string;
  query_value: number;
  analog_value: number;
};
export type SimilarCell = {
  h3_index: string;
  lat: number;
  lon: number;
  country_name: string | null;
  continent: string | null;
  holdout_region: string | null;
  geo_dominant_lith: string | null;
  geo_age_mid_ma: number | null;
  tect_dist_convergent_km: number | null;
  topo_elev_mean_m: number | null;
  prospectivity_score: number;
  prospectivity_percentile: number;
  prospectivity_tier: Tier;
  uncertainty_tier: UncertaintyTier;
  site_count: number;
  deposit_count: number;
  top_site_name: string | null;
  unexplored: boolean;
  boundary: Coordinate[];
};
export type CellSummary = SimilarCell & { known_sites: Site[] };
type Match = { cosine_similarity: number; similarity_percentile: number; distance_km: number };
export type Analog = SimilarCell & Match & { rank: number | null; matching_traits: MatchingTrait[] };
export type CompactAnalog = Pick<
  Analog,
  "h3_index" | "lat" | "lon" | "country_name" | "cosine_similarity" | "distance_km" | "top_site_name"
>;
export type SimilarEnvironments = {
  top_countries: CountryAnalogSummary[];
  top_analogs: CompactAnalog[];
};
export type SimilaritySearchResult = {
  mineral_id: string;
  query_cell: CellSummary;
  query_deposit: Detail | null;
  filters: SimilarityFilters;
  analogs: Analog[];
  similar_countries: CountryAnalogSummary[];
};
export type SimilarityMapState = {
  result: SimilaritySearchResult | null;
  hovered: string | null;
  selected: string | null;
};
export type ComparisonMetric = {
  feature: string;
  label: string;
  unit: string;
  source: number | null;
  target: number | null;
  delta: number | null;
};
export type ProfileEntry = {
  domain: string;
  label: string;
  source: number | null;
  target: number | null;
  agreement_score: number | null;
};
export type CellComparison = Match & {
  mineral_id: string;
  source: CellSummary;
  target: CellSummary;
  domain_profile: ProfileEntry[];
  metrics: ComparisonMetric[];
  shap_comparison: { domain: string; label: string; source: number; target: number }[];
};
export type GeoModel = Model | "multimodal_nn";
type Metrics = {
  roc_auc: number;
  average_precision: number;
  deposit_roc_auc: number;
  deposit_average_precision: number;
  capture: Record<string, { site_recall: number; deposit_recall: number }>;
};
type Precision = { precision_at_10: number; lift: number; hits: number };
export type Benchmarks = {
  mineral_id: string;
  benchmark: { global_cv: Record<GeoModel, Metrics>; lro: Record<string, Record<GeoModel, Metrics>> };
  retrieval: {
    query_count: number;
    k: number;
    min_distance_km: number;
    base_rate: number;
    contrastive: Precision;
    raw_geo: Precision;
    coherence: { min_distance_km: number; query_count: number; pearson: Record<string, number> };
  };
};
