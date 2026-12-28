import { memo, useEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  ChartColumn,
  ChevronDown,
  ChevronRight,
  Crosshair,
  Earth,
  Eye,
  EyeOff,
  Hexagon,
  Layers3,
  LockKeyhole,
  MapPin,
  PanelRightClose,
  PanelRightOpen,
  RotateCcw,
  Search,
  ShieldCheck,
  X,
} from "lucide-react";
import { modelLabels, type Model } from "@/lib/analysis";
import {
  budgets,
  regionOrder,
  type BlindRegion,
  type BlindSite,
  type BlindCell,
  type CaptureTable,
  type RegionId,
} from "@/lib/blind";
import { coordinates, mineral, number } from "@/lib/data";
import type { Challenge } from "@/lib/use-blind";
import ShareTools, { type ShareProps } from "./ShareTools";
import CaptureCurve from "./CaptureCurve";
import "./blind.css";

const colors = { 1: "#fef08a", 5: "#fb923c", 10: "#ea580c", 20: "#cc3267" };
const names: Record<RegionId, string> = {
  chile: "Chile",
  peru: "Peru",
  tethyan_belt: "Tethyan Belt",
  indonesia_sw_pacific: "Indonesia / SW Pacific",
  sw_usa: "SW USA",
};
const percent = (fraction: number) => (100 * fraction).toFixed(1) + "%";
const areaLabel = (v: number) => (v < 0.1 ? "<0.1%" : v.toFixed(1) + "%");

function ModelChooser({ c }: { c: Challenge }) {
  return (
    <label className="blind-model">
      <Layers3 size={15} />
      <span>Blind model</span>
      <select
        aria-label="Blind Model"
        value={c.model}
        onChange={(e) => c.setModel(e.target.value as Model)}
      >
        {Object.entries(modelLabels).map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </select>
      <ChevronDown size={14} />
    </label>
  );
}

function ChallengeHeader({ c, share }: { c: Challenge; share: ShareProps }) {
  const tabs = useRef<HTMLElement>(null);
  useEffect(() => {
    tabs.current
      ?.querySelector<HTMLElement>("[aria-pressed=true]")
      ?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [c.regionId]);
  return (
    <>
      <header className="blind-header flex items-center">
        <div className="brand flex items-center gap-2.5">
          <img src="/icon.svg" width="32" height="32" alt="" />
          <h1>TerraScope</h1>
        </div>
        <div className="blind-mineral">
          <span className="element">{mineral.symbol}</span>
          {mineral.name} · {mineral.type}
        </div>
        <ModelChooser c={c} />
        <button
          className="analyze-button"
          aria-label="All 5 Regions Benchmark"
          onClick={() => c.setBenchmark(true)}
        >
          <ChartColumn size={17} />
          <span>All 5 Regions Benchmark</span>
        </button>
        <ShareTools {...share} />
      </header>
      <div className="holdout-bar">
        <nav ref={tabs} aria-label="Blind regions">
          {regionOrder.map((id) => {
            const r = c.summary?.regions.find((item) => item.region_id === id);
            return (
              <button
                key={id}
                aria-pressed={id === c.regionId}
                aria-label={names[id]}
                onClick={() => c.choose(id)}
              >
                {names[id]} <span className="numeric">{r?.test.sites ?? "…"}</span>
              </button>
            );
          })}
        </nav>
        <label className="layer-toggle">
          Show 150 km Exclusion Buffer
          <input
            type="checkbox"
            role="switch"
            checked={c.showBuffer}
            onChange={() => c.setShowBuffer(!c.showBuffer)}
          />
        </label>
      </div>
    </>
  );
}

function BudgetStrip({ c }: { c: Challenge }) {
  const r = c.region!;
  const budget = c.budget ?? 10;
  const n = c.budget ? r.capture[c.budget].ranked_cells : r.test.cells;
  return (
    <section className="land-budget panel" aria-label="Land budget filter">
      <div className="budget-heading">
        <b>Land budget</b>
        <span className="numeric">
          {number(n)} / {number(r.test.cells)} cells
        </span>
      </div>
      <div className="budget-buttons">
        <button aria-pressed={!c.budget} onClick={() => c.setBudget(null)}>
          All Land
        </button>
        {budgets.map((b) => (
          <button
            key={b}
            aria-pressed={c.budget === b}
            onClick={() => c.setBudget(b)}
            aria-label={`Top ${b}% land`}
          >
            <i style={{ background: colors[b] }} />
            Top {b}%
          </button>
        ))}
      </div>
      <div className="budget-note">
        {c.progress === null ? (
          <span>
            {c.budget
              ? r.capture[c.budget].realized_area_pct.toFixed(2) + "% of clipped land selected"
              : "Regional rank · Darker cells fall outside the top 20%"}
          </span>
        ) : (
          <>
            <span>
              <i className="hit" />
              Recovered in top {budget}%
            </span>
            <span>
              <i className="miss" />
              Outside budget
            </span>
          </>
        )}
        {c.showBuffer && <span className="buffer-key">150 km</span>}
      </div>
    </section>
  );
}

function Protocol({ c }: { c: Challenge }) {
  const r = c.region!;
  return (
    <div className="blind-protocol">
      <div className="blind-kicker">
        <LockKeyhole size={13} />
        Discoveries hidden
      </div>
      <h2>{r.label}</h2>
      <div className="blind-meta">
        {number(r.test.land_area_km2, 0)} km² of clipped land · {number(r.test.cells)} H3 cells
      </div>
      <div className="blind-stats">
        <div>
          <strong>{r.test.sites}</strong>Withheld sites
        </div>
        <div>
          <strong>{r.test.deposits}</strong>Deposits
        </div>
      </div>
      <h3>Experimental protocol</h3>
      <div className="protocol-step">
        <MapPin />
        <p>
          <b>Hold out {r.label}</b>
          <br />
          Training excludes all {r.test.sites} USGS sites here.
        </p>
      </div>
      <div className="protocol-step">
        <ShieldCheck />
        <p>
          <b>Exclude the {r.buffer_km} km border</b>
          <br />
          {r.buffer.sites} more sites in {number(r.buffer.cells)} buffer cells are excluded.
        </p>
      </div>
      <div className="protocol-step">
        <Earth />
        <p>
          <b>Train on the rest of the world</b>
          <br />
          {number(r.train.sites)} sites inform the regional ranking.
        </p>
      </div>
      <div className="blind-reveal">
        <button onClick={c.reveal}>
          <Eye size={17} /> Reveal Actual Discoveries
        </button>
        <p>Inspect a hexagon or choose a budget. Hits use the top {c.budget ?? 10}% of regional land.</p>
      </div>
    </div>
  );
}

function Population({ c }: { c: Challenge }) {
  return (
    <div className="blind-population">
      <button aria-pressed={!c.depositsOnly} onClick={() => c.setDepositsOnly(false)}>
        All USGS Sites
      </button>
      <button
        aria-pressed={c.depositsOnly}
        onClick={() => c.setDepositsOnly(true)}
        title="USGS records with reported grade and tonnage"
      >
        Confirmed Deposits
      </button>
    </div>
  );
}

function Recovery({ c }: { c: Challenge }) {
  const r = c.region!;
  const total = c.depositsOnly ? r.test.deposits : r.test.sites;
  const visible = Math.floor((c.progress ?? 0) * total);
  return (
    <div className="recovery-grid" aria-label="Recovery at each land budget">
      {budgets.map((b) => {
        const stats = r.capture[b];
        const hits = Math.min(visible, c.depositsOnly ? stats.deposit_hits : stats.site_hits);
        const recall = hits / total;
        const lift = (recall * 100) / b;
        return (
          <div className="recovery" key={b} data-selected={b === (c.budget ?? 10)}>
            <div>
              <span>
                <i style={{ background: colors[b] }} />
                Top {b}%
              </span>
              <b>
                {lift.toFixed(1)}× <small>random</small>
              </b>
            </div>
            <div>
              <strong>{percent(recall)}</strong>
              <span>
                {hits} / {total}
              </span>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function status(site: BlindSite) {
  return site.status === "deposit"
    ? "Deposit"
    : site.status === "prospect"
      ? "Prospect"
      : "Unclassified";
}
function assay(site: BlindSite) {
  return [
    site.cu_grade_pct == null ? "" : number(site.cu_grade_pct, 3) + "% Cu",
    site.tonnage_mt == null ? "" : number(site.tonnage_mt, 3) + " Mt",
  ]
    .filter(Boolean)
    .join(" · ");
}

const Discoveries = memo(function Discoveries({
  r,
  pick,
  only,
  selected,
  threshold,
}: {
  r: BlindRegion;
  threshold: number;
  pick: Challenge["pick"];
  only: boolean;
  selected?: string;
}) {
  const [filter, setFilter] = useState("all");
  const [text, setText] = useState("");
  const term = text.trim().toLowerCase();
  const filtered = r.sites.filter(
    (s) =>
      (!only || s.status === "deposit") &&
      (filter === "all" ||
        (filter === "deposits" ? s.status === "deposit" : s.top_area_pct <= Number(filter))) &&
      (!term || (s.name + " " + s.country).toLowerCase().includes(term)),
  );
  return (
    <div className="ranked-discoveries">
      <div className="discovery-caption">
        <h3>Withheld discoveries · {filtered.length}</h3>
        <select
          aria-label="Filter discoveries"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        >
          <option value="all">All</option>
          <option value="10">Top 10%</option>
          <option value="5">Top 5%</option>
          <option value="1">Top 1%</option>
          <option value="deposits">Deposits only</option>
        </select>
      </div>
      <label className="discovery-search">
        <Search size={14} />
        <input
          aria-label="Search withheld discoveries"
          placeholder="Search by site or country…"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      <div
        className="discovery-list"
        tabIndex={0}
        aria-label="Ranked withheld sites"
        key={filter + text + only}
      >
        {filtered.map((s) => (
          <button
            key={s.deposit_id}
            aria-pressed={s.deposit_id === selected}
            onClick={() => pick(s.h3_r4, s.deposit_id)}
          >
            <div>
              <strong>{s.name}</strong>
              <span>
                <em>{status(s)}</em> {assay(s)}
              </span>
            </div>
            <b className="numeric" data-hit={s.top_area_pct <= threshold}>
              Top {areaLabel(s.top_area_pct)}
            </b>
            <ChevronRight size={14} />
          </button>
        ))}
        {!filtered.length && <p>No withheld sites match these filters.</p>}
      </div>
    </div>
  );
});

function Results({ c }: { c: Challenge }) {
  const r = c.region!;
  return (
    <>
      <div className="blind-results">
        <div className="results-title">
          <h2>{r.label}</h2>
          <div>
            <button aria-label="Replay Reveal" title="Replay Reveal" onClick={c.reveal}>
              <RotateCcw size={13} />
              Replay
            </button>
            <button aria-label="Hide Discoveries" title="Hide Discoveries" onClick={c.hide}>
              <EyeOff size={14} />
              Hide
            </button>
          </div>
        </div>
        <Population c={c} />
        <Recovery c={c} />
        <CaptureCurve region={r} depositsOnly={c.depositsOnly} />
      </div>
      {c.progress === 1 && (
        <Discoveries
          threshold={c.budget ?? 10}
          r={r}
          pick={c.pick}
          only={c.depositsOnly}
          selected={c.selectedSite?.deposit_id}
        />
      )}
    </>
  );
}

function Drawer({ c }: { c: Challenge }) {
  const r = c.region!;
  if (c.collapsed)
    return (
      <button
        className="open-drawer panel"
        aria-label="Open challenge results"
        onClick={() => c.setCollapsed(false)}
      >
        <PanelRightOpen size={17} />
        {c.progress === null ? "View challenge" : "View results"}
      </button>
    );
  return (
    <aside className="blind-drawer drawer panel" aria-label="Blind Discovery Challenge">
      <div className="drawer-head flex items-center gap-2.5">
        <Crosshair />
        <h2>Blind Discovery Challenge</h2>
        <button
          aria-label="Collapse challenge"
          className="icon ml-auto"
          onClick={() => c.setCollapsed(true)}
        >
          <PanelRightClose />
        </button>
      </div>
      <div className="drawer-content" key={r.region_id + String(c.progress !== null)}>
        {c.progress === null ? <Protocol c={c} /> : <Results c={c} />}
        <p className="blind-note">
          Narrow arcs like Chile offer less geological contrast. Scores rank relative potential. Deposits
          have reported grade and tonnage. Economic viability is unverified.
        </p>
      </div>
    </aside>
  );
}

function Detail({ c, onGlobal }: { c: Challenge; onGlobal: (cell: BlindCell) => void }) {
  const cell = c.selected!;
  const site = c.selectedSite;
  return (
    <section className="blind-detail panel">
      <div className="detail-name">
        <div>
          <span className="blind-kicker">
            <Hexagon size={13} /> {site ? status(site) : "Blind cell"}
          </span>
          <h2>{site?.name ?? cell.h3_index}</h2>
        </div>
        <button
          className="icon"
          aria-label="Return to region"
          title="Return to region"
          onClick={c.closeDetail}
        >
          <X />
        </button>
      </div>
      <div className="numeric">{coordinates(site?.lat ?? cell.lat, site?.lon ?? cell.lon, 3)}</div>
      <p>
        Blind rank <strong>#{number(cell.blind_rank)}</strong> · Top {areaLabel(cell.top_area_pct)} of
        regional land
      </p>
      <dl>
        <div>
          <dt>Blind score</dt>
          <dd>{cell.blind_score.toFixed(4)}</dd>
        </div>
        <div>
          <dt title="Blind score standard deviation across the bias-aware PU ensemble">
            Uncertainty · primary SD
          </dt>
          <dd>{cell.blind_uncertainty_std.toFixed(4)}</dd>
        </div>
        {site && assay(site) && (
          <div>
            <dt>Ore</dt>
            <dd>{assay(site)}</dd>
          </div>
        )}
        {c.progress === 1 && (
          <div>
            <dt>USGS sites in cell</dt>
            <dd>{cell.site_count}</dd>
          </div>
        )}
      </dl>
      <button className="blind-global" onClick={() => onGlobal(cell)}>
        Switch to Global Analysis
        <ArrowUpRight size={14} />
      </button>
    </section>
  );
}

function Summary({ c }: { c: Challenge }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const summary = c.summary!;
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  const target = c.depositsOnly ? "deposit" : "site";
  const counts = c.depositsOnly ? "deposits" : "sites";
  function columns(capture: CaptureTable) {
    return budgets.map((b) => (
      <td key={b}>
        {percent(capture[b][target === "site" ? "site_recall" : "deposit_recall"])}
        <small>{capture[b][target === "site" ? "site_hits" : "deposit_hits"]} hits</small>
      </td>
    ));
  }
  return (
    <dialog
      className="blind-summary panel"
      ref={dialog}
      onCancel={() => c.setBenchmark(false)}
      onClick={(e) => {
        if (e.target === e.currentTarget) c.setBenchmark(false);
      }}
      aria-label="All 5 Regions Summary"
    >
      <div>
        <div className="summary-title">
          <div>
            <span className="blind-kicker">
              <ChartColumn size={14} /> {modelLabels[c.model]}
            </span>
            <h2>All 5 Regions Summary</h2>
          </div>
          <button aria-label="Close summary" className="icon" onClick={() => c.setBenchmark(false)}>
            <X />
          </button>
        </div>
        <Population c={c} />
        <div className="summary-table">
          <table>
            <thead>
              <tr>
                <th>Holdout region</th>
                <th>{c.depositsOnly ? "Deposits" : "Sites"}</th>
                {budgets.map((b) => (
                  <th key={b}>Top {b}%</th>
                ))}
                <th>ROC AUC</th>
                <th>PR AUC</th>
              </tr>
            </thead>
            <tbody>
              {regionOrder.map((id) => {
                const r = summary.regions.find((item) => item.region_id === id)!;
                return (
                  <tr key={id} onClick={() => c.choose(id)}>
                    <td>
                      <button>
                        {r.label}
                        <ChevronRight size={14} />
                      </button>
                    </td>
                    <td>{number(r.test[counts])}</td>
                    {columns(r.capture)}
                    <td>{(c.depositsOnly ? r.deposit_roc_auc : r.roc_auc).toFixed(3)}</td>
                    <td>
                      {(c.depositsOnly ? r.deposit_average_precision : r.average_precision).toFixed(3)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
            <tfoot>
              <tr>
                <td>Pooled</td>
                <td>{number(summary.pooled[counts])}</td>
                {columns(summary.pooled.capture)}
                <td colSpan={2}>Regional ranks</td>
              </tr>
            </tfoot>
          </table>
        </div>
        <p className="blind-note">{summary.method_note}</p>
      </div>
    </dialog>
  );
}

export default function BlindChallenge({
  challenge: c,
  share,
  onGlobal,
}: {
  challenge: Challenge;
  share: ShareProps;
  onGlobal: (cell: BlindCell) => void;
}) {
  return (
    <>
      <ChallengeHeader c={c} share={share} />
      {c.failed ? (
        <div className="panel notice" role="alert">
          Could not load this blind experiment.<button onClick={c.retry}>Retry</button>
        </div>
      ) : !c.region ? (
        <div className="panel notice" role="status">
          Loading regional ranks…
        </div>
      ) : (
        <>
          <BudgetStrip c={c} />
          <Drawer c={c} />
          {c.selected && <Detail c={c} onGlobal={onGlobal} />}
        </>
      )}
      {c.benchmark && c.summary && <Summary c={c} />}
    </>
  );
}
