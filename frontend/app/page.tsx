"use client";

import dynamic from "next/dynamic";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Compass, Minus, Plus, Scan } from "lucide-react";
import { useAnalogs, type Reference } from "@/lib/use-analogs";
import SimilarityView from "@/components/SimilarityView";
import BlindChallenge from "@/components/BlindChallenge";
import { useBlind } from "@/lib/use-blind";
import { encodeLink, readLink, scenarios, type Scenario } from "@/lib/links";
import type { BlindCell } from "@/lib/blind";
import Dock from "@/components/Dock";
import Drawer from "@/components/Drawer";
import Header from "@/components/Header";
import AnalysisDrawer from "@/components/AnalysisDrawer";
import Layers from "@/components/Layers";
import { SketchTools } from "@/components/MapTools";
import { useAnalysis } from "@/lib/use-analysis";
import {
  primary,
  type Layer,
  type Catalog,
  type Mode,
  type PointAnalysis,
  type Cell,
  type Coordinate,
} from "@/lib/analysis";
import { counts, readApi, type Dataset, type Region, type Site, type View } from "@/lib/data";

const Globe = dynamic(() => import("@/components/Globe"), { ssr: false });
const noLayers: Layer[] = [];
const noCells: Cell[] = [];
const noSites = new Set<string>();

function frameRegion(points: Coordinate[]): View {
  const lon = points.map((p) => p[0]),
    lat = points.map((p) => p[1]);
  const west = Math.min(...lon),
    east = Math.max(...lon),
    south = Math.min(...lat),
    north = Math.max(...lat);
  return {
    target: {
      kind: "region",
      region: {
        region: "selection",
        count: 0,
        centroid: { lat: (south + north) / 2, lon: (west + east) / 2 },
        bbox: [west, south, east, north],
      },
    },
  };
}

export default function Home() {
  const [sites, setSites] = useState<Site[]>([]);
  const [regions, setRegions] = useState<Region[]>([]);
  const [catalog, setCatalog] = useState<Catalog>();
  const [initialized, setInitialized] = useState(false);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [view, setView] = useState<View>({ target: { kind: "global" } });
  const [open, setOpen] = useState(true);
  const [labels, setLabels] = useState(true);
  const [hidden, setHidden] = useState<string[]>([]);
  const [selected, setSelected] = useState<Site>();
  const [year, setYear] = useState<number | null>(null);
  const [undated, setUndated] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [mode, setMode] = useState<Mode>("history");
  const blindMode = mode === "blind";
  const similarMode = mode === "similarity";
  const analogs = useAnalogs(similarMode, setView, setOpen);
  const challenge = useBlind(blindMode, setView);
  const previous = useRef<View>({ target: { kind: "global" } });
  const [choices, setChoices] = useState({
    predictions: "weighted_pu",
    uncertainty: "combined",
    geology: "lithology",
  });
  const [opacity, setOpacity] = useState(0.72);
  const [known, setKnown] = useState(false);
  const [plates, setPlates] = useState(false);
  const layers = catalog?.layers ?? noLayers;
  const layer =
    mode === "timeline" || mode === "history" || mode === "blind" || mode === "similarity"
      ? null
      : (layers.find((l) => l.mode === mode && l.sublayer === choices[mode]) ?? null);
  const focus = useCallback(({ lat, lon }: PointAnalysis) => {
    setView((previous) =>
      previous.target.kind === "point" && previous.target.lat === lat && previous.target.lon === lon
        ? previous
        : { target: { kind: "point", lat, lon } },
    );
  }, []);
  const fitRegion = useCallback((vertices: Coordinate[]) => setView(frameRegion(vertices)), []);
  const analysis = useAnalysis(layer?.model_key ?? primary, focus, fitRegion);
  const { report, clear, drawing, inspect } = analysis;
  const point = report && "on_land" in report ? report : null;
  const cells = report && "cells" in report ? report.cells : noCells;
  const beacons = !blindMode && !similarMode && (!layer || known);
  useEffect(() => {
    const controller = new AbortController();
    if (window.matchMedia("(max-width: 980px)").matches) setOpen(false);
    Promise.all([
      readApi<Dataset>("deposits", controller.signal),
      readApi<Region[]>("regions", controller.signal),
      readApi<Catalog>("layers/catalog", controller.signal),
    ])
      .then(([data, groups, layers]) => {
        if (controller.signal.aborted) return;
        setSites(data.deposits);
        setRegions(groups);
        setCatalog(layers);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [retry]);

  const dated = useMemo(() => sites.map((s) => s.discovery_year).filter((y) => y !== null), [sites]);
  const years = useMemo(() => [...new Set(dated)].sort((a, b) => a - b), [dated]);
  const filtered = useMemo(
    () =>
      sites.filter(
        (s) =>
          !hidden.includes(s.status ?? "unknown") &&
          (year === null || (s.discovery_year === null ? undated : s.discovery_year <= year)),
      ),
    [sites, hidden, year, undated],
  );
  const visible = useMemo(() => new Set(filtered.map((s) => s.deposit_id)), [filtered]);
  const select = useCallback(
    (site: Site) => {
      clear();
      setPlaying(false);
      setOpen(true);
      setSelected(site);
      setView({ target: { kind: "site", site } });
    },
    [clear],
  );
  const clickPoint = useCallback(
    (p: Coordinate) => {
      setSelected(undefined);
      setPlaying(false);
      inspect(p);
    },
    [inspect],
  );
  function showSite(site: Site) {
    if (!visible.has(site.deposit_id)) {
      if (mode === "timeline") changeMode("history");
      setHidden(hidden.filter((id) => id !== (site.status ?? "unknown")));
    }
    if (layer) setKnown(true);
    select(site);
  }
  function openGlobal(cell: BlindCell) {
    challenge.reset();
    setChoices((old) => ({ ...old, predictions: "weighted_pu" }));
    setMode("predictions");
    setOpen(true);
    inspect([cell.lon, cell.lat]);
  }
  function openSimilar(ref: Reference, compareTo?: string) {
    if (!blindMode && !similarMode) previous.current = { target: view.target };
    if (blindMode) challenge.reset();
    setPlaying(false);
    setYear(null);
    setSelected(undefined);
    clear();
    setMode("similarity");
    setOpen(true);
    analogs.search(ref, similarMode ? analogs.filters : undefined, compareTo);
  }
  function changeMode(next: Mode) {
    if (next === "similarity") {
      if (similarMode) {
        setOpen(true);
        analogs.showOrbit();
        return;
      }
      const source = selected ?? sites.find((s) => s.name === "Escondida") ?? sites[0];
      if (point) openSimilar({ cell: point.h3_index });
      else if (source) openSimilar({ deposit: source.deposit_id });
      return;
    }
    if (similarMode) {
      analogs.reset();
      if (next !== "blind") setView(previous.current);
    }
    if (next === "blind") {
      if (blindMode) {
        challenge.closeDetail();
        return;
      }
      if (!similarMode) previous.current = { target: view.target };
      clear();
      setSelected(undefined);
    } else if (blindMode) {
      challenge.reset();
      setView(previous.current);
    }
    setPlaying(false);
    setMode(next);
    setYear(next === "timeline" ? (year ?? years.at(-1) ?? null) : null);
    if (!selected && !report) setOpen(window.innerWidth > 980);
  }
  function jump(key: string) {
    clear();
    const region = regions.find((r) => r.region === key);
    setSelected(undefined);
    setView({ target: region ? { kind: "region", region } : { kind: "global" } });
    if (window.innerWidth <= 980) setOpen(false);
  }
  function control(action: View["action"]) {
    setView({ target: view.target, action });
  }
  const active =
    view.target.kind === "region" ? view.target.region.region : view.target.kind === "global" ? "" : "-";
  useEffect(() => {
    if (selected && !visible.has(selected.deposit_id)) setSelected(undefined);
  }, [visible, selected]);

  function closeReport() {
    clear();
    setSelected(undefined);
    if (window.innerWidth <= 980) setOpen(false);
  }
  function begin() {
    if (drawing) {
      clear();
      return;
    }
    setSelected(undefined);
    setPlaying(false);
    analysis.start();
  }
  function back() {
    if (analysis.parent) {
      analysis.goBack();
    } else if (selected) select(selected);
  }
  // User-visible links and guide presets follow the same validated restoration path.
  function restore(search: string) {
    const link = readLink(search);
    const site = sites.find((s) => s.deposit_id === link.deposit);
    const mode = link.mode;
    const key = (
      mode === "predictions"
        ? layers.find((l) => l.model_key === link.model)
        : layers.find((l) => l.mode === mode && l.sublayer === link.layer && l.id !== "tectonics")
    )?.sublayer;
    const target = regions.find((r) => r.region === link.focus);
    const base: View = target
      ? { target: { kind: "region", region: target } }
      : { target: { kind: "global" } };
    previous.current = base;
    setView(base);
    setSelected(undefined);
    clear();
    analogs.reset();
    challenge.reset(mode === "blind" ? link : undefined);
    setMode(mode);
    setPlaying(false);
    setLabels(link.labels);
    setHidden(site ? link.hidden.filter((id) => id !== (site.status ?? "unknown")) : link.hidden);
    setOpacity(link.opacity);
    setKnown(link.known);
    setPlates(link.plates);
    setChoices({
      predictions: mode === "predictions" && key ? key : "weighted_pu",
      geology: mode === "geology" && key ? key : "lithology",
      uncertainty: mode === "uncertainty" && key ? key : "combined",
    });
    const last = years.at(-1);
    const cutoff =
      last !== undefined && link.year >= years[0] && link.year <= last && Number.isInteger(link.year)
        ? link.year
        : last;
    setYear(
      mode === "timeline" && cutoff !== undefined
        ? Math.max(cutoff, site?.discovery_year ?? cutoff)
        : null,
    );
    setUndated(link.undated || site?.discovery_year === null);
    setOpen(window.innerWidth > 980 || !!site || !!link.h3);
    if (mode === "blind") return;
    if (mode === "similarity") {
      const reference = site ?? sites.find((s) => s.name === "Escondida") ?? sites[0];
      analogs.search(
        link.h3 ? { cell: link.h3 } : { deposit: reference.deposit_id },
        link.filters,
        link.compare,
      );
    } else if (link.h3) {
      analysis.inspectCell(link.h3);
    } else if (site) select(site);
  }

  useEffect(() => {
    if (initialized || !sites.length || !catalog) return;
    restore(window.location.search);
    setInitialized(true);
  }, [initialized, sites, catalog]);

  const source = analogs.comparison?.source ?? analogs.result?.query_cell;
  const link = encodeLink({
    mode,
    layer,
    labels,
    hidden,
    opacity,
    known,
    plates,
    year,
    undated,
    focus: view.target.kind === "region" && active !== "selection" ? active : undefined,
    deposit: selected?.deposit_id,
    h3: point?.h3_index ?? analysis.requestedCell,
    blind: challenge,
    similar: {
      deposit:
        source?.h3_index === analogs.result?.query_cell.h3_index
          ? analogs.result?.query_deposit?.deposit_id
          : undefined,
      h3: source?.h3_index,
      compare: analogs.comparison?.target.h3_index,
      filters: analogs.filters,
    },
  });
  const waiting = !initialized || (similarMode && !analogs.result);
  useEffect(() => {
    if (waiting || window.location.search === link) return;
    window.history.replaceState(null, "", window.location.pathname + link + window.location.hash);
  }, [waiting, link]);

  useEffect(() => {
    function keyboard(e: KeyboardEvent) {
      if (e.defaultPrevented || document.querySelector("dialog[open]")) return;
      if (
        e.key === "/" &&
        blindMode &&
        !e.metaKey &&
        !e.altKey &&
        !e.ctrlKey &&
        challenge.progress === 1 &&
        !(e.target instanceof HTMLInputElement)
      ) {
        e.preventDefault();
        challenge.setCollapsed(false);
        requestAnimationFrame(() =>
          document.querySelector<HTMLInputElement>(".discovery-search input")?.focus(),
        );
        return;
      }
      if (e.key !== "Escape" || drawing) return;
      if (blindMode) {
        if (challenge.selected) challenge.closeDetail();
        else challenge.setCollapsed(true);
      } else if (similarMode && analogs.comparison) analogs.back();
      else {
        closeReport();
        setOpen(false);
      }
    }
    window.addEventListener("keydown", keyboard);
    return () => window.removeEventListener("keydown", keyboard);
  });
  const share = {
    onScenario: (id: Scenario) => {
      if (initialized) restore(scenarios[id].search);
    },
    disabled: waiting || analysis.busy || analogs.busy,
  };
  const expanded = blindMode ? !challenge.collapsed : open || !!report || !!selected;
  return (
    <main
      className={`${blindMode ? "blind-mode" : similarMode ? "similarity-mode" : ""} h-screen w-screen overflow-hidden bg-[#05080F] relative ${expanded ? "expanded" : ""} ${drawing ? "drawing" : ""} ${report ? "inspecting" : ""}`}
    >
      <div className="sky absolute inset-0" />
      {initialized && (
        <Globe
          similarity={analogs.map}
          onAnalog={analogs.onAnalog}
          blind={challenge.map}
          onBlindPick={challenge.pick}
          sites={sites}
          visible={beacons ? visible : noSites}
          view={view}
          labels={labels}
          onSelect={select}
          selected={selected?.deposit_id ?? ""}
          layers={layers}
          layer={layer}
          opacity={opacity}
          tectonics={mode === "geology" && plates}
          drawing={drawing}
          vertices={analysis.vertices}
          highlight={point}
          cells={cells}
          onPoint={similarMode ? (p) => openSimilar({ point: p }) : clickPoint}
          onVertex={analysis.onVertex}
          onFinish={analysis.finish}
        />
      )}
      {blindMode ? (
        <BlindChallenge share={share} challenge={challenge} onGlobal={openGlobal} />
      ) : (
        <Header
          share={share}
          sites={sites}
          visible={filtered.length}
          landCells={!beacons ? catalog?.model_summary.cell_count : undefined}
          countries={counts(filtered, "country").size}
          onJump={jump}
          active={active}
          labels={labels}
          setLabels={setLabels}
          drawing={drawing}
          onDraw={begin}
          hidden={hidden}
          toggle={(id) =>
            setHidden(hidden.includes(id) ? hidden.filter((c) => c !== id) : [...hidden, id])
          }
          orbit={similarMode ? analogs.showOrbit : undefined}
          landmark={analogs.result?.query_deposit?.deposit_id}
          onSelect={similarMode ? (s) => openSimilar({ deposit: s.deposit_id }) : showSite}
        />
      )}
      <div className="controls flex flex-col">
        <button
          title="Reset north"
          aria-label="Reset north"
          className="compass panel"
          onClick={() => control("north")}
        >
          <Compass />
        </button>
        <div className="panel">
          <button title="Zoom in" aria-label="Zoom in" onClick={() => control("in")}>
            <Plus />
          </button>
          <button title="Zoom out" aria-label="Zoom out" onClick={() => control("out")}>
            <Minus />
          </button>
        </div>
        <button
          title="Reset view"
          aria-label="Reset view"
          className="panel"
          onClick={() =>
            blindMode ? challenge.closeDetail() : similarMode ? analogs.showOrbit() : jump("")
          }
        >
          <Scan />
        </button>
      </div>
      {failed ? (
        <div className="notice panel" role="alert">
          Cannot reach the TerraScope API.
          <button
            onClick={() => {
              setFailed(false);
              setRetry(retry + 1);
            }}
          >
            Retry
          </button>
        </div>
      ) : !sites.length ? (
        <div className="notice panel">Loading USGS sites…</div>
      ) : blindMode ? null : similarMode ? (
        <SimilarityView orbit={analogs} open={open} setOpen={setOpen} />
      ) : report ? (
        <AnalysisDrawer
          analysis={report}
          onSimilar={(target) => {
            if (point) openSimilar({ cell: point.h3_index }, target);
          }}
          onClear={closeReport}
          onBack={point && (selected || analysis.parent) ? back : undefined}
          onSite={(id) => {
            const site = sites.find((s) => s.deposit_id === id);
            if (site) showSite(site);
          }}
          onExplore={() => {
            changeMode("geology");
            setPlates(true);
          }}
          onTarget={(cell) => inspect([cell.lon, cell.lat], true)}
        />
      ) : (
        (!layer || selected) &&
        !drawing && (
          <Drawer
            sites={filtered}
            open={open}
            setOpen={setOpen}
            selected={selected}
            similar={() => {
              if (selected) openSimilar({ deposit: selected.deposit_id });
            }}
            inspect={() => {
              if (selected) inspect([selected.lon, selected.lat]);
            }}
            jump={jump}
            clear={closeReport}
          />
        )
      )}
      {layer && catalog && !drawing && (
        <Layers
          layer={layer}
          catalog={catalog}
          compact={!!report || !!selected}
          open={open}
          setOpen={setOpen}
          onChange={(l) => setChoices((c) => ({ ...c, [l.mode]: l.sublayer }))}
          opacity={opacity}
          setOpacity={setOpacity}
          known={known}
          setKnown={setKnown}
          plates={plates}
          setPlates={setPlates}
        />
      )}
      <SketchTools analysis={analysis} />
      <Dock
        mode={mode}
        changeMode={changeMode}
        years={years}
        year={year}
        setYear={setYear}
        undated={undated}
        setUndated={setUndated}
        datedCount={dated.length}
        playing={playing}
        setPlaying={setPlaying}
      />
    </main>
  );
}
