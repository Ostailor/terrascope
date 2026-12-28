"use client";

import { ArrowLeft, ArrowLeftRight, LocateFixed, Orbit } from "lucide-react";
import { useState } from "react";
import type { CellComparison, ProfileEntry, SimilarCell } from "@/lib/analogs";
import { coordinates, number } from "@/lib/data";
import { countryLabel } from "./SimilarityDrawer";
import "./comparison.css";

type Props = {
  comparison: CellComparison;
  sourceName?: string;
  onFly: (cell: SimilarCell) => void;
  onClose: () => void;
  onOrbit: () => void;
  onSwap: () => void;
};

const axes = [
  { label: "Tectonics", x: 170, y: 12 },
  { label: "Rock composition", x: 286, y: 65 },
  { label: "Geological age", x: 286, y: 138 },
  { label: "Topography", x: 170, y: 188 },
  { label: "Magnetics", x: 54, y: 138 },
  { label: "Gravity", x: 54, y: 65 },
];
const center = [170, 101];

function position(i: number, score: number) {
  const theta = (Math.PI * i) / 3;
  const radius = 0.69 * score;
  return [center[0] + Math.sin(theta) * radius, center[1] - Math.cos(theta) * radius];
}

function Trace({ profile, side }: { profile: ProfileEntry[]; side: "source" | "target" }) {
  // Omit unsupported axes and their edges instead of implying a measured zero.
  const points = profile.map((d, i) => (d[side] === null ? null : position(i, d[side])));
  return (
    <g className={`profile-${side}`}>
      {points.includes(null) ? (
        points.map((a, i) => {
          const b = points[(i + 1) % points.length];
          return a && b ? <line key={i} x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} /> : null;
        })
      ) : (
        <polygon points={points.join(" ")} fillOpacity={0.12} />
      )}
      {points.map((p, i) => p && <circle key={i} cx={p[0]} cy={p[1]} r={2.8} />)}
    </g>
  );
}

function Profile({ profile }: { profile: ProfileEntry[] }) {
  const [active, setActive] = useState(0);
  const current = profile[active];
  return (
    <section className="compare-profile">
      <h3>
        Geological profile <small>Global index · 0–100</small>
      </h3>
      <svg viewBox="0 0 340 210" role="group" aria-label="Six-domain geological profile">
        <g className="profile-web">
          {[25, 50, 75, 100].map((r) => (
            <polygon key={r} points={axes.map((_, i) => position(i, r)).join(" ")} />
          ))}
          {axes.map((_, i) => {
            const [x, y] = position(i, 100);
            return <line key={i} x1={center[0]} y1={center[1]} x2={x} y2={y} />;
          })}
        </g>
        <Trace side="source" profile={profile} />
        <Trace side="target" profile={profile} />
        {profile.map((row, i) => {
          const { x, y, label } = axes[i];
          return (
            <g
              key={row.domain}
              tabIndex={0}
              role="button"
              aria-pressed={active === i}
              aria-label={`${row.label}, source ${number(row.source, 1)}, target ${number(row.target, 1)}, agreement ${number(row.agreement_score, 1)}`}
              onPointerEnter={() => setActive(i)}
              onClick={() => setActive(i)}
              onFocus={() => setActive(i)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  setActive(i);
                }
              }}
              className="profile-axis"
              transform={`translate(${x} ${y})`}
            >
              <rect x={-51} y={-11} width={102} height={30} rx={5} />
              <text>{label}</text>
              <text y={13} className="numeric">
                <tspan className="profile-source">{number(row.source, 1)}</tspan>
                <tspan> / </tspan>
                <tspan className="profile-target">{number(row.target, 1)}</tspan>
              </text>
            </g>
          );
        })}
      </svg>
      <div className="compare-agreement">
        <span>{current.label} agreement</span>
        <span className="compare-agreement-track">
          {current.agreement_score !== null && <i style={{ width: current.agreement_score + "%" }} />}
        </span>
        <b>{number(current.agreement_score, 1)}</b>
      </div>
      <details>
        <summary>How to read the profile</summary>
        <p>
          Each axis averages global percentiles of mapped measurements. Tectonic distances are reversed,
          so higher means closer. Missing axes stay open. Select a domain label to see its agreement
          score, 100 minus the average percentile gap on shared measurements.
        </p>
      </details>
    </section>
  );
}

function Location({
  cell,
  role,
  sourceName,
  onFly,
}: {
  cell: SimilarCell;
  role: "source" | "target";
  sourceName?: string;
  onFly: Props["onFly"];
}) {
  const name = sourceName ?? cell.top_site_name;
  return (
    <button
      className="compare-location"
      data-side={role}
      onClick={() => onFly(cell)}
      aria-label={`Fly to ${role}`}
    >
      <span>
        <LocateFixed size={13} /> {role}
      </span>
      <strong>{name ?? countryLabel(cell.country_name ?? cell.continent)}</strong>
      {name && cell.country_name && <small>{countryLabel(cell.country_name)}</small>}
      <small className="numeric">{coordinates(cell.lat, cell.lon, 2)}</small>
      <span
        className="compare-tier"
        title={number(cell.prospectivity_percentile, 2) + " prospectivity percentile"}
      >
        {cell.prospectivity_tier} prospectivity
      </span>
      <span className="compare-risk">{cell.uncertainty_tier} uncertainty</span>
    </button>
  );
}

function signed(value: number | null, digits = 2) {
  if (value === null) return "—";
  if (value !== 0 && Math.abs(value) < 10 ** -digits)
    return value < 0 ? "−<" + 10 ** -digits : "+<" + 10 ** -digits;
  return (value > 0 ? "+" : "") + number(value, digits);
}

function Measurements({ comparison: c }: { comparison: CellComparison }) {
  return (
    <>
      <section className="compare-table">
        <h3>Physical measurements</h3>
        <table aria-label="Physical measurements">
          <thead>
            <tr>
              <th>Measurement</th>
              <th>Source</th>
              <th>Target</th>
              <th>Δ</th>
            </tr>
          </thead>
          <tbody>
            {c.metrics.map((m) => {
              const fraction = m.unit === "fraction";
              const scale = (v: number | null) => (v === null ? null : fraction ? v * 100 : v);
              return (
                <tr key={m.feature}>
                  <th scope="row">
                    {m.label} <small>{fraction ? "%" : m.unit}</small>
                  </th>
                  <td title={String(scale(m.source) ?? "Unmapped")}>{number(scale(m.source), 2)}</td>
                  <td title={String(scale(m.target) ?? "Unmapped")}>{number(scale(m.target), 2)}</td>
                  <td title={String(scale(m.delta) ?? "Unmapped")}>{signed(scale(m.delta))}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p>
          Δ is target minus source. Fraction differences are percentage points. A dash indicates a
          missing value.
        </p>
      </section>
      <section className="compare-table">
        <h3>
          TreeSHAP drivers <small>Log-odds</small>
        </h3>
        <table aria-label="TreeSHAP by domain">
          <thead>
            <tr>
              <th>Domain</th>
              <th>Source</th>
              <th>Target</th>
              <th>Δ</th>
            </tr>
          </thead>
          <tbody>
            {c.shap_comparison.map((d) => (
              <tr key={d.domain}>
                <th scope="row">{d.label}</th>
                <td title={String(d.source)}>{signed(d.source, 3)}</td>
                <td title={String(d.target)}>{signed(d.target, 3)}</td>
                <td title={String(d.target - d.source)}>{signed(d.target - d.source, 3)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p>
          These contributions explain each cell’s primary out-of-block prospectivity score. Similarity
          comes from the independent geological embedding.
        </p>
      </section>
    </>
  );
}

export default function Comparison({
  comparison: c,
  sourceName,
  onFly,
  onClose,
  onOrbit,
  onSwap,
}: Props) {
  return (
    <aside className="drawer panel comparison-drawer" aria-label="Compare regions">
      <div className="drawer-head flex items-center gap-2.5">
        <button className="icon" onClick={onClose} title="Back to results" aria-label="Back to results">
          <ArrowLeft />
        </button>
        <h2>Compare regions</h2>
        <button
          className="icon ml-auto"
          onClick={onOrbit}
          title="Show connection"
          aria-label="Show connection"
        >
          <Orbit />
        </button>
        <button
          className="icon"
          onClick={onSwap}
          title="Swap source and target"
          aria-label="Swap source and target"
        >
          <ArrowLeftRight />
        </button>
      </div>
      <div className="drawer-content" key={c.source.h3_index + c.target.h3_index}>
        <div className="compare-summary">
          <strong>
            {(c.cosine_similarity * 100).toFixed(1)}% <span>cosine similarity</span>
          </strong>
          <span>{number(c.distance_km, 0)} km apart</span>
        </div>
        <div className="compare-locations">
          <Location role="source" cell={c.source} sourceName={sourceName} onFly={onFly} />
          <Location role="target" cell={c.target} onFly={onFly} />
        </div>
        <Profile profile={c.domain_profile} />
        <Measurements comparison={c} />
      </div>
    </aside>
  );
}
