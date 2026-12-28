import type { Coordinate, Model } from "./analysis";
import type { Region, Site } from "./data";

export const regionOrder = ["chile", "peru", "tethyan_belt", "indonesia_sw_pacific", "sw_usa"] as const;
export type RegionId = (typeof regionOrder)[number];
export const budgets = [1, 5, 10, 20] as const;
export type Budget = (typeof budgets)[number];
export type LandBudget = Budget | null; // null shows all cells; hits use 10% by default
export type Counts = {
  cells: number;
  sites: number;
  deposits: number;
  positive_cells: number;
  deposit_cells: number;
  land_area_km2: number;
};
export type CurvePoint = {
  area_pct: number;
  realized_area_pct: number;
  site_recall: number;
  deposit_recall: number;
  cell_recall: number;
  deposit_cell_recall: number;
};
export type Capture = CurvePoint & {
  ranked_cells: number;
  site_hits: number;
  deposit_hits: number;
  cell_hits: number;
  deposit_cell_hits: number;
  site_lift: number;
  deposit_lift: number;
  cell_lift: number;
  deposit_cell_lift: number;
};
export type CaptureTable = Record<Budget, Capture>;
export type BlindMetrics = {
  roc_auc: number;
  average_precision: number;
  deposit_roc_auc: number;
  deposit_average_precision: number;
  capture: CaptureTable;
};
export type RegionSummary = BlindMetrics &
  Pick<Region, "centroid" | "bbox"> & {
    region_id: RegionId;
    label: string;
    train: Counts;
    test: Counts;
    buffer: Counts;
    land_area_km2: number;
  };
type Scope = { mineral_id: string; model: Model; buffer_km: number };
export type BlindSummary = Scope & {
  method_note: string;
  regions: RegionSummary[];
  pooled: Counts & { capture: CaptureTable };
};
type Ranked = {
  lat: number;
  lon: number;
  blind_score: number;
  blind_rank: number;
  top_area_pct: number;
} & Record<`in_top_${Budget}pct`, boolean>;
export type BlindCell = Ranked & {
  h3_index: string;
  boundary: Coordinate[];
  land_area_km2: number;
  blind_area_percentile: number;
  blind_uncertainty_std: number;
  site_count: number;
  deposit_count: number;
};
export type BlindSite = Ranked & Omit<Site, "region"> & { h3_r4: string };
export type BlindRegion = Scope &
  RegionSummary & {
    curve: CurvePoint[];
    model_comparison: Record<Model, BlindMetrics & { curve: CurvePoint[] }>;
    cells: BlindCell[];
    sites: BlindSite[];
    buffer_preview: {
      buffer_cell_count: number;
      buffer_site_count: number;
      cells: { h3_index: string; boundary: Coordinate[] }[];
    };
  };
export type BlindMapState = {
  region: BlindRegion | null;
  budget: LandBudget;
  showBuffer: boolean;
  progress: number | null;
  depositsOnly: boolean;
  selectedCell: string | null;
  selectedSite: string | null;
};
