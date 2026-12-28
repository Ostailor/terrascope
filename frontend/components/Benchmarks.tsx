import { useState, useEffect, useRef } from "react";
import {
  ArrowUpRight,
  BrainCircuit,
  Crosshair,
  Fingerprint,
  Layers3,
  ScanSearch,
  X,
} from "lucide-react";
import { readApi, number } from "@/lib/data";
import { modelLabels } from "@/lib/analysis";
import { scenarios, type Scenario } from "@/lib/links";
import type { Benchmarks, GeoModel } from "@/lib/analogs";
import "./benchmarks.css";

const models: Record<GeoModel, string> = {
  logistic_baseline: "Logistic baseline",
  xgb_naive: "Naive XGBoost",
  xgb_pu_unweighted: "Unweighted PU",
  xgb_pu_bias_aware: modelLabels.xgb_pu_bias_aware,
  multimodal_nn: "Multimodal NN",
};
const regions: Record<string, string> = {
  chile: "Chile",
  peru: "Peru",
  indonesia_sw_pacific: "Indonesia / SW Pacific",
  sw_usa: "SW USA",
  tethyan_belt: "Tethyan Belt",
};
const percent = (v: number) => (100 * v).toFixed(1) + "%";

function Tables({ data }: { data: Benchmarks }) {
  const [scope, setScope] = useState("global");
  const [deposits, setDeposits] = useState(false);
  const table = scope === "global" ? data.benchmark.global_cv : data.benchmark.lro[scope];
  const r = data.retrieval;
  return (
    <>
      <div className="architecture-steps">
        <div>
          <Layers3 /> <b>01 · XGBoost</b>
          <p>Spatial PU bags and exact TreeSHAP explain the primary ranking.</p>
        </div>
        <div>
          <BrainCircuit /> <b>02 · Multimodal PyTorch</b>
          <p>A residual CNN reads 9 × 9 patches alongside 37 tabular predictors.</p>
        </div>
        <div>
          <Fingerprint /> <b>03 · Contrastive + FAISS</b>
          <p>
            Raster patches pair with 22 geology and tectonic attributes to train a label-free
            64-dimensional index.
          </p>
        </div>
      </div>
      <div className="benchmark-controls">
        <h3>Prospectivity</h3>
        <select value={scope} onChange={(e) => setScope(e.target.value)} aria-label="Benchmark split">
          <option value="global">Global spatial CV</option>
          {Object.keys(data.benchmark.lro).map((id) => (
            <option value={id} key={id}>
              {regions[id]} · blind
            </option>
          ))}
        </select>
        <select
          value={deposits ? "deposit" : "site"}
          onChange={(e) => setDeposits(e.target.value === "deposit")}
          aria-label="Benchmark target"
        >
          <option value="site">All USGS sites</option>
          <option value="deposit">Deposits only</option>
        </select>
      </div>
      <div className="benchmark-grid">
        <table aria-label="Spatial model benchmarks">
          <thead>
            <tr>
              <th>Model</th>
              <th>ROC AUC</th>
              <th>Avg. precision</th>
              {[1, 5, 10, 20].map((b) => (
                <th key={b}>Top {b}%</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(Object.keys(models) as GeoModel[]).map((k) => {
              const row = table[k];
              return (
                <tr key={k}>
                  <td>{models[k]}</td>
                  <td>{(deposits ? row.deposit_roc_auc : row.roc_auc).toFixed(3)}</td>
                  <td>
                    {(deposits ? row.deposit_average_precision : row.average_precision).toFixed(3)}
                  </td>
                  {[1, 5, 10, 20].map((b) => (
                    <td key={b}>
                      {percent(row.capture[b][deposits ? "deposit_recall" : "site_recall"])}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p>
        AUC and average precision count occupied cells. Recovery counts individual{" "}
        {deposits ? "deposit records" : "sites"} within each clipped land budget. All models share the
        same spatial folds and 150 km blind exclusion buffers.
      </p>
      <h3>Geological retrieval · Precision@{r.k}</h3>
      <div className="retrieval-stats">
        {(
          [
            ["Contrastive embedding", r.contrastive],
            ["Standardized features", r.raw_geo],
          ] as const
        ).map(([name, v]) => (
          <div key={name}>
            <b>{name}</b>
            <span>{(100 * v.precision_at_10).toFixed(2)}%</span> <em>{v.lift.toFixed(2)}× base rate</em>
          </div>
        ))}
      </div>
      <p>
        Across {number(r.query_count)} occupied cells, this measures how often the nearest {r.k} matches
        beyond {number(r.min_distance_km)} km also contain a USGS site. Global base rate{" "}
        {(100 * r.base_rate).toFixed(2)}%. Survey coverage varies. Geological similarity alone cannot
        establish mineralization.
      </p>
      <details>
        <summary>How closely do the physical measurements match?</summary>
        <p>
          Pearson correlation between each land cell and its nearest analog beyond{" "}
          {number(r.coherence.min_distance_km)} km. Missing pairs are excluded. Stronger agreement on
          elevation or gravity can coexist with different rock compositions.
        </p>
        <div className="coherence">
          {Object.entries({
            topo_elev_mean_m: "Elevation",
            geophys_grav_bouguer_mean_mgal: "Bouguer gravity",
            tect_dist_convergent_km: "Convergent distance",
            geo_frac_igneous: "Igneous fraction",
          }).map(([key, label]) => {
            const value = r.coherence.pearson[key];
            return (
              <div key={key}>
                <span>{label}</span>
                <i>
                  <b style={{ width: Math.abs(value) * 100 + "%" }} />
                </i>
                <strong>{value.toFixed(3)}</strong>
              </div>
            );
          })}
        </div>
      </details>
      <details>
        <summary>Map guide &amp; interpretation</summary>
        <p>
          Drag to rotate and scroll or pinch to zoom. Select a site for its record, click land for a cell
          report, or use Analyze Region to draw a polygon. In Similar Locations, click land to change the
          source. Arcs connect similar physical environments. A distance threshold alone does not require
          a continent change. Press / to search and Escape to close the active panel. Copy link shares
          the current reference and mode. Blind challenges always reopen with discoveries hidden.
        </p>
        <p>
          Point size reflects reported copper content or tonnage. Deposit status indicates that the
          source reports both grade and tonnage. Prospects have neither. Timeline playback uses
          documented years only, with an optional layer for undated records.
        </p>
      </details>
    </>
  );
}

export default function BenchmarkDialog({
  close,
  onScenario,
}: {
  close: () => void;
  onScenario: (scenario: Scenario) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [data, setData] = useState<Benchmarks>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    const controller = new AbortController();
    readApi<Benchmarks>("models/benchmarks", controller.signal)
      .then(setData)
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => {
      controller.abort();
      el.close();
    };
  }, []);
  return (
    <dialog
      ref={dialog}
      className="benchmarks panel"
      aria-label="Map guide and methodology"
      onCancel={close}
      onClick={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <div>
        <div className="bench-heading">
          <h2>Model Architecture &amp; Benchmarks</h2>
          <button className="icon" onClick={close} aria-label="Close methodology">
            <X />
          </button>
        </div>
        <section className="guided">
          <h3>Guided Exploration Scenarios</h3>
          <div className="guided-list">
            {(
              [
                ["tethyan", Crosshair],
                ["andes", ScanSearch],
                ["escondida", Fingerprint],
              ] as const
            ).map(([id, Icon]) => {
              const label = scenarios[id].label;
              const [mode, focus] = label.split(": ");
              return (
                <button
                  key={id}
                  aria-label={label}
                  onClick={() => {
                    close();
                    onScenario(id);
                  }}
                >
                  <Icon size={19} />
                  <span>
                    {mode}
                    <b>{focus}</b>
                  </span>
                  <ArrowUpRight size={15} />
                </button>
              );
            })}
          </div>
        </section>
        {data ? (
          <Tables data={data} />
        ) : (
          <p role="status">{failed ? "Benchmark data unavailable." : "Loading model provenance…"}</p>
        )}
      </div>
    </dialog>
  );
}
