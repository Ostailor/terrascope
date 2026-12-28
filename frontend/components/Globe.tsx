import Script from "next/script";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createScene, type GlobeEvents } from "@/lib/scene";
import type { Site, View } from "@/lib/data";
import type { Cell, Coordinate, Layer } from "@/lib/analysis";
import type { SimilarityMapState } from "@/lib/analogs";
import type { BlindMapState } from "@/lib/blind";

type Props = GlobeEvents & {
  similarity: SimilarityMapState | null;
  blind: BlindMapState | null;
  sites: Site[];
  visible: Set<string>;
  selected: string;
  labels: boolean;
  view: View;
  layers: Layer[];
  layer: Layer | null;
  opacity: number;
  tectonics: boolean;
  drawing: boolean;
  vertices: Coordinate[];
  highlight: Cell | null;
  cells: Cell[];
};

export default function Globe(props: Props) {
  const {
    similarity,
    blind,
    sites,
    visible,
    selected,
    labels,
    view,
    layers,
    layer,
    opacity,
    tectonics,
    drawing,
    vertices,
    highlight,
    cells,
  } = props;
  const host = useRef<HTMLDivElement>(null);
  const credits = useRef<HTMLDivElement>(null);
  const tip = useRef<HTMLDivElement>(null);
  const telemetry = useRef<HTMLSpanElement>(null);
  const scene = useRef<ReturnType<typeof createScene> | null>(null);
  const events = useRef<GlobeEvents>(props);
  const [loaded, setLoaded] = useState(false);
  const [pending, setPending] = useState(false);
  const [progress, setProgress] = useState(false);
  const [error, setError] = useState("");

  // Preserve camera and GPU resources while changing modes and callbacks.
  useLayoutEffect(() => {
    events.current = props;
  });
  useEffect(() => {
    if (!pending) {
      setProgress(false);
      return;
    }
    const timer = window.setTimeout(() => setProgress(true), 150);
    return () => clearTimeout(timer);
  }, [pending]);

  useEffect(() => {
    if (!loaded) return;
    try {
      window.CESIUM_BASE_URL = "/cesium";
      const current = createScene(
        host.current!,
        credits.current!,
        sites,
        {
          onSelect: (site) => events.current.onSelect(site),
          onPoint: (point) => events.current.onPoint(point),
          onVertex: (point) => events.current.onVertex(point),
          onFinish: () => events.current.onFinish(),
          onAnalog: (cell) => events.current.onAnalog(cell),
          onBlindPick: (cell, site) => events.current.onBlindPick(cell, site),
        },
        tip.current!,
        telemetry.current!,
        setError,
        setPending,
      );
      scene.current = current;
      return () => {
        current.destroy();
        scene.current = null;
      };
    } catch (err) {
      console.error(err);
      setError("Could not initialize the globe. Enable WebGL 2 and reload.");
    }
  }, [loaded, sites]);
  useEffect(() => scene.current?.similarity(similarity), [similarity, loaded, sites]);
  useEffect(() => scene.current?.blind(blind), [blind, loaded, sites]);
  useEffect(() => scene.current?.filter(visible), [visible, loaded, sites]);
  useEffect(() => scene.current?.select(selected), [selected, loaded, sites]);
  useEffect(() => scene.current?.labels(labels), [labels, loaded, sites]);
  useEffect(() => scene.current?.move(view), [view, loaded, sites]);
  useEffect(() => scene.current?.overlays.preload(layers), [layers, loaded, sites]);
  useEffect(() => scene.current?.overlays.raster(layer, opacity), [layer, opacity, loaded, sites]);
  useEffect(() => {
    void scene.current?.overlays.tectonics(
      layers.find((entry) => entry.id === "tectonics"),
      tectonics,
    );
  }, [layers, tectonics, loaded, sites]);
  useEffect(() => scene.current?.selection.cells(cells), [cells, loaded, sites]);
  const focus = blind
    ? (blind.region?.cells.find((cell) => cell.h3_index === blind.selectedCell) ?? null)
    : highlight;
  useEffect(() => scene.current?.selection.highlight(focus), [focus, loaded, sites]);
  useEffect(() => scene.current?.sketch(vertices, drawing), [vertices, drawing, loaded, sites]);
  return (
    <>
      <Script
        src="/cesium/Cesium.js"
        onReady={() => setLoaded(true)}
        onError={() => setError("Cesium assets unavailable. Run npm ci and reload.")}
      />
      <div className="world absolute" ref={host} aria-label="Interactive 3D globe" />
      <div className="credits" ref={credits} />
      <span className="location numeric" ref={telemetry} />
      <div className="map-tip panel" hidden ref={tip} />
      {progress && pending && (
        <div className="layer-loading panel" role="status">
          Loading {layer?.title}…
        </div>
      )}
      {error && (
        <div role="alert" className="notice panel">
          {error}
          <button onClick={() => setError("")}>Dismiss</button>
        </div>
      )}
    </>
  );
}
