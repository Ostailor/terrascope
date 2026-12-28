import type { Mode } from "@/lib/analysis";
import { useEffect, useState, useRef } from "react";
import {
  BrainCircuit,
  ChartSpline,
  Crosshair,
  Fingerprint,
  History,
  Layers3,
  MapPinned,
  Pause,
  Play,
  X,
} from "lucide-react";

const overlays = [
  { name: "AI Predictions", id: "predictions", Icon: BrainCircuit },
  { name: "Geological Layers", id: "geology", Icon: Layers3 },
  { name: "Model Uncertainty", id: "uncertainty", Icon: ChartSpline },
  { name: "Blind Challenge", id: "blind", Icon: Crosshair },
  { name: "Similar Locations", id: "similarity", Icon: Fingerprint },
] as const;

type Props = {
  mode: Mode;
  changeMode: (mode: Mode) => void;
  years: number[];
  year: number | null;
  setYear: (year: number | null) => void;
  undated: boolean;
  setUndated: (v: boolean) => void;
  datedCount: number;
  playing: boolean;
  setPlaying: (v: boolean) => void;
};

export default function Dock({
  mode,
  changeMode,
  years,
  year,
  setYear,
  undated,
  setUndated,
  datedCount,
  playing,
  setPlaying,
}: Props) {
  const nav = useRef<HTMLElement>(null);
  useEffect(() => {
    nav.current
      ?.querySelector<HTMLElement>("[aria-pressed=true]")
      ?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [mode]);
  const [speed, setSpeed] = useState(1);
  const first = years[0];
  const last = years.at(-1)!;
  useEffect(() => {
    if (!playing || year === null) return;
    const next = years.find((y) => y > year);
    if (!next) {
      setPlaying(false);
      return;
    }
    const timer = setTimeout(() => setYear(next), 400 / speed);
    return () => clearTimeout(timer);
  }, [year, years, setYear, playing, setPlaying, speed]);

  function stop() {
    changeMode("history");
  }
  return (
    <>
      {year !== null && (
        <section className="timeline panel">
          <div className="flex items-center gap-3">
            <button
              aria-label={playing ? "Pause" : "Play"}
              className="play"
              onClick={() => {
                if (!playing && year === last) setYear(first);
                setPlaying(!playing);
              }}
            >
              {playing ? <Pause /> : <Play />}
            </button>
            <b className="numeric">{year}</b>
            <input
              type="range"
              min={first}
              max={last}
              value={year}
              aria-label="Discovery year"
              onChange={(e) => {
                setPlaying(false);
                setYear(Number(e.target.value));
              }}
            />
            <button
              className="speed numeric"
              aria-label="Change playback speed"
              onClick={() => setSpeed(speed === 4 ? 1 : speed * 2)}
            >
              {speed}×
            </button>
            <button className="icon" aria-label="Close timeline" onClick={stop}>
              <X />
            </button>
          </div>
          <div className="timeline-caption flex items-center justify-between gap-2">
            <span>
              {first}–{last} · {datedCount} dated sites ·{" "}
              <a href="https://doi.org/10.3133/ofr20081155" target="_blank" rel="noreferrer">
                USGS 2008
              </a>
            </span>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={undated} onChange={() => setUndated(!undated)} />
              Include undated
            </label>
          </div>
        </section>
      )}
      <nav ref={nav} className="dock panel" aria-label="Exploration modes">
        <button aria-pressed={mode === "history"} onClick={stop}>
          <MapPinned />
          <span>Historical Discoveries</span>
        </button>
        <button
          aria-pressed={mode === "timeline"}
          disabled={!years.length}
          onClick={() => changeMode("timeline")}
        >
          <History />
          <span>Discovery Timeline</span>
        </button>
        {overlays.map(({ name, id, Icon }) => (
          <button key={id} aria-pressed={mode === id} onClick={() => changeMode(id)}>
            <Icon />
            <span>{name}</span>
          </button>
        ))}
      </nav>
    </>
  );
}
