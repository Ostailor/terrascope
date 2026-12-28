"""Verify all blind presentations independently against the Phase 3 snapshots."""

import hashlib
import inspect
import json
import statistics
import time
from itertools import accumulate
from typing import get_args
from zipfile import ZipFile

import duckdb
import h3
import numpy as np
import pytest
from app.main import app
from app.models import PRIMARY, ModelKey
from app.storage.base import DataStore
from app.storage.blind import BlindChallenge
from app.storage.duckdb_store import PROCESSED_DIR, DuckDBParquetStore, DuckSnapshot
from app.storage.postgis_store import PostGISStore
from fastapi.testclient import TestClient

SUMMARY = "/api/blind/summary"
REGION = "/api/blind/region/"
KEYS = get_args(ModelKey)
REGIONS = ("chile", "peru", "tethyan_belt", "indonesia_sw_pacific", "sw_usa")
BUDGETS = (1, 5, 10, 20)
FIELDS = (
    "roc_auc",
    "average_precision",
    "deposit_roc_auc",
    "deposit_average_precision",
    "capture",
)
DENOMINATORS = {
    "site": "sites",
    "deposit": "deposits",
    "cell": "positive_cells",
    "deposit_cell": "deposit_cells",
}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test:
        yield test


@pytest.fixture(scope="module")
def regions():
    return json.loads((PROCESSED_DIR / "blind_metrics_copper.json").read_text())[
        "regions"
    ]


@pytest.fixture(scope="module")
def reference():
    with duckdb.connect() as conn:

        def read(name):
            table = conn.read_parquet(str(PROCESSED_DIR / (name + ".parquet")))
            return [
                dict(zip(table.columns, row, strict=True)) for row in table.fetchall()
            ]

        grid = sorted(read("grid_h3_r4"), key=lambda x: x["h3_index"])
        cells = {cell["h3_index"]: cell for cell in grid}
        for row in read("blind_predictions_copper"):
            cells[row["h3_index"]].update(row)
        sites = read("deposits_copper")
    return grid, sites


@pytest.mark.parametrize("model", KEYS)
def test_summary_and_pooled_denominators(client, regions, model):
    response = client.get(SUMMARY, params={"mineral": "copper", "model": model})
    assert response.status_code == 200
    summary = response.json()
    assert summary["mineral_id"] == "copper" and summary["model"] == model
    assert summary["buffer_km"] == 150 and summary["method_note"]
    assert [r["region_id"] for r in summary["regions"]] == list(REGIONS)
    pooled = summary["pooled"]
    assert [
        pooled[k]
        for k in ("cells", "sites", "deposits", "positive_cells", "deposit_cells")
    ] == [7524, 1001, 371, 519, 222]
    for row in summary["regions"]:
        expected = regions[row["region_id"]]
        for part in ("train", "buffer", "test"):
            assert row[part] == expected[part]
        assert row["land_area_km2"] == expected["test"]["land_area_km2"]
        for key in FIELDS:
            assert row[key] == expected["ablation"][model][key]
    for budget in BUDGETS:
        bucket = pooled["capture"][str(budget)]
        points = [
            r["ablation"][model]["capture"][str(budget)] for r in regions.values()
        ]
        for target, denom in DENOMINATORS.items():
            count = sum(x[target + "_hits"] for x in points)
            assert bucket[target + "_hits"] == count
            assert bucket[target + "_recall"] == count / pooled[denom]
            assert bucket[target + "_lift"] == count / pooled[denom] / (budget / 100)
        area = sum(
            p["realized_area_pct"] * r["test"]["land_area_km2"]
            for p, r in zip(points, regions.values())
        )
        assert bucket["realized_area_pct"] == pytest.approx(
            area / pooled["land_area_km2"]
        )


@pytest.mark.parametrize("model", KEYS)
@pytest.mark.parametrize("region", REGIONS)
def test_every_rank_capture_curve_and_site(client, reference, regions, model, region):
    response = client.get(REGION + region, params={"model": model, "mineral": "copper"})
    assert response.status_code == 200
    assert response.headers["content-encoding"] == "gzip"
    assert int(response.headers["content-length"]) < 750_000
    detail = response.json()
    assert detail["model"] == model and detail["mineral_id"] == "copper"
    assert detail["region_id"] == region and detail["uncertainty_model"] == PRIMARY
    expected = regions[region]
    for key in FIELDS + ("curve",):
        assert detail[key] == expected["ablation"][model][key]
        for variant in KEYS:
            assert (
                detail["model_comparison"][variant][key]
                == expected["ablation"][variant][key]
            )
    assert len(detail["curve"]) == 101
    assert len(detail["cells"]) == detail["test"]["cells"]
    assert (
        sum(c["site_count"] for c in detail["cells"])
        == len(detail["sites"])
        == detail["test"]["sites"]
    )
    assert (
        sum(c["deposit_count"] for c in detail["cells"]) == detail["test"]["deposits"]
    )

    # Python tuple ordering and a sequential float64 accumulator are independent
    # from the serving code's stable NumPy sort, including for tied cell scores.
    grid, sites = reference
    score = "blind_score" if model == PRIMARY else "score_" + model
    ordered = sorted(
        (x for x in grid if x["holdout_region"] == region),
        key=lambda c: (-c[score], c["h3_index"]),
    )
    total = list(accumulate(x["land_area_km2"] for x in ordered))
    index = {}
    west, south, east, north = detail["bbox"]
    for rank, (raw, cell) in enumerate(zip(ordered, detail["cells"], strict=True), 1):
        pct = total[rank - 1] * 100 / total[-1] if rank < len(total) else 100
        assert cell["blind_score"] == raw[score]
        assert cell["blind_rank"] == rank
        assert cell["top_area_pct"] == pct
        assert cell["blind_area_percentile"] == 100 - pct
        if model == PRIMARY:
            assert raw["top_area_pct"] == pct and raw["blind_rank"] == rank
        for key in (
            "lat",
            "lon",
            "land_area_km2",
            "h3_index",
            "blind_uncertainty_std",
            "site_count",
            "deposit_count",
        ):
            assert cell[key] == raw[key]
        assert south <= cell["lat"] <= north
        assert (cell["lon"] - west) % 360 <= (east - west) % 360 + 1e-10
        assert cell["boundary"] == [
            [lng, lat] for lat, lng in h3.cell_to_boundary(cell["h3_index"])
        ]
        index[cell["h3_index"]] = cell
        for k in BUDGETS:
            assert cell[f"in_top_{k}pct"] is (pct <= k)
    # Verify hits against *every* precomputed curve point, not just the four UI budgets.
    targets = {
        "site": "site_count",
        "deposit": "deposit_count",
        "cell": "y_site",
        "deposit_cell": "y_deposit",
    }
    used = 0
    counts = dict.fromkeys(targets, 0)
    for k, point in enumerate(detail["curve"]):
        while used < len(ordered) and detail["cells"][used]["top_area_pct"] <= k:
            for target, col in targets.items():
                counts[target] += ordered[used][col]
            used += 1
        assert point["area_pct"] == k
        assert point["realized_area_pct"] == (
            detail["cells"][used - 1]["top_area_pct"] if used else 0
        )
        for target, denominator in DENOMINATORS.items():
            assert (
                point[target + "_recall"]
                == counts[target] / detail["test"][denominator]
            )
            if k in BUDGETS:
                assert detail["capture"][str(k)][target + "_hits"] == counts[target]

    regional = [x for x in sites if x["h3_r4"] in index]
    regional.sort(
        key=lambda x: (
            index[x["h3_r4"]]["top_area_pct"],
            index[x["h3_r4"]]["blind_rank"],
            x["deposit_id"],
        )
    )
    for raw, site in zip(regional, detail["sites"], strict=True):
        cell = index[site["h3_r4"]]
        for key, value in site.items():
            assert value == (raw[key] if key in raw else cell[key])
    if model == PRIMARY:
        for published, site in zip(
            expected["site_recovery"], detail["sites"], strict=True
        ):
            for key, value in published.items():
                if key != "holdout_region":
                    assert site["h3_r4" if key == "h3_index" else key] == value
        with ZipFile(PROCESSED_DIR / "models_copper.zip") as archive:
            train = archive.read(f"blind/{region}/train.u32")
            assert (
                hashlib.sha256(train).hexdigest()
                == expected["audit"]["train_rows_sha256"]
            )
            training = set(np.frombuffer(train, dtype="<u4"))
        excluded = {
            r["h3_index"]
            for i, r in enumerate(grid)
            if i not in training and r["h3_index"] not in index
        }
        preview = detail["buffer_preview"]
        assert (
            len(preview["cells"])
            == preview["buffer_cell_count"]
            == expected["buffer"]["cells"]
        )
        assert {c["h3_index"] for c in preview["cells"]} == excluded
        assert (
            sum(x["h3_r4"] in excluded for x in sites)
            == preview["buffer_site_count"]
            == expected["buffer"]["sites"]
        )


def test_warm_region_latency(client):
    # Measure the largest full HTTP response, including gzip and client decoding,
    # with a warm endpoint and a median to tolerate occasional OS scheduling stalls.
    url = REGION + "tethyan_belt"
    client.get(url)
    durations = []
    for _ in range(7):
        start = time.perf_counter()
        response = client.get(url, headers={"Accept-Encoding": "gzip"})
        durations.append(time.perf_counter() - start)
        assert response.status_code == 200
    assert statistics.median(durations) < 0.050


def test_blind_scope_and_validation(client):
    assert client.get(SUMMARY).json()["model"] == PRIMARY
    assert client.get(REGION + "unsupported").status_code == 404
    for path in [SUMMARY, REGION + "peru"]:
        assert client.get(path, params={"mineral": "gold"}).status_code == 404
        assert client.get(path, params={"model": "unknown"}).status_code == 422


def test_unaligned_snapshot_rejected(client, tmp_path):
    store = client.app.state.store
    analysis = store._analyses["copper"]
    (tmp_path / "blind_predictions_copper.parquet").write_bytes(b"incomplete download")
    with pytest.raises(ValueError, match="Hash mismatch"):
        BlindChallenge(DuckSnapshot(store.db, tmp_path), analysis)


def test_blind_datastore_contract():
    for method in ("blind_summary", "blind_region"):
        for impl in (DuckDBParquetStore, PostGISStore):
            assert inspect.signature(getattr(impl, method)) == inspect.signature(
                getattr(DataStore, method)
            )
        assert not getattr(getattr(PostGISStore, method), "__isabstractmethod__", False)
