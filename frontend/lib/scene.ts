import { siteLabels } from "./labels";
import { createOverlays } from "./overlays";
import { createSelection } from "./selection";
import { createSimilarity, orbitDestination } from "./similarity";
import type { SimilarityMapState } from "./analogs";
import { createBlindMap, blindDestination } from "./blind-map";
import type { BlindMapState } from "./blind";
import type { Coordinate } from "./analysis";
import type { PointPrimitive, Viewer, Cartesian2, PerspectiveFrustum } from "cesium";
import type { Site, View } from "./data";
import { coordinates } from "./data";

declare global {
  interface Window {
    CESIUM_BASE_URL: string;
    Cesium: typeof import("cesium");
  }
}

const esri = "https://server.arcgisonline.com/ArcGIS/rest/services/";
const token = process.env.NEXT_PUBLIC_CESIUM_ION_TOKEN;

function globalHeight(viewer: Viewer) {
  // Project a sphere of known radius into the usable space above the dock.
  const { clientWidth: w, clientHeight: h } = viewer.canvas;
  const fov = (viewer.camera.frustum as PerspectiveFrustum).fovy!;
  const diameter = Math.min(
    h - 239,
    window.innerWidth <= 980 ? window.innerWidth * 0.95 : window.innerWidth - 403,
  );
  const focalLength = h / (2 * Math.tan(fov / 2));
  return 6378137 * (Math.hypot(1, (2 * focalLength) / Math.max(220, Math.min(w, diameter))) - 1);
}

export type GlobeEvents = {
  onAnalog: (h3: string) => void;
  onBlindPick: (h3: string, depositId?: string) => void;
  onSelect: (site: Site) => void;
  onPoint: (position: Coordinate) => void;
  onVertex: (position: Coordinate) => void;
  onFinish: () => void;
};

export function createScene(
  host: HTMLElement,
  credits: HTMLElement,
  sites: Site[],
  events: GlobeEvents,
  tooltip: HTMLElement,
  telemetry: HTMLElement,
  warn: (message: string) => void,
  pending: (loading: boolean) => void,
) {
  const C = window.Cesium;
  const imagery = (name: string, maximumLevel: number, credit: string) =>
    new C.UrlTemplateImageryProvider({
      url: esri + name + "/MapServer/tile/{z}/{y}/{x}",
      maximumLevel,
      credit: new C.Credit(credit),
    });
  const satellite = new C.ImageryLayer(
    imagery("World_Imagery", 19, "Esri, Maxar, Earthstar Geographics, and the GIS User Community"),
  );
  satellite.brightness = 0.72;
  satellite.saturation = 0.83;
  satellite.contrast = 1.1;
  const viewer = new C.Viewer(host, {
    animation: false,
    baseLayerPicker: false,
    fullscreenButton: false,
    geocoder: false,
    homeButton: false,
    infoBox: false,
    navigationHelpButton: false,
    sceneModePicker: false,
    selectionIndicator: false,
    timeline: false,
    scene3DOnly: true,
    skyBox: false,
    skyAtmosphere: new C.SkyAtmosphere(),
    baseLayer: satellite,
    creditContainer: credits,
    requestRenderMode: true,
    maximumRenderTimeChange: Infinity,
    contextOptions: { webgl: { alpha: true } },
  });
  const { scene, camera } = viewer;
  scene.backgroundColor = C.Color.TRANSPARENT;
  scene.globe.baseColor = C.Color.fromCssColorString("#102536");
  scene.globe.showGroundAtmosphere = true;
  scene.globe.atmosphereLightIntensity = 2.9;
  scene.skyAtmosphere!.perFragmentAtmosphere = true;
  scene.skyAtmosphere!.atmosphereRayleighScaleHeight = 15000;
  scene.globe.maximumScreenSpaceError = 1.1;
  scene.screenSpaceCameraController.minimumZoomDistance = 500;
  scene.screenSpaceCameraController.maximumZoomDistance = 85_000_000;
  viewer.resolutionScale = Math.min(1.75, window.devicePixelRatio);
  const reference = viewer.imageryLayers.addImageryProvider(
    imagery("Reference/World_Boundaries_and_Places", 16, "Esri, HERE, Garmin, FAO, NOAA, USGS"),
  );
  reference.alpha = 0.54;
  if (token) {
    C.Ion.defaultAccessToken = token;
    // Keep the working keyless layers until both ion providers are ready.
    Promise.all([C.createWorldTerrainAsync(), C.createWorldImageryAsync()])
      .then(([terrain, imagery]) => {
        if (viewer.isDestroyed()) return;
        const aerial = viewer.imageryLayers.addImageryProvider(imagery, 0);
        aerial.brightness = satellite.brightness;
        aerial.saturation = satellite.saturation;
        aerial.contrast = satellite.contrast;
        viewer.terrainProvider = terrain;
        viewer.imageryLayers.remove(satellite);
        scene.requestRender();
      })
      .catch(() => {
        if (!viewer.isDestroyed()) warn("Ion unavailable. Using Esri imagery.");
      });
  }
  const home = () => C.Cartesian3.fromDegrees(-89, 10, globalHeight(viewer));
  camera.setView({ destination: home() });
  const duration = matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 1.65;
  const collection: import("cesium").PointPrimitiveCollection = scene.primitives.add(
    new C.PointPrimitiveCollection(),
  );
  const byId = new Map<
    string,
    { site: Site; point: PointPrimitive; glow: PointPrimitive; size: number }
  >();
  for (const site of sites) {
    const prospect = site.status === "prospect";
    const major = (site.contained_cu_kt ?? 0) >= 10000;
    const color = C.Color.fromCssColorString(
      prospect ? "#38BDF8" : !site.status ? "#bec6d2" : major ? "#FB923C" : "#F59E0B",
    );
    const size = prospect
      ? 3.4
      : 3.8 + Math.min(4.6, Math.log10(1 + (site.contained_cu_kt ?? site.tonnage_mt ?? 0)) * 0.76);
    const base = {
      id: site.deposit_id,
      position: C.Cartesian3.fromDegrees(site.lon, site.lat, 300),
      scaleByDistance: new C.NearFarScalar(200_000, 1.85, 12_000_000, 1),
    };
    const glow = collection.add({
      ...base,
      pixelSize: size * 2.6,
      color: color.withAlpha(prospect ? 0.075 : 0.125),
    });
    const point = collection.add({
      ...base,
      pixelSize: size,
      color,
      outlineWidth: prospect ? 0.4 : 0.85,
      outlineColor: C.Color.fromCssColorString(
        prospect ? "#a9e8ff" : site.status ? "#ffe3a2" : "#edf2ff",
      ),
    });
    byId.set(site.deposit_id, { site, point, glow, size });
  }

  const labels = siteLabels(viewer, byId.values(), events.onSelect);
  const overlays = createOverlays(viewer, reference, warn, pending);
  const challenge = createBlindMap(viewer);
  const orbital = createSimilarity(viewer);
  const selection = createSelection(viewer);
  let drawing = false;
  let lastClick: { x: number; y: number; time: number } | undefined;
  function surface(position: Cartesian2): Coordinate | undefined {
    const ray = camera.getPickRay(position);
    const point =
      (ray && scene.globe.pick(ray, scene)) ?? camera.pickEllipsoid(position, scene.globe.ellipsoid);
    if (!point) return;
    const ll = C.Cartographic.fromCartesian(point);
    return [C.Math.toDegrees(ll.longitude), C.Math.toDegrees(ll.latitude)];
  }
  let moving = false;
  let hovered = "",
    selected = "";
  function highlight(id: string) {
    const item = byId.get(id);
    if (!item) return;
    const active = id === selected || id === hovered;
    item.point.pixelSize = active ? 12 : item.size;
    item.glow.pixelSize = active ? 28 : item.size * 2.6;
    item.glow.outlineColor = C.Color.WHITE;
    item.glow.outlineWidth = active ? 1.5 : 0;
    scene.requestRender();
  }
  function pick(position: Cartesian2) {
    if (drawing || !collection.show) return;
    return byId.get(scene.pick(position, 3, 3)?.id);
  }
  function clearHover() {
    const previous = hovered;
    hovered = "";
    highlight(previous);
    tooltip.hidden = true;
    host.style.cursor = drawing ? "crosshair" : "grab";
  }
  viewer.screenSpaceEventHandler.setInputAction(() => {
    if (drawing && !challenge.active) events.onFinish();
  }, C.ScreenSpaceEventType.LEFT_DOUBLE_CLICK);
  viewer.screenSpaceEventHandler.setInputAction(({ position }: { position: Cartesian2 }) => {
    if (orbital.active) {
      const match = orbital.pick(position);
      if (match) return events.onAnalog(match.h3_index);
      const p = surface(position);
      if (p) events.onPoint(p);
      return;
    }
    if (challenge.active) {
      const site = challenge.nearest(position);
      if (site) return events.onBlindPick(site.h3_r4, site.deposit_id);
      const p = surface(position);
      const cell = p && challenge.cellAt(p);
      if (cell) events.onBlindPick(cell.h3_index);
      return;
    }
    const hit = pick(position);
    if (hit) return events.onSelect(hit.site);
    const coordinate = surface(position);
    if (!coordinate) return;
    if (!drawing) return events.onPoint(coordinate);
    // Browser double-clicks issue two ordinary clicks before the finish event.
    const time = performance.now();
    if (
      lastClick &&
      time - lastClick.time < 650 &&
      Math.hypot(position.x - lastClick.x, position.y - lastClick.y) < 5
    )
      return;
    lastClick = { x: position.x, y: position.y, time };
    events.onVertex(coordinate);
  }, C.ScreenSpaceEventType.LEFT_CLICK);
  let frame = 0;
  viewer.screenSpaceEventHandler.setInputAction(({ endPosition }: { endPosition: Cartesian2 }) => {
    if (moving) return;
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => {
      if (drawing && !challenge.active) return selection.preview(surface(endPosition));
      clearHover();
      if (orbital.active) {
        const match = orbital.pick(endPosition);
        orbital.hover(match?.h3_index ?? null);
        if (!match) return;
        tooltip.textContent =
          (match.rank == null ? "" : "#" + match.rank + " · ") +
          (match.top_site_name ?? match.country_name ?? match.h3_index) +
          " · " +
          (match.cosine_similarity * 100).toFixed(1) +
          "% match";
      } else if (challenge.active) {
        const site = challenge.nearest(endPosition);
        const p = !site && surface(endPosition);
        const target = site || (p && challenge.cellAt(p));
        if (!target) return;
        tooltip.textContent =
          (site ? site.name + " · " : "") +
          "#" +
          target.blind_rank +
          " · Top " +
          target.top_area_pct.toFixed(1) +
          "% of regional land";
      } else {
        const hit = pick(endPosition);
        if (!hit) return;
        hovered = hit.site.deposit_id;
        highlight(hovered);
        tooltip.textContent = hit.site.name + " · " + hit.site.country;
      }
      host.style.cursor = "pointer";
      tooltip.hidden = false;
      const bounds = host.getBoundingClientRect();
      tooltip.style.left =
        Math.min(window.innerWidth - tooltip.offsetWidth - 12, bounds.left + endPosition.x + 14) + "px";
      tooltip.style.top = bounds.top + endPosition.y - tooltip.offsetHeight - 10 + "px";
    });
  }, C.ScreenSpaceEventType.MOUSE_MOVE);
  function stopPicking() {
    cancelAnimationFrame(frame);
    selection.preview();
    orbital.hover(null);
    clearHover();
  }
  host.addEventListener("mouseleave", stopPicking);
  camera.moveStart.addEventListener(() => {
    moving = true;
    stopPicking();
  });
  camera.moveEnd.addEventListener(() => {
    moving = false;
  });
  const updateTelemetry = () => {
    const pos = camera.positionCartographic;
    telemetry.textContent =
      coordinates(C.Math.toDegrees(pos.latitude), C.Math.toDegrees(pos.longitude), 2) +
      "   /   " +
      Math.round(pos.height / 1000).toLocaleString("en-US") +
      " km";
  };
  camera.changed.addEventListener(updateTelemetry);
  camera.moveEnd.addEventListener(updateTelemetry);
  updateTelemetry();

  let homeView = true;
  let orbitView: Extract<View["target"], { kind: "orbit" }> | undefined;
  let fittedRegion: Extract<View["target"], { kind: "blind" }> | undefined;
  function fit() {
    viewer.resize();
    if (homeView) camera.setView({ destination: home() });
    if (orbitView && orbital.active)
      camera.setView({ destination: orbitDestination(orbitView, globalHeight(viewer)) });
    if (fittedRegion && challenge.active) {
      camera.setView({
        destination: blindDestination(viewer, fittedRegion, challenge.state?.region?.cells),
      });
    }
    labels.update();
    updateTelemetry();
  }
  const observer = new ResizeObserver(fit);
  observer.observe(host);
  const leaveHome = () => {
    homeView = false;
    fittedRegion = undefined;
    orbitView = undefined;
  };
  viewer.canvas.addEventListener("pointerdown", leaveHome);
  viewer.canvas.addEventListener("wheel", leaveHome);
  return {
    overlays,
    selection,
    similarity(state: SimilarityMapState | null) {
      const transition = orbital.active !== (state !== null);
      if (transition) stopPicking();
      orbital.update(state);
      if (transition) labels.show(reference.show && !drawing && !challenge.active && !orbital.active);
    },
    blind(state: BlindMapState | null) {
      const previous = challenge.state;
      const transition = challenge.active !== (state !== null);
      if (
        transition ||
        previous?.region !== state?.region ||
        previous?.budget !== state?.budget ||
        previous?.depositsOnly !== state?.depositsOnly ||
        (state && (state.progress === null || state.progress === 0))
      ) {
        stopPicking();
      }
      challenge.update(state);
      if (transition) {
        labels.show(reference.show && !drawing && !challenge.active && !orbital.active);
      }
    },
    sketch(vertices: Coordinate[], active: boolean) {
      if (drawing !== active) {
        drawing = active;
        lastClick = undefined;
        stopPicking();
        labels.show(reference.show && !drawing && !challenge.active && !orbital.active);
      }
      selection.draw(vertices, active);
    },
    filter(visible: Set<string>) {
      collection.show = visible.size > 0;
      for (const [id, { point, glow }] of byId) {
        point.show = glow.show = visible.has(id);
      }
      if (!visible.has(hovered)) clearHover();
      labels.update();
      scene.requestRender();
    },
    select(id: string) {
      const previous = selected;
      selected = id;
      highlight(previous);
      highlight(selected);
    },
    labels(show: boolean) {
      reference.show = show;
      labels.show(show && !drawing && !challenge.active && !orbital.active);
      scene.requestRender();
    },
    move({ target, action }: View) {
      camera.cancelFlight();
      homeView = !action && target.kind === "global";
      orbitView = !action && target.kind === "orbit" ? target : undefined;
      fittedRegion = !action && target.kind === "blind" ? target : undefined;
      if (action === "north") {
        camera.flyTo({
          destination: camera.positionWC.clone(),
          orientation: { heading: 0, pitch: -Math.PI / 2, roll: 0 },
          duration: duration / 2,
        });
      } else if (action) {
        const distance = camera.positionCartographic.height;
        const controller = scene.screenSpaceCameraController;
        if (action === "in")
          camera.zoomIn(
            Math.max(0, Math.min(distance * 0.4, distance - controller.minimumZoomDistance)),
          );
        else
          camera.zoomOut(
            Math.max(0, Math.min(distance * 0.6, controller.maximumZoomDistance - distance)),
          );
      } else if (target.kind === "orbit") {
        viewer.resize();
        camera.flyTo({ destination: orbitDestination(target, globalHeight(viewer)), duration });
      } else if (target.kind === "blind") {
        viewer.resize();
        camera.flyTo({
          destination: blindDestination(viewer, target, challenge.state?.region?.cells),
          duration,
        });
      } else if (target.kind === "region") {
        const {
          centroid,
          bbox: [west, south, east, north],
        } = target.region;
        const width = ((east - west + 360) % 360) * Math.cos(C.Math.toRadians(centroid.lat));
        const span = Math.max(
          north - south,
          (width * viewer.canvas.clientHeight) / viewer.canvas.clientWidth,
          target.region.region === "selection" ? 0.75 : 6,
        );
        const height = (span * 93_000) / Math.tan((camera.frustum as PerspectiveFrustum).fovy! / 2);
        camera.flyTo({
          destination: C.Cartesian3.fromDegrees(
            centroid.lon,
            centroid.lat,
            Math.min(globalHeight(viewer), height),
          ),
          duration,
        });
      } else {
        const destination =
          target.kind === "global"
            ? home()
            : target.kind === "point"
              ? C.Cartesian3.fromDegrees(target.lon, target.lat, 180_000)
              : C.Cartesian3.fromDegrees(target.site.lon, target.site.lat, 90_000);
        camera.flyTo({ destination, duration });
      }
      scene.requestRender();
    },
    destroy() {
      cancelAnimationFrame(frame);
      observer.disconnect();
      overlays.destroy();
      labels.remove();
      host.removeEventListener("mouseleave", stopPicking);
      viewer.destroy();
    },
  };
}
