"""Regression checks against the real snapshot, with extra checks after a fresh download."""

import csv
import hashlib
import json
import unittest
from collections import Counter

import h3
import pyarrow.parquet as pq

from ingest_usgs_copper import DATA, MINERAL, SCHEMA


class CopperSnapshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = DATA / "processed" / f"deposits_{MINERAL}.parquet"
        cls.manifest = json.loads((DATA / "provenance" / f"usgs_{MINERAL}.json").read_text(encoding="utf-8"))
        cls.table = pq.read_table(cls.path)
        cls.sites = cls.table.to_pylist()

    def test_schema_and_provenance(self):
        self.assertEqual(self.table.schema, SCHEMA)
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), self.manifest["parquet_sha256"])
        self.assertEqual(len(self.sites), self.manifest["cleaned_row_count"])
        self.assertEqual(len(self.sites), len({s["deposit_id"] for s in self.sites}))
        self.assertEqual(len(self.sites), self.manifest["raw_row_count"] - 1)
        self.assertEqual(Counter(s["country"] for s in self.sites), self.manifest["country_breakdown"])
        self.assertEqual(sum(s["name"] == "Allard" for s in self.sites), 1)

    def test_spatial_and_assay_fields(self):
        for site in self.sites:
            self.assertEqual(site["mineral_id"], MINERAL)
            self.assertTrue(-90 <= site["lat"] <= 90 and -180 <= site["lon"] <= 180)
            self.assertEqual(site["h3_r4"], h3.latlng_to_cell(site["lat"], site["lon"], 4))
            if site["tonnage_mt"] is None or site["cu_grade_pct"] is None:
                self.assertIsNone(site["contained_cu_kt"])
            else:
                kt = site["tonnage_mt"] * 1000 * site["cu_grade_pct"] / 100
                self.assertAlmostEqual(site["contained_cu_kt"], kt)

    def test_historical_dates(self):
        years = [s["discovery_year"] for s in self.sites if s["discovery_year"] is not None]
        self.assertEqual(len(years), self.manifest["discovery_year_count"])
        self.assertEqual([min(years), max(years)], self.manifest["discovery_year_range"])
        dates = {s["name"]: s["discovery_year"] for s in self.sites}
        self.assertEqual(dates["Escondida"], 1981)
        # Singer has a date for Grasberg, but its point lies outside the matching radius.
        self.assertIsNone(dates["Grasberg"])

    def test_downloaded_coordinates_preserved(self):
        source = DATA / "raw" / self.manifest["filename"]
        if not source.exists():
            self.skipTest("Run ingestion to compare the snapshot with the raw USGS table")
        for record in (self.manifest, self.manifest["discovery_source"]):
            payload = (DATA / "raw" / record["filename"]).read_bytes()
            self.assertEqual(hashlib.sha256(payload).hexdigest(), record["sha256"])
        with source.open(encoding="cp1252", newline="") as f:
            observed = {
                (" ".join(r["DEPOSIT"].split()), float(r["LATITUDE"]), float(r["LONGITUDE"]))
                for r in csv.DictReader(f)
            }
        self.assertEqual(observed, {(s["name"], s["lat"], s["lon"]) for s in self.sites})
