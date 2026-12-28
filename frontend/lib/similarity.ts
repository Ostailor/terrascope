import type { Cartesian2, Color, Label, PointPrimitive, Polyline, Viewer } from "cesium";
import type { SimilarityMapState } from "./analogs";
import type { Target } from "./data";
import { glow } from "./overlays";
import { polygonInstance } from "./selection";

type Orbit = Extract<Target, { kind: "orbit" }>;
type Location = { lon: number; lat: number };
type Results = NonNullable<SimilarityMapState["result"]>;
type Match = Results["analogs"][number];

const RAD = Math.PI / 180;
const SOURCE = "#22D3EE";
const KNOWN = "#F59E0B";
const UNEXPLORED = "#34D399";

// Resolve the great-circle path by its initial bearing, which avoids linear
// interpolation across ±180° and divisions by sin(angle) near antipodes.
function route(a: Location, b: Location) {
  const phi = a.lat * RAD,
    theta = b.lat * RAD,
    d = (b.lon - a.lon) * RAD;
  const east = Math.sin(d) * Math.cos(theta);
  const north = Math.cos(phi) * Math.sin(theta) - Math.sin(phi) * Math.cos(theta) * Math.cos(d);
  const dot = Math.sin(phi) * Math.sin(theta) + Math.cos(phi) * Math.cos(theta) * Math.cos(d);
  return { bearing: Math.atan2(east, north), angle: Math.atan2(Math.hypot(east, north), dot) };
}

function advance(start: Location, bearing: number, angle: number) {
  const phi = start.lat * RAD;
  const x = Math.cos(angle) * Math.cos(phi) - Math.sin(angle) * Math.sin(phi) * Math.cos(bearing);
  const y = Math.sin(angle) * Math.sin(bearing);
  const z = Math.cos(angle) * Math.sin(phi) + Math.sin(angle) * Math.cos(phi) * Math.cos(bearing);
  return { lon: start.lon + Math.atan2(y, x) / RAD, lat: Math.atan2(z, Math.hypot(x, y)) / RAD };
}

function arcPoint(source: Location, angle: number, bearing: number, t: number) {
  // A square-root height scale keeps shorter links distinct at orbital zoom.
  const peak = Math.min(1_650_000, Math.sqrt(angle) * 1_500_000);
  const p = advance(source, bearing, t * angle);
  return window.Cesium.Cartesian3.fromDegrees(p.lon, p.lat, 450 + 4 * peak * t * (1 - t));
}

export function orbitalArc(source: Location, target: Location) {
  const { angle, bearing } = route(source, target);
  const steps = Math.max(32, Math.ceil(angle / RAD));
  return Array.from({ length: steps + 1 }, (_, i) => arcPoint(source, angle, bearing, i / steps));
}

export function orbitDestination(target: Orbit, globalHeight: number) {
  const C = window.Cesium;
  const points = target.destinations.map(([lon, lat]) => ({
    lon,
    lat,
    ...route(target, { lon, lat }),
  }));
  // Invert the sphere projection used by globalHeight, then fit elevated
  // paths too. Long routes may pass above the limb into the dock/header.
  const radius = C.Ellipsoid.WGS84.maximumRadius;
  const focalRatio = Math.sqrt((1 + globalHeight / radius) ** 2 - 1);
  // In a two-cell comparison, short connections need a regional
  // view. Offset perpendicular to the route so the arc is visible.
  if (points.length === 1 && points[0].angle < 45 * RAD) {
    const { angle, bearing } = points[0];
    const middle = advance(target, bearing, angle / 2);
    const offset = advance(middle, bearing + Math.PI / 2, Math.min(angle * 0.21, 0.1));
    const height = Math.max(650_000, radius * angle * focalRatio * 0.91, Math.sqrt(angle) * 3_500_000);
    return C.Cartesian3.fromDegrees(offset.lon, offset.lat, Math.min(height, globalHeight));
  }
  const samples = points.flatMap(({ angle, bearing }) =>
    Array.from({ length: 19 }, (_, i) => arcPoint(target, angle, bearing, (i + 1) / 20)),
  );
  function fitHeight(center: Location) {
    const normal = C.Cartesian3.fromDegrees(center.lon, center.lat, 0, C.Ellipsoid.UNIT_SPHERE);
    const east = C.Cartesian3.fromDegrees(center.lon + 90, 0, 0, C.Ellipsoid.UNIT_SPHERE);
    const north = C.Cartesian3.cross(normal, east, new C.Cartesian3());
    let min = globalHeight * 1.04;
    for (const p of samples) {
      const rise = Math.abs(C.Cartesian3.dot(north, p)) * focalRatio;
      min = Math.max(min, C.Cartesian3.dot(normal, p) + rise * 1.04 - radius);
    }
    return min;
  }
  let best: Location = target;
  // Oblique viewing makes elevation on the arcs legible. Search a small
  // spherical cap around the query for a view showing many near-side matches.
  if (points.length === 1 && points[0].angle > 75 * RAD) {
    const { angle, bearing } = points[0];
    best = advance(target, bearing, Math.min(angle / 2, 62 * RAD));
  } else if (points.length) {
    const horizon = radius / (radius + globalHeight);
    let high = -Infinity;
    for (const offset of [27, 40, 53]) {
      for (let angle = 0; angle < 360; angle += 15) {
        const candidate = advance(target, angle * RAD, offset * RAD);
        const east = C.Cartesian3.fromDegrees(candidate.lon + 90, 0, 0, C.Ellipsoid.UNIT_SPHERE);
        const bias =
          samples.reduce((sum, p) => sum + C.Cartesian3.dot(p, east), 0) / (radius * samples.length);
        let score =
          -0.01 * Math.abs(offset - 32) -
          3 * (fitHeight(candidate) / globalHeight - 1) -
          Math.abs(bias) -
          0.02 * Math.max(0, Math.abs(candidate.lat) - 65);
        for (const point of points) {
          const { angle: distance } = route(candidate, point);
          const visible = Math.min(1, Math.max(0, (Math.cos(distance) - horizon) * 4));
          // Seen side-on, even several links along the same arc of crust
          // form separate parabolas rather than a single straight line.
          score += visible * (1 + 0.12 * Math.abs(Math.sin(point.bearing - angle * RAD)));
        }
        if (score > high) {
          high = score;
          best = candidate;
        }
      }
    }
  }
  return C.Cartesian3.fromDegrees(best.lon, best.lat, fitHeight(best));
}

type Connection = {
  match: Match;
  color: Color;
  line: Polyline;
  dot: PointPrimitive;
  halo: PointPrimitive;
  outline: Polyline;
  label: Label;
};

export function createSimilarity(viewer: Viewer) {
  const C = window.Cesium;
  const scene = viewer.scene;
  const group = scene.primitives.add(new C.PrimitiveCollection());
  const routes = new Map<string, Connection>();
  let state: SimilarityMapState | null = null;
  let hover: string | null = null;
  let focused: string | null = null;

  function draw(result: Results) {
    const { query_cell: query, analogs } = result;
    const lines = group.add(new C.PolylineCollection());
    const points = group.add(new C.PointPrimitiveCollection());
    const labels = group.add(new C.LabelCollection({ scene }));
    const polygons = [];
    const reference = result.query_deposit?.name ?? query.country_name ?? "Reference";
    for (const cell of [...analogs, query]) {
      const id = cell.h3_index;
      const source = id === query.h3_index;
      const hex = source ? SOURCE : cell.unexplored ? UNEXPLORED : KNOWN;
      const color = C.Color.fromCssColorString(hex);
      const vertices = C.Cartesian3.fromDegreesArray(cell.boundary.flat());
      const footprint = polygonInstance(vertices, color.withAlpha(source ? 0.48 : 0.36), 200, id);
      if (footprint) polygons.push(footprint);
      const outline = lines.add({
        id,
        positions: [...cell.boundary, cell.boundary[0]].map(([lon, lat]) =>
          C.Cartesian3.fromDegrees(lon, lat, 320),
        ),
        width: source ? 12 : 7,
        material: glow(hex, 0.21),
      });
      const position = C.Cartesian3.fromDegrees(cell.lon, cell.lat, 520);
      const halo = points.add({
        id,
        position,
        pixelSize: source ? 33 : 21,
        color: color.withAlpha(0.24),
        outlineColor: color,
        outlineWidth: source ? 1.7 : 0,
      });
      const dot = points.add({
        id,
        position,
        pixelSize: source ? 13 : 8,
        color,
        outlineWidth: source ? 2 : 1.15,
        outlineColor: C.Color.WHITE.withAlpha(0.95),
      });
      const label = labels.add({
        id,
        position,
        show: source,
        text: source
          ? reference
          : ("rank" in cell && cell.rank != null ? "#" + cell.rank + " · " : "") +
            (cell.top_site_name ?? cell.country_name ?? id),
        horizontalOrigin: C.HorizontalOrigin.CENTER,
        verticalOrigin: C.VerticalOrigin.CENTER,
        pixelOffset: new C.Cartesian2(0, source ? 33 : -31),
        showBackground: true,
        backgroundColor: C.Color.fromCssColorString("#06101D").withAlpha(0.9),
        backgroundPadding: new C.Cartesian2(9, 5),
        fillColor: color,
        font: "600 13px sans-serif",
      });
      if ("rank" in cell) {
        const line = lines.add({
          id,
          positions: orbitalArc(query, cell),
          width: 7,
          material: glow(hex, 0.14),
        });
        routes.set(id, { match: cell, color, line, dot, halo, outline, label });
      }
    }
    group.add(
      new C.Primitive({
        geometryInstances: polygons,
        appearance: new C.PerInstanceColorAppearance({ flat: true, translucent: true }),
        asynchronous: false,
      }),
    );
  }

  function highlight(force = false) {
    const active = hover ?? state?.hovered ?? state?.selected ?? null;
    if (active === focused && !force) return;
    focused = active;
    for (const [id, link] of routes) {
      const enabled = id === active;
      const baseAlpha = 0.25 + 0.55 * Math.max(0, link.match.cosine_similarity);
      link.line.material.uniforms.color = link.color.withAlpha(
        enabled ? 1 : active ? baseAlpha * 0.31 : baseAlpha,
      );
      link.line.width = enabled ? 14 : 7;
      link.line.material.uniforms.glowPower = enabled ? 0.22 : 0.14;
      link.outline.width = enabled ? 13 : 7;
      link.dot.pixelSize = enabled ? 12 : 8;
      link.halo.pixelSize = enabled ? 29 : 21;
      link.halo.outlineWidth = enabled ? 1.5 : 0;
      link.label.show = enabled;
    }
    scene.requestRender();
  }

  function update(next: SimilarityMapState | null) {
    const changed = state?.result !== next?.result;
    state = next;
    if (changed) {
      hover = null;
      group.removeAll();
      routes.clear();
      if (next?.result) draw(next.result);
    }
    highlight(changed);
  }

  function pick(position: Cartesian2) {
    if (!state?.result) return;
    // Arc, marker, label, and the exact cell footprint carry the same H3 ID.
    return routes.get(scene.pick(position, 3, 3)?.id)?.match;
  }

  return {
    get active() {
      return state !== null;
    },
    update,
    pick,
    hover(id: string | null) {
      hover = id;
      highlight();
    },
  };
}
