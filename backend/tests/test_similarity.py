"""Integration tests against the actual normalized vectors and published benchmarks."""

import inspect
import json
import time

import duckdb
import faiss
import h3
import numpy as np
import pytest
from app.main import app
from app.models import SimilarityFilters
from app.storage.base import DataStore
from app.storage.duckdb_store import PROCESSED_DIR, DuckDBParquetStore, DuckSnapshot
from app.storage.postgis_store import PostGISStore
from app.storage.similarity import _read_index
from fastapi.testclient import TestClient

SOURCE = "84b220bffffffff"  # Escondida
OTHER = "8426961ffffffff"  # Bingham Canyon
SITE = "usgs-copper-6fe57a263c576b3f"
CELL = f"/api/similarity/cell/{SOURCE}"
DEPOSIT = f"/api/similarity/deposit/{SITE}"
COMPARE = "/api/similarity/compare"
BENCHMARK = "/api/models/benchmarks"
POINT = "/api/analyze/point?lat=-24.265&lon=-69.07167"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def index():
    return faiss.read_index(str(PROCESSED_DIR / "faiss_geology_h3_r4.index"))


@pytest.fixture(scope="module")
def reference():
    with duckdb.connect() as db:
        return db.execute(
            """SELECT g.h3_index, g.lat, g.lon, g.country_name, p.site_count,
                      p.prospectivity_percentile, p.prospectivity_score
               FROM read_parquet(?) g JOIN read_parquet(?) p USING(h3_index)
               ORDER BY g.h3_index""",
            [
                str(PROCESSED_DIR / "grid_h3_r4.parquet"),
                str(PROCESSED_DIR / "predictions_copper.parquet"),
            ],
        ).fetchnumpy()


@pytest.fixture(scope="module")
def distances(reference):
    # Independent vectorized Cartesian chord gap check on a unit sphere.
    lat, lon = np.deg2rad(reference["lat"]), np.deg2rad(reference["lon"])
    xyz = np.column_stack(
        (np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat))
    )
    i = np.searchsorted(reference["h3_index"], SOURCE)
    return 2 * 6371.007180918475 * np.arcsin(np.linalg.norm(xyz - xyz[i], axis=1) / 2)


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"k": 1, "min_distance_km": 0},
        {"k": 50, "min_distance_km": 1500, "exclude_same_country": True},
        {
            "only_unexplored": True,
            "min_distance_km": 1500,
            "exclude_same_country": True,
        },
        {"only_known_sites": True, "exclude_same_country": True},
        {"only_known_sites": True, "min_distance_km": 15000, "k": 50},
    ],
)
def test_filtered_exact_top_k(client, index, reference, distances, params):
    response = client.get(CELL, params=params)
    assert response.status_code == 200
    report = response.json()
    actual = report["analogs"]
    filters = report["filters"]
    assert filters == SimilarityFilters(**params).model_dump()
    assert report["mineral_id"] == "copper" and report["query_deposit"] is None
    keys = reference["h3_index"]
    i = np.searchsorted(keys, SOURCE)
    country = np.ma.filled(reference["country_name"], "")
    valid = (keys != SOURCE) & (distances >= filters["min_distance_km"])
    if filters["exclude_same_country"]:
        valid &= country != country[i]
    if filters["only_known_sites"]:
        valid &= reference["site_count"] > 0
    if filters["only_unexplored"]:
        valid &= reference["site_count"] == 0
    scores, ids = index.search(index.reconstruct(int(i))[None, :], index.ntotal)
    scores = np.clip(scores[0], -1, 1)
    ids = ids[0]
    order = np.lexsort((ids, -scores))
    positions = order[valid[ids[order]]]
    top = positions[: filters["k"]]
    assert [hit["h3_index"] for hit in actual] == keys[ids[top]].tolist()
    vectors = index.reconstruct_n(0, index.ntotal)
    independent = vectors @ vectors[i]
    np.testing.assert_allclose(
        [s["cosine_similarity"] for s in actual], independent[ids[top]], atol=1e-5
    )
    for rank, (pos, hit) in enumerate(zip(top, actual, strict=True), 1):
        j = ids[pos]
        assert 0 <= hit["cosine_similarity"] <= 1 and hit["rank"] == rank
        assert hit["similarity_percentile"] == pytest.approx(
            100 * np.mean(scores <= scores[pos])
        )
        assert hit["distance_km"] == pytest.approx(distances[j], abs=1e-5)
        assert hit["prospectivity_score"] == reference["prospectivity_score"][j]
        assert (
            hit["prospectivity_percentile"] == reference["prospectivity_percentile"][j]
        )
        assert hit["site_count"] == reference["site_count"][j]
        assert hit["unexplored"] == (hit["site_count"] == 0)
        assert bool(hit["top_site_name"]) == bool(hit["site_count"])
        assert hit["boundary"] == [
            [lon, lat] for lat, lon in h3.cell_to_boundary(hit["h3_index"])
        ]
        assert len(hit["matching_traits"]) == 3
        assert all(
            np.isfinite(t["query_value"]) and np.isfinite(t["analog_value"])
            for t in hit["matching_traits"]
        )
    countries = {}
    for j in positions[:50]:
        if name := country[ids[j]]:
            countries.setdefault(name, []).append(float(scores[j]))
    top_countries = sorted(
        countries, key=lambda c: (-len(countries[c]), -sum(countries[c]), c)
    )[:6]
    assert [c["country_name"] for c in report["similar_countries"]] == top_countries
    for c in report["similar_countries"]:
        values = countries[c["country_name"]]
        assert c["count"] == len(values)
        assert c["mean_similarity"] == pytest.approx(np.mean(values))


def test_deposit_point_and_cell_agree(client):
    cell = client.get(CELL).json()
    deposit = client.get(DEPOSIT).json()
    assert deposit["query_deposit"] == client.get(f"/api/deposits/{SITE}").json()
    assert deposit["query_deposit"]["name"] == "Escondida"
    assert deposit["query_deposit"]["h3_r4"] == SOURCE
    assert deposit["analogs"] == cell["analogs"]
    assert deposit["query_cell"] == cell["query_cell"]
    assert (
        cell["query_cell"]["site_count"] == len(cell["query_cell"]["known_sites"]) == 2
    )
    for suffix in ("", "&model=xgb_naive"):
        point = client.get(POINT + suffix).json()["similar_environments"]
        assert point["top_countries"] == cell["similar_countries"]
        assert len(point["top_analogs"]) == 3
        for top, analog in zip(point["top_analogs"], cell["analogs"][:3], strict=True):
            assert top == {k: analog[k] for k in top}
    test = client.get(
        CELL, params={"k": 5, "min_distance_km": 1500, "only_known_sites": True}
    ).json()
    matches = client.get(DEPOSIT, params=test["filters"]).json()
    assert test["analogs"] == matches["analogs"] and len(test["analogs"]) == 5


@pytest.mark.parametrize("url", [CELL, DEPOSIT])
@pytest.mark.parametrize(
    "filters",
    [
        {"k": 0},
        {"k": 51},
        {"min_distance_km": -1},
        {"min_distance_km": 15001},
        {"min_distance_km": "nan"},
        {"only_known_sites": True, "only_unexplored": True},
    ],
)
def test_invalid_filters(client, url, filters):
    assert client.get(url, params=filters).status_code == 422


def test_scope_and_unknown_keys(client):
    for path in [
        CELL,
        DEPOSIT,
        BENCHMARK,
        COMPARE + "?source_h3=" + SOURCE + "&target_h3=" + OTHER,
    ]:
        assert client.get(path, params={"mineral": "unknown"}).status_code == 404
    for path in [
        "/api/similarity/cell/missing",
        CELL + "123",
        DEPOSIT + "123",
        "/api/similarity/cell/" + h3.latlng_to_cell(0, -150, 4),
        COMPARE + "?source_h3=" + SOURCE + "&target_h3=missing",
    ]:
        assert client.get(path).status_code == 404


def test_compare_symmetry_and_primary_explanations(client, index, reference):
    direct = client.get(
        COMPARE, params={"source_h3": SOURCE, "target_h3": OTHER}
    ).json()
    reverse = client.get(
        COMPARE, params={"source_h3": OTHER, "target_h3": SOURCE}
    ).json()
    assert (
        direct["source"] == reverse["target"] and direct["target"] == reverse["source"]
    )
    for key in ("distance_km", "cosine_similarity"):
        assert direct[key] == pytest.approx(reverse[key], abs=1e-6)
    i, j = np.searchsorted(reference["h3_index"], [SOURCE, OTHER])
    cosine = np.dot(index.reconstruct(int(i)), index.reconstruct(int(j)))
    assert direct["cosine_similarity"] == pytest.approx(cosine, abs=1e-6)
    assert direct["distance_km"] == pytest.approx(
        h3.great_circle_distance(
            h3.cell_to_latlng(SOURCE), h3.cell_to_latlng(OTHER), unit="km"
        )
    )
    assert len(direct["domain_profile"]) == len(direct["shap_comparison"]) == 6
    assert len(direct["metrics"]) == 9
    for name in ("domain_profile", "metrics", "shap_comparison"):
        for a, b in zip(direct[name], reverse[name], strict=True):
            assert a["source"] == b["target"] and a["target"] == b["source"]
            if name == "domain_profile":
                assert 0 <= a["source"] <= 100 and 0 <= a["target"] <= 100
                assert a["agreement_score"] == b["agreement_score"]
                assert 0 <= a["agreement_score"] <= 100
            if name == "metrics":
                assert a["delta"] == pytest.approx(a["target"] - a["source"])
                assert a["delta"] == -b["delta"]
    point = client.get(POINT).json()
    impacts = {v["domain"]: v["shap_value"] for v in point["domain_shap"]}
    assert {v["domain"]: v["source"] for v in direct["shap_comparison"]} == impacts
    hit = client.get(CELL).json()["analogs"][0]
    twin = client.get(
        COMPARE, params={"source_h3": SOURCE, "target_h3": hit["h3_index"]}
    ).json()
    assert twin["similarity_percentile"] == hit["similarity_percentile"]
    same = client.get(COMPARE, params={"source_h3": SOURCE, "target_h3": SOURCE}).json()
    assert same["distance_km"] == 0 and same["cosine_similarity"] == pytest.approx(1.0)
    assert same["similarity_percentile"] == 100


def test_unmapped_features_remain_null(client):
    data = client.app.state.store._analyses["copper"].data
    for field, feature, domain in (
        ("cov_magnetic", "geophys_mag_std_nt", "magnetics"),
        ("cov_geologic_age", "geo_age_mid_ma", "age"),
    ):
        key = data["h3_index"][np.flatnonzero(data[field] == 0)[0]]
        obj = client.get(COMPARE, params={"source_h3": key, "target_h3": SOURCE}).json()
        metric = next(m for m in obj["metrics"] if m["feature"] == feature)
        profile = next(p for p in obj["domain_profile"] if p["domain"] == domain)
        assert metric["source"] is None and metric["delta"] is None
        assert profile["source"] is None and profile["agreement_score"] is None


def test_benchmarks_from_published_provenance(client):
    manifest = json.loads(
        (PROCESSED_DIR.parent / "provenance/embeddings_copper.json").read_text()
    )
    payload = client.get(BENCHMARK).json()
    assert payload["mineral_id"] == "copper"
    assert set(payload["benchmark"]["lro"]) == {
        "chile",
        "peru",
        "indonesia_sw_pacific",
        "sw_usa",
        "tethyan_belt",
    }
    for scope in ["global_cv", *payload["benchmark"]["lro"]]:
        data = (
            payload["benchmark"]
            if scope == "global_cv"
            else payload["benchmark"]["lro"]
        )
        expected = (
            manifest["benchmark"]
            if scope == "global_cv"
            else manifest["benchmark"]["lro"]
        )
        assert len(data[scope]) == 5 and "multimodal_nn" in data[scope]
        for name, metrics in data[scope].items():
            for field, value in metrics.items():
                assert value == expected[scope][name][field]
    for family in ("contrastive", "raw_geo"):
        assert payload["retrieval"][family] == manifest["retrieval"][family]
    assert (
        payload["retrieval"]["coherence"]["pearson"]
        == manifest["retrieval"]["coherence"]["pearson"]
    )


def test_hash_and_order_guard(reference):
    meta = json.loads(
        (PROCESSED_DIR.parent / "provenance/embeddings_copper.json").read_text()
    )
    pins = meta["artifacts_sha256"]
    with duckdb.connect() as db:
        with pytest.raises(ValueError, match="Hash mismatch"):
            _read_index(
                DuckSnapshot(db, PROCESSED_DIR),
                reference["h3_index"],
                {**pins, "faiss_geology_h3_r4.index": "bad"},
            )
        with pytest.raises(ValueError, match="Misaligned"):
            _read_index(
                DuckSnapshot(db, PROCESSED_DIR), reference["h3_index"][::-1], pins
            )


def test_datastore_and_postgis_contract():
    for name in (
        "similar_cell",
        "similar_deposit",
        "compare_cells",
        "model_benchmarks",
    ):
        for store in [PostGISStore, DuckDBParquetStore]:
            assert inspect.signature(getattr(store, name)) == inspect.signature(
                getattr(DataStore, name)
            )
        assert not getattr(getattr(PostGISStore, name), "__isabstractmethod__", False)


def test_warm_search_latency(client):
    urls = [
        CELL,
        DEPOSIT,
        POINT,
        CELL + "?only_known_sites=true&k=50",
        CELL + "?only_unexplored=true&min_distance_km=1500&exclude_same_country=true",
        COMPARE + "?source_h3=" + SOURCE + "&target_h3=" + OTHER,
        BENCHMARK,
    ]
    for url in urls:
        client.get(url)
        durations = []
        for _ in range(20):
            start = time.perf_counter()
            r = client.get(url)
            durations.append((time.perf_counter() - start) * 1000)
            assert r.status_code == 200
        assert np.percentile(durations, 95) < 15, (url, durations)
