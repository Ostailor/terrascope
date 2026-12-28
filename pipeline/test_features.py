"""Phase 2 scientific regression checks against real snapshots and native grids."""

import json
import unittest
from datetime import datetime, timedelta

import h3
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import rasterio
import shapely
from rasterio.windows import Window
from scipy.stats import mannwhitneyu

from build_grid import HOLDOUTS, SCHEMA, cell_polygons
from features.common import PROCESSED, PROVENANCE, RAW, sha256
from features.diagnostics import REGIONS, SIGNALS
from features.noaa import ETOPO_FILE, EMAG_STEM

FRACTIONS = (
    "plutonic",
    "volcanic",
    "igneous",
    "sedimentary",
    "metamorphic",
    "unconsolidated",
)
TEXT = {
    "h3_index",
    "geo_dominant_lith",
    "geo_dominant_rock_class",
    "geo_map_color_hex",
    "tect_plate_code",
}
INTEGERS = {
    "tect_in_orogen": pa.int8(),
    "geo_unit_diversity": pa.int16(),
    "tect_boundary_density_250km": pa.int32(),
    "bias_geology_unit_density": pa.int32(),
}
FLOATS = {
    "tect_dist_boundary_km",
    "tect_dist_convergent_km",
    "tect_dist_divergent_km",
    "tect_dist_transform_km",
    "tect_dist_orogen_km",
    "tect_dist_volcano_km",
    *("geo_frac_" + name for name in FRACTIONS),
    "geo_neighbor_frac_igneous",
    "geo_age_min_ma",
    "geo_age_max_ma",
    "geo_age_mid_ma",
    "geo_age_log_ma",
    "cov_geology",
    "cov_surface_map",
    "cov_geologic_age",
    "cov_lithology",
    "topo_elev_mean_m",
    "topo_elev_std_m",
    "topo_elev_min_m",
    "topo_elev_max_m",
    "topo_slope_mean_deg",
    "topo_tri",
    "topo_relief_m",
    "cov_topography",
    "geophys_mag_mean_nt",
    "geophys_mag_std_nt",
    "geophys_mag_abs_max_nt",
    "geophys_mag_grad_mean",
    "cov_magnetic",
    "geophys_grav_bouguer_mean_mgal",
    "geophys_grav_bouguer_std_mgal",
    "geophys_grav_freeair_mean_mgal",
    "geophys_grav_grad_mean",
    "cov_gravity",
    "cov_freeair",
    "bias_dist_coast_km",
    "bias_dist_city_km",
    "bias_abs_lat",
    "bias_unconsolidated_cover",
}
# Broad physical ranges for whole cells, not point elevations or inferred paleo-trench distances.
SPOTS = {
    "Escondida": ("chile", 1800, 4000, 100, 400),
    "Grasberg": ("indonesia_sw_pacific", 1500, 4500, 100, 600),
    "Bingham Canyon": ("sw_usa", 1100, 2900, 500, 1200),
    "Safford": ("sw_usa", 600, 2400, 400, 1100),
}


class FeatureSnapshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.grid = pq.read_table(PROCESSED / "grid_h3_r4.parquet")
        cls.features = pq.read_table(PROCESSED / "features_h3_r4.parquet")
        cls.meta = json.loads((PROVENANCE / "features_h3_r4.json").read_text())
        cls.data = cls.grid.to_pandas().merge(
            cls.features.to_pandas(), on="h3_index", validate="one_to_one"
        )
        cls.sites = pq.read_table(PROCESSED / "deposits_copper.parquet").to_pandas()
        cls.obs = cls.sites[["name", "h3_r4", "deposit_id"]].merge(
            cls.data, left_on="h3_r4", right_on="h3_index", validate="many_to_one"
        )
        cls.known = cls.data.h3_index.isin(cls.sites.h3_r4)

    def test_contract_and_order(self):
        self.assertEqual(self.grid.schema, SCHEMA)
        self.assertEqual(set(self.features.column_names), TEXT | set(INTEGERS) | FLOATS)
        for field in self.features.schema:
            expected = INTEGERS.get(
                field.name, pa.string() if field.name in TEXT else pa.float32()
            )
            self.assertEqual(field.type, expected, field.name)
        keys = self.grid["h3_index"].to_pylist()
        self.assertEqual(keys, sorted(set(keys)))
        self.assertEqual(keys, self.features["h3_index"].to_pylist())
        self.assertEqual(len(self.data), len(keys))
        self.assertEqual(len(keys), self.meta["cell_count"])
        self.assertGreater(len(keys), 75000)
        self.assertTrue(
            all(h3.is_valid_cell(i) and h3.get_resolution(i) == 4 for i in keys)
        )
        self.assertTrue(
            np.isfinite(
                self.data[list(FLOATS)].to_numpy(na_value=np.nan, dtype=float)[
                    self.data[list(FLOATS)].notna()
                ]
            ).all()
        )

    def test_grid_geography(self):
        g = self.data
        self.assertTrue(g.lat.between(-60, 90).all())
        self.assertFalse(g.country_iso3.eq("ATA").any())
        self.assertTrue(g.lon.between(-180, 180).all())
        np.testing.assert_allclose(
            g[["lat", "lon"]], [h3.cell_to_latlng(i) for i in g.h3_index], atol=1e-9
        )
        np.testing.assert_allclose(
            g.area_km2, [h3.cell_area(i, unit="km^2") for i in g.h3_index]
        )
        self.assertEqual(
            g.spatial_block_id.tolist(), [h3.cell_to_parent(i, 1) for i in g.h3_index]
        )
        self.assertEqual(self.grid.schema.field("land_area_km2").type, pa.float64())
        self.assertTrue(((0 < g.land_area_km2) & (g.land_area_km2 <= g.area_km2)).all())
        self.assertAlmostEqual(g.land_area_km2.sum(), self.meta["land_area_km2"], delta=0.001)
        # Check the fixed Phase 2 denominator independently of the regenerated manifest.
        self.assertAlmostEqual(g.land_area_km2.sum(), 134_477_405.6859172, delta=0.001)
        self.assertLess(self.meta["land_area_km2"], g.area_km2.sum())
        self.assertAlmostEqual(
            self.meta["whole_cell_area_km2"], g.area_km2.sum(), places=4
        )
        self.assertTrue(130e6 < self.meta["land_area_km2"] < 140e6)
        ids = g.loc[g.lon.abs() > 179, "h3_index"].tolist()
        pieces = shapely.get_parts(cell_polygons(ids))
        bounds = shapely.bounds(pieces)
        self.assertTrue(shapely.is_valid(pieces).all())
        self.assertTrue(((bounds[:, 2] - bounds[:, 0]) < 10).all())

    def test_observations_and_holdouts(self):
        self.assertEqual(len(self.obs), len(self.sites))
        self.assertEqual(
            self.sites.h3_r4.tolist(),
            [h3.latlng_to_cell(x.lat, x.lon, 4) for x in self.sites.itertuples()],
        )
        g = self.data
        self.assertEqual(set(g.holdout_region.dropna()), set(REGIONS))
        for key, codes in HOLDOUTS.items():
            np.testing.assert_array_equal(
                g.holdout_region.eq(key).fillna(False), g.country_iso3.isin(codes)
            )
        self.assertTrue(
            g.loc[g.holdout_region == "sw_usa", "country_iso3"].eq("USA").all()
        )
        for key in REGIONS:
            region = self.meta["holdout_regions"][key]
            self.assertEqual(region["cell_count"], (g.holdout_region == key).sum())
            self.assertGreater(region["cell_count"], 0)
            self.assertAlmostEqual(
                region["clipped_land_area_km2"],
                g.loc[g.holdout_region == key, "land_area_km2"].sum(),
                delta=1e-6,
            )
            self.assertEqual(
                region["usgs_site_count"], (self.obs.holdout_region == key).sum()
            )
            self.assertGreater(region["usgs_site_count"], 0)

    def test_coverage_and_nulls(self):
        g = self.data
        for name in g.filter(regex="^cov_"):
            self.assertTrue(g[name].between(0, 1).all(), name)
        for flag, prefix, field in [
            ("cov_magnetic", "geophys_mag_", "geophys_mag_mean_nt"),
            ("cov_topography", "topo_", "topo_elev_mean_m"),
            ("cov_gravity", "geophys_grav_bouguer_", "geophys_grav_bouguer_mean_mgal"),
            ("cov_freeair", "geophys_grav_freeair_", "geophys_grav_freeair_mean_mgal"),
            ("cov_surface_map", "geo_", "geo_unit_diversity"),
            ("cov_lithology", "geo_frac_", "geo_frac_igneous"),
            ("cov_geologic_age", "geo_age_", "geo_age_mid_ma"),
        ]:
            missing = g[flag] == 0
            self.assertTrue(
                g.loc[missing, g.columns.str.startswith(prefix)].isna().all().all(),
                prefix,
            )
            self.assertTrue(g.loc[~missing, field].notna().all())
        self.assertTrue(
            (g.cov_magnetic == 0).any()
            and g.cov_magnetic.between(0, 1, inclusive="neither").any()
        )
        self.assertTrue((g.cov_surface_map == 0).any())
        self.assertTrue(
            g.loc[
                g.cov_surface_map == 0,
                ["bias_unconsolidated_cover", "bias_geology_unit_density"],
            ]
            .isna()
            .all()
            .all()
        )
        self.assertTrue(
            (g.cov_geology <= g.cov_lithology).all()
            and (g.cov_lithology <= g.cov_surface_map).all()
        )
        # Mapped surficial sediment can be real even when no bedrock is classified.
        self.assertTrue(
            g.loc[
                (g.cov_geology == 0) & (g.cov_lithology > 0), "geo_frac_unconsolidated"
            ]
            .eq(1)
            .all()
        )

    def test_geology_and_bias(self):
        g = self.data
        for key in FRACTIONS:
            self.assertTrue(g["geo_frac_" + key].dropna().between(0, 1).all())
        d = g[g.cov_lithology > 0]
        np.testing.assert_allclose(
            d.geo_frac_igneous, d.geo_frac_plutonic + d.geo_frac_volcanic, atol=1e-6
        )
        np.testing.assert_allclose(
            d.geo_frac_igneous
            + d.geo_frac_sedimentary
            + d.geo_frac_metamorphic
            + d.geo_frac_unconsolidated,
            1,
            atol=1e-6,
        )
        np.testing.assert_allclose(
            g.bias_unconsolidated_cover, g.geo_frac_unconsolidated
        )
        np.testing.assert_allclose(g.bias_abs_lat, g.lat.abs(), atol=1e-5)
        self.assertTrue(
            (g[["bias_dist_coast_km", "bias_dist_city_km"]] >= 0).all().all()
        )
        age = g[g.cov_geologic_age > 0]
        self.assertTrue(
            (
                (0 <= age.geo_age_min_ma)
                & (age.geo_age_min_ma <= age.geo_age_max_ma)
                & (age.geo_age_max_ma <= 4600)
            ).all()
        )
        np.testing.assert_allclose(
            (age.geo_age_min_ma + age.geo_age_max_ma) * 0.5,
            age.geo_age_mid_ma,
            rtol=2e-6,
        )
        np.testing.assert_allclose(
            np.log1p(age.geo_age_mid_ma), age.geo_age_log_ma, rtol=2e-6
        )
        self.assertTrue(
            g.geo_map_color_hex.dropna().str.fullmatch(r"#[0-9a-fA-F]{6}").all()
        )
        self.assertTrue((g.geo_unit_diversity.dropna() > 0).all())
        lookup = g.set_index("h3_index").geo_frac_igneous
        for row in g[g.geo_neighbor_frac_igneous.notna()].iloc[::433].itertuples():
            neighbors = [n for n in h3.grid_disk(row.h3_index, 1) if n != row.h3_index]
            self.assertAlmostEqual(
                lookup.reindex(neighbors).mean(),
                row.geo_neighbor_frac_igneous,
                places=5,
            )

    def test_terrain_and_geophysics(self):
        g = self.data
        np.testing.assert_allclose(
            g.topo_elev_max_m - g.topo_elev_min_m, g.topo_relief_m, atol=0.001
        )
        self.assertTrue(
            g.topo_elev_mean_m.between(g.topo_elev_min_m, g.topo_elev_max_m).all()
        )
        self.assertTrue(g.topo_slope_mean_deg.between(0, 90).all())
        for name in [
            "topo_tri",
            "topo_elev_std_m",
            "geophys_mag_grad_mean",
            "geophys_mag_std_nt",
            "geophys_grav_grad_mean",
            "geophys_grav_bouguer_std_mgal",
        ]:
            self.assertTrue((g[name].dropna() >= 0).all())
        self.assertTrue(
            (g.geophys_mag_abs_max_nt >= g.geophys_mag_mean_nt.abs())[
                g.cov_magnetic > 0
            ].all()
        )
        self.assertTrue(
            g.geophys_grav_bouguer_mean_mgal.dropna().between(-1500, 1500).all()
        )

    def test_world_class_sites(self):
        for name, (region, low, high, near, far) in SPOTS.items():
            row = self.obs.loc[self.obs.name == name].iloc[0]
            self.assertEqual(row.holdout_region, region)
            self.assertTrue(low < row.topo_elev_mean_m < high, name)
            self.assertTrue(near < row.tect_dist_convergent_km < far, name)
            self.assertTrue(
                row[
                    [
                        "geo_dominant_lith",
                        "geo_age_mid_ma",
                        "geophys_mag_mean_nt",
                        "geophys_grav_bouguer_mean_mgal",
                        "tect_plate_code",
                    ]
                ]
                .notna()
                .all()
            )
            if name == "Grasberg":
                self.assertTrue(0 < row.cov_magnetic < 1)

    def test_distance_signal_against_random_land(self):
        dist = self.data.tect_dist_convergent_km.astype(float)
        known = dist[self.known]
        other = dist[~self.known]
        # A distribution check only. No train/test split, parameter tuning or fitted model.
        reference = other.sample(n=len(known), random_state=42)
        self.assertLess(known.median(), reference.median())
        self.assertLess(
            mannwhitneyu(known, reference, alternative="less").pvalue, 0.001
        )
        for field in SIGNALS:
            saved = self.meta["geological_signal"]["comparison"][field]
            self.assertAlmostEqual(
                saved["usgs_cells"]["mean"],
                self.data.loc[self.known, field].astype(float).mean(),
            )
            self.assertAlmostEqual(
                saved["all_land"]["median"], self.data[field].astype(float).median()
            )

    def test_boundaries(self):
        path = PROCESSED / "tectonic_boundaries.geojson"
        self.assertLess(path.stat().st_size, 5_000_000)
        geo = json.loads(path.read_bytes())
        self.assertEqual(geo["type"], "FeatureCollection")
        kinds = set()
        for f in geo["features"]:
            self.assertEqual(f["type"], "Feature")
            geometry = shapely.geometry.shape(f["geometry"])
            self.assertEqual(geometry.geom_type, "LineString")
            self.assertTrue(geometry.is_valid and not geometry.is_empty)
            xy = shapely.get_coordinates(geometry)
            self.assertTrue((np.abs(xy) <= [180, 90]).all())
            self.assertTrue((np.abs(np.diff(xy[:, 0])) <= 180).all())
            kinds.add(f["properties"]["boundary_type"])
        self.assertTrue(
            {"convergent", "divergent", "transform"}
            <= kinds
            <= {"convergent", "divergent", "transform", "other"}
        )
        g = self.data
        np.testing.assert_array_equal(
            g.tect_dist_orogen_km.eq(0), g.tect_in_orogen.eq(1)
        )
        np.testing.assert_array_equal(
            g.tect_boundary_density_250km.gt(0), g.tect_dist_boundary_km.le(250)
        )
        np.testing.assert_allclose(
            g.tect_dist_boundary_km,
            g[
                [
                    "tect_dist_divergent_km",
                    "tect_dist_convergent_km",
                    "tect_dist_transform_km",
                ]
            ].min(axis=1),
        )

    def test_provenance(self):
        for name in ("grid", "features"):
            self.assertEqual(
                self.meta[name + "_sha256"], sha256(PROCESSED / f"{name}_h3_r4.parquet")
            )
        self.assertEqual(
            self.meta["tectonic_boundaries"]["sha256"],
            sha256(PROCESSED / "tectonic_boundaries.geojson"),
        )
        for key, records in self.meta["sources"].items():
            self.assertTrue(records, key)
            for record in records:
                self.assertTrue(record["url"].startswith("https://"))
                self.assertEqual(
                    datetime.fromisoformat(record["downloaded_at"]).utcoffset(),
                    timedelta(0),
                )
                self.assertRegex(record["sha256"], "^[a-f0-9]{64}$")
                path = RAW / record["filename"]
                if path.exists():
                    self.assertEqual(record["sha256"], sha256(path))
        for key in ("global", *REGIONS):
            g = (
                self.data
                if key == "global"
                else self.data[self.data.holdout_region == key]
            )
            self.assertEqual(
                self.meta["coverage"][key]["non_null_pct"],
                (100 * g.notna().mean()).round(6).to_dict(),
            )

    def test_independent_native_pixel_means(self):
        """Cross-check the rasterizer with H3's own inverse lookup near four real sites."""
        files = [
            ("noaa/" + ETOPO_FILE, "topo_elev_mean_m"),
            ("noaa/" + EMAG_STEM + "_UpCont_WGS84.tif", "geophys_mag_mean_nt"),
            ("gravity/WGM2012_bouguer.tif", "geophys_grav_bouguer_mean_mgal"),
            ("gravity/WGM2012_freeair.tif", "geophys_grav_freeair_mean_mgal"),
        ]
        if not all((RAW / p).exists() for p, _ in files):
            self.skipTest(
                "Rebuild native raster stages to run local pixel-level checks"
            )
        for path, attr in files:
            with rasterio.open(RAW / path) as src:
                for name in SPOTS:
                    site = self.obs.loc[self.obs.name == name].iloc[0]
                    r, c = src.index(site.lon, site.lat)
                    window = Window(c - 32, r - 32, 65, 65)
                    block = src.read(1, window=window, masked=True).filled(np.nan)
                    t = src.window_transform(window)
                    values = [
                        block[i, j]
                        for i, j in np.ndindex(block.shape)
                        if h3.latlng_to_cell(
                            t.f + (i + 0.5) * t.e, t.c + (j + 0.5) * t.a, 4
                        )
                        == site.h3_index
                    ]
                    self.assertAlmostEqual(
                        np.nanmean(values, dtype=float),
                        site[attr],
                        delta=0.001,
                        msg=f"{name} {attr}",
                    )


if __name__ == "__main__":
    unittest.main(verbosity=2)
