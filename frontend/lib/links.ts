import { modelLabels, primary, type Layer, type Mode, type Model } from "./analysis";
import { budgets, regionOrder, type LandBudget, type RegionId } from "./blind";
import type { SimilarityFilters } from "./analogs";
import { categories } from "./data";

const modes = {
  history: "discoveries",
  timeline: "timeline",
  predictions: "ai",
  geology: "geology",
  uncertainty: "uncertainty",
  blind: "blind",
  similarity: "similar",
} satisfies Record<Mode, string>;

export const scenarios = {
  tethyan: {
    label: "Blind Discovery: Tethyan Belt",
    search: "mode=blind&region=tethyan_belt&model=xgb_pu_unweighted",
  },
  andes: {
    label: "Predict Anywhere: High-Potential Andes",
    search: "mode=ai&h3=84b22e5ffffffff",
  },
  escondida: {
    label: "Geology Search: Unexplored Twins of Escondida",
    search:
      "mode=similar&deposit=usgs-copper-6fe57a263c576b3f&min_distance_km=1500&only_unexplored=true",
  },
};
export type Scenario = keyof typeof scenarios;

function cell(value: string | null) {
  return value && /^84[0-9a-f]{13}$/i.test(value) ? value.toLowerCase() : undefined;
}

export function readLink(search: string) {
  const q = new URLSearchParams(search);
  const flag = (name: string) => q.get(name) === "true";
  const mode = (Object.keys(modes) as Mode[]).find((key) => modes[key] === q.get("mode")) ?? "history";
  const region = regionOrder.find((id) => id === q.get("region")) ?? "chile";
  const model = (Object.keys(modelLabels) as Model[]).find((key) => key === q.get("model")) ?? primary;
  const budget = budgets.find((b) => String(b) === q.get("budget")) ?? null;
  const opacity = Number(q.get("opacity") ?? 72);
  const distance = Number(q.get("min_distance_km") ?? 500);
  const filters: SimilarityFilters = {
    k: 12,
    min_distance_km: [0, 500, 1500].includes(distance) ? distance : 500,
    exclude_same_country: flag("exclude_same_country"),
    only_unexplored: flag("only_unexplored"),
    only_known_sites: !flag("only_unexplored") && flag("only_known_sites"),
  };
  const hidden = new Set(q.get("hidden")?.split(","));
  return {
    mode,
    region,
    model,
    budget,
    filters,
    buffer: flag("buffer"),
    depositsOnly: flag("deposits_only"),
    deposit: q.get("deposit"),
    h3: cell(q.get("h3")),
    compare: cell(q.get("compare")),
    year: Number(q.get("year")),
    undated: flag("undated"),
    layer: q.get("layer"),
    plates: flag("plates"),
    known: flag("known"),
    opacity: Number.isInteger(opacity) && opacity >= 0 && opacity <= 100 ? opacity / 100 : 0.72,
    labels: q.get("labels") !== "false",
    hidden: categories.map((c) => c.id).filter((id) => hidden.has(id)),
    focus: q.get("focus"),
  };
}

type LinkState = {
  mode: Mode;
  layer: Layer | null;
  labels: boolean;
  hidden: string[];
  opacity: number;
  known: boolean;
  plates: boolean;
  year: number | null;
  undated: boolean;
  focus?: string;
  deposit?: string;
  h3?: string;
  blind: {
    regionId: RegionId;
    model: Model;
    budget: LandBudget;
    showBuffer: boolean;
    depositsOnly: boolean;
  };
  similar: { deposit?: string; h3?: string; compare?: string; filters: SimilarityFilters };
};

export function encodeLink(state: LinkState) {
  const { mode, layer, blind, similar } = state;
  const q = new URLSearchParams({ mode: modes[mode] });
  if (mode === "blind") {
    q.set("region", blind.regionId);
    q.set("model", blind.model);
    if (blind.budget) q.set("budget", String(blind.budget));
    if (blind.showBuffer) q.set("buffer", "true");
    if (blind.depositsOnly) q.set("deposits_only", "true");
    // The shared challenge always starts with discoveries hidden.
  } else if (mode === "similarity") {
    if (similar.deposit) q.set("deposit", similar.deposit);
    else if (similar.h3) q.set("h3", similar.h3);
    if (similar.compare) q.set("compare", similar.compare);
    const f = similar.filters;
    if (f.min_distance_km !== 500) q.set("min_distance_km", String(f.min_distance_km));
    for (const key of ["only_unexplored", "only_known_sites", "exclude_same_country"] as const)
      if (f[key]) q.set(key, "true");
  } else {
    if (state.h3) q.set("h3", state.h3);
    else if (state.deposit) q.set("deposit", state.deposit);
    else if (state.focus) q.set("focus", state.focus);
    if (layer?.model_key && layer.model_key !== primary) q.set("model", layer.model_key);
    if (layer && mode !== "predictions") q.set("layer", layer.sublayer);
    if (layer && state.opacity !== 0.72) q.set("opacity", String(Math.round(state.opacity * 100)));
    if (layer && state.known) q.set("known", "true");
    if (mode === "geology" && state.plates) q.set("plates", "true");
    if (mode === "timeline" && state.year !== null) {
      q.set("year", String(state.year));
      if (state.undated) q.set("undated", "true");
    }
    if (state.hidden.length) q.set("hidden", state.hidden.join(","));
  }
  if (!state.labels) q.set("labels", "false");
  return "?" + q.toString();
}
