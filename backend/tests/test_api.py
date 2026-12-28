"""Integration tests against the real USGS snapshot produced by pipeline/."""

import hashlib
import json
from collections import Counter
from statistics import median
from unittest.mock import Mock

import duckdb
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import app, configure_cors, create_store, get_store, serve
from app.models import ArtifactReadiness, Health
from app.storage.base import DataStore
from app.storage.duckdb_store import (
    PROCESSED_DIR,
    DuckDBParquetStore,
    _longitude_extent,
)


@pytest.fixture(scope="module")
def sites():
    with duckdb.connect() as conn:
        records = conn.read_parquet(str(PROCESSED_DIR / "deposits_copper.parquet"))
        return [dict(zip(records.columns, row)) for row in records.fetchall()]


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as client:
        yield client


def test_health_and_cors(client, sites):
    origin = "http://localhost:3000"
    result = client.get("/api/health", headers={"Origin": origin})
    assert result.status_code == 200
    assert result.headers["access-control-allow-origin"] == origin
    health = result.json()
    assert result.headers["cache-control"] == "no-store"
    assert health["status"] == "ok"
    assert health["ready"] and health["database_ready"]
    root = PROCESSED_DIR.parent
    artifacts = {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for folder in (PROCESSED_DIR, root / "provenance")
        for path in folder.rglob("*")
        if path.is_file()
        and not any(part.startswith(".") for part in path.relative_to(root).parts)
    }
    canonical = json.dumps(artifacts, sort_keys=True, separators=(",", ":")).encode()
    assert health["snapshot_version"] == hashlib.sha256(canonical).hexdigest()
    assert health["artifacts"] == {
        "deposits": True,
        "predictions": True,
        "shap": True,
        "blind": True,
        "faiss": True,
        "layers": True,
    }
    assert health["backend"] == "duckdb"
    assert "copper" in health["minerals"]
    assert health["deposit_count"] >= len(sites) > 0
    if health["minerals"] == ["copper"]:
        assert health["deposit_count"] == len(sites)


def test_points_and_stats(client, sites):
    response = client.get("/api/deposits?mineral=copper&max_year=&region=&status=")
    assert response.status_code == 200
    data = response.json()
    points = data["deposits"]
    years = [
        site["discovery_year"] for site in sites if site["discovery_year"] is not None
    ]
    assert len(points) == len(sites)
    assert {point["deposit_id"] for point in points} == {
        site["deposit_id"] for site in sites
    }
    assert all(
        point["mineral_id"] == "copper" and "source" not in point for point in points
    )
    assert data["stats"] == {
        "total_deposits": len(sites),
        "countries": len({site["country"] for site in sites}),
        "median_tonnage_mt": median(
            s["tonnage_mt"] for s in sites if s["tonnage_mt"] is not None
        ),
        "median_cu_grade_pct": median(
            s["cu_grade_pct"] for s in sites if s["cu_grade_pct"] is not None
        ),
        "min_year": min(years),
        "max_year": max(years),
    }


def test_filter_year_region_and_status(client, sites):
    sample = next(s for s in sites if s["discovery_year"] is not None and s["status"])
    year = sample["discovery_year"]
    region, status = sample["region"], sample["status"]
    expected = [
        s
        for s in sites
        if s["region"] == region
        and s["status"] == status
        and s["discovery_year"] is not None
        and s["discovery_year"] <= year
    ]
    result = client.get(
        "/api/deposits",
        params={"max_year": year, "region": region, "status": status.upper()},
    ).json()
    assert {p["deposit_id"] for p in result["deposits"]} == {
        s["deposit_id"] for s in expected
    }
    assert result["stats"]["total_deposits"] == len(expected)
    assert result["stats"]["max_year"] == year


def test_empty_and_invalid_filters(client):
    empty = client.get("/api/deposits", params={"region": "missing"}).json()
    assert empty["deposits"] == []
    assert empty["stats"] == {
        "total_deposits": 0,
        "countries": 0,
        "min_year": None,
        "max_year": None,
        "median_tonnage_mt": None,
        "median_cu_grade_pct": None,
    }
    assert client.get("/api/deposits?max_year=invalid").status_code == 422
    assert client.get("/api/deposits", params={"max_year": 2**31}).status_code == 422
    assert client.get("/api/deposits?mineral=unavailable").status_code == 404


def test_detail(client, sites):
    sample = max(sites, key=lambda s: s["contained_cu_kt"] or 0)
    url = f"/api/deposits/{sample['deposit_id']}"
    detail = client.get(url, params={"mineral": "copper"}).json()
    assert detail == sample
    assert detail["h3_r4"]
    assert client.get(url, params={"mineral": "unavailable"}).status_code == 404
    assert client.get("/api/deposits/missing").status_code == 404


def test_regional_coverage(client, sites):
    regions = client.get("/api/regions?mineral=copper").json()
    assert {r["region"]: r["count"] for r in regions} == Counter(
        s["region"] for s in sites
    )
    for region in regions:
        west, south, east, north = region["bbox"]
        members = [s for s in sites if s["region"] == region["region"]]
        for point in [region["centroid"], *members]:
            assert south - 1e-9 <= point["lat"] <= north + 1e-9
            lon = point["lon"]
            if east >= west:
                assert west - 1e-9 <= lon <= east + 1e-9
            else:
                assert lon >= west or lon <= east


def test_dateline_extent_uses_shortest_arc(sites):
    longitudes = [site["lon"] for site in sites]
    pair = [min(longitudes), max(longitudes)]
    west, east, center = _longitude_extent(pair)
    assert west == max(pair) and east == min(pair)
    assert center >= west or center <= east


def test_backend_configuration(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_STORE_BACKEND", "postgis")
    monkeypatch.delenv("POSTGIS_DSN", raising=False)
    with pytest.raises(ValueError, match="POSTGIS_DSN"):
        create_store()
    monkeypatch.setenv("DATA_STORE_BACKEND", "unknown")
    with pytest.raises(ValueError, match="DATA_STORE_BACKEND"):
        create_store()
    with pytest.raises(FileNotFoundError, match="ingest_usgs_copper.py"):
        DuckDBParquetStore(tmp_path)


@pytest.mark.parametrize("missing", [*ArtifactReadiness.model_fields, "database"])
def test_not_ready_returns_503(client, monkeypatch, missing):
    store = Mock(spec=DataStore)
    store.health.return_value = Health(
        backend="postgis",
        minerals=["copper"],
        deposit_count=2393,
        snapshot_version="a" * 64,
        database_ready=missing != "database",
        artifacts=ArtifactReadiness(
            **{key: key != missing for key in ArtifactReadiness.model_fields}
        ),
    )
    monkeypatch.setitem(app.dependency_overrides, get_store, lambda: store)
    response = client.get("/api/health")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready" and body["ready"] is False
    if missing == "database":
        assert not body["database_ready"]
    else:
        assert not body["artifacts"][missing]


@pytest.mark.parametrize(
    "origins,origin,allowed",
    [
        (None, "http://127.0.0.1:3000", True),
        (None, "http://localhost:3000", True),
        ("https://a.test/ , https://b.test, ", "https://b.test", True),
        ("https://a.test/ , https://b.test, ", "https://a.test", True),
        ("https://a.test", "https://a.test.invalid", False),
        ("https://a.test", "http://localhost:3000", False),
        ("", "http://localhost:3000", False),
    ],
)
def test_origin_allowlist_json_preflight(monkeypatch, origins, origin, allowed):
    if origins is None:
        monkeypatch.delenv("CORS_ORIGINS", raising=False)
    else:
        monkeypatch.setenv("CORS_ORIGINS", origins)
    application = FastAPI()
    configure_cors(application)
    with TestClient(application) as http:
        result = http.options(
            "/api/analyze/polygon",
            headers={
                "origin": origin,
                "access-control-request-method": "POST",
                "access-control-request-headers": "content-type",
            },
        )
    assert result.status_code == (200 if allowed else 400)
    assert result.headers.get("access-control-allow-origin") == (
        origin if allowed else None
    )


@pytest.mark.parametrize("port,expected", [(None, 8000), ("10000", 10000)])
def test_server_port(monkeypatch, port, expected):
    if port is None:
        monkeypatch.delenv("PORT", raising=False)
    else:
        monkeypatch.setenv("PORT", port)
    run = Mock()
    monkeypatch.setattr("uvicorn.run", run)
    serve()
    run.assert_called_once_with(app, host="0.0.0.0", port=expected)


@pytest.mark.parametrize("value", ["0", "-1", "65536", "not-a-port"])
def test_invalid_server_port(monkeypatch, value):
    monkeypatch.setenv("PORT", value)
    with pytest.raises(ValueError):
        serve()
