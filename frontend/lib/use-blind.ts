import { useCallback, useEffect, useRef, useState } from "react";
import { mineral, type View } from "./data";
import { primary, type Model } from "./analysis";
import type { BlindMapState, BlindRegion, BlindSummary, LandBudget, RegionId } from "./blind";

const REVEAL_DURATION = 2200;

function useSnapshot<T>(path: string | null) {
  const cache = useRef(new Map<string, T>());
  const [failed, setFailed] = useState<string>();
  const [attempt, retry] = useState(0);
  const [, refresh] = useState(0);
  useEffect(() => {
    if (!path || cache.current.has(path)) return;
    const controller = new AbortController();
    setFailed(undefined);
    async function load(url: string) {
      try {
        const response = await fetch(url, { signal: controller.signal });
        if (!response.ok) throw new Error("Blind snapshot unavailable");
        const result: T = await response.json();
        if (!controller.signal.aborted) {
          cache.current.set(url, result);
          refresh((v) => v + 1);
        }
      } catch {
        if (!controller.signal.aborted) setFailed(url);
      }
    }
    void load(path);
    return () => controller.abort();
  }, [path, attempt]);
  return {
    data: path ? cache.current.get(path) : undefined,
    failed: !!path && path === failed,
    retry: () => retry((n) => n + 1),
  };
}

export function useBlind(active: boolean, setView: (view: View) => void) {
  const [regionId, setRegionId] = useState<RegionId>("chile");
  const [model, selectModel] = useState<Model>(primary);
  const [budget, changeBudget] = useState<LandBudget>(null);
  const [showBuffer, setShowBuffer] = useState(false);
  const [depositsOnly, changeTarget] = useState(false);
  const [benchmark, setBenchmark] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [selection, setSelection] = useState<{ h3: string; site?: string }>();
  const [progress, setProgress] = useState<number | null>(null);
  const [run, setRun] = useState(0);
  const params = new URLSearchParams({ mineral: mineral.id, model });
  const overview = useSnapshot<BlindSummary>(active ? `/api/blind/summary?${params}` : null);
  const detail = useSnapshot<BlindRegion>(active ? `/api/blind/region/${regionId}?${params}` : null);
  const region = detail.data;
  const framed = useRef<RegionId | null>(null);
  const frame = useCallback(() => {
    if (!region) return;
    framed.current = region.region_id;
    setView({ target: { kind: "blind", bbox: region.bbox, ...region.centroid } });
  }, [region, setView]);
  useEffect(() => {
    if (region && framed.current !== region.region_id) frame();
  }, [region, frame]);
  useEffect(() => {
    if (!run || !active) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setProgress(1);
      return;
    }
    const start = performance.now();
    let id = 0;
    function step(now: number) {
      const v = Math.max(0, Math.min(1, (now - start) / REVEAL_DURATION));
      setProgress(v);
      if (v < 1) id = requestAnimationFrame(step);
    }
    id = requestAnimationFrame(step);
    return () => cancelAnimationFrame(id);
  }, [active, run]);
  function hide() {
    if (selection) frame();
    setRun(0);
    setProgress(null);
    setSelection(undefined);
  }
  function reveal() {
    if (selection) frame();
    if (window.innerWidth <= 980) setCollapsed(true);
    setSelection(undefined);
    setProgress(0);
    setRun((n) => n + 1);
  }
  function closeDetail() {
    setSelection(undefined);
    frame();
  }
  function choose(id: RegionId) {
    setBenchmark(false);
    setCollapsed(false);
    if (id === regionId) {
      closeDetail();
      return;
    }
    setRun(0);
    setProgress(null);
    setSelection(undefined);
    setRegionId(id);
  }
  function reset(link?: {
    region: RegionId;
    model: Model;
    budget: LandBudget;
    buffer: boolean;
    depositsOnly: boolean;
  }) {
    setRun(0);
    setProgress(null);
    setSelection(undefined);
    setRegionId(link?.region ?? "chile");
    selectModel(link?.model ?? primary);
    changeTarget(link?.depositsOnly ?? false);
    setBenchmark(false);
    setCollapsed(false);
    changeBudget(link?.budget ?? null);
    setShowBuffer(link?.buffer ?? false);
    framed.current = null;
    if (link && region?.region_id === link.region && region.model === link.model) frame();
  }
  function setModel(next: Model) {
    if (next === model) return;
    if (selection) closeDetail();
    if (progress !== null) {
      setRun(0);
      setProgress(1);
    }
    selectModel(next);
  }
  function pick(h3: string, depositId?: string) {
    const cell = region?.cells.find((c) => c.h3_index === h3);
    if (!cell) return;
    const site = progress !== null && region?.sites.find((s) => s.deposit_id === depositId);
    setSelection({ h3, site: site ? site.deposit_id : undefined });
    if (window.innerWidth <= 980) setCollapsed(true);
    setView({
      target: { kind: "point", lat: site ? site.lat : cell.lat, lon: site ? site.lon : cell.lon },
    });
  }
  function setBudget(next: LandBudget) {
    if (selection) closeDetail();
    changeBudget(next);
  }
  function setDepositsOnly(next: boolean) {
    if (selection) closeDetail();
    changeTarget(next);
  }
  const selected = region?.cells.find((c) => c.h3_index === selection?.h3);
  const selectedSite =
    progress === null ? undefined : region?.sites.find((s) => s.deposit_id === selection?.site);
  const map: BlindMapState | null = active
    ? {
        region: region ?? null,
        showBuffer,
        budget,
        depositsOnly,
        progress,
        selectedCell: selected?.h3_index ?? null,
        selectedSite: selectedSite?.deposit_id ?? null,
      }
    : null;
  return {
    map,
    region,
    summary: overview.data,
    regionId,
    model,
    setModel,
    budget,
    setBudget,
    showBuffer,
    setShowBuffer,
    progress,
    reveal,
    hide,
    benchmark,
    setBenchmark,
    collapsed,
    setCollapsed,
    depositsOnly,
    setDepositsOnly,
    selected,
    selectedSite,
    closeDetail,
    pick,
    choose,
    reset,
    failed: detail.failed || overview.failed,
    retry: () => {
      overview.retry();
      detail.retry();
    },
  };
}

export type Challenge = ReturnType<typeof useBlind>;
