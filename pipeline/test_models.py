"""Audit recorded training membership, replay held-out boosters and verify published metrics."""

import json
import unittest
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import xgboost as xgb
from scipy.spatial import cKDTree
from scipy.special import expit
from sklearn.metrics import average_precision_score, roc_auc_score

from features.common import PROCESSED, PROVENANCE, sha256
from ml import engine, features, metrics, spatial
from ml.engine import MODELS, PRIMARY, SEED
from train_copper import load_inputs


def read_json(path):
    return json.loads(
        path.read_text(), parse_constant=lambda v: (_ for _ in ()).throw(ValueError(v))
    )


class ModelAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.sites, cls.buffers, cls.hashes = load_inputs("copper")
        cls.pred = pd.read_parquet(PROCESSED / "predictions_copper.parquet")
        cls.shap = pd.read_parquet(PROCESSED / "shap_copper.parquet")
        cls.blind = pd.read_parquet(PROCESSED / "blind_predictions_copper.parquet")
        cls.meta = read_json(PROVENANCE / "model_xgb_copper.json")
        cls.global_cv = cls.meta["global_cv"]
        cls.regions = read_json(PROCESSED / "blind_metrics_copper.json")["regions"]
        cls.archive = ZipFile(PROCESSED / "models_copper.zip")
        cls.addClassCleanup(cls.archive.close)

    def test_input_and_output_integrity(self):
        self.assertEqual(self.meta["inputs_sha256"], self.hashes)
        for filename, expected in self.meta["artifacts_sha256"].items():
            self.assertEqual(sha256(PROCESSED / filename), expected)
        for filename, expected in self.meta["code_sha256"].items():
            path = Path(__file__).parent / filename
            # New packages can change the live lockfile without changing the
            # environment used to train the already published Phase 3 ensemble.
            if filename == "uv.lock" and sha256(path) != expected:
                path = path.parent / "locks/phase3.uv.lock"
            self.assertEqual(sha256(path), expected)
        self.assertEqual(len(self.data), 82850)
        self.assertEqual(len(self.blind), 7524)
        self.assertTrue(self.data.h3_index.is_unique)
        for table in (self.pred, self.shap, self.blind):
            keys = (
                self.data.loc[self.data.holdout_region.notna()]
                if table is self.blind
                else self.data
            )
            np.testing.assert_array_equal(table.h3_index, keys.h3_index)
            self.assertTrue(table.mineral_id.eq("copper").all())
            self.assertFalse(table.isna().any().any())
            self.assertTrue(np.isfinite(table.select_dtypes("number")).all().all())
        for name in ("predictions", "shap", "blind_predictions"):
            schema = pq.read_schema(PROCESSED / f"{name}_copper.parquet")
            self.assertEqual(schema.field("h3_index").type, pa.string())
            for field in schema:
                if field.name.startswith(("shap_", "score_")) or field.name in {
                    "prospectivity_score",
                    "prospectivity_percentile",
                    "mean_oob_margin",
                    "exploration_propensity",
                    "uncertainty_score",
                    "uncertainty_data_gap",
                    "uncertainty_ensemble_std",
                    "blind_score",
                    "blind_uncertainty_std",
                }:
                    self.assertEqual(field.type, pa.float32())
        schema = pq.read_schema(PROCESSED / "grid_h3_r4.parquet")
        self.assertEqual(schema.field("land_area_km2").type, pa.float64())
        area = self.data.land_area_km2
        self.assertTrue(((area > 0) & (area <= self.data.area_km2)).all())
        self.assertAlmostEqual(area.sum(), 134477405.6859172, delta=1e-4)

    def test_labels_and_feature_hygiene(self):
        self.assertEqual(self.pred.y_site.sum(), 1415)
        self.assertEqual(self.pred.y_deposit.sum(), 589)
        for field, rows in [
            ("site", self.sites),
            ("deposit", self.sites[self.sites.status == "deposit"]),
        ]:
            counts = (
                rows.h3_r4.value_counts()
                .reindex(self.pred.h3_index, fill_value=0)
                .to_numpy()
            )
            np.testing.assert_array_equal(counts, self.pred[field + "_count"])
            np.testing.assert_array_equal(counts > 0, self.pred["y_" + field])
        metadata = read_json(PROCESSED / "feature_metadata.json")
        allowed = {
            s for s in self.data if s.startswith(("geo_", "tect_", "topo_", "geophys_"))
        }
        allowed -= {"tect_plate_code", "geo_map_color_hex"}
        self.assertEqual(len(allowed), 37)
        self.assertEqual(set(self.meta["X_geo"]), allowed)
        self.assertEqual(set(metadata), allowed)
        self.assertEqual(metadata, features.METADATA)
        self.assertEqual(
            set(self.meta["X_bias"]),
            {
                "bias_dist_coast_km",
                "bias_dist_city_km",
                "bias_abs_lat",
                "bias_geology_unit_density",
            },
        )
        for v in metadata.values():
            self.assertEqual(set(v), {"label", "unit", "domain", "description"})
            self.assertTrue(all(v.values()))
            self.assertIn(v["domain"], features.DOMAINS.values())
        # Run the real encoder with and without all possible leaking fields.
        a = self.data.iloc[:1000]
        b = self.data.iloc[1000:]
        x, z, names = features.encode(a, b)
        only = list(allowed)
        gx, gz, gn = features.encode(a[only], b[only])
        self.assertEqual(set(names), allowed)
        self.assertEqual(names, gn)
        np.testing.assert_array_equal(x, gx)
        np.testing.assert_array_equal(z, gz)
        for cat, levels in features.CATEGORIES.items():
            selected = z[:, np.asarray(names) == cat]
            self.assertEqual(selected.shape[1], len(levels))
            self.assertTrue(np.isnan(selected[b[cat].isna()]).all())
            np.testing.assert_array_equal(selected[b[cat].notna()].sum(axis=1), 1)

    def _verify_split(self, path, train, test, audit, published, explain):
        """Check the precise ordered row list for every primary fit, then replay every prediction."""
        for part, frame in [("train", train), ("test", test)]:
            payload = self.archive.read(f"{path}/{part}.u32")
            self.assertEqual(engine.digest(payload), audit[part + "_rows_sha256"])
            np.testing.assert_array_equal(np.frombuffer(payload, "<u4"), frame.index)
        observed, weights, parameters = engine.propensity(train, test)
        np.testing.assert_allclose(
            observed, published.exploration_propensity, atol=1e-6
        )
        np.testing.assert_allclose(
            parameters["coefficients"], audit["propensity"]["coefficients"], atol=1e-6
        )
        self.assertAlmostEqual(weights.mean(), 1, places=6)
        self.assertGreater(weights.std(), 0)
        _, matrix, names = features.encode(train.iloc[:0], test)
        dm = xgb.DMatrix(matrix, nthread=1)
        pred, margin = [], []
        sample_shap = np.zeros((8, len(names) + 1))
        self.assertEqual(len(audit["bags"]), 8)
        for bag in audit["bags"]:
            prefix = bag["prefix"]
            self.assertTrue(prefix.startswith(path + "/"))
            payload = self.archive.read(prefix + ".u32")
            self.assertEqual(engine.digest(payload), bag["train_rows_sha256"])
            rows = np.frombuffer(payload, "<u4")
            self.assertTrue(np.isin(rows, train.index).all())
            self.assertEqual(len(rows), len(np.unique(rows)))
            positives = train.index[train.y_site == 1]
            np.testing.assert_array_equal(rows[: len(positives)], positives)
            self.assertEqual(len(rows), 7 * len(positives))
            selected = engine.sample(train.y_site.to_numpy(), bag["seed"])
            np.testing.assert_array_equal(rows, train.index[selected])
            raw = self.archive.read(prefix + ".ubj")
            self.assertEqual(engine.digest(raw), bag["booster_sha256"])
            booster = xgb.Booster(model_file=bytearray(raw))
            booster.set_param({"nthread": 1})
            self.assertEqual(booster.num_features(), len(names))
            current = booster.predict(dm, output_margin=True)
            margin.append(current)
            pred.append(expit(current.astype(float)))
            if explain:
                sample_shap += booster.predict(
                    dm.slice(np.arange(8)), pred_contribs=True, approx_contribs=False
                )
        mean, std = np.mean(pred, axis=0), np.std(pred, axis=0)
        np.testing.assert_allclose(
            mean,
            published.prospectivity_score if explain else published.blind_score,
            atol=2e-7,
        )
        np.testing.assert_allclose(
            std,
            published.uncertainty_ensemble_std
            if explain
            else published.blind_uncertainty_std,
            atol=2e-7,
        )
        if explain:
            np.testing.assert_allclose(
                np.mean(margin, axis=0, dtype=float),
                published.mean_oob_margin,
                atol=1e-6,
            )
            group = self.shap.loc[test.index[:8]]
            for feature in features.GEO_FEATURES:
                actual = (
                    sample_shap[:, :-1][:, np.asarray(names) == feature].sum(axis=1) / 8
                )
                np.testing.assert_allclose(actual, group["shap_" + feature], atol=1e-6)
            np.testing.assert_allclose(
                sample_shap[:, -1] / 8, group.shap_base_value, atol=1e-6
            )

    def test_every_global_booster_is_out_of_block(self):
        labels = spatial.folds(self.data, SEED)
        np.testing.assert_array_equal(self.pred.spatial_fold, labels)
        self.assertEqual(self.data.spatial_block_id.nunique(), 481)
        visits = np.zeros(len(labels), int)
        for fold in range(5):
            held = labels == fold
            visits[held] += 1
            train, test = self.data[~held], self.data[held]
            path = f"global/{fold}"
            audit = self.global_cv["folds"][path]
            self.assertEqual(set(test.spatial_block_id), set(audit["test_blocks"]))
            self.assertFalse(set(test.spatial_block_id) & set(train.spatial_block_id))
            self.assertEqual(test.y_site.sum(), 283)
            self._verify_split(path, train, test, audit, self.pred[held], True)
        np.testing.assert_array_equal(visits, 1)

    def test_all_blind_training_rows_outside_geodesic_buffers(self):
        # Independent Euclidean chord distances on the unit sphere vs the haversine training code.
        lat, lon = np.radians(self.data[["lat", "lon"]].to_numpy()).T
        xyz = np.column_stack(
            (np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat))
        )
        for region, report in self.regions.items():
            held = self.data.holdout_region.eq(region).to_numpy(bool, na_value=False)
            chord = cKDTree(xyz[held]).query(xyz)[0]
            distance = 2 * 6371.007180918475 * np.arcsin(np.minimum(chord / 2, 1))
            excluded = (distance <= 150) & ~held
            np.testing.assert_array_equal(self.buffers[region], excluded)
            self.assertEqual(report["buffer"]["cells"], excluded.sum())
            for label in ["site", "deposit"]:
                self.assertEqual(
                    report["buffer"][label + "s"],
                    self.data.loc[excluded, label + "_count"].sum(),
                )
            published = self.blind[self.blind.holdout_region == region]
            np.testing.assert_array_equal(
                published.h3_index, self.data.loc[held, "h3_index"]
            )
            self._verify_split(
                "blind/" + region,
                self.data[distance > 150],
                self.data[held],
                report["audit"],
                published,
                False,
            )

    def test_inner_validation_excludes_all_blind_areas(self):
        permitted = self.data.holdout_region.isna().to_numpy() & ~np.logical_or.reduce(
            list(self.buffers.values())
        )
        for i in range(5):
            eligible = self.data[permitted & self.pred.spatial_fold.ne(i).to_numpy()]
            report = self.global_cv["nested_validation"]["results"][f"global/{i}"]
            ids = spatial.folds(eligible, report["fold_seed"], 3)
            self.assertEqual(len(report["splits"]), 3)
            for k, audit in enumerate(report["splits"]):
                train, test = eligible[ids != k], eligible[ids == k]
                self.assertFalse(
                    set(train.spatial_block_id) & set(test.spatial_block_id)
                )
                for split, rows in [("train", train), ("test", test)]:
                    self.assertEqual(
                        engine.digest(engine.row_bytes(rows)),
                        audit[split + "_rows_sha256"],
                    )

    def test_percentiles_and_uncertainty(self):
        p = self.pred
        order = np.lexsort((p.h3_index, -p.prospectivity_score))
        area = self.data.land_area_km2.to_numpy()
        pct = 100 * (1 - np.cumsum(area[order]) / area.sum())
        np.testing.assert_allclose(
            p.prospectivity_percentile.to_numpy()[order], pct, atol=5e-6, rtol=0
        )
        self.assertTrue(p.prospectivity_percentile.between(0, 100).all())
        levels = np.select(
            [
                p.prospectivity_percentile >= 95,
                p.prospectivity_percentile >= 85,
                p.prospectivity_percentile >= 60,
            ],
            ["Very High", "High", "Moderate"],
            default="Low",
        )
        np.testing.assert_array_equal(p.prospectivity_tier, levels)
        for name in [
            "prospectivity_score",
            "exploration_propensity",
            "uncertainty_score",
            "uncertainty_data_gap",
            "uncertainty_ensemble_std",
        ]:
            self.assertTrue(p[name].between(0, 1).all())
        gap = 1 - self.data[list(engine.GAP)].astype(float).mean(axis=1)
        score = 0.6 * np.minimum(p.uncertainty_ensemble_std * 10, 1) + 0.4 * gap
        np.testing.assert_allclose(p.uncertainty_data_gap, gap, atol=1e-7)
        np.testing.assert_allclose(p.uncertainty_score, score, atol=1e-7)
        tiers = np.select(
            [p.uncertainty_score >= 0.4, p.uncertainty_score >= 0.2],
            ["High", "Moderate"],
            default="Low",
        )
        np.testing.assert_array_equal(tiers, p.uncertainty_tier)

    def test_tree_shap_margin_domains_and_drivers(self):
        shap = self.shap
        fields = ["shap_" + key for key in features.GEO_FEATURES]
        domain_cols = ["shap_domain_" + key for key in features.DOMAINS]
        self.assertEqual(
            set(shap.columns),
            {"h3_index", "mineral_id", "shap_base_value", *fields, *domain_cols},
        )
        for cols in (fields, domain_cols):
            reconstructed = shap[cols].astype(float).sum(axis=1) + shap.shap_base_value
            self.assertLess(
                (reconstructed - self.pred.mean_oob_margin).abs().max(), 1e-4
            )
        for key, label in features.DOMAINS.items():
            cols = [
                "shap_" + k
                for k, v in features.METADATA.items()
                if v["domain"] == label
            ]
            np.testing.assert_allclose(
                shap[cols].astype(float).sum(axis=1),
                shap["shap_domain_" + key],
                atol=1e-6,
            )
        importance = (
            shap[fields].astype(float).abs().mean().sort_values(ascending=False)
        )
        ranked = [s.removeprefix("shap_") for s in importance.index]
        self.assertEqual(
            ranked, [s["feature"] for s in self.global_cv["global_shap_importance"]]
        )
        top = ranked[:15]
        for prefix in (
            "tect_dist_convergent",
            "geo_neighbor_frac_igneous",
            "topo_",
            "geophys_mag_",
            "geophys_grav_",
        ):
            self.assertTrue(any(key.startswith(prefix) for key in top))

    def test_ablation_metrics_and_all_recovery_records(self):
        groups = [(self.pred, self.global_cv["ablation"], "prospectivity_score")]
        recovered = set()
        for region, report in self.regions.items():
            b = self.blind[self.blind.holdout_region == region].sort_values(
                "blind_rank"
            )
            groups.append((b, report["ablation"], "blind_score"))
            self.assertEqual(report["ablation"], self.meta["lro"][region]["ablation"])
            self.assertTrue(b.blind_score.is_monotonic_decreasing)
            np.testing.assert_array_equal(b.blind_rank, np.arange(1, len(b) + 1))
            land = (
                self.data.set_index("h3_index")
                .loc[b.h3_index, "land_area_km2"]
                .to_numpy()
            )
            pct = land.cumsum() * 100 / land.sum()
            np.testing.assert_allclose(pct, b.top_area_pct, atol=1e-9)
            np.testing.assert_allclose(100 - pct, b.blind_area_percentile, atol=1e-9)
            for budget in metrics.BUDGETS:
                np.testing.assert_array_equal(pct <= budget, b[f"in_top_{budget}pct"])
            lookup = b.set_index("h3_index")
            for row in report["site_recovery"]:
                self.assertNotIn(row["deposit_id"], recovered)
                recovered.add(row["deposit_id"])
                cell = lookup.loc[row["h3_index"]]
                self.assertEqual(row["blind_rank"], cell.blind_rank)
                self.assertEqual(row["top_area_pct"], cell.top_area_pct)
        self.assertEqual(
            recovered,
            set(
                self.sites.loc[self.sites.h3_r4.isin(self.blind.h3_index), "deposit_id"]
            ),
        )
        for group, results, primary in groups:
            self.assertEqual(set(results), set(MODELS))
            for model, report in results.items():
                key = primary if model == PRIMARY else "score_" + model
                ordered = group.sort_values([key, "h3_index"], ascending=[False, True])
                land = (
                    self.data.set_index("h3_index")
                    .loc[ordered.h3_index, "land_area_km2"]
                    .to_numpy()
                )
                area = land.cumsum() * 100 / land.sum()
                area[-1] = 100
                for prefix, target in [("", "y_site"), ("deposit_", "y_deposit")]:
                    self.assertAlmostEqual(
                        report[prefix + "roc_auc"],
                        roc_auc_score(ordered[target], ordered[key]),
                    )
                    self.assertAlmostEqual(
                        report[prefix + "average_precision"],
                        average_precision_score(ordered[target], ordered[key]),
                    )
                self.assertEqual(len(report["curve"]), 101)
                for target, col in metrics.TARGETS.items():
                    hits = np.r_[0, ordered[col].to_numpy().cumsum()]
                    expected = (
                        hits[area.searchsorted(np.arange(101), side="right")] / hits[-1]
                    )
                    np.testing.assert_allclose(
                        expected, [r[target + "_recall"] for r in report["curve"]]
                    )
                    for budget in metrics.BUDGETS:
                        point = report["capture"][str(budget)]
                        self.assertAlmostEqual(
                            point[target + "_lift"], expected[budget] * 100 / budget
                        )
                        self.assertAlmostEqual(
                            point[target + "_recall"], expected[budget]
                        )

    def test_ranking_improves_on_random_background(self):
        primary = self.global_cv["ablation"][PRIMARY]
        self.assertGreater(primary["roc_auc"], 0.7)
        self.assertGreater(primary["average_precision"], self.pred.y_site.mean())
        blind = [r["ablation"][PRIMARY] for r in self.regions.values()]
        self.assertEqual(len(blind), 5)
        for target in ("site", "deposit", "cell"):
            lifts = [r["capture"]["10"][target + "_lift"] for r in blind]
            self.assertGreater(np.mean(lifts), 1.5)
            self.assertGreaterEqual(sum(value > 1 for value in lifts), 3)

    def test_reproducible_refit(self):
        # Refit both variants and both baselines from scratch using a real blinded split.
        held = self.data.holdout_region.eq("peru").to_numpy(bool, na_value=False)
        audit = self.regions["peru"]["audit"]
        refit = engine.fit_split(
            self.data[~(held | self.buffers["peru"])],
            self.data[held],
            audit["seed"],
            "blind/peru",
        )
        expected = self.blind[self.blind.holdout_region == "peru"]
        for model, scores in refit.scores.items():
            key = "blind_score" if model == PRIMARY else "score_" + model
            np.testing.assert_allclose(scores, expected[key], rtol=1e-6, atol=1e-7)
        np.testing.assert_array_equal(refit.propensity, expected.exploration_propensity)


if __name__ == "__main__":
    unittest.main(verbosity=2)
