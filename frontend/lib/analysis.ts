import type { SimilarEnvironments } from "./analogs";
export const modelLabels = {
  xgb_pu_bias_aware: "Bias-Aware PU · Primary",
  xgb_pu_unweighted: "Unweighted PU",
  xgb_naive: "Naive XGBoost",
  logistic_baseline: "Logistic Baseline",
};
export type Model = keyof typeof modelLabels;
export const primary = "xgb_pu_bias_aware";
export type LayerMode = "predictions" | "geology" | "uncertainty";
export type Mode = "history" | "timeline" | "blind" | "similarity" | LayerMode;
export type Coordinate = [number, number]; // [longitude, latitude]
export type LegendStop = { value: number; label: string; color: string };
export type Layer = {
  id: string;
  mode: LayerMode;
  sublayer: string;
  title: string;
  description: string;
  unit: string;
  url: string;
  model_key?: Model | null;
  legend_stops: LegendStop[];
};
export type Catalog = {
  mineral_id: string;
  layers: Layer[];
  model_summary: {
    primary_model: Model;
    folds: number;
    cell_count: number;
    bags_per_split: number;
    disclaimer: string;
    models: Record<
      Model,
      {
        roc_auc: number;
        average_precision: number;
        site_recall_top_10: number;
        deposit_recall_top_10: number;
      }
    >;
  };
};
export type Cell = { h3_index: string; boundary: Coordinate[]; prospectivity_percentile: number };
export type Tier = "Very High" | "High" | "Moderate" | "Low";
export type UncertaintyTier = "High" | "Moderate" | "Low";
export type TargetCell = Cell & {
  lat: number;
  lon: number;
  prospectivity_score: number;
  prospectivity_tier: Tier;
  site_count: number;
};
export type DomainShap = { domain: string; label: string; shap_value: number };
export type Driver = {
  feature: string;
  label: string;
  domain: string;
  value: number | string | null;
  unit: string;
  shap_value: number;
  direction: "positive" | "negative";
};
type Drivers = {
  mineral_id: string;
  model: Model;
  shap_model: Model;
  uncertainty_model: Model;
  domain_shap: DomainShap[];
  top_features: Driver[];
};
export type Ocean = { on_land: false; h3_index: string };
export type PointAnalysis = Drivers &
  TargetCell & {
    on_land: true;
    similar_environments: SimilarEnvironments | null;
    land_area_km2: number;
    country_name: string | null;
    continent: string | null;
    holdout_region: string | null;
    exploration_propensity: number;
    model_scores: Record<Model, number>;
    model_percentiles: Record<Model, number>;
    uncertainty_score: number;
    uncertainty_tier: UncertaintyTier;
    uncertainty_ensemble_std: number;
    uncertainty_data_gap: number;
    cov_geology: number;
    cov_lithology: number;
    cov_geologic_age: number;
    cov_magnetic: number;
    cov_gravity: number;
    geo_dominant_lith: string | null;
    geo_dominant_rock_class: string | null;
    geo_age_min_ma: number | null;
    geo_age_max_ma: number | null;
    geo_age_mid_ma: number | null;
    geo_frac_igneous: number | null;
    geo_frac_plutonic: number | null;
    geo_frac_volcanic: number | null;
    tect_dist_convergent_km: number;
    tect_dist_orogen_km: number;
    tect_in_orogen: number;
    tect_plate_code: string | null;
    topo_elev_mean_m: number;
    topo_relief_m: number;
    geophys_mag_std_nt: number | null;
    geophys_grav_bouguer_mean_mgal: number | null;
    shap_base_value: number;
    mean_oob_margin: number;
    known_sites: { deposit_id: string; name: string; status: string | null }[];
    neighboring_site_count: number;
  };
export type TierStats = { cell_count: number; area_pct: number };
export type PolygonAnalysis = Drivers & {
  cell_count: number;
  total_land_area_km2: number;
  countries: { country_name: string; cell_count: number }[];
  mean_prospectivity_score: number;
  max_prospectivity_score: number;
  area_weighted_percentile: number;
  p90_percentile: number;
  tier_breakdown: Record<Tier, TierStats>;
  mean_uncertainty_score: number;
  uncertainty_tier_breakdown: Record<UncertaintyTier, TierStats>;
  mean_coverage: { geology: number; magnetic: number; gravity: number };
  known_site_count: number;
  known_deposit_count: number;
  unexplored_high_potential_cells: number;
  top_target_cells: TargetCell[];
  cells: Cell[];
  cells_truncated: boolean;
};
