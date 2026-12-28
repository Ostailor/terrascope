"use client";

import { Fingerprint, GitCompareArrows, LocateFixed, Orbit, PanelRightClose } from "lucide-react";
import type {
  Analog,
  MatchingTrait,
  SimilarCell,
  SimilarityFilters,
  SimilaritySearchResult,
} from "@/lib/analogs";
import { coordinates, number } from "@/lib/data";
import "./similarity-drawer.css";

type Props = {
  result: SimilaritySearchResult;
  filters: SimilarityFilters;
  onFilters: (filters: SimilarityFilters) => void;
  selected: string | null;
  onHover: (h3: string | null) => void;
  onFly: (cell: SimilarCell) => void;
  onCompare: (h3: string) => void;
  onOrbit: () => void;
  onCollapse: () => void;
};

const distances = [
  [500, "> 500 km"],
  [1500, "> 1,500 km (Cross-Continental)"],
  [0, "Global (Any)"],
] as const;

const targets = [
  ["all", "All Land"],
  ["unexplored", "Unexplored Targets Only"],
  ["known", "Known Sites Only"],
] as const;

function Controls({ filters, onFilters }: Pick<Props, "filters" | "onFilters">) {
  const target = filters.only_known_sites ? "known" : filters.only_unexplored ? "unexplored" : "all";
  return (
    <div className="analog-filters">
      <div className="analog-segments" role="group" aria-label="Minimum distance">
        {distances.map(([km, label]) => (
          <button
            key={km}
            aria-pressed={filters.min_distance_km === km}
            onClick={() => onFilters({ ...filters, min_distance_km: km })}
            title={
              km === 1500 ? "Filter by distance. Matches may still be on the same continent." : undefined
            }
          >
            {label}
          </button>
        ))}
      </div>
      <div className="analog-segments" role="group" aria-label="Target filter">
        {targets.map(([id, label]) => (
          <button
            key={id}
            aria-pressed={target === id}
            onClick={() =>
              onFilters({
                ...filters,
                only_known_sites: id === "known",
                only_unexplored: id === "unexplored",
              })
            }
          >
            {label}
          </button>
        ))}
      </div>
      <label className="layer-toggle">
        Exclude Same Country
        <input
          type="checkbox"
          role="switch"
          checked={filters.exclude_same_country}
          onChange={(e) => onFilters({ ...filters, exclude_same_country: e.target.checked })}
        />
      </label>
    </div>
  );
}

function traitText(trait: MatchingTrait) {
  const format = (v: number) =>
    trait.unit === "fraction" ? number(v * 100, 2) + "%" : number(v, 2) + " " + trait.unit;
  return `${trait.label} · Source ${format(trait.query_value)} · Match ${format(trait.analog_value)}`;
}

const chipLabels: Record<string, string> = {
  "Convergent distance": "Convergence",
  "Orogen distance": "Orogens",
  "Igneous fraction": "Igneous",
  "Plutonic fraction": "Plutonic",
  "Geological age": "Age",
  "Mean elevation": "Elevation",
  "Terrain relief": "Relief",
  "Magnetic SD": "Magnetic SD",
  "Bouguer gravity": "Gravity",
};

export function countryLabel(value: string | null) {
  if (value === "United States of America") return "United States";
  if (value === "People's Republic of China") return "China";
  return value ?? "Unassigned";
}

function percentile(value: number) {
  if (value > 99.999 && value < 100) return ">99.999";
  return number(value, value > 99 ? 3 : 2);
}

function MatchCard({
  match,
  selected,
  onFly,
  onHover,
  onCompare,
}: Pick<Props, "selected" | "onFly" | "onHover" | "onCompare"> & { match: Analog }) {
  const h3 = match.h3_index;
  const name = match.top_site_name ?? countryLabel(match.country_name);
  const country = match.top_site_name ? match.country_name : null;
  return (
    <li
      className="analog-match"
      data-chosen={selected === h3}
      data-unexplored={match.unexplored}
      onPointerEnter={() => onHover(h3)}
      onPointerLeave={() => onHover(null)}
      onFocus={() => onHover(h3)}
      onBlur={() => onHover(null)}
    >
      <button
        className="analog-fly"
        aria-pressed={selected === h3}
        onClick={() => onFly(match)}
        title={`Fly to ${name} · ${coordinates(match.lat, match.lon)}`}
      >
        <span className="analog-match-id">
          <span className="numeric">{String(match.rank).padStart(2, "0")}</span>
          {name}
        </span>
        <span className="analog-match-score">{(match.cosine_similarity * 100).toFixed(1)}% match</span>
        <span className="analog-distance">
          {country
            ? countryLabel(country) + " · "
            : !match.top_site_name && coordinates(match.lat, match.lon, 1) + " · "}
          {number(match.distance_km, 0)} km away
        </span>
        <span
          className="analog-relative"
          title="Percentile of cosine similarity to this source across the global grid"
        >
          {percentile(match.similarity_percentile)} percentile
        </span>
        <span className="analog-tags">
          <span>{match.unexplored ? "Unexplored Target" : "Known Site"}</span>
          <span data-tier={match.prospectivity_tier}>{match.prospectivity_tier} prospectivity</span>
        </span>
        <span className="analog-traits">
          {match.matching_traits.map((t) => (
            <span key={t.feature} title={traitText(t)}>
              {chipLabels[t.label] ?? t.label}
            </span>
          ))}
        </span>
      </button>
      <button
        className="analog-compare"
        onClick={() => {
          onHover(null);
          onCompare(h3);
        }}
        title={`Compare regions · ${name}`}
      >
        <GitCompareArrows size={13} /> Compare
      </button>
    </li>
  );
}

export default function SimilarityDrawer({
  result,
  filters,
  onFilters,
  selected,
  onHover,
  onFly,
  onCompare,
  onOrbit,
  onCollapse,
}: Props) {
  const { query_cell: source, query_deposit: deposit, analogs, similar_countries: countries } = result;
  const lith = source.geo_dominant_lith
    ?.replaceAll("_", " ")
    .replace("felsic int", "felsic–intermediate");
  const queryName = deposit?.name ?? coordinates(source.lat, source.lon, 3);
  return (
    <aside className="drawer panel similarity-drawer" aria-label="Similar Locations">
      <div className="drawer-head flex items-center gap-2.5">
        <Fingerprint />
        <h2>Similar Locations</h2>
        <button
          className="icon ml-auto"
          title="Show all connections"
          aria-label="Show all connections"
          onClick={onOrbit}
        >
          <Orbit />
        </button>
        <button
          className="icon"
          title="Collapse similar locations"
          aria-label="Collapse similar locations"
          onClick={onCollapse}
        >
          <PanelRightClose />
        </button>
      </div>
      <div className="drawer-content" key={source.h3_index}>
        <button className="analog-source" onClick={() => onFly(source)} title={"Fly to " + queryName}>
          <span className="analog-source-id">
            <LocateFixed size={14} />
            Reference · {countryLabel(deposit?.country ?? source.country_name ?? source.continent)}
          </span>
          <strong>{queryName}</strong>
          <span className="analog-source-rock">
            {lith ? lith[0].toUpperCase() + lith.slice(1) : "Lithology unavailable"} ·{" "}
            {source.geo_age_mid_ma === null ? "Undated" : number(source.geo_age_mid_ma, 2) + " Ma"}
          </span>
          <span className="analog-source-rank">
            <b>{percentile(source.prospectivity_percentile)}</b>Prospectivity percentile
          </span>
        </button>
        <Controls
          filters={filters}
          onFilters={(next) => {
            onHover(null);
            onFilters(next);
          }}
        />
        {countries.length > 0 && (
          <div className="analog-countries">
            <h3>Similar geological environments</h3>
            <div>
              {countries.map((country) => (
                <span
                  key={country.country_name}
                  title={`${country.count} among the first 50 matches · ${(country.mean_similarity * 100).toFixed(1)}% mean similarity`}
                >
                  {countryLabel(country.country_name)} <b>{country.count}</b>
                </span>
              ))}
            </div>
          </div>
        )}
        <div className="analog-list-title">
          <h3>Ranked analogs · {analogs.length}</h3>
          <span>Cosine similarity</span>
        </div>
        {analogs.length > 0 ? (
          <ol className="analog-list">
            {analogs.map((match) => (
              <MatchCard key={match.h3_index} {...{ match, selected, onHover, onFly, onCompare }} />
            ))}
          </ol>
        ) : (
          <p className="analog-note" role="status">
            No locations meet these filters. Try a shorter distance or include all land.
          </p>
        )}
        <p className="analog-note">
          Country counts reflect up to 50 matches. Unexplored means no site appears in the USGS snapshot.
          Similarity cannot establish discovery probability.
        </p>
      </div>
    </aside>
  );
}
