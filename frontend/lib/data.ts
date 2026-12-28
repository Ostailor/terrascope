export type Site = {
  deposit_id: string;
  mineral_id: string;
  name: string;
  country: string;
  region: string;
  lat: number;
  lon: number;
  status: string | null;
  tonnage_mt: number | null;
  contained_cu_kt: number | null;
  cu_grade_pct: number | null;
  discovery_year: number | null;
};

export type Detail = Site & {
  deposit_type: string | null;
  age_ma: number | null;
  h3_r4: string;
  source: string;
};

export type Region = {
  region: string;
  count: number;
  centroid: { lat: number; lon: number };
  bbox: [number, number, number, number];
};

export type Dataset = {
  deposits: Site[];
  stats: {
    total_deposits: number;
    countries: number;
    median_tonnage_mt: number | null;
    median_cu_grade_pct: number | null;
    min_year: number | null;
    max_year: number | null;
  };
};

export type Target =
  | { kind: "global" }
  | { kind: "orbit"; lat: number; lon: number; destinations: [number, number][] }
  | { kind: "blind"; bbox: [number, number, number, number]; lat: number; lon: number }
  | { kind: "region"; region: Region }
  | { kind: "site"; site: Site }
  | { kind: "point"; lat: number; lon: number };
export type View = { target: Target; action?: "in" | "out" | "north" };

export const mineral = { id: "copper", name: "Copper", type: "Porphyry", symbol: "Cu" };
export const presets = [
  ["Global", ""],
  ["Chilean Andes", "Andes - Chile"],
  ["Peruvian Belt", "Andes - Peru"],
  ["SW USA", "SW North America"],
  ["Indonesia / SW Pacific", "SW Pacific & Indonesia"],
  ["Tethyan Belt", "Tethyan Belt"],
];

export const categories = [
  { id: "deposit", label: "Deposits", color: "#ffa33e" },
  { id: "prospect", label: "Prospects", color: "#48c5ff" },
  { id: "unknown", label: "Unclassified", color: "#bec6d2" },
];

export async function readApi<T>(path: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(`/api/${path}?mineral=${mineral.id}`, { signal });
  if (!response.ok) throw new Error(`API returned ${response.status}`);
  return response.json();
}

export function number(value: number | null, digits = 2) {
  if (value === null) return "—";
  return value.toLocaleString("en-US", { maximumFractionDigits: digits });
}

export function coordinates(lat: number, lon: number, digits = 4) {
  return `${Math.abs(lat).toFixed(digits)}° ${lat < 0 ? "S" : "N"}  ${Math.abs(lon).toFixed(digits)}° ${lon < 0 ? "W" : "E"}`;
}

export function counts(sites: Site[], field: "country" | "region" | "status") {
  const result = new Map<string, number>();
  for (const site of sites) {
    const key = site[field] ?? "unknown";
    result.set(key, (result.get(key) ?? 0) + 1);
  }
  return result;
}

export function median(values: (number | null)[]) {
  const sorted = values.filter((x) => x !== null).sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  if (!sorted.length) return null;
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}
