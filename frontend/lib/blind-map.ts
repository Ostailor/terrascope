import type {
  Cartesian2,
  PointPrimitive,
  PointPrimitiveCollection,
  Viewer,
  PerspectiveFrustum,
} from "cesium";
import type { Target } from "./data";
import type { Coordinate } from "./analysis";
import type { BlindCell, BlindMapState, BlindSite } from "./blind";
import { regionMesh } from "./selection";

// Fit a nadir view into the visible canvas, leaving room for the two HUD
// bars and the drawer. Account for Earth curvature for the wide Pacific box.
export function blindDestination(
  viewer: Viewer,
  target: Extract<Target, { kind: "blind" }>,
  cells?: BlindCell[],
) {
  const C = window.Cesium;
  const [west, south, east, north] = target.bbox;
  const span = (east - west + 360) % 360;
  // A bounding-box center can lie far offshore for narrow continental arcs
  // with distant islands. Keep the arc in view without cropping the islands.
  const lon = span < (north - south) * 1.25 ? target.lon : west + span / 2;
  const lat = (north + south) / 2;
  const phi = C.Math.toRadians(lat);
  const { clientHeight: h, clientWidth: w } = viewer.canvas;
  const focal = h / (2 * Math.tan((viewer.camera.frustum as PerspectiveFrustum).fovy! / 2));
  const halfHeight = Math.max(100, (h - 310) / 2);
  const halfWidth = Math.max(130, window.innerWidth - w / 2 - 95);
  let height = 0;
  function fit([x, y]: Coordinate) {
    const p = C.Math.toRadians(y);
    const delta = C.Math.toRadians(x - lon);
    const dx = Math.cos(p) * Math.sin(delta);
    const dy = Math.cos(phi) * Math.sin(p) - Math.sin(phi) * Math.cos(p) * Math.cos(delta);
    const z = Math.sin(phi) * Math.sin(p) + Math.cos(phi) * Math.cos(p) * Math.cos(delta);
    height = Math.max(
      height,
      Math.max(Math.abs(dx) / halfWidth, Math.abs(dy) / halfHeight) * focal + z - 1,
    );
  }
  if (cells?.length) {
    for (const cell of cells) cell.boundary.forEach(fit);
  } else {
    for (const x of [west, east, lon]) for (const y of [south, north]) fit([x, y]);
  }
  return C.Cartesian3.fromDegrees(lon, lat, 6378137 * height);
}

function palette(hex: string, opacity: number, border: string, borderOpacity: number) {
  const { Color } = window.Cesium;
  return {
    fill: Color.fromCssColorString(hex).withAlpha(opacity),
    edge: Color.fromCssColorString(border).withAlpha(borderOpacity),
  };
}

// Project each local ring onto the tangent plane at the pick. Great-circle
// edges become straight, including for cells cut by the dateline. Test
// whether a ray heading east from the origin crosses an odd number of edges.
export function blindCellAt(cells: BlindCell[], [lon, lat]: Coordinate) {
  const rad = Math.PI / 180;
  const sin = Math.sin(lat * rad),
    cos = Math.cos(lat * rad);
  return cells.find((cell) => {
    // R4 footprints have radii below a degree; wrap longitude before culling.
    const delta = ((cell.lon - lon + 540) % 360) - 180;
    if (Math.abs(cell.lat - lat) > 1 || Math.abs(delta * cos) > 1) return false;
    const ring = cell.boundary.map(([x, y]) => {
      const d = (x - lon) * rad;
      const parallel = Math.cos(d) * Math.cos(y * rad);
      const scale = cos * parallel + sin * Math.sin(y * rad);
      return [
        (Math.sin(d) * Math.cos(y * rad)) / scale,
        (cos * Math.sin(y * rad) - sin * parallel) / scale,
      ];
    });
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [x, y] = ring[i],
        [prevX, prevY] = ring[j];
      const crosses = y > 0 !== prevY > 0;
      if (crosses && x + ((prevX - x) * y) / (y - prevY) > 0) inside = !inside;
    }
    return inside;
  });
}

type Beacon = { site: BlindSite; dot: PointPrimitive; halo: PointPrimitive; size: number; glow: number };
function addBeacon(points: PointPrimitiveCollection, site: BlindSite, budget: number): Beacon {
  const C = window.Cesium;
  const hit = site.top_area_pct <= budget;
  const best = hit && site.top_area_pct <= 5;
  const size = best ? 9 : hit ? 7.5 : 5.5;
  const glow = best ? 26 : hit ? 17 : 9;
  const color = C.Color.fromCssColorString(best ? "#2DD4BF" : hit ? "#34D399" : "#94A3B8");
  const base = {
    id: site.deposit_id,
    position: C.Cartesian3.fromDegrees(site.lon, site.lat, 450),
    scaleByDistance: new C.NearFarScalar(160_000, 1.85, 11_000_000, 0.95),
    show: false,
  };
  const halo = points.add({
    ...base,
    pixelSize: glow,
    color: color.withAlpha(best ? 0.26 : hit ? 0.19 : 0.08),
  });
  const dot = points.add({
    ...base,
    pixelSize: size,
    color,
    outlineColor: C.Color.fromCssColorString(hit ? "#DAFFF0" : "#263549"),
    outlineWidth: hit ? 1.15 : 0.8,
  });
  return { site, dot, halo, size, glow };
}

export function createBlindMap(viewer: Viewer) {
  const C = window.Cesium;
  const scene = viewer.scene;
  const excluded = scene.primitives.add(new C.PrimitiveCollection());
  const heatmap = scene.primitives.add(new C.PrimitiveCollection());
  const markers = scene.primitives.add(new C.PrimitiveCollection());
  const colors = [
    palette("#FEF08A", 1, "#FFFECC", 0.98),
    palette("#FB923C", 0.98, "#FFBF75", 0.79),
    palette("#EA580C", 0.95, "#FF873E", 0.74),
    palette("#9D174D", 0.83, "#F35C79", 0.52),
    palette("#60758C", 0.38, "#A9C5DD", 0.24),
  ];
  const steel = palette("#5886AB", 0.22, "#9BC3E6", 0.48);
  let current: BlindMapState | null = null;
  let shown: BlindCell[] = [];
  let beacons: Beacon[] = [];

  function update(state: BlindMapState | null) {
    const old = current;
    current = state;
    const region = state?.region;
    if (!region || !state) {
      if (old?.region) {
        heatmap.removeAll();
        excluded.removeAll();
        markers.removeAll();
        beacons = [];
        shown = [];
        scene.requestRender();
      }
      return;
    }
    const changed = region !== old?.region;
    const rankChanged = changed || old?.budget !== state.budget;
    if (rankChanged) {
      heatmap.removeAll();
      shown = region.cells.filter((cell) => state.budget === null || cell.top_area_pct <= state.budget);
      regionMesh(heatmap, shown, (cell) => {
        if (cell.in_top_1pct) return colors[0];
        if (cell.in_top_5pct) return colors[1];
        if (cell.in_top_10pct) return colors[2];
        if (cell.in_top_20pct) return colors[3];
        return colors[4];
      });
    }
    if (changed || old?.showBuffer !== state.showBuffer) {
      excluded.removeAll();
      if (state.showBuffer) regionMesh(excluded, region.buffer_preview.cells, () => steel, true);
    }

    // Allocate only on reveal or styling changes. During playback, set show
    // and animate the newest beacons without touching the region geometry.
    if (
      rankChanged ||
      old?.depositsOnly !== state.depositsOnly ||
      (old?.progress === null) !== (state.progress === null)
    ) {
      markers.removeAll();
      beacons = [];
      if (state.progress !== null) {
        const points = markers.add(new C.PointPrimitiveCollection());
        beacons = region.sites
          .filter((s) => !state.depositsOnly || s.status === "deposit")
          .map((s) => addBeacon(points, s, state.budget ?? 10));
      }
    }

    const progress = state.progress ?? 0;
    const visible = Math.floor(progress * beacons.length);
    for (let i = 0; i < beacons.length; i++) {
      const { dot, halo, size, glow, site } = beacons[i];
      const show = i < visible;
      if (dot.show !== show) dot.show = halo.show = show;
      if (i >= visible) continue;
      const selected = site.deposit_id === state.selectedSite;
      const pulse = progress === 1 ? 0 : Math.max(0, 1 - (progress - (i + 1) / beacons.length) * 10);
      dot.pixelSize = selected ? 13 : size * (1 + pulse * 0.7);
      halo.pixelSize = selected ? 29 : glow * (1 + pulse);
      halo.outlineColor = C.Color.WHITE;
      halo.outlineWidth = selected ? 1.4 : 0;
    }
    scene.requestRender();
  }

  const occluder = new C.EllipsoidalOccluder(scene.globe.ellipsoid);
  function nearest(position: Cartesian2) {
    // Use visible dot centers rather than glow radii when markers overlap.
    let best: BlindSite | undefined;
    let distance = Infinity;
    occluder.cameraPosition = viewer.camera.positionWC;
    for (const { dot, site } of beacons) {
      if (!dot.show || !occluder.isPointVisible(dot.position)) continue;
      const p = C.SceneTransforms.worldToWindowCoordinates(scene, dot.position);
      if (!p) continue;
      const d = C.Cartesian2.distance(p, position);
      if (d < distance && d <= Math.max(5, dot.pixelSize)) {
        distance = d;
        best = site;
      }
    }
    return best;
  }

  return {
    get state() {
      return current;
    },
    update,
    nearest,
    get active() {
      return current !== null;
    },
    cellAt: (p: Coordinate) => blindCellAt(shown, p),
  };
}
