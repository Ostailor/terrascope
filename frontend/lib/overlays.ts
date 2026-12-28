import type { ImageryLayer, PolylineCollection, Viewer } from "cesium";
import type { Coordinate, Layer } from "./analysis";

const PLATE_COLORS = {
  convergent: "#ff615d",
  divergent: "#34dbf8",
  transform: "#b28aff",
  other: "#b7c4d7",
};

type PlateSegment = {
  properties: { boundary_type: keyof typeof PLATE_COLORS };
  geometry: { type: "LineString"; coordinates: Coordinate[] };
};

export function glow(color: string, power = 0.19) {
  const C = window.Cesium;
  return C.Material.fromType(C.Material.PolylineGlowType, {
    color: C.Color.fromCssColorString(color),
    glowPower: power,
    taperPower: 1,
  });
}

function plateLines(features: PlateSegment[], layer: Layer) {
  const C = window.Cesium;
  const lines = new C.PolylineCollection();
  const colors = { ...PLATE_COLORS };
  for (const kind of Object.keys(colors) as (keyof typeof colors)[]) {
    const stop = layer.legend_stops.find(({ label }) => label.toLowerCase().startsWith(kind));
    if (stop) colors[kind] = stop.color;
  }
  for (const { geometry, properties } of features) {
    const kind = properties.boundary_type;
    // The simplified source is already split at the antimeridian. Subdivide
    // long chords so none of the segments disappear beneath the ellipsoid.
    const positions = C.Cartesian3.fromDegreesArray(geometry.coordinates.flat());
    lines.add({
      positions: C.PolylinePipeline.generateCartesianArc({
        positions,
        granularity: C.Math.toRadians(0.6),
        height: 240,
      }),
      width: kind === "convergent" ? 7 : 5,
      material: glow(colors[kind] ?? colors.other),
    });
  }
  return lines;
}

export function createOverlays(
  viewer: Viewer,
  reference: ImageryLayer,
  warn: (message: string) => void,
  pending: (loading: boolean) => void,
) {
  const C = window.Cesium;
  const { scene, imageryLayers } = viewer;
  const cache = new Map<string, ImageryLayer>();
  const loading = new Map<string, Promise<void>>();
  const compact = matchMedia("(max-width: 980px)").matches;
  let plateRequest: AbortController | undefined;
  let disposed = false;
  let active = "";
  let opacity = 0;
  let prefetchTimer = 0;
  let plates: PolylineCollection | undefined;
  let plateUrl = "";

  function load(url: string) {
    if (cache.has(url)) return Promise.resolve();
    const inflight = loading.get(url);
    if (inflight) return inflight;
    const request = C.SingleTileImageryProvider.fromUrl(url, { rectangle: C.Rectangle.MAX_VALUE })
      .then((provider) => {
        if (disposed) return;
        const layer = new C.ImageryLayer(provider, { alpha: url === active ? opacity : 0 });
        imageryLayers.add(layer, imageryLayers.indexOf(reference));
        cache.set(url, layer);
        // On small devices bound texture memory and rely on the HTTP cache.
        if (compact && cache.size > 3) {
          const oldest = [...cache.keys()].find((key) => key !== active)!;
          imageryLayers.remove(cache.get(oldest)!);
          cache.delete(oldest);
        }
        scene.requestRender();
      })
      .catch(() => {
        if (!disposed && active === url) warn("This map layer is unavailable. Please retry.");
      })
      .finally(() => {
        loading.delete(url);
        if (!disposed && active === url) pending(false);
      });
    loading.set(url, request);
    return request;
  }

  function preload(layers: Layer[]) {
    clearTimeout(prefetchTimer);
    if (compact) return;
    // Stagger uploads behind the first Earth render. Cesium skips layers
    // with alpha=0 in the globe shader, while retaining the prepared tiles.
    const queue = layers.filter((layer) => layer.id !== "tectonics").map((layer) => layer.url);
    function next() {
      const url = queue.shift();
      if (!url || disposed) return;
      void load(url).then(() => {
        if (!disposed) prefetchTimer = window.setTimeout(next, 180);
      });
    }
    prefetchTimer = window.setTimeout(next, 650);
  }

  function raster(layer: Layer | null, alpha: number) {
    const url = layer?.url ?? "";
    if (active !== url) {
      const previous = cache.get(active);
      if (previous) previous.alpha = 0;
      active = url;
    }
    opacity = alpha;
    const current = cache.get(url);
    if (current) current.alpha = opacity;
    pending(Boolean(url && !current));
    if (url && !current) void load(url);
    scene.requestRender();
  }

  async function tectonics(layer: Layer | undefined, enabled: boolean) {
    const url = layer?.url ?? "";
    plateRequest?.abort();
    if (plateUrl !== url && plates) {
      scene.primitives.remove(plates);
      plates = undefined;
    }
    plateUrl = url;
    if (plates) {
      plates.show = enabled;
      scene.requestRender();
      return;
    }
    if (!layer || !enabled) return;
    const controller = new AbortController();
    plateRequest = controller;
    try {
      const response = await fetch(url, { signal: controller.signal });
      if (!response.ok) throw new Error("Missing plate boundaries");
      const { features } = (await response.json()) as { features: PlateSegment[] };
      if (disposed || controller.signal.aborted) return;
      plates = scene.primitives.add(plateLines(features, layer));
      scene.requestRender();
    } catch {
      if (!disposed && !controller.signal.aborted)
        warn("Tectonic boundaries are unavailable. Please retry.");
    }
  }

  return {
    raster,
    preload,
    tectonics,
    destroy() {
      disposed = true;
      plateRequest?.abort();
      clearTimeout(prefetchTimer);
      // Viewer.destroy owns all attached imagery and primitives.
    },
  };
}
