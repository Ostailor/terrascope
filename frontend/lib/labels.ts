import type { PointPrimitive, Viewer } from "cesium";
import type { Site } from "./data";

// Label widely separated, high-content sites using the same measured
// coordinates as the point collection. Never label the far side of Earth.
export function siteLabels(
  viewer: Viewer,
  items: Iterable<{ site: Site; point: PointPrimitive }>,
  select: (site: Site) => void,
) {
  const C = window.Cesium;
  const layer = document.createElement("div");
  layer.className = "site-labels";
  viewer.container.append(layer);
  const candidates = [...items]
    .filter(({ site }) => (site.contained_cu_kt ?? 0) >= 10_000 && site.name.length <= 18)
    .sort((a, b) => b.site.contained_cu_kt! - a.site.contained_cu_kt!);
  const occluder = new C.EllipsoidalOccluder(viewer.scene.globe.ellipsoid);
  let enabled = true;
  let moving = false;
  function update() {
    layer.replaceChildren();
    if (
      moving ||
      !enabled ||
      window.innerWidth < 981 ||
      viewer.camera.positionCartographic.height < 1_500_000
    )
      return;
    const { clientWidth: width, clientHeight: height } = viewer.canvas;
    const margin = width - window.innerWidth + 66;
    const ys: number[] = [];
    occluder.cameraPosition = viewer.camera.positionWC;
    for (const { point, site } of candidates) {
      if (!point.show || !occluder.isPointVisible(point.position)) continue;
      const p = C.SceneTransforms.worldToWindowCoordinates(viewer.scene, point.position);
      if (!p || p.y < 160 || p.y > height - 154 || p.x < margin || p.x > width - margin) continue;
      if (ys.some((y) => Math.abs(y - p.y) < Math.max(115, height * 0.18))) continue;
      const left = p.x < width / 2;
      if (Math.min(p.x, width - p.x) < margin + 210) continue;
      const label = document.createElement("button");
      label.className = left ? "west" : "east";
      label.style.left = p.x + "px";
      label.style.top = p.y + "px";
      label.textContent = site.name;
      label.onclick = () => select(site);
      layer.append(label);
      ys.push(p.y);
      if (ys.length === 3) break;
    }
  }
  viewer.camera.moveStart.addEventListener(() => {
    moving = true;
    layer.replaceChildren();
  });
  viewer.camera.moveEnd.addEventListener(() => {
    moving = false;
    update();
  });
  return {
    update,
    show(value: boolean) {
      enabled = value;
      update();
    },
    remove() {
      layer.remove();
    },
  };
}
