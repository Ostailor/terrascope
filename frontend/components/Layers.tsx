import {
  BrainCircuit,
  ChartSpline,
  ChevronDown,
  ChevronUp,
  Layers3,
  MousePointerClick,
  PanelRightClose,
  PanelRightOpen,
  SlidersHorizontal,
} from "lucide-react";
import { useState } from "react";
import { type Catalog, type Layer, type LegendStop } from "@/lib/analysis";
import { number } from "@/lib/data";
import { Foldout } from "./MapTools";
import "./layers.css";

const headings = {
  predictions: { icon: BrainCircuit, title: "AI Predictions", selector: "Prospectivity model" },
  uncertainty: { icon: ChartSpline, title: "Model Uncertainty", selector: "Uncertainty measure" },
  geology: { icon: Layers3, title: "Geological Layers", selector: "Surface geology" },
};

function gradient(stops: LegendStop[], log: boolean) {
  const scale = (n: number) => (log ? Math.log1p(n) : n);
  const last = scale(stops[stops.length - 1].value) || 1;
  return (
    "linear-gradient(90deg," +
    stops.map((s) => s.color + " " + (scale(s.value) * 100) / last + "%").join(",") +
    ")"
  );
}

function Legend({ layer, plates }: { layer: Layer; plates?: Layer }) {
  const [minimized, setMinimized] = useState(false);
  const stops = layer.legend_stops;
  const ai = layer.mode === "predictions";
  const lith = layer.sublayer === "lithology";
  const age = layer.sublayer === "age";
  const ticks = ai ? stops.filter((s) => isNaN(Number(s.label))) : stops;
  return (
    <section className="map-legend panel" aria-label="Map legend" data-mini={minimized}>
      <button
        aria-label="Toggle map legend"
        aria-expanded={!minimized}
        onClick={() => setMinimized(!minimized)}
      >
        {ai ? "Prospectivity percentile" : layer.title}
        {minimized ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
      </button>
      {!minimized && (
        <>
          {lith ? (
            <div className="swatches">
              {stops.map((s) => (
                <i key={s.value} style={{ backgroundColor: s.color }} />
              ))}
            </div>
          ) : (
            <>
              <div className="ramp" style={{ background: gradient(stops, age) }} />
              {ai ? (
                <div className="tier-scale">
                  {ticks.map((s) => (
                    <span key={s.value}>
                      <i style={{ backgroundColor: s.color }} />
                      {s.label} <b>{s.value}+</b>
                    </span>
                  ))}
                </div>
              ) : (
                <div className="ramp-labels numeric">
                  <span>{ticks[0].label}</span>
                  <span>
                    {ticks.at(-1)!.label}
                    {layer.sublayer === "epistemic" ? "+ σ" : ""}
                  </span>
                </div>
              )}
            </>
          )}
          <p>{ai ? "Out-of-block relative prospectivity" : layer.description}</p>
          {plates && (
            <div className="plate-key">
              {plates.legend_stops.map((s) => (
                <span key={s.label}>
                  <i style={{ background: s.color, color: s.color }} />
                  {s.label}
                </span>
              ))}
            </div>
          )}
        </>
      )}
    </section>
  );
}

function Switch({
  label,
  checked,
  change,
}: {
  label: string;
  checked: boolean;
  change: (v: boolean) => void;
}) {
  return (
    <label className="layer-toggle">
      {label}
      <input
        type="checkbox"
        role="switch"
        checked={checked}
        onChange={(e) => change(e.target.checked)}
      />
    </label>
  );
}

type Props = {
  layer: Layer;
  catalog: Catalog;
  compact: boolean;
  open: boolean;
  setOpen: (v: boolean) => void;
  onChange: (layer: Layer) => void;
  opacity: number;
  setOpacity: (v: number) => void;
  known: boolean;
  setKnown: (v: boolean) => void;
  plates: boolean;
  setPlates: (v: boolean) => void;
};

export default function Layers({
  catalog,
  layer,
  compact,
  open,
  setOpen,
  onChange,
  opacity,
  setOpacity,
  known,
  setKnown,
  plates,
  setPlates,
}: Props) {
  const alternatives = catalog.layers.filter((l) => l.mode === layer.mode && l.id !== "tectonics");
  const vector = catalog.layers.find((l) => l.id === "tectonics");
  const { icon: Icon, title, selector } = headings[layer.mode];
  const summary = catalog.model_summary;
  const stats = layer.model_key && summary.models[layer.model_key];
  const panel = (
    <>
      <div className="layer-choices">
        <h3>{selector}</h3>
        {alternatives.map((l) => (
          <button key={l.id} aria-pressed={l.id === layer.id} onClick={() => onChange(l)}>
            <span className="layer-radio" />
            {l.title}
            {l.mode !== "predictions" && (
              <i style={{ background: gradient(l.legend_stops, l.sublayer === "age") }} />
            )}
          </button>
        ))}
      </div>
      <div className="layer-adjust">
        <label>
          Overlay Opacity <span className="numeric">{Math.round(opacity * 100)}%</span>
          <input
            aria-label="Overlay Opacity"
            style={{ "--level": opacity * 100 + "%" } as React.CSSProperties}
            type="range"
            min={0}
            max={100}
            value={Math.round(opacity * 100)}
            onChange={(e) => setOpacity(Number(e.target.value) / 100)}
          />
        </label>
        <Switch label="Show Known Deposits" checked={known} change={setKnown} />
        {layer.mode === "geology" && vector && (
          <Switch label={vector.title} checked={plates} change={setPlates} />
        )}
      </div>
    </>
  );
  return (
    <>
      <Legend layer={layer} plates={plates && layer.mode === "geology" ? vector : undefined} />
      {compact ? (
        <Foldout key={layer.mode} className="compact-layer" title={layer.title}>
          <div className="panel">{panel}</div>
        </Foldout>
      ) : open ? (
        <aside className="panel drawer layer-panel" aria-label={title + " controls"}>
          <div className="drawer-head flex items-center gap-2.5">
            <Icon />
            <h2>{title}</h2>
            <button
              className="icon ml-auto"
              aria-label="Collapse layer controls"
              onClick={() => setOpen(false)}
            >
              <PanelRightClose />
            </button>
          </div>
          <div className="drawer-content">
            {panel}
            {stats ? (
              <section className="model-summary">
                <h3>{summary.folds}-fold spatial validation</h3>
                <div className="flex gap-8">
                  <div>
                    ROC AUC<strong>{stats.roc_auc.toFixed(3)}</strong>
                  </div>
                  <div>
                    Avg. precision<strong>{stats.average_precision.toFixed(3)}</strong>
                  </div>
                </div>
                <p>
                  <b>{(stats.site_recall_top_10 * 100).toFixed(1)}%</b> of sites in the top 10% of land.
                </p>
                <details>
                  <summary>How to interpret scores</summary>
                  <p>{summary.disclaimer}</p>
                </details>
              </section>
            ) : (
              <section className="model-summary">
                <h3>{layer.mode === "geology" ? "Map source" : "Primary ensemble"}</h3>
                <p>
                  {layer.mode === "geology"
                    ? "Macrostrat surface units · H3 resolution 4"
                    : "Bias-Aware PU · " + summary.bags_per_split + " bags per spatial fold"}
                </p>
                <p>
                  {layer.mode === "geology"
                    ? "Each cell summarizes the mapped surface. Unmapped areas remain transparent. Plate boundaries show present-day margins from PB2002."
                    : "Disagreement measures variation across the model fits. Coverage gaps reflect missing geology and geophysics. Neither measures discovery probability."}
                </p>
              </section>
            )}
          </div>
          <div className="layer-tip">
            <MousePointerClick size={15} />
            Click land to inspect one of {number(summary.cell_count)} cells
          </div>
        </aside>
      ) : (
        <button
          className="panel open-drawer"
          aria-label="Open layer controls"
          onClick={() => setOpen(true)}
        >
          <SlidersHorizontal size={16} />
          {title}
          <PanelRightOpen size={16} />
        </button>
      )}
    </>
  );
}
