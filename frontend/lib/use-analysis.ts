import { useCallback, useEffect, useState, useRef } from "react";
import { mineral } from "./data";
import type { Coordinate, Model, Ocean, PointAnalysis, PolygonAnalysis } from "./analysis";

type Query = { point: Coordinate } | { polygon: Coordinate[] } | { h3: string };
type AnalysisResponse = PointAnalysis | Ocean | PolygonAnalysis;

async function analyze(query: Query, model: Model, signal: AbortSignal): Promise<AnalysisResponse> {
  const scope = { mineral: mineral.id, model };
  let res: Response;
  if ("h3" in query) {
    // Resolve arbitrary H3 links against the published grid rather than a second client-side dataset.
    const cell = await fetch(
      "/api/similarity/cell/" + encodeURIComponent(query.h3) + "?k=1&mineral=" + mineral.id,
      { signal },
    );
    if (!cell.ok) throw new Error("This cell is unavailable in the land grid.");
    const {
      query_cell: { lon, lat },
    } = await cell.json();
    query = { point: [lon, lat] };
  }
  if ("point" in query) {
    const [lon, lat] = query.point;
    const params = new URLSearchParams({ ...scope, lat: String(lat), lon: String(lon) });
    res = await fetch("/api/analyze/point?" + params, { signal });
  } else {
    res = await fetch("/api/analyze/polygon", {
      method: "POST",
      signal,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...scope, coordinates: query.polygon }),
    });
  }
  if (!res.ok) {
    const err = await res.json().catch(() => null);
    throw new Error(
      typeof err?.detail === "string"
        ? err.detail
        : "Analysis unavailable. Try a smaller region or retry.",
    );
  }
  return res.json();
}

export function useAnalysis(
  model: Model,
  onFocus: (point: PointAnalysis) => void,
  onRegion: (vertices: Coordinate[]) => void,
) {
  const framed = useRef<Query | undefined>(undefined);
  const [query, setQuery] = useState<Query>();
  const [report, setReport] = useState<PointAnalysis | PolygonAnalysis>();
  const [parent, setParent] = useState<Coordinate[]>();
  const [drawing, setDrawing] = useState(false);
  const [vertices, setVertices] = useState<Coordinate[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const clear = useCallback(() => {
    setQuery(undefined);
    setReport(undefined);
    setParent(undefined);
    setDrawing(false);
    setVertices([]);
    setError("");
    setBusy(false);
  }, []);
  const start = useCallback(() => {
    clear();
    setDrawing(true);
  }, [clear]);
  const onVertex = useCallback((p: Coordinate) => {
    setError("");
    setVertices((old) => {
      if (old.length >= 512) return old;
      const last = old.at(-1);
      if (last && Math.hypot(p[0] - last[0], p[1] - last[1]) < 1e-6) return old;
      return [...old, p];
    });
  }, []);
  const undo = useCallback(() => {
    setVertices((v) => v.slice(0, -1));
    setError("");
  }, []);
  const finish = useCallback(() => {
    if (!drawing || vertices.length < 3) return;
    setDrawing(false);
    setError("");
    setQuery({ polygon: vertices });
  }, [drawing, vertices]);
  const inspect = useCallback(
    (point: Coordinate, fromRegion = false) => {
      if (fromRegion) setParent(vertices);
      else setParent(undefined);
      setDrawing(false);
      setVertices([]);
      setReport(undefined);
      setError("");
      setQuery({ point });
    },
    [vertices],
  );
  const inspectCell = useCallback(
    (h3: string) => {
      clear();
      setQuery({ h3 });
    },
    [clear],
  );
  const goBack = useCallback(() => {
    if (!parent) return;
    setVertices(parent);
    setQuery({ polygon: parent });
    setReport(undefined);
    setParent(undefined);
  }, [parent]);

  useEffect(() => {
    if (!query) return;
    const abort = new AbortController();
    setBusy(true);
    analyze(query, model, abort.signal)
      .then((data) => {
        if (abort.signal.aborted) return;
        if ("on_land" in data) {
          if (!data.on_land) {
            setReport(undefined);
            setQuery(undefined);
            setError("Outside the land grid. Select a point on land.");
            return;
          }
          if (framed.current !== query) onFocus(data);
        } else if ("polygon" in query && framed.current !== query) {
          onRegion(query.polygon);
        }
        framed.current = query;
        setReport(data);
      })
      .catch((err) => {
        if (abort.signal.aborted) return;
        setReport(undefined);
        setQuery(undefined);
        setError(err.message || "Analysis unavailable.");
        if ("polygon" in query) setDrawing(true);
      })
      .finally(() => {
        if (!abort.signal.aborted) setBusy(false);
      });
    return () => abort.abort();
  }, [query, model, onFocus, onRegion]);

  useEffect(() => {
    if (!error || drawing) return;
    const timer = setTimeout(() => setError(""), 4500);
    return () => clearTimeout(timer);
  }, [error, drawing]);

  useEffect(() => {
    if (!drawing) return;
    function key(e: KeyboardEvent) {
      if (e.defaultPrevented || document.querySelector("dialog[open]")) return;
      if (e.key === "Escape") clear();
      if (e.target instanceof HTMLInputElement) return;
      if (e.key === "Enter") finish();
      if (e.key === "Backspace") {
        e.preventDefault();
        undo();
      }
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [drawing, clear, finish, undo]);

  return {
    report,
    drawing,
    vertices,
    start,
    clear,
    onVertex,
    finish,
    inspect,
    inspectCell,
    requestedCell: query && "h3" in query ? query.h3 : undefined,
    undo,
    error,
    busy,
    parent,
    goBack,
  };
}
