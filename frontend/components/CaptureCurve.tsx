"use client";

import { memo, useId, useState, type KeyboardEvent, type PointerEvent } from "react";
import { primary, type Model } from "@/lib/analysis";
import type { BlindRegion, CurvePoint } from "@/lib/blind";
import "./curve.css";

const models: Record<Model, string> = {
  xgb_pu_bias_aware: "Bias-Aware PU",
  xgb_pu_unweighted: "Unweighted PU",
  xgb_naive: "Naive XGBoost",
  logistic_baseline: "Logistic Baseline",
};

const width = 320,
  height = 162,
  left = 39,
  right = 307,
  top = 9,
  bottom = 126;
const ticks = [0, 25, 50, 75, 100];
const guides = [1, 5, 10];
const x = (land: number) => left + ((right - left) * land) / 100;
const y = (recall: number) => bottom - (bottom - top) * recall;

type Props = { region: BlindRegion; depositsOnly: boolean };

function CaptureCurve({ region, depositsOnly }: Props) {
  const [cursor, setCursor] = useState<number | null>(null);
  const gradient = useId();
  const compare =
    region.model === primary || region.model === "logistic_baseline"
      ? "xgb_pu_unweighted"
      : "logistic_baseline";
  const recall = depositsOnly ? "deposit_recall" : "site_recall";
  const target = depositsOnly ? "deposits" : "sites";
  const line = (points: CurvePoint[]) => points.map((p) => `${x(p.area_pct)},${y(p[recall])}`).join(" ");
  const active = line(region.curve);
  const point = region.curve[cursor ?? 10];
  const budget = point.area_pct;
  const recovered = (point[recall] * 100).toFixed(1) + "%";
  const lift = budget > 0 ? ((100 * point[recall]) / budget).toFixed(2) + "×" : "—";
  const actual = point.realized_area_pct.toFixed(2) + "%";
  const subject = `${region.label} · ${models[region.model]} · withheld ${target}`;

  function inspect(event: PointerEvent<SVGSVGElement>) {
    // Respect the SVG viewBox, including any letterboxing in wide drawers.
    const projection = event.currentTarget.getScreenCTM();
    if (!projection) return;
    const px = new DOMPoint(event.clientX, event.clientY).matrixTransform(projection.inverse()).x;
    const index = Math.round(((px - left) * 100) / (right - left));
    setCursor(Math.min(100, Math.max(0, index)));
  }

  function step(event: KeyboardEvent<SVGSVGElement>) {
    const positions: Record<string, number> = {
      ArrowLeft: budget - 1,
      ArrowDown: budget - 1,
      ArrowRight: budget + 1,
      ArrowUp: budget + 1,
      PageDown: budget - 10,
      PageUp: budget + 10,
      Home: 0,
      End: 100,
    };
    if (event.key === "Escape") setCursor(null);
    if (event.key in positions) {
      event.preventDefault();
      setCursor(Math.min(100, Math.max(0, positions[event.key])));
    }
  }

  return (
    <div className="capture-curve">
      <div className="capture-heading">
        <h3>Capture efficiency</h3>
        <span>Random baseline (1×)</span>
      </div>
      <div className="capture-legend">
        <span>{models[region.model]}</span>
        <span>{models[compare]}</span>
      </div>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        role="slider"
        tabIndex={0}
        aria-label={`Capture curve · ${subject} · land budget`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={budget}
        aria-valuetext={`${budget}% budget, ${actual} land ranked, ${recovered} recovered, ${lift} lift`}
        onPointerMove={inspect}
        onPointerDown={inspect}
        onPointerLeave={(e) => {
          if (e.pointerType === "mouse") setCursor(null);
        }}
        onPointerCancel={() => setCursor(null)}
        onFocus={() => setCursor((value) => value ?? 10)}
        onBlur={() => setCursor(null)}
        onKeyDown={step}
      >
        <defs>
          <linearGradient id={gradient} x1="0" x2="0" y1="0" y2="1">
            <stop stopColor="#ff9242" stopOpacity=".2" />
            <stop offset="1" stopColor="#ff9242" stopOpacity=".01" />
          </linearGradient>
        </defs>
        <g className="capture-axis">
          {ticks.map((t) => (
            <g key={t}>
              <line x1={left} x2={right} y1={y(t / 100)} y2={y(t / 100)} />
              <line x1={x(t)} x2={x(t)} y1={top} y2={bottom} />
              <text x={left - 6} y={y(t / 100)} textAnchor="end" dy="3">
                {t}
              </text>
              <text x={x(t)} y={bottom + 14}>
                {t}
              </text>
            </g>
          ))}
          <text x={x(10)} y={bottom + 14} fill="#ffc18f">
            10
          </text>
        </g>
        <text x={x(50)} y={height - 5}>
          Regional land ranked (%)
        </text>
        <text transform={`translate(9 ${y(0.5)}) rotate(-90)`}>
          {depositsOnly ? "Deposits" : "Sites"} recovered (%)
        </text>
        {guides.map((t) => (
          <line
            key={t}
            x1={x(t)}
            x2={x(t)}
            y1={top}
            y2={bottom}
            stroke="#ffb374"
            strokeOpacity=".3"
            strokeDasharray="2 3"
          />
        ))}
        <polygon points={`${active} ${right},${bottom}`} fill={`url(#${gradient})`} />
        <line
          x1={left}
          x2={right}
          y1={bottom}
          y2={top}
          stroke="#a3afc1"
          strokeWidth="1.2"
          strokeDasharray="4 4"
        />
        <polyline
          points={line(region.model_comparison[compare].curve)}
          stroke="#6ac6b7"
          opacity=".77"
          strokeWidth="1.55"
        />
        <polyline points={active} stroke="#ffac62" strokeWidth="2.4" className="capture-line" />
        {guides.map((t) => (
          <circle
            key={t}
            cx={x(t)}
            cy={y(region.curve[t][recall])}
            r={2.6}
            fill="#ffd196"
            stroke="#492816"
          />
        ))}
        {cursor !== null && (
          <g>
            <line
              x1={x(budget)}
              x2={x(budget)}
              y1={top}
              y2={bottom}
              stroke="#ffe5c7"
              strokeOpacity=".75"
            />
            <circle
              cx={x(budget)}
              cy={y(point[recall])}
              r={4}
              fill="#ffc384"
              stroke="#271c15"
              strokeWidth={1.5}
            />
            <g
              transform={`translate(${budget < 50 ? x(budget) + 8 : x(budget) - 132} 30)`}
              className="capture-tooltip"
            >
              <rect width="124" height="67" rx="6" />
              <text x="9" y="16">
                Top {budget}% of land
              </text>
              <text x="9" y="31">
                {actual} realized
              </text>
              <text x="9" y="46">
                {recovered} recovered
              </text>
              <text x="9" y="60">
                {budget > 0 ? `${lift} random` : "Lift undefined"}
              </text>
            </g>
          </g>
        )}
      </svg>
      <div className="capture-badges">
        <span title={`ROC AUC for cells with withheld ${target}`}>
          ROC AUC{" "}
          <strong className="numeric">
            {(depositsOnly ? region.deposit_roc_auc : region.roc_auc).toFixed(3)}
          </strong>
        </span>
        <span title={`Average precision for cells with withheld ${target}`}>
          PR AUC{" "}
          <strong className="numeric">
            {(depositsOnly ? region.deposit_average_precision : region.average_precision).toFixed(3)}
          </strong>
        </span>
      </div>
    </div>
  );
}

export default memo(CaptureCurve);
