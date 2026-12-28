import { useEffect, useRef, useState } from "react";
import {
  Check,
  ChevronDown,
  Earth,
  Hexagon,
  MapPin,
  Pentagon,
  Orbit,
  Search,
  SlidersHorizontal,
  X,
} from "lucide-react";
import ShareTools, { type ShareProps } from "./ShareTools";
import { categories, mineral, number, presets, type Site } from "@/lib/data";

type Menu = "search" | "mineral" | "display" | null;
function normalize(text: string) {
  return text.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "");
}

type Props = {
  share: ShareProps;
  orbit?: () => void;
  landmark?: string;
  drawing: boolean;
  onDraw: () => void;
  sites: Site[];
  visible: number;
  landCells?: number;
  countries: number;
  onJump: (region: string) => void;
  onSelect: (site: Site) => void;
  active: string;
  labels: boolean;
  setLabels: (v: boolean) => void;
  hidden: string[];
  toggle: (id: string) => void;
};

export default function Header({
  share,
  orbit,
  landmark,
  drawing,
  onDraw,
  sites,
  visible,
  landCells,
  countries,
  onJump,
  onSelect,
  active,
  labels,
  setLabels,
  hidden,
  toggle,
}: Props) {
  const [menu, setMenu] = useState<Menu>(null);
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const top = useRef<HTMLElement>(null);
  const term = normalize(query.trim());
  const results = term
    ? sites
        .filter((s) => normalize(s.name + " " + s.country).includes(term))
        .sort(
          (a, b) =>
            Number(normalize(b.name).startsWith(term)) - Number(normalize(a.name).startsWith(term)) ||
            (b.contained_cu_kt ?? 0) - (a.contained_cu_kt ?? 0),
        )
    : [];
  function choose(site: Site) {
    onSelect(site);
    input.current?.blur();
    setMenu(null);
    setQuery("");
  }
  function open(which: Menu) {
    setMenu(menu === which ? null : which);
  }
  useEffect(() => {
    function outside(e: PointerEvent) {
      if (!top.current?.contains(e.target as Node)) setMenu(null);
    }
    function keyboard(e: KeyboardEvent) {
      if (
        e.key === "/" &&
        !e.altKey &&
        !e.metaKey &&
        !e.ctrlKey &&
        !document.querySelector("dialog[open]") &&
        document.activeElement !== input.current
      ) {
        e.preventDefault();
        input.current?.focus();
      }
      if (e.key === "Escape" && !document.querySelector("dialog[open]")) {
        if (menu) e.preventDefault();
        setMenu(null);
        input.current?.blur();
      }
    }
    document.addEventListener("keydown", keyboard);
    document.addEventListener("pointerdown", outside);
    return () => {
      document.removeEventListener("keydown", keyboard);
      document.removeEventListener("pointerdown", outside);
    };
  }, [menu]);
  return (
    <>
      <header className="flex items-center" ref={top}>
        <div className="brand flex items-center gap-2.5">
          <img src="/icon.svg" width="32" height="32" alt="" />
          <h1>TerraScope</h1>
        </div>
        <div className="mineral relative">
          <button
            className="flex items-center gap-2.5"
            aria-label="Choose mineral"
            aria-expanded={menu === "mineral"}
            onClick={() => open("mineral")}
          >
            <span className="element">{mineral.symbol}</span>
            <span>
              {mineral.name} <em>·</em> {mineral.type}
            </span>
            <ChevronDown size={15} />
          </button>
          {menu === "mineral" && (
            <div className="popover panel minerals">
              <strong>Mineral system</strong>
              <button onClick={() => setMenu(null)}>
                <span>
                  {mineral.name} · {mineral.type}
                </span>
                <Check size={16} />
              </button>
              {["Gold", "Lithium", "Nickel"].map((m) => (
                <button key={m} disabled>
                  {m}
                  <small>Upcoming</small>
                </button>
              ))}
            </div>
          )}
        </div>
        <div className="search ml-auto flex items-center gap-3 relative">
          <Search size={17} />
          <input
            ref={input}
            value={query}
            aria-label="Search deposits or countries"
            placeholder="Search deposits or countries…"
            onFocus={() => setMenu("search")}
            onClick={() => setMenu("search")}
            onChange={(e) => {
              setQuery(e.target.value);
              setIndex(0);
              setMenu("search");
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && results[index]) choose(results[index]);
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault();
                const i = Math.max(
                  0,
                  Math.min(results.length - 1, index + (e.key === "ArrowDown" ? 1 : -1)),
                );
                setIndex(i);
                document.getElementById("result-" + i)?.scrollIntoView({ block: "nearest" });
              }
            }}
          />
          {query ? (
            <button
              aria-label="Clear search"
              onClick={() => {
                setQuery("");
                input.current?.focus();
              }}
            >
              <X size={15} />
            </button>
          ) : (
            <kbd>/</kbd>
          )}
          {menu === "search" && (
            <div className="popover panel results">
              <strong>
                {term
                  ? results.length
                    ? number(results.length) + " results"
                    : "No matching sites"
                  : "Search all USGS sites by name or country"}
              </strong>
              {results.map((site, i) => (
                <button
                  id={"result-" + i}
                  key={site.deposit_id}
                  className={index === i ? "focused" : ""}
                  onClick={() => choose(site)}
                >
                  <MapPin size={15} />
                  <span>{site.name}</span>
                  <small>{site.country}</small>
                </button>
              ))}
            </div>
          )}
        </div>
        {orbit ? (
          <button
            className="analyze-button orbit-action"
            aria-label="Reset orbit"
            title="Reset orbit"
            onClick={orbit}
          >
            <Orbit size={16} />
            <span>Reset orbit</span>
          </button>
        ) : (
          <button
            className="analyze-button flex items-center gap-2"
            aria-label="Analyze Region"
            aria-pressed={drawing}
            title="Analyze Region"
            onClick={() => {
              setMenu(null);
              onDraw();
            }}
          >
            <Pentagon size={16} />
            <span>Analyze Region</span>
          </button>
        )}
        <div className="relative">
          <button
            className="icon"
            title="Map settings"
            aria-label="Map settings"
            aria-expanded={menu === "display"}
            onClick={() => open("display")}
          >
            <SlidersHorizontal />
          </button>
          {menu === "display" && (
            <div className="popover panel settings">
              <strong>Map settings</strong>
              <label>
                Boundaries & labels
                <input type="checkbox" checked={labels} onChange={() => setLabels(!labels)} />
              </label>
              {!orbit &&
                categories.map((c) => (
                  <label key={c.id}>
                    {c.label}
                    <input
                      type="checkbox"
                      checked={!hidden.includes(c.id)}
                      onChange={() => toggle(c.id)}
                    />
                  </label>
                ))}
            </div>
          )}
        </div>
        <ShareTools {...share} onOpen={() => setMenu(null)} />
      </header>
      {orbit ? (
        <nav className="landmarks" aria-label="Geological reference sites">
          <strong>Reference sites</strong>
          {["Escondida", "Grasberg", "Antamina", "Bingham Canyon", "Sar Cheshmeh"].map((name) => {
            const site = sites.find((s) => s.name === name);
            return (
              site && (
                <button
                  key={name}
                  aria-pressed={landmark === site.deposit_id}
                  onClick={() => onSelect(site)}
                >
                  {name} <small>{site.country === "United States" ? "USA" : site.country}</small>
                </button>
              )
            );
          })}
        </nav>
      ) : (
        <div className="subbar flex items-center justify-between">
          <div className="telemetry flex items-center">
            <i className="live" />
            {landCells ? (
              <>
                <span>
                  <b>{number(landCells)}</b> land cells
                </span>
                <em>·</em>
                <span>Sites hidden</span>
              </>
            ) : (
              <>
                <span>
                  <b>{number(visible)}</b> sites visible
                </span>
                <em>·</em>
                <span>
                  <b>{countries}</b> countries
                </span>
              </>
            )}
            <span className="h3-chip numeric flex items-center gap-1">
              <Hexagon size={12} /> H3-R4
            </span>
          </div>
          <nav className="jumps flex items-center" aria-label="Quick jump">
            {presets.map(([label, key]) => (
              <button key={label} onClick={() => onJump(key)} aria-pressed={active === key}>
                {key === "" && <Earth size={14} />}
                {label}
              </button>
            ))}
          </nav>
        </div>
      )}
    </>
  );
}
