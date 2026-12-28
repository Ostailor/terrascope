"""PostgreSQL 16 / PostGIS snapshot adapter with native indexed intersections."""

import os
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import psycopg
from psycopg_pool import ConnectionPool

from app.models import (
    Coordinates,
    Deposit,
    DepositCollection,
    DepositPoint,
    DepositStats,
    Health,
    Region,
)
from app.storage.analysis import MAX_REGION_CELLS
from app.storage.base import AnalysisUnavailable
from app.storage.geometry import _longitude_extent
from app.storage.snapshot import PROCESSED_DIR, SnapshotStore
from app.storage.source import Snapshot

# Static projections and predicates only. All request parameters are bound separately.
_GRID_FIELDS = """
    h3_index, lat, lon, area_km2, land_area_km2,
    country_iso3, country_name, continent, holdout_region, spatial_block_id
"""
_SHARED = {
    "grid_h3_r4.parquet": f"SELECT {_GRID_FIELDS} FROM terrascope.grid_h3_r4",
    "features_h3_r4.parquet": "SELECT * FROM terrascope.features_h3_r4",
}
_SCOPED = {
    "predictions": "SELECT * FROM terrascope.predictions WHERE mineral_id = %s",
    "shap": "SELECT * FROM terrascope.shap_values WHERE mineral_id = %s",
    "blind_predictions": "SELECT * FROM terrascope.blind_predictions WHERE mineral_id = %s",
}
_VERSION = "SELECT mineral_id, snapshot_sha256 FROM terrascope.snapshot_metadata ORDER BY mineral_id"
_INTERSECT = """
    WITH drawn AS (SELECT ST_GeomFromWKB(%s, 4326) AS shape)
    SELECT h3_index FROM terrascope.grid_h3_r4, drawn
    WHERE ST_Intersects(geom, shape) OR ST_Intersects(geom_wrapped, shape)
    LIMIT %s
"""
_POINT_FIELDS = ", ".join(DepositPoint.model_fields)
_FIELDS = ", ".join(Deposit.model_fields)
_ORDER = 'ORDER BY name COLLATE "C", deposit_id COLLATE "C"'


def _filters(mineral_id, max_year=None, region=None, status=None):
    clauses = ["mineral_id = %s"]
    args = [mineral_id]
    if max_year is not None:
        clauses.append("discovery_year <= %s")
        args.append(max_year)
    if region:
        clauses.append("lower(region) = lower(%s)")
        args.append(region)
    if status:
        clauses.append("lower(status) = lower(%s)")
        args.append(status)
    return " AND ".join(clauses), args


class PostGISSnapshot(Snapshot):
    """Project normalized SQL tables into the exact same ordered physical arrays as Parquet."""

    def __init__(self, conn: psycopg.Connection, directory: Path):
        self.conn = conn
        rows = conn.execute(_VERSION).fetchall()
        if not rows:
            raise ValueError(
                "No PostGIS snapshot loaded. Run pipeline/load_postgis.py."
            )
        artifacts, self.manifests = conn.execute(
            "SELECT artifacts, manifests FROM terrascope.snapshot_metadata WHERE mineral_id = %s",
            [rows[0][0]],
        ).fetchone()
        super().__init__(directory, artifacts)
        if any(version != self.version for _, version in rows):
            raise ValueError("PostGIS snapshot manifest digest mismatch")
        self.counts = dict(
            conn.execute(
                "SELECT mineral_id, count(*) FROM terrascope.deposits GROUP BY mineral_id ORDER BY mineral_id"
            ).fetchall()
        )
        if list(self.counts) != [r[0] for r in rows]:
            raise ValueError("PostGIS mineral inventory differs from snapshot metadata")

    def metadata(self, path: Path) -> dict:
        return self.manifests[path.name]

    def arrays(self, name, mineral=None):
        if mineral is None:
            statement = _SHARED[name]
            args = ()
        else:
            lookup = {
                f"{table}_{mineral}.parquet": query for table, query in _SCOPED.items()
            }
            statement = lookup[name]
            args = (mineral,)
        # Chunked binary reads preserve float32 rounding for rank ties and avoid
        # simultaneously materializing millions of Python floats.
        with self.conn.cursor(name="physical_arrays", binary=True) as cursor:
            cursor.execute(statement + ' ORDER BY h3_index COLLATE "C"', args)
            columns = cursor.description
            parts = {c.name: [] for c in columns}
            while rows := cursor.fetchmany(4096):
                for c, values in zip(columns, zip(*rows, strict=True), strict=True):
                    dtype = {
                        25: object,
                        700: np.float32,
                        701: np.float64,
                        16: bool,
                    }.get(c.type_code, np.float64)
                    parts[c.name].append(np.asarray(values, dtype=dtype))
        if not parts["h3_index"]:
            raise ValueError(f"Empty PostGIS table for {name}")
        return {key: np.concatenate(blocks) for key, blocks in parts.items()}

    def site_rows(self, mineral):
        return self.conn.execute(
            f"SELECT h3_r4, {_POINT_FIELDS} FROM terrascope.deposits WHERE mineral_id = %s {_ORDER}",
            [mineral],
            binary=True,
        ).fetchall()

    def check_vectors(self, keys, vectors):
        pos = 0
        with self.conn.cursor(name="vector_alignment", binary=True) as cursor:
            cursor.execute(
                'SELECT h3_index, embedding FROM terrascope.embeddings_h3_r4 ORDER BY h3_index COLLATE "C"'
            )
            while rows := cursor.fetchmany(4096):
                end = pos + len(rows)
                cells, values = zip(*rows, strict=True)
                if not np.array_equal(cells, keys[pos:end]) or not np.array_equal(
                    np.asarray(values, dtype=np.float32), vectors[pos:end]
                ):
                    raise ValueError(
                        "FAISS rows disagree with the PostGIS embedding table"
                    )
                pos = end
        if pos != len(keys):
            raise ValueError("Misaligned PostGIS embedding row count")


class PostGISStore(SnapshotStore):
    """Pin memory-resident analytics and all live SQL reads to one release."""

    def __init__(self, dsn: str | None = None, directory: Path = PROCESSED_DIR) -> None:
        dsn = dsn or os.getenv("POSTGIS_DSN")
        if not dsn:
            raise ValueError("Set POSTGIS_DSN when DATA_STORE_BACKEND=postgis")
        self.pool = ConnectionPool(
            dsn,
            min_size=1,
            max_size=8,
            timeout=5,
            open=False,
            kwargs={"connect_timeout": 5, "application_name": "terrascope-api"},
        )
        try:
            self.pool.open(wait=True, timeout=10)
            with self.pool.connection() as conn:
                conn.execute(
                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
                )
                source = PostGISSnapshot(conn, directory)
                self._initialize(
                    source,
                    backend="postgis",
                    counts=source.counts,
                    intersection=self._intersect,
                )
        except Exception:
            self.close()
            raise

    @contextmanager
    def _read(self):
        with self.pool.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            expected = [(m, self._health.snapshot_version) for m in self.minerals]
            if conn.execute(_VERSION).fetchall() != expected:
                raise AnalysisUnavailable("PostGIS snapshot changed. Restart the API.")
            yield conn

    def health(self) -> Health:
        try:
            with self._read():
                return self._health
        except (psycopg.Error, AnalysisUnavailable):
            return self._health.model_copy(update={"database_ready": False})

    def _intersect(self, polygon):
        with self._read() as conn:
            return [
                r[0]
                for r in conn.execute(
                    _INTERSECT, (polygon.wkb, MAX_REGION_CELLS + 1)
                ).fetchall()
            ]

    def list_deposits(
        self,
        mineral_id: str,
        *,
        max_year: int | None = None,
        region: str | None = None,
        status: str | None = None,
    ) -> DepositCollection:
        where, args = _filters(mineral_id, max_year, region, status)
        with self._read() as conn:
            rows = conn.execute(
                f"SELECT {_POINT_FIELDS} FROM terrascope.deposits WHERE {where} {_ORDER}",
                args,
                binary=True,
            ).fetchall()
            summary = conn.execute(
                f"""SELECT count(*), count(DISTINCT country),
                    percentile_cont(0.5) WITHIN GROUP (ORDER BY tonnage_mt),
                    percentile_cont(0.5) WITHIN GROUP (ORDER BY cu_grade_pct),
                    min(discovery_year), max(discovery_year)
                    FROM terrascope.deposits WHERE {where}""",
                args,
                binary=True,
            ).fetchone()
        return DepositCollection(
            mineral_id=mineral_id,
            deposits=[
                DepositPoint(**dict(zip(DepositPoint.model_fields, row, strict=True)))
                for row in rows
            ],
            stats=DepositStats(
                **dict(zip(DepositStats.model_fields, summary, strict=True))
            ),
        )

    def get_deposit(self, mineral_id: str, deposit_id: str) -> Deposit | None:
        with self._read() as conn:
            row = conn.execute(
                f"SELECT {_FIELDS} FROM terrascope.deposits WHERE mineral_id = %s AND deposit_id = %s",
                (mineral_id, deposit_id),
                binary=True,
            ).fetchone()
        return (
            Deposit(**dict(zip(Deposit.model_fields, row, strict=True)))
            if row
            else None
        )

    def regions(self, mineral_id: str) -> list[Region]:
        with self._read() as conn:
            rows = conn.execute(
                """SELECT region, min(lat), max(lat), avg(lat), array_agg(lon)
                   FROM terrascope.deposits WHERE mineral_id = %s
                   GROUP BY region ORDER BY count(*) DESC, region COLLATE "C" """,
                [mineral_id],
                binary=True,
            ).fetchall()
        result = []
        for name, south, north, lat, longitudes in rows:
            west, east, lon = _longitude_extent(longitudes)
            result.append(
                Region(
                    mineral_id=mineral_id,
                    region=name,
                    count=len(longitudes),
                    centroid=Coordinates(lat=lat, lon=lon),
                    bbox=(west, south, east, north),
                )
            )
        return result

    def close(self) -> None:
        self.pool.close()
