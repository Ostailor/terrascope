import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { mineral, type View } from "./data";
import type { Coordinate } from "./analysis";
import type {
  CellComparison,
  SimilarCell,
  SimilarityFilters,
  SimilarityMapState,
  SimilaritySearchResult,
} from "./analogs";

export type Reference = { deposit: string } | { cell: string } | { point: Coordinate };
const defaults: SimilarityFilters = {
  k: 12,
  min_distance_km: 500,
  exclude_same_country: false,
  only_known_sites: false,
  only_unexplored: false,
};

async function get<T>(
  path: string,
  signal: AbortSignal,
  query: Record<string, number | string | boolean>,
): Promise<T> {
  const params = new URLSearchParams({ mineral: mineral.id });
  for (const [k, value] of Object.entries(query)) params.set(k, String(value));
  const response = await fetch(`/api/${path}?${params}`, { signal });
  if (!response.ok) throw new Error("Similarity data unavailable. Select another reference or retry.");
  return response.json();
}

export function useAnalogs(
  active: boolean,
  setView: (view: View) => void,
  setOpen: (value: boolean) => void,
) {
  const [result, setResult] = useState<SimilaritySearchResult | null>(null);
  const [comparison, setComparison] = useState<CellComparison | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [hovered, setHovered] = useState<string | null>(null);
  const [requested, setRequested] = useState<SimilarityFilters>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<AbortController | null>(null);

  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => {
    if (!error) return;
    const id = setTimeout(() => setError(""), 4500);
    return () => clearTimeout(id);
  }, [error]);

  const orbit = useCallback(
    (search: SimilaritySearchResult, pair: CellComparison | null = null) => {
      const { lat, lon } = pair?.source ?? search.query_cell;
      const ends = pair ? [pair.target] : search.analogs;
      setSelected(pair?.target.h3_index ?? null);
      setHovered(null);
      setView({ target: { kind: "orbit", lat, lon, destinations: ends.map((c) => [c.lon, c.lat]) } });
    },
    [setView],
  );

  function reset() {
    pending.current?.abort();
    setResult(null);
    setComparison(null);
    setHovered(null);
    setSelected(null);
    setBusy(false);
    setError("");
  }

  async function execute(task: (signal: AbortSignal) => Promise<void>) {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setError("");
    try {
      await task(controller.signal);
    } catch (e) {
      if (!controller.signal.aborted)
        setError(e instanceof Error ? e.message : "Search unavailable. Try again.");
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  async function loadPair(
    search: SimilaritySearchResult,
    source: string,
    target: string,
    signal: AbortSignal,
  ) {
    const pair = await get<CellComparison>("similarity/compare", signal, {
      source_h3: source,
      target_h3: target,
    });
    if (signal.aborted) return;
    setComparison(pair);
    orbit(search, pair);
    setOpen(true);
  }

  function search(reference: Reference, filters: SimilarityFilters = defaults, compareTo?: string) {
    // Reflect rapid consecutive filter changes synchronously while the new rows load.
    setRequested(filters);
    void execute(async (signal) => {
      let ref = reference;
      if ("point" in ref) {
        const [lon, lat] = ref.point;
        const data = await get<{ on_land: boolean; h3_index: string }>("analyze/point", signal, {
          lon,
          lat,
        });
        if (!data.on_land) throw new Error("Outside the land grid. Choose another reference point.");
        ref = { cell: data.h3_index };
      }
      const path =
        "deposit" in ref
          ? "deposit/" + encodeURIComponent(ref.deposit)
          : "cell/" + encodeURIComponent(ref.cell);
      const next = await get<SimilaritySearchResult>("similarity/" + path, signal, filters);
      if (signal.aborted) return;
      setResult(next);
      setComparison(null);
      setOpen(true);
      if (compareTo) await loadPair(next, next.query_cell.h3_index, compareTo, signal);
      else orbit(next);
    });
  }

  function compare(h3: string) {
    if (result) void execute((signal) => loadPair(result, result.query_cell.h3_index, h3, signal));
  }
  function swap() {
    if (result && comparison)
      void execute((signal) =>
        loadPair(result, comparison.target.h3_index, comparison.source.h3_index, signal),
      );
  }
  function changeFilters(filters: SimilarityFilters) {
    if (result)
      search(
        result.query_deposit
          ? { deposit: result.query_deposit.deposit_id }
          : { cell: result.query_cell.h3_index },
        filters,
      );
  }
  function fly(cell: SimilarCell) {
    setSelected(cell.h3_index);
    setHovered(null);
    setView({ target: { kind: "point", lon: cell.lon, lat: cell.lat } });
    if (window.innerWidth <= 980) setOpen(false);
  }
  function onAnalog(h3: string) {
    const target = comparison?.target ?? result?.analogs.find((a) => a.h3_index === h3);
    if (target) fly(target);
  }
  function showOrbit() {
    if (result) orbit(result, comparison);
  }
  function back() {
    pending.current?.abort();
    setBusy(false);
    setComparison(null);
    if (result) orbit(result);
  }

  const mapResult = useMemo<SimilaritySearchResult | null>(() => {
    if (!comparison || !result) return result;
    const { source, target, cosine_similarity, similarity_percentile, distance_km } = comparison;
    const direct = source.h3_index === result.query_cell.h3_index;
    const original = direct ? result.analogs.find((a) => a.h3_index === target.h3_index) : undefined;
    // A reversed comparison need not be a reciprocal top-k match. Never invent its rank.
    return {
      ...result,
      query_cell: source,
      query_deposit: direct ? result.query_deposit : null,
      analogs: [
        original ?? {
          ...target,
          rank: null,
          cosine_similarity,
          similarity_percentile,
          distance_km,
          matching_traits: [],
        },
      ],
    };
  }, [result, comparison]);
  const map: SimilarityMapState | null = active ? { result: mapResult, selected, hovered } : null;
  return {
    map,
    filters: (busy && requested) || result?.filters || defaults,
    result,
    comparison,
    selected,
    setHovered,
    search,
    compare,
    swap,
    changeFilters,
    fly,
    onAnalog,
    showOrbit,
    back,
    reset,
    busy,
    error,
  };
}
