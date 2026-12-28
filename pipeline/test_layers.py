"""Check Phase 4 PNG integrity and compare actual pixels to the physical and model tables."""

import json
import unittest
import warnings
from pathlib import Path

import h3
import numpy as np
import pandas as pd
import rasterio
from rasterio.enums import ColorInterp
from rasterio.errors import NotGeoreferencedWarning

from features.common import PROCESSED, PROVENANCE, sha256

LAYERS = PROCESSED / "layers"
MODELS = {
    "weighted_pu": "xgb_pu_bias_aware",
    "pu": "xgb_pu_unweighted",
    "naive": "xgb_naive",
    "logistic": "logistic_baseline",
}
EXPECTED = (
    {"copper_prospectivity_" + key for key in MODELS}
    | {"copper_uncertainty_" + key for key in ("combined", "epistemic", "data_gap")}
    | {"geology_" + key for key in ("lithology", "age", "igneous")}
)


def read(layer_id):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
        with rasterio.open(LAYERS / f"{layer_id}.png") as src:
            return src.read()


class GlobeLayers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads((PROVENANCE / "layers_copper.json").read_text())
        cls.layers = {row["id"]: row for row in cls.manifest["layers"]}

    def test_catalog_and_lineage(self):
        self.assertEqual(len(self.manifest["layers"]), 10)
        self.assertEqual(set(self.layers), EXPECTED)
        self.assertEqual(self.manifest["bounds"], [-180, -90, 180, 90])
        self.assertEqual(
            (self.manifest["width"], self.manifest["height"]), (3600, 1800)
        )
        self.assertEqual(self.manifest["mineral_id"], "copper")
        for name, digest in self.manifest["inputs_sha256"].items():
            base = PROVENANCE if name.endswith(".json") else PROCESSED
            self.assertEqual(sha256(base / name), digest)
        self.assertEqual(
            sha256(Path(__file__).with_name("build_layers.py")),
            self.manifest["code_sha256"]["build_layers.py"],
        )
        for key, layer in self.layers.items():
            self.assertEqual(layer["filename"], key + ".png")
            self.assertEqual(layer["sha256"], sha256(LAYERS / layer["filename"]))
            self.assertEqual(layer["model_key"], MODELS.get(layer["sublayer"]))
            stops = layer["legend_stops"]
            self.assertGreater(len(stops), 1)
            self.assertTrue(all(np.diff([s["value"] for s in stops]) > 0))
            for stop in stops:
                self.assertRegex(stop["color"], r"^#[a-fA-F0-9]{6}$")

    def test_rgba_global_mask(self):
        for key, layer in self.layers.items():
            with self.subTest(layer=key), warnings.catch_warnings():
                warnings.simplefilter("ignore", NotGeoreferencedWarning)
                with rasterio.open(LAYERS / layer["filename"]) as src:
                    self.assertEqual(src.driver, "PNG")
                    self.assertEqual(src.shape, (1800, 3600))
                    self.assertEqual(src.dtypes, ("uint8",) * 4)
                    self.assertEqual(
                        src.colorinterp,
                        (
                            ColorInterp.red,
                            ColorInterp.green,
                            ColorInterp.blue,
                            ColorInterp.alpha,
                        ),
                    )
                    rgba = src.read()
                self.assertFalse(rgba[3, 1500:].any())  # south of 60° S
                self.assertFalse(
                    rgba[3, 890:910, 290:310].any()
                )  # central Pacific 150° W, 0°
                self.assertTrue(rgba[3, 1142, 1109])  # Chilean Andes near Escondida
                visible = np.count_nonzero(rgba[3])
                self.assertGreater(visible, 1_000_000)
                self.assertEqual(visible, layer["visible_pixels"])
                self.assertGreater(np.ptp(rgba[0]), 100)

    def test_h3_pixel_values_and_nodata(self):
        # Sample independently of the renderer, including water-masked coastal cells
        # with partial alpha. Sample positions are taken from the published PNG itself.
        y, x = np.nonzero(read("copper_prospectivity_weighted_pu")[3])
        y, x = y[::397], x[::397]
        keys = [
            h3.latlng_to_cell(90 - (i + 0.5) / 10, (j + 0.5) / 10 - 180, 4)
            for i, j in zip(y, x)
        ]
        frame = pd.read_parquet(PROCESSED / "grid_h3_r4.parquet").set_index("h3_index")
        for name in ("predictions_copper", "features_h3_r4"):
            frame = frame.join(
                pd.read_parquet(PROCESSED / f"{name}.parquet").set_index("h3_index"),
                validate="one_to_one",
            )
        sampled = frame.loc[keys]
        self.assertGreater(sampled.geo_map_color_hex.isna().sum(), 0)
        self.assertGreater(sampled.geo_frac_igneous.isna().sum(), 0)
        for key, layer in self.layers.items():
            with self.subTest(layer=key):
                actual = read(key)[:, y, x].T
                field = layer["field"]
                stops = layer["legend_stops"]
                if key == "geology_lithology":
                    hexes = sampled.geo_map_color_hex.fillna(
                        sampled.geo_dominant_rock_class.map(
                            self.manifest["rock_fallback"]
                        )
                    ).dropna()
                    valid = sampled.index.isin(hexes.index)
                    expected = np.array([list(bytes.fromhex(h[1:])) for h in hexes])
                else:
                    points = np.array([v["value"] for v in stops])
                    colors = np.array(
                        [list(bytes.fromhex(v["color"][1:])) for v in stops]
                    )
                    if layer["mode"] == "predictions":
                        ordered = frame.sort_values(
                            [field, "h3_index"], ascending=[False, True]
                        )
                        cumulative = ordered.land_area_km2.cumsum()
                        values = (
                            (100 * (1 - cumulative / cumulative.iloc[-1]))
                            .loc[keys]
                            .to_numpy()
                        )
                    else:
                        values = sampled[field].to_numpy()
                    if key == "geology_age":
                        points = np.log1p(points)
                    if key == "geology_igneous":
                        values = 100 * values
                    valid = np.isfinite(values)
                    expected = np.stack(
                        [
                            np.interp(values[valid], points, channel)
                            for channel in colors.T
                        ],
                        axis=1,
                    )
                np.testing.assert_array_equal(actual[:, 3] > 0, valid)
                np.testing.assert_allclose(actual[valid, :3], expected, atol=0.501)


if __name__ == "__main__":
    unittest.main(verbosity=2)
