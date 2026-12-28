"""Check disjoint representation hygiene, spatial splits and exact retrieval."""

import json
import unittest
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import h3
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from features.common import PROCESSED, PROVENANCE, RAW, sha256
from ml import features, metrics, patches, spatial


def _check_transforms(cache):
    from ml import neural

    np.testing.assert_equal(neural.CHANNELS, patches.CHANNELS)
    grid = pd.read_parquet(PROCESSED / "grid_h3_r4.parquet")
    sites = pd.read_parquet(PROCESSED / "deposits_copper.parquet")
    frame = spatial.label_cells(grid, sites).join(
        pd.read_parquet(PROCESSED / "features_h3_r4.parquet").drop(columns="h3_index")
    )
    raw = np.load(cache, mmap_mode="r", allow_pickle=False)
    np.testing.assert_equal(raw.shape, (len(frame), 5, 9, 9))
    # Keep the original patch row IDs but remove every potentially leaking field.
    train, test = frame.iloc[::120], frame.iloc[1::120]
    x, t, info = neural.prepare(train, test, raw)
    geo = list(features.GEO_FEATURES)
    expected_x, expected_t, _ = neural.prepare(train[geo], test[geo], raw)
    np.testing.assert_array_equal(x.numpy(), expected_x.numpy())
    np.testing.assert_array_equal(t.numpy(), expected_t.numpy())
    combined = raw[train.index.append(test.index)]
    valid = np.isfinite(combined)
    np.testing.assert_equal(valid.all(), False)
    np.testing.assert_array_equal(x[:, 5:].numpy(), valid)
    np.testing.assert_array_equal(x[:, :5].numpy()[~valid], 0)
    tab_train, tab_test, _ = features.encode(train, test)
    missing = ~np.isfinite(np.concatenate([tab_train, tab_test]))
    np.testing.assert_array_equal(t[:, 51:].numpy(), missing)
    np.testing.assert_array_equal(t[:, :51].numpy()[missing], 0)
    np.testing.assert_allclose(
        info["patch"]["mean"],
        np.nanmean(raw[train.index], axis=(0, 2, 3), dtype=float),
    )
    np.testing.assert_allclose(
        info["tabular"]["mean"], np.nanmean(tab_train, axis=0, dtype=float)
    )
    np.testing.assert_equal(
        np.isfinite(x.numpy()).all() and np.isfinite(t.numpy()).all(), True
    )
    surface = list(neural.SURFACE_FEATURES)
    # Interventions on every excluded input must leave both physical tensors unchanged.
    changed = frame.copy()
    changed.loc[:, [key for key in geo if key not in surface]] = np.nan
    sample = frame.iloc[::120]
    changed_sample = changed.iloc[::120]
    image, surface_tab, meta = neural.prepare(
        sample[surface], test[surface], raw, surface_only=True
    )
    masked_image, masked_tab, _ = neural.prepare(
        changed_sample[surface], test[surface], raw, surface_only=True
    )
    np.testing.assert_array_equal(image.numpy(), masked_image.numpy())
    np.testing.assert_array_equal(surface_tab.numpy(), masked_tab.numpy())
    np.testing.assert_array_equal(image.numpy(), x.numpy())
    selected = [
        i
        for i, key in enumerate(info["tabular_columns_before_missing_flags"])
        if key in surface
    ]
    np.testing.assert_array_equal(
        surface_tab.numpy(), t.numpy()[:, selected + [i + 51 for i in selected]]
    )
    np.testing.assert_equal(surface_tab.shape[1], 72)
    np.testing.assert_equal(neural.SurfaceGeologyTectonicEncoder().stem.in_features, 72)
    np.testing.assert_equal(neural.MultimodalGeoNet().tabular.stem.in_features, 102)
    np.testing.assert_equal(
        set(meta["tabular_columns_before_missing_flags"]), set(surface)
    )
    for forbidden in (
        "site_count",
        "lat",
        "bias_abs_lat",
        "cov_magnetic",
        "tect_plate_code",
        "topo_elev_mean_m",
        "geophys_grav_grad_mean",
    ):
        with np.testing.assert_raises(ValueError):
            neural._surface_matrix(sample[surface + [forbidden]])
    with np.testing.assert_raises(ValueError):
        neural.fit_contrastive(frame[geo], raw)
    with np.testing.assert_raises(ValueError):
        neural.fit_contrastive(frame, raw)


class EmbeddingAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import faiss

        cls.meta = json.loads((PROVENANCE / "embeddings_copper.json").read_text())
        cls.phase3 = json.loads((PROVENANCE / "model_xgb_copper.json").read_text())
        cls.grid = pd.read_parquet(PROCESSED / "grid_h3_r4.parquet")
        cls.sites = pd.read_parquet(PROCESSED / "deposits_copper.parquet")
        cls.frame = spatial.label_cells(cls.grid, cls.sites).join(
            pd.read_parquet(PROCESSED / "features_h3_r4.parquet").drop(
                columns="h3_index"
            )
        )
        cls.table = pq.read_table(PROCESSED / "embeddings_h3_r4.parquet")
        cls.z = (
            cls.table["embedding"].combine_chunks().values.to_numpy().reshape(-1, 64)
        )
        cls.index = faiss.read_index(str(PROCESSED / "faiss_geology_h3_r4.index"))
        cls.pred = pd.read_parquet(PROCESSED / "multimodal_predictions_copper.parquet")

    def test_snapshot_lineage(self):
        for filename, digest in self.meta["inputs_sha256"].items():
            folder = PROCESSED if (PROCESSED / filename).exists() else PROVENANCE
            self.assertEqual(sha256(folder / filename), digest, filename)
        for filename, digest in self.meta["artifacts_sha256"].items():
            self.assertEqual(sha256(PROCESSED / filename), digest, filename)
        for filename, digest in self.meta["code_sha256"].items():
            self.assertEqual(sha256(Path(__file__).parent / filename), digest, filename)
        self.assertEqual(
            self.meta["patches"]["inputs"]["grid_sha256"],
            self.meta["inputs_sha256"]["grid_h3_r4.parquet"],
        )

    def test_encoder_allowlists(self):
        allowed = [
            k
            for k in self.frame
            if k.startswith(("tect_", "geo_", "geophys_", "topo_"))
            and k not in {"tect_plate_code", "geo_map_color_hex"}
        ]
        self.assertEqual(len(allowed), 37)
        self.assertEqual(set(allowed), set(features.GEO_FEATURES))
        self.assertEqual(self.meta["X_geo"], self.phase3["X_geo"])
        self.assertFalse(self.meta["contrastive"]["labels_used"])
        self.assertEqual(
            self.meta["contrastive"]["preprocessing"]["fit_cells"], len(self.grid)
        )
        physical = [
            "elevation_m",
            "slope_deg",
            "magnetic_nt",
            "bouguer_mgal",
            "freeair_mgal",
        ]
        self.assertEqual(self.meta["patches"]["channels"], physical)
        self.assertEqual(list(patches.CHANNELS), physical)
        contrast = self.meta["contrastive"]
        tect = [s for s in allowed if s.startswith("tect_")]
        geo = [s for s in allowed if s.startswith("geo_")]
        self.assertEqual((len(tect), len(geo)), (8, 14))
        self.assertEqual(contrast["view_a"], physical)
        self.assertEqual(set(contrast["view_b"]), set(tect + geo))
        self.assertEqual(contrast["view_b"], contrast["predictors"])
        prep = contrast["preprocessing"]
        self.assertEqual(prep["physical_channels_before_validity_flags"], physical)
        expanded = prep["tabular_columns_before_missing_flags"]
        self.assertEqual(set(expanded), set(tect + geo))
        self.assertEqual(len(expanded), 36)
        self.assertFalse(any(s.startswith(("topo_", "geophys_")) for s in expanded))
        self.assertIn("SurfaceGeologyTectonicEncoder", contrast["architecture"])
        self.assertTrue(np.isfinite(contrast["epoch_losses"]).all())
        runs = [s["training"] for s in self.meta["supervised"]["splits"].values()]
        for audit in runs:
            self.assertEqual(audit["predictors"], self.phase3["X_geo"])
            prep = audit["preprocessing"]
            self.assertEqual(prep["physical_channels_before_validity_flags"], physical)
            self.assertEqual(
                set(prep["tabular_columns_before_missing_flags"]), set(allowed)
            )
            self.assertEqual(len(prep["tabular_columns_before_missing_flags"]), 51)
            self.assertTrue(np.isfinite(audit["epoch_losses"]).all())

    def test_training_only_transforms_and_native_masks(self):
        cache = RAW / self.meta["patches"]["filename"]
        if not cache.exists():
            self.skipTest("Build the local patch cache to audit raw pixel masks")
        self.assertEqual(sha256(cache), self.meta["patches"]["sha256"])
        # Some wheels bundle different OpenMP runtimes. Isolate PyTorch from FAISS.
        with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
            pool.submit(_check_transforms, cache).result()

    def test_canonical_order_faiss_and_unit_norms(self):
        import faiss

        self.assertEqual(len(self.grid), 82850)
        self.assertTrue(
            self.grid.h3_index.is_unique and self.grid.h3_index.is_monotonic_increasing
        )
        self.assertEqual(self.table.schema.field("h3_index").type, pa.string())
        self.assertEqual(
            self.table.schema.field("embedding").type, pa.list_(pa.float32(), 64)
        )
        self.assertEqual(
            self.table["h3_index"].to_pylist(), self.grid.h3_index.tolist()
        )
        self.assertIsInstance(self.index, faiss.IndexFlatIP)
        self.assertEqual(self.index.metric_type, faiss.METRIC_INNER_PRODUCT)
        self.assertEqual(self.z.shape, (82850, 64))
        self.assertEqual((self.index.ntotal, self.index.d), self.z.shape)
        np.testing.assert_array_equal(
            self.z, self.index.reconstruct_n(0, len(self.grid))
        )
        self.assertTrue(np.isfinite(self.z).all() and (self.z >= 0).all())
        self.assertLess(float(np.max(np.abs(np.linalg.norm(self.z, axis=1) - 1))), 1e-4)

    def test_numpy_faiss_top_k_parity(self):
        rows = np.linspace(0, len(self.grid) - 1, 33, dtype=int)
        scores, ids = self.index.search(self.z[rows], 12)
        # Independent full float64 products. Check scores and their row IDs.
        dot = self.z[rows].astype(float) @ self.z.astype(float).T
        expected = np.sort(np.partition(dot, -12, axis=1)[:, -12:], axis=1)[:, ::-1]
        actual = np.take_along_axis(dot, ids, axis=1)
        self.assertLess(float(np.max(np.abs(expected - scores))), 1e-5)
        self.assertLess(float(np.max(np.abs(expected - actual))), 1e-5)
        self.assertTrue(all(len(set(rank)) == 12 for rank in ids))

    def test_shared_spatial_splits_and_benchmarks(self):
        pred = self.pred
        previous = pd.read_parquet(PROCESSED / "predictions_copper.parquet")
        np.testing.assert_array_equal(pred.h3_index, self.grid.h3_index)
        np.testing.assert_array_equal(pred.spatial_fold, previous.spatial_fold)
        self.assertTrue(pred.holdout_region.equals(self.grid.holdout_region))
        self.assertTrue(pred.multimodal_score.between(0, 1).all())
        self.assertTrue(pred.blind_score.isna().equals(self.grid.holdout_region.isna()))
        self.assertEqual(pred.blind_score.count(), 7524)
        runs = self.meta["supervised"]["splits"]
        self.assertEqual(
            set(runs),
            {
                *(f"global/{k}" for k in range(5)),
                *(f"blind/{r}" for r in spatial.REGIONS),
            },
        )
        for key, run in runs.items():
            group, identifier = key.split("/")
            prior = (
                self.phase3["global_cv"]["folds"][key]
                if group == "global"
                else self.phase3["lro"][identifier]["audit"]
            )
            for part in ("train_rows_sha256", "test_rows_sha256"):
                self.assertEqual(run[part], prior[part])
                self.assertEqual(run["training"][part], prior[part])
            self.assertEqual(
                run["training"]["preprocessing"]["fit_cells"], prior["train_cells"]
            )
            self.assertEqual(run["training"]["seed"], prior["seed"])
        benchmark = self.meta["benchmark"]
        comparisons = [
            (
                benchmark["global_cv"],
                self.phase3["global_cv"]["ablation"],
                self.frame,
                pred.multimodal_score,
            )
        ]
        for region in spatial.REGIONS:
            keep = self.grid.holdout_region == region
            comparisons.append(
                (
                    benchmark["lro"][region],
                    self.phase3["lro"][region]["ablation"],
                    self.frame[keep],
                    pred.blind_score[keep],
                )
            )
        for report, reference, subset, scores in comparisons:
            self.assertTrue(scores.between(0, 1).all())
            self.assertEqual(set(report), {*reference, "multimodal_nn"})
            actual = metrics.evaluate(subset, scores.to_numpy())
            for field in (
                "roc_auc",
                "average_precision",
                "deposit_roc_auc",
                "deposit_average_precision",
            ):
                self.assertAlmostEqual(report["multimodal_nn"][field], actual[field])
            self.assertEqual(report["multimodal_nn"]["capture"], actual["capture"])
            for model, r in reference.items():
                self.assertEqual(report[model]["capture"], r["capture"])

    def test_cross_regional_lift(self):
        from ml import retrieval

        report = self.meta["retrieval"]
        occupied = self.frame.y_site.to_numpy(dtype=bool)
        self.assertEqual(report["query_count"], 1415)
        self.assertEqual(report["k"], 10)
        self.assertEqual(report["min_distance_km"], 500)
        self.assertAlmostEqual(report["base_rate"], occupied.mean())
        self.assertGreater(report["contrastive"]["lift"], 1.0)
        xyz = retrieval._xyz(self.frame)
        source = np.flatnonzero(occupied)
        raw = retrieval.make_index(retrieval.standardized_geo(self.frame))
        for key, index in (("contrastive", self.index), ("raw_geo", raw)):
            found = retrieval.distant_neighbors(index, xyz, source, 10, 500)
            distances = np.linalg.norm(xyz[source, None, :] - xyz[found], axis=-1)
            self.assertTrue(
                (distances > 2 * np.sin(500 / (2 * spatial.RADIUS_KM))).all()
            )
            precision = occupied[found].mean()
            self.assertAlmostEqual(precision, report[key]["precision_at_10"])
            self.assertAlmostEqual(precision / report["base_rate"], report[key]["lift"])
        self.assertEqual(report["coherence"]["query_count"], len(self.grid))
        self.assertEqual(report["coherence"]["min_distance_km"], 1500)
        for name in retrieval.COHERENCE_FIELDS:
            self.assertTrue(-1 <= report["coherence"]["pearson"][name] <= 1)
            self.assertGreater(report["coherence"]["valid_pairs"][name], 0)

    def test_before_after_audit(self):
        comparison = self.meta["comparison"]
        archive = PROVENANCE / comparison["phase6_manifest"]
        self.assertEqual(sha256(archive), comparison["phase6_sha256"])
        original = json.loads(archive.read_text())
        self.assertEqual(original["retrieval"], comparison["phase6_overlapping"])
        self.assertEqual(self.meta["retrieval"], comparison["phase7_disjoint"])
        if comparison["same_geographic_feature_and_observation_inputs"]:
            self.assertEqual(
                original["retrieval"]["raw_geo"]["hits"],
                self.meta["retrieval"]["raw_geo"]["hits"],
            )
        for run in ("phase6_overlapping", "phase7_disjoint", "standardized_physical"):
            pearson = comparison[run]["coherence"]["pearson"]
            self.assertEqual(len(pearson), 4)
            self.assertTrue(all(-1 <= r <= 1 for r in pearson.values()))

    def test_landmark_matches(self):
        from ml import retrieval

        frame = self.grid.set_index("h3_index")
        for name in retrieval.LANDMARKS:
            key = self.sites.loc[self.sites.name == name, "h3_r4"].item()
            source = frame.loc[key]
            i = frame.index.get_loc(key)
            dot = self.z @ self.z[i]
            # Independent haversine distance, including neighbors over the dateline.
            y, x = np.deg2rad(frame[["lat", "lon"]].to_numpy()).T
            sy, sx = np.deg2rad([source.lat, source.lon])
            dist = (
                2
                * spatial.RADIUS_KM
                * np.arcsin(
                    np.sqrt(
                        np.sin((y - sy) / 2) ** 2
                        + np.cos(y) * np.cos(sy) * np.sin((x - sx) / 2) ** 2
                    ).clip(0, 1)
                )
            )
            for section in ("spots", "spots_other_continent"):
                entries = self.meta["retrieval"][section][name]
                self.assertEqual(len(entries), 5)
                mask = dist > 1500
                if section == "spots_other_continent":
                    mask &= (
                        frame.continent.notna() & frame.continent.ne(source.continent)
                    ).to_numpy(bool)
                expected = np.sort(dot[mask])[-5:][::-1]
                for entry, match in zip(entries, expected, strict=True):
                    target = frame.index.get_loc(entry["h3_index"])
                    self.assertTrue(mask[target])
                    point = frame.iloc[target]
                    distance = h3.great_circle_distance(
                        (source.lat, source.lon), (point.lat, point.lon), unit="km"
                    )
                    self.assertAlmostEqual(distance, entry["distance_km"], places=6)
                    self.assertAlmostEqual(dot[target], match, places=5)
                    self.assertAlmostEqual(entry["cosine_similarity"], match, places=5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
