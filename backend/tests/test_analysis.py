"""End-to-end checks against the published Phase 3 predictions and Phase 4 overlays."""

import hashlib
import inspect
import json
from typing import get_args

import duckdb
import h3
import numpy as np
import pytest
from app.main import app
from app.models import PRIMARY, ModelKey
from app.storage.base import DataStore
from app.storage.duckdb_store import PROCESSED_DIR, DuckDBParquetStore
from app.storage.postgis_store import PostGISStore
from fastapi.testclient import TestClient

POINT = "/api/analyze/point"
POLYGON = "/api/analyze/polygon"
CHILE = [[-71, -22], [-68, -22], [-68, -26], [-71, -26]]
ESCONDIDA = {"lat": -24.265, "lon": -69.07167}
KEY = "84b220bffffffff"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def data():
    with duckdb.connect() as db:
        paths = [
            str(PROCESSED_DIR / f"{name}.parquet")
            for name in (
                "grid_h3_r4",
                "predictions_copper",
                "shap_copper",
                "features_h3_r4",
            )
        ]
        yield db.execute(
            """
            SELECT g.h3_index, g.lat, g.lon, g.land_area_km2,
                   p.prospectivity_score, p.prospectivity_percentile, p.score_logistic_baseline,
                   p.score_xgb_naive, p.score_xgb_pu_unweighted, p.site_count, p.deposit_count,
                   p.uncertainty_score, s.shap_domain_tectonics, f.cov_magnetic, f.cov_surface_map
            FROM read_parquet(?) g
              JOIN read_parquet(?) p USING(h3_index)
              JOIN read_parquet(?) s USING(h3_index)
              JOIN read_parquet(?) f USING(h3_index)
            ORDER BY g.h3_index
        """,
            paths,
        ).fetchnumpy()


def test_catalog_raster_integrity(client):
    catalog = client.get("/api/layers/catalog?mineral=copper").json()
    assert catalog["mineral_id"] == "copper"
    summary = catalog["model_summary"]
    assert summary["primary_model"] == PRIMARY and summary["cell_count"] == 82850
    assert summary["bags_per_split"] == 8 and summary["folds"] == 5
    manifest = PROCESSED_DIR.parent / "provenance"
    trained = json.loads((manifest / "model_xgb_copper.json").read_text())
    published = json.loads((manifest / "layers_copper.json").read_text())
    rasters = {r["id"]: r for r in published["layers"]}
    assert len(rasters) == 10
    assert {layer["id"] for layer in catalog["layers"]} == set(rasters) | {"tectonics"}
    for key, stats in summary["models"].items():
        assert stats["roc_auc"] == trained["global_cv"]["ablation"][key]["roc_auc"]
    for layer in catalog["layers"]:
        assert layer["legend_stops"] and layer["description"] and layer["title"]
        result = client.get(layer["url"], headers={"Accept-Encoding": "gzip"})
        assert result.status_code == 200
        assert result.headers["cache-control"] == "public, max-age=3600"
        if layer["id"] == "tectonics":
            assert result.headers["content-encoding"] == "gzip"
            assert result.headers["content-type"] == "application/geo+json"
            assert result.json()["type"] == "FeatureCollection"
            assert (
                result.content
                == (PROCESSED_DIR / "tectonic_boundaries.geojson").read_bytes()
            )
        else:
            assert result.headers["content-type"] == "image/png"
            assert result.content.startswith(b"\x89PNG\r\n\x1a\n")
            assert (
                hashlib.sha256(result.content).hexdigest()
                == rasters[layer["id"]]["sha256"]
            )


@pytest.mark.parametrize(
    "path",
    [
        "../predictions_copper.parquet",
        "%2e%2e%2ffeature_metadata.json",
        "%2e%2e%5Cfeature_metadata.json",
        "geology_age.png",
        "other",
    ],
)
def test_reject_non_catalog_paths(client, path):
    assert client.get("/api/layers/raster/" + path).status_code == 404


@pytest.mark.parametrize("origin", ["http://localhost:3000", "http://127.0.0.1:3000"])
def test_cors_post(client, origin):
    response = client.options(
        POLYGON,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "POST" in response.headers["access-control-allow-methods"]


def check_explanation(report):
    assert report["shap_model"] == report["uncertainty_model"] == PRIMARY
    for key in ("domain_shap", "top_features"):
        values = [abs(v["shap_value"]) for v in report[key]]
        assert len(values) == 6 and values == sorted(values, reverse=True)
    for driver in report["top_features"]:
        assert driver["direction"] == (
            "positive" if driver["shap_value"] >= 0 else "negative"
        )
        assert driver["feature"].startswith(("geo_", "tect_", "topo_", "geophys_"))


@pytest.mark.parametrize("model", get_args(ModelKey))
def test_known_cell_model_variants(client, data, model):
    report = client.get(POINT, params={**ESCONDIDA, "model": model}).json()
    assert report["on_land"] and report["h3_index"] == KEY and report["model"] == model
    assert report["boundary"] == [[lon, lat] for lat, lon in h3.cell_to_boundary(KEY)]
    assert (report["lat"], report["lon"]) == h3.cell_to_latlng(KEY)
    assert report["country_name"] == "Chile" and report["holdout_region"] == "chile"
    assert any(x["name"] == "Escondida" for x in report["known_sites"])
    assert report["site_count"] == len(report["known_sites"])
    neighboring = np.isin(data["h3_index"], h3.grid_ring(KEY, 1))
    assert report["neighboring_site_count"] == data["site_count"][neighboring].sum()
    check_explanation(report)
    assert report["shap_base_value"] + sum(
        v["shap_value"] for v in report["domain_shap"]
    ) == pytest.approx(report["mean_oob_margin"], abs=1e-4)
    row = np.flatnonzero(data["h3_index"] == KEY)[0]
    col = "prospectivity_score" if model == PRIMARY else f"score_{model}"
    assert (
        report["prospectivity_score"] == report["model_scores"][model] == data[col][row]
    )
    earlier = (data[col] > data[col][row]) | (
        (data[col] == data[col][row]) & (data["h3_index"] <= KEY)
    )
    area = data["land_area_km2"]
    pct = 100 * (1 - area[earlier].sum() / area.sum())
    assert report["prospectivity_percentile"] == report["model_percentiles"][model]
    assert report["prospectivity_percentile"] == pytest.approx(pct, abs=5e-6)


def test_point_unexplored_and_missing_profiles(client, data):
    for mask in (
        (data["site_count"] == 0) & (data["prospectivity_percentile"] >= 95),
        data["cov_magnetic"] == 0,
        data["cov_surface_map"] == 0,
    ):
        i = np.flatnonzero(mask)[0]
        report = client.get(
            POINT, params={"lat": data["lat"][i], "lon": data["lon"][i]}
        ).json()
        assert report["on_land"] and report["h3_index"] == data["h3_index"][i]
        if data["cov_magnetic"][i] == 0:
            assert report["geophys_mag_std_nt"] is None
        if data["cov_surface_map"][i] == 0:
            assert (
                report["geo_age_mid_ma"] is None and report["geo_dominant_lith"] is None
            )
        if data["site_count"][i] == 0:
            assert report["known_sites"] == []


@pytest.mark.parametrize("lat,lon", [(0, -150), (-80, 45)])
def test_ocean_or_antarctica(client, lat, lon):
    response = client.get(POINT, params={"lat": lat, "lon": lon})
    assert response.status_code == 200
    data = response.json()
    assert not data["on_land"] and data["h3_index"] == h3.latlng_to_cell(lat, lon, 4)
    assert "prospectivity_score" not in data


def test_scope_and_query_validation(client):
    for params in [{"lat": 91}, {"lon": -181}, {"model": "unknown"}, {"lon": "nan"}]:
        assert client.get(POINT, params={**ESCONDIDA, **params}).status_code == 422
    for path in [
        POINT,
        "/api/layers/catalog",
        "/api/layers/raster/geology_age",
        "/api/layers/tectonics",
    ]:
        assert (
            client.get(path, params={**ESCONDIDA, "mineral": "gold"}).status_code == 404
        )
    assert (
        client.post(POLYGON, json={"mineral": "gold", "coordinates": CHILE}).status_code
        == 404
    )
    assert (
        client.post(POLYGON + "?mineral=gold", json={"coordinates": CHILE}).status_code
        == 404
    )
    assert (
        client.post(POLYGON, json={"model": "other", "coordinates": CHILE}).status_code
        == 422
    )


def test_polygon_summary_matches_cell_rows(client, data):
    response = client.post(
        POLYGON, json={"mineral": "copper", "model": PRIMARY, "coordinates": CHILE}
    )
    assert response.status_code == 200
    polygon = response.json()
    check_explanation(polygon)
    assert polygon["cell_count"] == len(polygon["cells"]) > 8
    assert not polygon["cells_truncated"]
    members = [cell["h3_index"] for cell in polygon["cells"]]
    assert len(set(members)) == len(members)
    assert KEY in members
    rows = np.isin(data["h3_index"], members)
    centered = (
        (data["lat"] >= -26)
        & (data["lat"] <= -22)
        & (data["lon"] >= -71)
        & (data["lon"] <= -68)
    )
    assert np.all(rows[centered]) and np.any(rows & ~centered)
    area = data["land_area_km2"][rows]
    pct = data["prospectivity_percentile"][rows]
    assert polygon["total_land_area_km2"] == pytest.approx(area.sum())
    assert polygon["area_weighted_percentile"] == pytest.approx(
        np.average(pct, weights=area)
    )
    assert polygon["p90_percentile"] == pytest.approx(np.percentile(pct, 90))
    assert polygon["mean_coverage"]["magnetic"] == pytest.approx(
        np.average(data["cov_magnetic"][rows], weights=area)
    )
    contributions = {v["domain"]: v["shap_value"] for v in polygon["domain_shap"]}
    assert contributions["tectonics"] == pytest.approx(
        np.average(data["shap_domain_tectonics"][rows], weights=area)
    )
    assert polygon["known_site_count"] == data["site_count"][rows].sum()
    assert polygon["known_deposit_count"] == data["deposit_count"][rows].sum()
    assert (
        polygon["unexplored_high_potential_cells"]
        == ((pct >= 85) & (data["site_count"][rows] == 0)).sum()
    )
    for key in ("tier_breakdown", "uncertainty_tier_breakdown"):
        stats = polygon[key].values()
        assert sum(v["area_pct"] for v in stats) == pytest.approx(100)
        assert sum(v["cell_count"] for v in stats) == len(members)
    targets = polygon["top_target_cells"]
    assert [t["h3_index"] for t in targets] == members[:8]
    assert targets[0]["prospectivity_score"] == polygon["max_prospectivity_score"]
    alternate = client.post(
        POLYGON, json={"model": "xgb_naive", "coordinates": CHILE}
    ).json()
    assert alternate["mean_prospectivity_score"] == pytest.approx(
        np.average(data["score_xgb_naive"][rows], weights=area)
    )
    assert alternate["domain_shap"] == polygon["domain_shap"]


def test_polygon_small_fully_inside_one_hex_and_closed_ring(client):
    x, y = ESCONDIDA["lon"], ESCONDIDA["lat"]
    ring = [[x, y], [x + 0.001, y], [x, y + 0.001], [x, y]]
    single = client.post(POLYGON, json={"coordinates": ring}).json()
    assert single["cell_count"] == 1 and single["cells"][0]["h3_index"] == KEY


def test_polygon_render_cap_does_not_truncate_totals(client):
    report = client.post(
        POLYGON, json={"coordinates": [[-78, -32], [-59, -32], [-59, -18], [-78, -18]]}
    ).json()
    assert report["cells_truncated"]
    assert len(report["cells"]) == 1000 < report["cell_count"] <= 5000
    assert (
        sum(t["cell_count"] for t in report["tier_breakdown"].values())
        == report["cell_count"]
    )


@pytest.mark.parametrize(
    "coordinates",
    [
        [[1, 2], [2, 3]],
        [[1, 2], [2, 3], [1, 2]],
        [[1, 1], [2, 2], [3, 3]],
        [[-71, -22], [-68, -26], [-68, -22], [-71, -26]],
        [[-150, -40], [20, -40], [20, 60], [-150, 60]],
        [[170, 0], [-170, 0], [-170, 5]],
        [[180.01, 0], [180, 1], [179, 2]],
        [[1, 91], [2, 3], [3, 4]],
        [[-150, 0], [-149, 1], [-148, 0]],
        CHILE * 129,
    ],
)
def test_polygon_rejects_invalid_geometry_or_size(client, coordinates):
    response = client.post(POLYGON, json={"coordinates": coordinates})
    assert response.status_code == 422 and response.json()["detail"]


def test_analysis_datastore_contract():
    for name in (
        "layer_catalog",
        "raster",
        "tectonics",
        "analyze_point",
        "analyze_polygon",
    ):
        signature = inspect.signature(getattr(DataStore, name))
        for impl in (PostGISStore, DuckDBParquetStore):
            assert inspect.signature(getattr(impl, name)) == signature
        assert not getattr(getattr(PostGISStore, name), "__isabstractmethod__", False)
