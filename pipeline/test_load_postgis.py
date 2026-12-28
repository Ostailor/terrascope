"""Offline PostGIS import contract on the actual published files. No DSN required."""

import hashlib
import json
import unittest
from unittest.mock import patch

import pyarrow.parquet as pq
import shapely

import load_postgis as loader


class PostGISLoaderTests(unittest.TestCase):
    def test_snapshot_digest_is_stable_and_binds_index(self):
        minerals, artifacts, manifests = loader.validate_snapshot(loader.DATA)
        self.assertIn("copper", minerals)
        pin = manifests["embeddings_copper.json"]["artifacts_sha256"]
        self.assertEqual(
            artifacts["processed/faiss_geology_h3_r4.index"],
            pin["faiss_geology_h3_r4.index"],
        )
        canonical = json.dumps(artifacts, sort_keys=True, separators=(",", ":"))
        self.assertEqual(
            loader.snapshot_version(dict(reversed(list(artifacts.items())))),
            hashlib.sha256(canonical.encode()).hexdigest(),
        )

    def test_bad_pin_fails_before_deserializing_or_writing(self):
        hashes = loader.artifact_hashes(loader.DATA)
        hashes["processed/faiss_geology_h3_r4.index"] = "0" * 64
        with (
            patch.object(loader, "artifact_hashes", return_value=hashes),
            patch.object(loader, "_verify_faiss") as verify,
            patch.object(loader.psycopg, "connect") as connect,
        ):
            with self.assertRaisesRegex(ValueError, "faiss_geology_h3_r4"):
                loader.load("dbname=unused")
            verify.assert_not_called()
            connect.assert_not_called()

    def test_short_rings_at_antimeridian(self):
        grid = pq.read_table(
            loader.DATA / "processed/grid_h3_r4.parquet",
            columns=["h3_index", "lon", "lat"],
        )
        seam = 0
        for row in grid.to_pylist():
            if abs(row["lon"]) < 179:
                continue
            geom, alternate = loader.cell_polygons(row["h3_index"])
            shapes = [
                shapely.from_wkt(wkt.removeprefix("SRID=4326;"))
                for wkt in (geom, alternate)
                if wkt
            ]
            self.assertTrue(
                all(p.is_valid and p.bounds[2] - p.bounds[0] < 10 for p in shapes)
            )
            self.assertTrue(
                any(p.covers(shapely.Point(row["lon"], row["lat"])) for p in shapes)
            )
            if alternate:
                seam += 1
                self.assertAlmostEqual(shapes[0].centroid.x - shapes[1].centroid.x, 360)
        self.assertGreater(seam, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
