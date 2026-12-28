"""PostGIS contract plus parity on an explicitly provisioned, read-only test DSN."""

import inspect
import os
from contextlib import nullcontext
from pathlib import Path
from typing import get_args
from unittest.mock import MagicMock

import numpy as np
import pytest
import shapely
from app.models import PRIMARY, Coordinates, ModelKey, SimilarityFilters
from app.storage.analysis import MAX_REGION_CELLS
from app.storage.base import DataStore, InvalidRegion
from app.storage.blind import REGIONS
from app.storage.duckdb_store import DuckDBParquetStore
from app.storage.postgis_store import PostGISStore, _filters


def test_relational_schema_and_native_indexes():
    schema = Path(__file__).resolve().parents[2] / "pipeline/sql/postgis_schema.sql"
    ddl = " ".join(schema.read_text().lower().split())
    for table in (
        "deposits",
        "grid_h3_r4",
        "features_h3_r4",
        "predictions",
        "shap_values",
        "blind_predictions",
        "snapshot_metadata",
        "embeddings_h3_r4",
    ):
        assert f"create table if not exists terrascope.{table} (" in ddl
    assert "geometry(point, 4326)" in ddl
    assert "geometry(polygon, 4326)" in ddl
    assert "using gist (geom_wrapped)" in ddl
    assert ddl.count("using gist (geom)") >= 2
    assert "primary key (mineral_id, h3_index)" in ddl
    assert "foreign key (mineral_id, h3_index)" in ddl
    assert "primary key (mineral_id, deposit_id)" in ddl
    assert "snapshot_sha256 text not null" in ddl


def test_full_datastore_contract():
    assert not inspect.isabstract(PostGISStore)
    assert not issubclass(PostGISStore, DuckDBParquetStore)
    for name in DataStore.__abstractmethods__:
        spec = getattr(DataStore, name)
        actual = getattr(PostGISStore, name)
        assert actual is not spec
        if isinstance(spec, property):
            assert isinstance(actual, property)
        else:
            assert inspect.signature(actual) == inspect.signature(spec)


def test_optional_parameters_are_bound():
    assert _filters("gold", None, "", "") == ("mineral_id = %s", ["gold"])
    condition, values = _filters("copper", 0, "Andes - Chile", "deposit")
    assert (
        condition
        == "mineral_id = %s AND discovery_year <= %s AND lower(region) = lower(%s) AND lower(status) = lower(%s)"
    )
    assert values == ["copper", 0, "Andes - Chile", "deposit"]
    store = object.__new__(PostGISStore)
    db = MagicMock()
    db.execute.return_value.fetchone.return_value = None
    store._read = lambda: nullcontext(db)
    assert store.get_deposit("gold", "O'Brien") is None
    statement, args = db.execute.call_args.args
    assert "O'Brien" not in statement and "gold" not in statement
    assert args == ("gold", "O'Brien")
    assert statement.count("%s") == 2


def test_bound_intersection_with_antimeridian_and_overflow_guard():
    store = object.__new__(PostGISStore)
    db = MagicMock()
    store._read = lambda: nullcontext(db)
    polygon = shapely.box(-71, -26, -68, -22)
    assert store._intersect(polygon) == []
    statement, parameters = db.execute.call_args.args
    assert "ST_Intersects(geom, shape)" in statement
    assert "ST_Intersects(geom_wrapped, shape)" in statement
    assert "ST_GeomFromWKB(%s, 4326)" in statement
    assert parameters == (polygon.wkb, MAX_REGION_CELLS + 1)


def test_health_detects_generation_change():
    store = object.__new__(PostGISStore)
    store.pool = MagicMock()
    conn = store.pool.connection.return_value.__enter__.return_value
    store._health = MagicMock(minerals=["copper"], snapshot_version="old")
    conn.execute.return_value.fetchall.return_value = [("copper", "new")]
    store.health()
    store._health.model_copy.assert_called_once_with(update={"database_ready": False})


@pytest.fixture(scope="module")
def stores():
    dsn = os.getenv("TERRASCOPE_TEST_POSTGIS_DSN")
    if not dsn:
        pytest.skip(
            "Set TERRASCOPE_TEST_POSTGIS_DSN to a disposable database loaded by pipeline/load_postgis.py"
        )
    pg = PostGISStore(dsn)
    try:
        duck = DuckDBParquetStore()
        try:
            yield duck, pg
        finally:
            duck.close()
    finally:
        pg.close()


def test_live_snapshot_and_observations(stores):
    a, b = stores
    assert b.health().ready
    assert b.health().backend == "postgis"
    assert b.health().model_dump(exclude={"backend"}) == a.health().model_dump(
        exclude={"backend"}
    )
    for mineral in a.minerals:
        records = a.list_deposits(mineral)
        assert b.list_deposits(mineral) == records
        for filters in [
            {"max_year": 2000, "region": "ANDES - CHILE", "status": "DEPOSIT"},
            {"max_year": 0},
            {"region": "no such region"},
            {"status": "prospect"},
        ]:
            assert b.list_deposits(mineral, **filters) == a.list_deposits(
                mineral, **filters
            )
        for key in (
            records.deposits[0].deposit_id,
            records.deposits[-1].deposit_id,
            "unknown",
        ):
            assert b.get_deposit(mineral, key) == a.get_deposit(mineral, key)
        for r, s in zip(a.regions(mineral), b.regions(mineral), strict=True):
            assert r.model_dump(exclude={"centroid"}) == s.model_dump(
                exclude={"centroid"}
            )
            assert r.centroid.lat == pytest.approx(s.centroid.lat, abs=1e-10)
            assert r.centroid.lon == pytest.approx(s.centroid.lon, abs=1e-10)


def test_live_analyses_and_spatial_membership(stores):
    a, b = stores
    for mineral in a.minerals:
        left = a._analyses[mineral].data
        right = b._analyses[mineral].data
        assert left.keys() == right.keys()
        for field in left:
            np.testing.assert_array_equal(left[field], right[field], err_msg=field)
        for model in get_args(ModelKey):
            for lat, lon in (
                (-24.265, -69.07167),
                (-4.05, 137.1),
                (0, -150),
                (-80, 45),
            ):
                coords = Coordinates(lat=lat, lon=lon)
                assert a.analyze_point(mineral, coords, model) == b.analyze_point(
                    mineral, coords, model
                )
            chile = [(-71, -22), (-68, -22), (-68, -26), (-71, -26)]
            assert a.analyze_polygon(mineral, chile, model) == b.analyze_polygon(
                mineral, chile, model
            )
        for west, east in [(179.6, 180), (-180, -179.6)]:
            ring = [(west, -20), (east, -20), (east, -15), (west, -15)]
            assert a.analyze_polygon(mineral, ring, PRIMARY) == b.analyze_polygon(
                mineral, ring, PRIMARY
            )
        for bad in [
            [(170, 0), (-170, 10), (-170, 5)],
            [(-150, -40), (20, -40), (20, 60), (-150, 60)],
        ]:
            with pytest.raises(InvalidRegion):
                b.analyze_polygon(mineral, bad, PRIMARY)


def test_live_blind_similarity_and_assets(stores):
    a, b = stores
    assert a.tectonics() == b.tectonics()
    for mineral in a.minerals:
        catalog = a.layer_catalog(mineral)
        assert catalog == b.layer_catalog(mineral)
        for layer in catalog.layers:
            assert a.raster(mineral, layer.id) == b.raster(mineral, layer.id)
        assert b.raster(mineral, "invalid") is None
        for model in get_args(ModelKey):
            assert a.blind_summary(mineral, model) == b.blind_summary(mineral, model)
            for region in REGIONS:
                assert a.blind_region(mineral, region, model) == b.blind_region(
                    mineral, region, model
                )
        assert a.model_benchmarks(mineral) == b.model_benchmarks(mineral)
        key = a.list_deposits(mineral).deposits[0].deposit_id
        source = a.get_deposit(mineral, key).h3_r4
        for filters in [
            SimilarityFilters(),
            SimilarityFilters(only_known_sites=True),
            SimilarityFilters(
                only_unexplored=True, min_distance_km=1500, exclude_same_country=True
            ),
        ]:
            report = a.similar_cell(mineral, source, filters)
            assert report == b.similar_cell(mineral, source, filters)
            assert a.similar_deposit(mineral, key, filters) == b.similar_deposit(
                mineral, key, filters
            )
            target = report.analogs[0].h3_index
            assert a.compare_cells(mineral, source, target) == b.compare_cells(
                mineral, source, target
            )
