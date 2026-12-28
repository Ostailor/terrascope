import { useEffect, useState } from "react";
import {
  ArrowUpRight,
  ChartNoAxesColumn,
  Database,
  Earth,
  Fingerprint,
  Info,
  ScanSearch,
  MapPin,
  PanelRightClose,
  PanelRightOpen,
  X,
} from "lucide-react";
import {
  categories,
  coordinates,
  counts,
  median,
  number,
  readApi,
  type Detail,
  type Site,
} from "@/lib/data";

function measure(value: number | null, unit: string, digits = 2) {
  return (
    <>
      {number(value, digits)}
      {value !== null && <small> {unit}</small>}
    </>
  );
}

function SiteInfo({ site, inspect, similar }: { site: Site; inspect: () => void; similar: () => void }) {
  const [detail, setDetail] = useState<Detail>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    readApi<Detail>("deposits/" + encodeURIComponent(site.deposit_id), controller.signal)
      .then(setDetail)
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [site.deposit_id]);
  return (
    <div className="site-info">
      <h3>{site.name}</h3>
      <div className="place">
        {site.country} · {site.region}
      </div>
      <p className="numeric">{coordinates(site.lat, site.lon, 5)}</p>
      <button className="inspect-cell" onClick={inspect}>
        <ScanSearch size={17} /> Inspect AI Cell Analysis
      </button>
      {failed ? (
        <p role="alert">Could not load additional metadata.</p>
      ) : !detail ? (
        <p>Loading metadata…</p>
      ) : (
        <dl>
          <div>
            <dt>H3 cell · R4</dt>
            <dd className="numeric">{detail.h3_r4}</dd>
          </div>
          <div>
            <dt>Deposit type</dt>
            <dd>{detail.deposit_type ?? "—"}</dd>
          </div>
          <div>
            <dt>Inferred status</dt>
            <dd className="capitalize">{detail.status ?? "Unclassified"}</dd>
          </div>
          <div>
            <dt>Ore tonnage</dt>
            <dd>{measure(detail.tonnage_mt, "Mt", 3)}</dd>
          </div>
          <div>
            <dt>Cu grade</dt>
            <dd>{measure(detail.cu_grade_pct, "%", 3)}</dd>
          </div>
          <div>
            <dt>Contained Cu</dt>
            <dd>{measure(detail.contained_cu_kt, "kt", 3)}</dd>
          </div>
          <div>
            <dt>Discovery year</dt>
            <dd>{detail.discovery_year ?? "Undated"}</dd>
          </div>
          <div>
            <dt>Geological age</dt>
            <dd>{measure(detail.age_ma, "Ma", 3)}</dd>
          </div>
        </dl>
      )}
      <button className="find-similar" onClick={similar}>
        <Fingerprint size={16} />
        Find Similar Geology
      </button>
    </div>
  );
}

function Overview({ sites, jump }: { sites: Site[]; jump: (region: string) => void }) {
  const regions = [...counts(sites, "region")].sort((a, b) => b[1] - a[1]).slice(0, 5);
  const statuses = counts(sites, "status");
  const tonnage = median(sites.map((s) => s.tonnage_mt));
  const grade = median(sites.map((s) => s.cu_grade_pct));
  return (
    <>
      <div className="summary">
        <div>
          <span className="big">{number(sites.length)}</span>
          <span>Sites</span>
        </div>
        <div>
          <span className="big">{counts(sites, "country").size}</span>
          <span>Countries</span>
        </div>
      </div>
      <section>
        <h3>
          Site status{" "}
          <span
            title="Inferred from availability of both, neither, or one of grade and tonnage."
            tabIndex={0}
          >
            <Info size={13} />
          </span>
        </h3>
        <div className="stack flex">
          {categories.map((c) => (
            <i key={c.id} style={{ background: c.color, flex: statuses.get(c.id) ?? 0 }} />
          ))}
        </div>
        {categories.map((c) => (
          <div className="status flex items-center" key={c.id}>
            <i style={{ background: c.color, color: c.color }} />
            {c.label}
            <b className="ml-auto numeric">{number(statuses.get(c.id) ?? 0)}</b>
          </div>
        ))}
      </section>
      <section className="regions">
        <h3>Top regions</h3>
        {regions.map(([name, count]) => (
          <button key={name} onClick={() => jump(name)} title={"Fly to " + name}>
            <span className="flex items-center justify-between gap-2">
              <span className="truncate">{name}</span>
              <b className="numeric">{number(count)}</b>
            </span>
            <span className="track">
              <i style={{ width: (100 * count) / regions[0][1] + "%" }} />
            </span>
          </button>
        ))}
        {!regions.length && <p>No sites match the current filters.</p>}
      </section>
      <div className="medians">
        <div>
          Median tonnage<b>{measure(tonnage, "Mt")}</b>
        </div>
        <div>
          Median Cu grade<b>{measure(grade, "%", 3)}</b>
        </div>
      </div>
    </>
  );
}

type Props = {
  open: boolean;
  setOpen: (v: boolean) => void;
  sites: Site[];
  selected?: Site;
  inspect: () => void;
  similar: () => void;
  clear: () => void;
  jump: (key: string) => void;
};
export default function Drawer({
  inspect,
  similar,
  open,
  setOpen,
  sites,
  selected,
  clear,
  jump,
}: Props) {
  if (!open)
    return (
      <button
        className="open-drawer panel"
        onClick={() => setOpen(true)}
        aria-label="Open dataset overview"
        title="Open dataset overview"
      >
        <ChartNoAxesColumn size={18} />
        <PanelRightOpen size={15} />
      </button>
    );
  return (
    <aside className="drawer panel">
      <div className="drawer-head flex items-center gap-2.5">
        {selected ? <MapPin /> : <Earth />}
        <h2>{selected ? "Site intelligence" : "Global overview"}</h2>
        <button
          onClick={() => (selected ? clear() : setOpen(false))}
          aria-label={selected ? "Close site" : "Collapse overview"}
          className="icon ml-auto"
        >
          {selected ? <X /> : <PanelRightClose />}
        </button>
      </div>
      <div className="drawer-content" key={selected?.deposit_id}>
        {selected ? (
          <SiteInfo site={selected} inspect={inspect} similar={similar} />
        ) : (
          <Overview sites={sites} jump={jump} />
        )}
      </div>
      <a
        className="source flex items-center gap-2"
        href="https://doi.org/10.5066/P14CCESQ"
        target="_blank"
        rel="noreferrer"
      >
        <Database size={13} />
        USGS · March 2025 <ArrowUpRight size={14} className="ml-auto" />
      </a>
    </aside>
  );
}
