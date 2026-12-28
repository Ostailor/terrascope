import {
  ArrowLeft,
  ChevronDown,
  ChevronRight,
  Hexagon,
  Layers3,
  Fingerprint,
  ScanSearch,
  Trash2,
  X,
} from "lucide-react";
import { coordinates, number } from "@/lib/data";
import {
  modelLabels,
  primary,
  type Driver,
  type PointAnalysis,
  type PolygonAnalysis,
  type TargetCell,
  type Tier,
  type TierStats,
} from "@/lib/analysis";
import { countryLabel } from "./SimilarityDrawer";
import "./analysis.css";

type Report = PointAnalysis | PolygonAnalysis;
type Props = {
  analysis: Report;
  onClear: () => void;
  onExplore: () => void;
  onSite: (id: string) => void;
  onTarget: (target: TargetCell) => void;
  onBack?: () => void;
  onSimilar: (target?: string) => void;
};

const domainNames: Record<string, string> = {
  tectonics: "Tectonics",
  geology: "Rock composition",
  age: "Geological age",
  topography: "Topography",
  magnetics: "Magnetics",
  gravity: "Gravity",
};
const tiers: Tier[] = ["Very High", "High", "Moderate", "Low"];
const tierColor = { "Very High": "#ffe3a1", High: "#ffa15b", Moderate: "#ff8774", Low: "#9ba8bd" };
const uncertaintyColor = { High: "#f49db3", Moderate: "#c0a6ff", Low: "#75d6c1" };

function pretty(value: string | null) {
  if (!value) return "—";
  const words = value.replaceAll("_", " ").replace("felsic int", "felsic–intermediate");
  return words[0].toUpperCase() + words.slice(1);
}

function measured(value: number | null, unit: string, digits = 1) {
  if (value === null) return "—";
  if (unit === "km²" && value > 0 && value < 0.01) return "<0.01 km²";
  if (unit === "fraction") return number(value * 100, digits) + "%";
  if (unit === "degrees") return number(value, digits) + "°";
  return number(value, digits) + (unit ? " " + unit : "");
}

function featureValue({ value, unit }: Driver, regional: boolean) {
  if (value === null) return "No measurement";
  if (typeof value === "string") return pretty(value);
  if (unit === "binary") return regional ? measured(value, "fraction") : value ? "Yes" : "No";
  return measured(value, unit, 2);
}

function ordinal(value: number) {
  const k = Math.floor(value);
  if (k === 0) return "<1st";
  const suffix = k % 100 >= 11 && k % 100 <= 13 ? "th" : (["th", "st", "nd", "rd"][k % 10] ?? "th");
  return k + suffix;
}

function delta(value: number) {
  const abs = Math.abs(value);
  if (abs > 0 && abs < 0.0005) return "≈0";
  return (value > 0 ? "+" : value < 0 ? "−" : "") + abs.toFixed(abs > 0 && abs < 0.005 ? 3 : 2);
}

function Coverage({ values }: { values: [string, number][] }) {
  return (
    <section>
      <h3>Data coverage</h3>
      {values.map(([key, coverage]) => (
        <div className="coverage-line" key={key}>
          <span>{key}</span>
          <span className="report-bar">
            <i style={{ width: coverage * 100 + "%" }} />
          </span>
          <span className="numeric">{measured(coverage, "fraction")}</span>
        </div>
      ))}
    </section>
  );
}

function Drivers({ report }: { report: Report }) {
  const region = !("on_land" in report);
  const max = Math.max(...report.domain_shap.map((d) => Math.abs(d.shap_value)), 1e-12);
  return (
    <>
      <section>
        <h3>Most influential features</h3>
        <p className="report-note">
          Exact TreeSHAP ·{" "}
          {report.shap_model === primary ? "Bias-Aware PU" : modelLabels[report.shap_model]}
        </p>
        <div
          className="effect-chart"
          role="group"
          aria-label="Geological domain contributions in log-odds"
        >
          {report.domain_shap.map(({ domain, label, shap_value: v }) => {
            const width = (Math.abs(v) * 50) / max;
            return (
              <div className="effect-row" key={domain} data-sign={Math.sign(v)} title={label}>
                <span>{domainNames[domain] ?? label}</span>
                <span className="effect-track">
                  <i style={{ width: width + "%", left: v < 0 ? 50 - width + "%" : "50%" }} />
                </span>
                <span className="numeric">{delta(v)}</span>
              </div>
            );
          })}
        </div>
        <p className="report-note">
          {region ? "Land-weighted mean change" : "Change"} in log-odds.{" "}
          <span data-sign="1">Amber increases</span> and <span data-sign="-1">blue decreases</span> the
          model score.
        </p>
        {!region && (
          <div className="report-inline report-note">
            <span>Base {number(report.shap_base_value, 2)}</span>
            <span>Mean margin {number(report.mean_oob_margin, 2)}</span>
          </div>
        )}
      </section>
      <section>
        <h3>{region ? "Top regional drivers" : "Top drivers"}</h3>
        {report.top_features.map((f) => (
          <div key={f.feature} className="report-driver">
            <div>
              {f.label}
              <span className="report-note">{featureValue(f, region)}</span>
            </div>
            <span className="numeric" data-sign={Math.sign(f.shap_value)}>
              {delta(f.shap_value)}
            </span>
          </div>
        ))}
      </section>
    </>
  );
}

function PointReport({
  point: p,
  onSite,
  onSimilar,
}: {
  point: PointAnalysis;
  onSite: Props["onSite"];
  onSimilar: Props["onSimilar"];
}) {
  const title = p.country_name || p.continent || "Land cell";
  const region =
    p.holdout_region === "sw_usa"
      ? "SW USA"
      : p.holdout_region === "indonesia_sw_pacific"
        ? "Indonesia / SW Pacific"
        : pretty(p.holdout_region);
  const secondary = p.holdout_region && region !== title ? region : p.continent;
  const uncertainty = uncertaintyColor[p.uncertainty_tier];
  const stats = [
    ["Lithology", pretty(p.geo_dominant_lith)],
    ["Rock class", pretty(p.geo_dominant_rock_class)],
    ["Mean rock age", measured(p.geo_age_mid_ma, "Ma", 2)],
    ["Igneous fraction", measured(p.geo_frac_igneous, "fraction")],
    [
      "Plutonic / volcanic",
      measured(p.geo_frac_plutonic, "fraction") + " / " + measured(p.geo_frac_volcanic, "fraction"),
    ],
    ["Elevation", measured(p.topo_elev_mean_m, "m", 0)],
    ["Relief", measured(p.topo_relief_m, "m", 0)],
    ["Convergent margin", measured(p.tect_dist_convergent_km, "km")],
    ["Orogenic belt", p.tect_in_orogen ? "Inside" : measured(p.tect_dist_orogen_km, "km") + " away"],
    ["Plate code", p.tect_plate_code ?? "—"],
    ["Magnetic SD", measured(p.geophys_mag_std_nt, "nT")],
    ["Bouguer gravity", measured(p.geophys_grav_bouguer_mean_mgal, "mGal")],
  ];
  return (
    <>
      <div className="cell-location">
        <div className="report-inline">
          <strong>
            {title}
            {secondary && secondary !== title && <small> · {secondary}</small>}
          </strong>
          <span className="h3-chip numeric flex items-center gap-1">
            <Hexagon size={12} /> H3-R4
          </span>
        </div>
        <div className="numeric" title="H3 cell center">
          {coordinates(p.lat, p.lon)}
        </div>
        <p className="report-note">
          {p.site_count ? (
            <b>
              {p.site_count} known USGS {p.site_count === 1 ? "site" : "sites"}
            </b>
          ) : (
            <>
              <b>Unexplored Ground</b> · No USGS sites in this cell
            </>
          )}{" "}
          · {p.neighboring_site_count} in adjacent cells
        </p>
      </div>

      <div className="report-score">
        <div className="report-inline">
          <span className="report-note">{modelLabels[p.model]}</span>
          <span className="report-badge" style={{ color: tierColor[p.prospectivity_tier] }}>
            {p.prospectivity_tier}
          </span>
        </div>
        <div className="rank" title={number(p.prospectivity_percentile, 3) + " percentile"}>
          <strong>{ordinal(p.prospectivity_percentile)}</strong> percentile
        </div>
        <div className="percentile-scale">
          <i style={{ left: p.prospectivity_percentile + "%" }} />
        </div>
        <div className="report-inline">
          <span>Prospectivity score</span>
          <span className="numeric">{p.prospectivity_score.toFixed(3)}</span>
        </div>
      </div>

      <div className="diagnostic">
        <div className="report-inline">
          <span>Model uncertainty{p.model !== primary ? " · Primary" : ""}</span>
          <span className="report-badge" style={{ color: uncertainty }}>
            {p.uncertainty_tier} · {p.uncertainty_score.toFixed(2)}
          </span>
        </div>
        <div className="report-bar" title="Weighted disagreement and coverage gap on a 0–1 scale">
          <i style={{ width: 60 * Math.min(p.uncertainty_ensemble_std / 0.1, 1) + "%" }} />
          <i style={{ width: 40 * p.uncertainty_data_gap + "%" }} />
        </div>
        <div className="report-inline report-note">
          <span>Disagreement {p.uncertainty_ensemble_std.toFixed(3)}</span>
          <span>Data gap {measured(p.uncertainty_data_gap, "fraction")}</span>
        </div>
        <details className="sensitivity">
          <summary>
            <span>Model sensitivity</span>
            <ChevronDown size={13} />
            <span className="report-inline report-note">
              <span>Primary {ordinal(p.model_percentiles[primary])}</span>
              <span>Unweighted PU {ordinal(p.model_percentiles.xgb_pu_unweighted)}</span>
            </span>
          </summary>
          <dl>
            {Object.entries(modelLabels).map(([model, label]) => {
              const key = model as keyof typeof modelLabels;
              return (
                <div key={model}>
                  <dt>{label}</dt>
                  <dd className="numeric">
                    {p.model_scores[key].toFixed(3)} · {ordinal(p.model_percentiles[key])}
                  </dd>
                </div>
              );
            })}
            <div>
              <dt>Observation propensity</dt>
              <dd>{measured(p.exploration_propensity, "fraction", 2)}</dd>
            </div>
          </dl>
          <p className="report-note">
            Scores and land percentiles rank relative prospectivity. Only the primary model supplies
            uncertainty and TreeSHAP.
          </p>
        </details>
      </div>
      {p.similar_environments && (
        <section className="local-analogs">
          <h3>Similar Geological Environments</h3>
          <p>
            {p.similar_environments.top_countries
              .slice(0, 4)
              .map((c) => countryLabel(c.country_name))
              .join(" · ")}
          </p>
          {p.similar_environments.top_analogs.map((a) => (
            <div key={a.h3_index}>
              <span>
                {a.top_site_name ?? countryLabel(a.country_name)}
                <small>{number(a.distance_km, 0)} km away</small>
              </span>
              <b>{(a.cosine_similarity * 100).toFixed(1)}%</b>
              <button onClick={() => onSimilar(a.h3_index)}>Compare</button>
            </div>
          ))}
          <button className="find-similar" onClick={() => onSimilar()}>
            <Fingerprint size={16} /> Explore All Analogs
          </button>
        </section>
      )}
      <Drivers report={p} />
      <section>
        <h3>Geology &amp; geophysics</h3>
        <dl>
          {stats.map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      </section>
      <Coverage
        values={[
          ["Bedrock", p.cov_geology],
          ["Lithology", p.cov_lithology],
          ["Rock age", p.cov_geologic_age],
          ["Magnetics", p.cov_magnetic],
          ["Gravity", p.cov_gravity],
        ]}
      />
      <section>
        <h3>Cell record</h3>
        <dl>
          <div>
            <dt>H3 index</dt>
            <dd className="numeric">{p.h3_index}</dd>
          </div>
          <div>
            <dt>Land area</dt>
            <dd>{measured(p.land_area_km2, "km²", 2)}</dd>
          </div>
        </dl>
        {p.known_sites.map((site) => (
          <button className="report-link" key={site.deposit_id} onClick={() => onSite(site.deposit_id)}>
            {site.name}
            <ChevronRight size={14} />
          </button>
        ))}
      </section>
    </>
  );
}

function Distribution({ parts }: { parts: { tier: string; color: string; stats: TierStats }[] }) {
  return (
    <>
      <div className="report-bar distribution">
        {parts.map(({ tier, color, stats }) => (
          <i key={tier} style={{ width: stats.area_pct + "%", background: color }} />
        ))}
      </div>
      <div className="distribution-key">
        {parts.map(({ tier, color, stats }) => (
          <div key={tier} title={number(stats.cell_count) + " cells"}>
            <span style={{ color }}>{tier}</span>
            <span className="numeric">{number(stats.area_pct, 1)}%</span>
          </div>
        ))}
      </div>
    </>
  );
}

function RegionReport({
  region: r,
  onTarget,
}: {
  region: PolygonAnalysis;
  onTarget: Props["onTarget"];
}) {
  return (
    <>
      <div className="summary">
        <div>
          <span className="big">
            {r.total_land_area_km2 < 1 ? "<1" : number(r.total_land_area_km2, 0)}
          </span>
          <span>Land area · km²</span>
        </div>
        <div>
          <span className="big">{number(r.cell_count)}</span>
          <span>H3-R4 cells</span>
        </div>
      </div>
      <div className="country-list">
        {r.countries.map((c) => (
          <span key={c.country_name}>
            {c.country_name}{" "}
            <small>
              {number(c.cell_count)} {c.cell_count === 1 ? "cell" : "cells"}
            </small>
          </span>
        ))}
      </div>
      {r.cells_truncated && (
        <p className="report-note">
          The map shows the top {number(r.cells.length)} of {number(r.cell_count)} analyzed cells.
        </p>
      )}
      <section>
        <h3>Prospectivity by land area</h3>
        <p className="report-note">{modelLabels[r.model]}</p>
        <Distribution
          parts={tiers.map((tier) => ({ tier, color: tierColor[tier], stats: r.tier_breakdown[tier] }))}
        />
        <div className="report-inline report-note">
          <span>
            Mean percentile <b>{number(r.area_weighted_percentile, 1)}</b>
          </span>
          <span>
            P90 <b>{number(r.p90_percentile, 1)}</b>
          </span>
        </div>
      </section>
      <div className="report-opportunity">
        <div className="report-inline">
          <span>Known USGS sites</span>
          <b>{number(r.known_site_count)}</b>
        </div>
        <div className="report-inline">
          <span>High and very high potential cells with no USGS site</span>
          <strong>{number(r.unexplored_high_potential_cells)}</strong>
        </div>
      </div>
      <section className="report-targets">
        <h3>
          Top target cells <small>Percentile</small>
        </h3>
        {r.top_target_cells.map((cell, i) => (
          <button
            className="report-link"
            key={cell.h3_index}
            title={cell.h3_index}
            onClick={() => onTarget(cell)}
          >
            <span className="numeric">{i + 1}</span>
            <span>
              {coordinates(cell.lat, cell.lon, 2)}
              <span className="report-note">
                {cell.site_count
                  ? cell.site_count + " USGS " + (cell.site_count === 1 ? "site" : "sites")
                  : "No USGS sites"}
              </span>
            </span>
            <b className="numeric" style={{ color: tierColor[cell.prospectivity_tier] }}>
              {cell.prospectivity_percentile > 99.99
                ? ">99.99"
                : number(cell.prospectivity_percentile, 2)}
            </b>
            <ChevronRight size={14} />
          </button>
        ))}
      </section>
      <Drivers report={r} />
      <section>
        <h3>Primary model uncertainty</h3>
        <p className="report-note">Mean score {r.mean_uncertainty_score.toFixed(2)} · Share of land</p>
        <Distribution
          parts={(["High", "Moderate", "Low"] as const).map((tier) => ({
            tier,
            color: uncertaintyColor[tier],
            stats: r.uncertainty_tier_breakdown[tier],
          }))}
        />
      </section>
      <Coverage
        values={[
          ["Bedrock", r.mean_coverage.geology],
          ["Magnetics", r.mean_coverage.magnetic],
          ["Gravity", r.mean_coverage.gravity],
        ]}
      />
      <section>
        <h3>Regional summary</h3>
        <dl>
          <div>
            <dt>Mean score</dt>
            <dd>{r.mean_prospectivity_score.toFixed(3)}</dd>
          </div>
          <div>
            <dt>Maximum score</dt>
            <dd>{r.max_prospectivity_score.toFixed(3)}</dd>
          </div>
          <div>
            <dt>USGS deposits</dt>
            <dd>{number(r.known_deposit_count)}</dd>
          </div>
        </dl>
        <p className="report-note">
          Totals use the land in all intersecting H3 cells. USGS coverage varies by region.
        </p>
      </section>
    </>
  );
}

export default function AnalysisDrawer({
  analysis,
  onClear,
  onExplore,
  onSite,
  onTarget,
  onBack,
  onSimilar,
}: Props) {
  const point = "on_land" in analysis;
  const heading = point ? "AI Geological Analysis" : "AI Regional Analysis";
  return (
    <aside className="drawer panel analysis-report" aria-label={heading}>
      <div className="drawer-head flex items-center gap-2">
        {point && onBack ? (
          <button
            className="icon"
            title="Back to previous report"
            aria-label="Back to previous report"
            onClick={onBack}
          >
            <ArrowLeft />
          </button>
        ) : (
          <ScanSearch />
        )}
        <h2>{heading}</h2>
        <button className="icon ml-auto" aria-label="Close analysis" onClick={onClear}>
          <X />
        </button>
      </div>
      <div className="drawer-content" tabIndex={0} key={point ? analysis.h3_index : "region"}>
        {point ? (
          <PointReport point={analysis} onSite={onSite} onSimilar={onSimilar} />
        ) : (
          <RegionReport region={analysis} onTarget={onTarget} />
        )}
      </div>
      <div className="report-action">
        {point ? (
          <button onClick={onExplore}>
            <Layers3 size={16} />
            Explore Geological Layers
          </button>
        ) : (
          <button onClick={onClear}>
            <Trash2 size={15} />
            Clear Polygon
          </button>
        )}
      </div>
    </aside>
  );
}
