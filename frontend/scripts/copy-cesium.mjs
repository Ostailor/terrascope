import { cp, mkdir, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";

const require = createRequire(import.meta.url);
const build = join(dirname(require.resolve("cesium/package.json")), "Build/Cesium");
const output = join(import.meta.dirname, "../public/cesium");
await mkdir(output, { recursive: true });
for (const name of ["Cesium.js", "Workers", "ThirdParty", "Assets", "Widgets"]) {
  const target = join(output, name);
  await rm(target, { recursive: true, force: true });
  await cp(join(build, name), target, { recursive: true });
}
