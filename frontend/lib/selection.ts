import type { Cartesian3, Color, PrimitiveCollection, Viewer } from "cesium";
import type { Cell, Coordinate } from "./analysis";
import { glow } from "./overlays";

function openRing(points: Coordinate[]) {
  const end = points.at(-1);
  return end && points.length > 1 && end[0] === points[0][0] && end[1] === points[0][1]
    ? points.slice(0, -1)
    : points;
}

function cellColors(percentile: number) {
  const C = window.Cesium;
  const tier = percentile >= 95 ? 3 : percentile >= 85 ? 2 : percentile >= 60 ? 1 : 0;
  const color = C.Color.fromCssColorString(["#6194be", "#e88f5b", "#ff682c", "#ffc339"][tier]);
  return {
    fill: color.withAlpha([0.21, 0.31, 0.43, 0.55][tier]),
    edge: C.Color.lerp(color, C.Color.WHITE, 0.32, new C.Color()).withAlpha(0.72),
  };
}

function mesh(positions: Float64Array, colors: Uint8Array, indices: number[], lines: boolean) {
  const C = window.Cesium;
  const attributes = new C.GeometryAttributes();
  attributes.position = new C.GeometryAttribute({
    componentDatatype: C.ComponentDatatype.DOUBLE,
    componentsPerAttribute: 3,
    values: positions,
  });
  attributes.color = new C.GeometryAttribute({
    componentDatatype: C.ComponentDatatype.UNSIGNED_BYTE,
    componentsPerAttribute: 4,
    normalize: true,
    values: colors,
  });
  const geometry = new C.Geometry({
    attributes,
    primitiveType: lines ? C.PrimitiveType.LINES : C.PrimitiveType.TRIANGLES,
    indices: new Uint32Array(indices),
    boundingSphere: C.BoundingSphere.fromVertices(positions),
  });
  return new C.Primitive({
    geometryInstances: new C.GeometryInstance({ geometry }),
    appearance: new C.PerInstanceColorAppearance({ flat: true, translucent: true }),
    asynchronous: false,
    allowPicking: false,
  });
}

// All returned cell footprints share two indexed meshes. A local triangle fan
// in Earth-fixed coordinates also handles H3 pentagons and ±180° crossings.
type Footprint = { boundary: Coordinate[] };

export function regionMesh<T extends Footprint>(
  group: PrimitiveCollection,
  cells: T[],
  colors: (cell: T) => { fill: Color; edge: Color },
  dashed = false,
) {
  const C = window.Cesium;
  const xyz: number[] = [],
    fills: number[] = [],
    borders: number[] = [];
  const triangles: number[] = [],
    lines: number[] = [];
  function append(p: Cartesian3, fill: Color, edge: Color) {
    xyz.push(p.x, p.y, p.z);
    fills.push(...fill.toBytes());
    borders.push(...edge.toBytes());
  }
  for (const cell of cells) {
    const ring = openRing(cell.boundary);
    if (ring.length < 3) continue;
    const { fill, edge } = colors(cell);
    const vertices = ring.map(([lon, lat]) => C.Cartesian3.fromDegrees(lon, lat, 120));
    const index = xyz.length / 3;
    const center = C.Cartographic.fromCartesian(C.BoundingSphere.fromPoints(vertices).center);
    append(C.Cartesian3.fromRadians(center.longitude, center.latitude, 120), fill, edge);
    vertices.forEach((vertex, i) => {
      append(vertex, fill, edge);
      const a = index + 1 + i,
        b = index + 1 + ((i + 1) % vertices.length);
      triangles.push(index, a, b);
      if (!dashed) lines.push(a, b);
    });
    if (dashed) {
      // Leave a gap at the center of each shared edge. Both incident cells
      // see the same symmetric pattern even when the traversal is reversed.
      vertices.forEach((vertex, i) => {
        const next = vertices[(i + 1) % vertices.length];
        const gap = xyz.length / 3;
        append(C.Cartesian3.lerp(vertex, next, 0.31, new C.Cartesian3()), fill, edge);
        append(C.Cartesian3.lerp(vertex, next, 0.69, new C.Cartesian3()), fill, edge);
        lines.push(index + 1 + i, gap, gap + 1, index + 1 + ((i + 1) % vertices.length));
      });
    }
  }
  if (!triangles.length) return;
  group.add(mesh(new Float64Array(xyz), new Uint8Array(fills), triangles, false));
  group.add(mesh(new Float64Array(xyz), new Uint8Array(borders), lines, true));
}

export function polygonInstance(vertices: Cartesian3[], color: Color, height: number, id?: string) {
  const C = window.Cesium;
  if (vertices.length < 3) return;
  const geometry = C.PolygonGeometry.createGeometry(
    C.PolygonGeometry.fromPositions({
      positions: vertices,
      vertexFormat: C.VertexFormat.POSITION_ONLY,
      height,
      granularity: C.Math.toRadians(0.5),
    }),
  );
  if (!geometry) return;
  return new C.GeometryInstance({
    id,
    geometry,
    attributes: { color: C.ColorGeometryInstanceAttribute.fromColor(color) },
  });
}

function polygon(group: PrimitiveCollection, vertices: Cartesian3[], color: Color, height: number) {
  const C = window.Cesium;
  const instance = polygonInstance(vertices, color, height);
  if (!instance) return;
  group.add(
    new C.Primitive({
      geometryInstances: instance,
      appearance: new C.PerInstanceColorAppearance({ flat: true, translucent: true }),
      asynchronous: false,
      allowPicking: false,
    }),
  );
}

function arc(positions: Cartesian3[]) {
  const C = window.Cesium;
  return C.PolylinePipeline.generateCartesianArc({
    positions,
    height: 260,
    granularity: C.Math.toRadians(0.5),
  });
}

export function createSelection(viewer: Viewer) {
  const C = window.Cesium;
  const { scene } = viewer;
  const region = scene.primitives.add(new C.PrimitiveCollection());
  const point = scene.primitives.add(new C.PrimitiveCollection());
  const sketch = scene.primitives.add(new C.PrimitiveCollection());
  const cursor = scene.primitives.add(new C.PolylineCollection());
  let fixed: Cartesian3[] = [];

  function highlight(cell: Footprint | null) {
    point.removeAll();
    if (cell) {
      const ring = openRing(cell.boundary);
      const vertices = C.Cartesian3.fromDegreesArray(ring.flat());
      if (vertices.length >= 3) {
        polygon(point, vertices, C.Color.fromCssColorString("#ff963d").withAlpha(0.27), 180);
        const outline = point.add(new C.PolylineCollection());
        const positions = arc([...vertices, vertices[0]]);
        outline.add({ positions, width: 12, material: glow("#ff9a3e", 0.17) });
        outline.add({
          positions,
          width: 1.7,
          material: C.Material.fromType("Color", { color: C.Color.fromCssColorString("#ffdf9e") }),
        });
        // At planetary zoom a 40 km cell is only 1–2 pixels. Keep the exact
        // shape and add a locator that disappears when zooming into the area.
        const locator = point.add(new C.PointPrimitiveCollection());
        locator.add({
          position: C.BoundingSphere.fromPoints(positions).center,
          pixelSize: 16,
          color: C.Color.fromCssColorString("#ff861c").withAlpha(0.34),
          outlineColor: C.Color.fromCssColorString("#ffe7b8"),
          outlineWidth: 1.6,
          distanceDisplayCondition: new C.DistanceDisplayCondition(4_500_000, Number.MAX_VALUE),
        });
      }
    }
    scene.requestRender();
  }

  function cells(results: Cell[]) {
    if (!region.length && !results.length) return;
    region.removeAll();
    if (results.length) regionMesh(region, results, (cell) => cellColors(cell.prospectivity_percentile));
    scene.requestRender();
  }

  function draw(vertices: Coordinate[], drawing: boolean) {
    sketch.removeAll();
    cursor.removeAll();
    fixed = vertices.length ? C.Cartesian3.fromDegreesArray(openRing(vertices).flat()) : [];
    if (fixed.length && drawing) {
      const dots = sketch.add(new C.PointPrimitiveCollection());
      for (const p of fixed) {
        const ll = C.Cartographic.fromCartesian(p);
        dots.add({
          position: C.Cartesian3.fromRadians(ll.longitude, ll.latitude, 300),
          pixelSize: 7,
          color: C.Color.fromCssColorString("#121c29"),
          outlineWidth: 2,
          outlineColor: C.Color.WHITE,
        });
      }
    }
    if (fixed.length > 1) {
      const line = sketch.add(new C.PolylineCollection());
      const closed = fixed.length >= 3 ? [...fixed, fixed[0]] : fixed;
      line.add({ positions: arc(closed), width: 9, material: glow("#42e5ff", 0.2) });
      if (drawing && fixed.length > 2) {
        // The API handles invalid sketches. Do not triangulate a potentially
        // self-intersecting or globe-spanning ring if Cesium rejects it.
        try {
          polygon(sketch, fixed, C.Color.fromCssColorString("#3ad5ff").withAlpha(0.16), 160);
        } catch {
          // Keep the editable outline until the user corrects or submits it.
        }
      }
    }
    scene.requestRender();
  }

  function preview(next?: Coordinate) {
    const last = fixed.at(-1);
    if (!next || !last) {
      if (cursor.length) {
        cursor.removeAll();
        scene.requestRender();
      }
      return;
    }
    const target = C.Cartesian3.fromDegrees(...next);
    if (C.Cartesian3.distance(last, target) < 1) return;
    const vertices = [last, target];
    if (fixed.length >= 2 && C.Cartesian3.distance(fixed[0], target) > 1) vertices.push(fixed[0]);
    const positions = arc(vertices);
    if (cursor.length) cursor.get(0).positions = positions;
    else cursor.add({ positions, width: 5, material: glow("#88e8ff", 0.17) });
    scene.requestRender();
  }

  return { highlight, cells, draw, preview };
}
