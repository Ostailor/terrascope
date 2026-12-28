"""Independent checks on Phase 6 geodesic sampling and raster provenance."""

import math
import unittest

import numpy as np
import pandas as pd
import rasterio
from pyproj import Geod

from features.common import PROCESSED, sha256
from ml.patches import CACHE, CHANNELS, RADIUS_KM, RASTERS, load_patches


class SpatialPatches(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not all(path.exists() for path in RASTERS.values()):
            raise unittest.SkipTest(
                "Rebuild local raster stages for native pixel checks"
            )
        cls.grid = pd.read_parquet(
            PROCESSED / "grid_h3_r4.parquet", columns=["h3_index", "lat", "lon"]
        )
        cls.patches, cls.metadata = load_patches(cls.grid)

    def test_shape_mask_and_cache(self):
        self.assertEqual(
            CHANNELS,
            ("elevation_m", "slope_deg", "magnetic_nt", "bouguer_mgal", "freeair_mgal"),
        )
        self.assertEqual(self.patches.shape, (len(self.grid), 5, 9, 9))
        self.assertEqual(self.patches.dtype, np.float32)
        self.assertEqual(self.metadata["sha256"], sha256(CACHE))
        self.assertTrue(np.isnan(self.patches[:, 2]).any())
        self.assertTrue(np.isfinite(self.patches[:, 2]).any())
        self.assertFalse(np.isinf(self.patches).any())
        with self.assertRaisesRegex(ValueError, "canonical H3 order"):
            load_patches(self.grid.iloc[::-1])

    def test_native_pixels_and_longitude_wrap(self):
        # Check all 81 nodes in each of the extremal cells plus a survey void.
        sphere = Geod(a=RADIUS_KM * 1000, f=0)
        cases = [
            self.grid.lat.idxmin(),
            self.grid.lat.idxmax(),
            self.grid.lon.idxmin(),
            self.grid.lon.idxmax(),
            np.flatnonzero(np.isnan(self.patches[:, 2, 4, 4]))[0],
        ]
        queries = []
        for k in cases:
            center = self.grid.iloc[k]
            for i, j in np.ndindex(9, 9):
                east, north = (j - 4) * 12500, (4 - i) * 12500
                azimuth = math.degrees(math.atan2(east, north))
                lon, lat, _ = sphere.fwd(
                    center.lon, center.lat, azimuth, math.hypot(east, north)
                )
                queries.append((lon, lat))
        self.assertTrue(
            any(
                abs(self.grid.lon[k] - queries[idx * 81][0]) > 180
                for idx, k in enumerate(cases)
            )
        )
        for key, channel in (
            ("topography", 0),
            ("magnetic", 2),
            ("bouguer", 3),
            ("freeair", 4),
        ):
            with rasterio.open(RASTERS[key]) as src:
                points = [
                    (lon if lon >= src.bounds.left else lon + 360, lat)
                    for lon, lat in queries
                ]
                samples = np.asarray(list(src.sample(points))).reshape(len(cases), 9, 9)
                np.testing.assert_array_equal(samples, self.patches[cases, channel])

    def test_native_slope(self):
        with rasterio.open(RASTERS["topography"]) as src:
            for k in (
                self.grid.lat.idxmin(),
                self.grid.lat.idxmax(),
                len(self.grid) // 2,
            ):
                center = self.grid.iloc[k]
                i, j = src.index(center.lon, center.lat)
                values = src.read(1, window=((i - 1, i + 2), (j - 1, j + 2))).astype(
                    float
                )
                dy = math.radians(abs(src.transform.e)) * RADIUS_KM * 1000
                dx = dy * math.cos(math.radians(src.xy(i, j)[1]))
                grad = math.hypot(
                    (values[1, 2] - values[1, 0]) / (2 * dx),
                    (values[0, 1] - values[2, 1]) / (2 * dy),
                )
                self.assertAlmostEqual(
                    self.patches[k, 1, 4, 4], math.degrees(math.atan(grad)), places=5
                )


if __name__ == "__main__":
    unittest.main()
