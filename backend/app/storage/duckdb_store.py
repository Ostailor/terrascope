import hashlib
from pathlib import Path

import duckdb
import numpy as np

from app.models import (
    Coordinates,
    Deposit,
    DepositCollection,
    DepositPoint,
    DepositStats,
    Health,
    Region,
)
from app.storage.geometry import _longitude_extent
from app.storage.snapshot import PROCESSED_DIR, SnapshotStore
from app.storage.source import Snapshot


class DuckSnapshot(Snapshot):
    def __init__(self, db, directory):
        root = directory.parent
        paths = (
            p
            for folder in (directory, root / "provenance")
            for p in folder.rglob("*")
            if p.is_file()
            and not any(part.startswith(".") for part in p.relative_to(root).parts)
        )

        artifacts = {}
        for path in sorted(paths):
            with path.open("rb") as data:
                artifacts[path.relative_to(root).as_posix()] = hashlib.file_digest(
                    data, "sha256"
                ).hexdigest()
        super().__init__(directory, artifacts)
        self.db = db

    def arrays(self, name, mineral=None):
        arrays = self.db.execute(
            "SELECT * FROM read_parquet(?) ORDER BY h3_index",
            [str(self.directory / name)],
        ).fetchnumpy()
        for key, values in arrays.items():
            if np.ma.isMaskedArray(values):
                if values.dtype.kind in "iu":
                    values = values.astype(float)
                column = values.data
                column[values.mask] = None if column.dtype.kind == "O" else np.nan
                arrays[key] = column
        return arrays

    def site_rows(self, mineral):
        fields = DepositPoint.model_fields
        return self.db.execute(
            f"SELECT h3_r4, {', '.join(fields)} FROM deposits WHERE mineral_id=? ORDER BY name,deposit_id",
            [mineral],
        ).fetchall()

    def check_vectors(self, keys, vectors):
        path = self.directory / "embeddings_h3_r4.parquet"
        dim = vectors.shape[1]
        columns = ", ".join(f"embedding[{i + 1}] AS e{i}" for i in range(dim))
        rows = self.db.execute(
            f"""SELECT h3_index, len(embedding) AS dims, {columns}
                 FROM read_parquet(?, file_row_number=true) ORDER BY file_row_number""",
            [str(path)],
        ).fetchnumpy()
        if not np.array_equal(rows["h3_index"], keys) or not np.all(
            rows["dims"] == dim
        ):
            raise ValueError("Misaligned embedding keys or dimensions")
        if not all(np.array_equal(rows[f"e{i}"], vectors[:, i]) for i in range(dim)):
            raise ValueError("FAISS rows disagree with embedding Parquet")


class DuckDBParquetStore(SnapshotStore):
    """Load a consistent observation snapshot once. Each request uses its own cursor."""

    def __init__(self, directory: Path = PROCESSED_DIR) -> None:
        paths = sorted(directory.glob("deposits_*.parquet"))
        if not paths:
            raise FileNotFoundError(
                f"No deposit snapshots in {directory}. Run pipeline/ingest_usgs_copper.py first."
            )
        self.db = duckdb.connect()
        try:
            self.db.execute(
                f"CREATE TABLE deposits AS SELECT {', '.join(Deposit.model_fields)}, "
                "filename FROM read_parquet(?, filename = true)",
                [[str(path.resolve()) for path in paths]],
            )
            counts = self.db.execute(
                """SELECT filename, mineral_id, count(*), count(DISTINCT deposit_id)
                   FROM deposits GROUP BY filename, mineral_id ORDER BY mineral_id"""
            ).fetchall()
            if len(counts) != len(paths) or any(
                not mineral
                or Path(filename).stem != f"deposits_{mineral}"
                or count != unique
                for filename, mineral, count, unique in counts
            ):
                raise ValueError(
                    "Each snapshot must be nonempty with matching mineral and unique IDs."
                )
            self._initialize(
                DuckSnapshot(self.db, directory),
                backend="duckdb",
                counts={row[1]: row[2] for row in counts},
            )
        except Exception:
            self.close()
            raise

    def health(self) -> Health:
        return self._health

    def list_deposits(
        self,
        mineral_id: str,
        *,
        max_year: int | None = None,
        region: str | None = None,
        status: str | None = None,
    ) -> DepositCollection:
        clauses = ["mineral_id = ?"]
        values: list[str | int] = [mineral_id]
        if max_year is not None:
            clauses.append("discovery_year <= ?")
            values.append(max_year)
        if region:
            clauses.append("lower(region) = lower(?)")
            values.append(region)
        if status:
            clauses.append("lower(status) = lower(?)")
            values.append(status)

        where = " AND ".join(clauses)
        fields = DepositPoint.model_fields
        with self.db.cursor() as cursor:
            rows = cursor.execute(
                f"SELECT {', '.join(fields)} FROM deposits WHERE {where} ORDER BY name, deposit_id",
                values,
            ).fetchall()
            summary = cursor.execute(
                f"""SELECT count(*) AS total_deposits, count(DISTINCT country) AS countries,
                           median(tonnage_mt) AS median_tonnage_mt,
                           median(cu_grade_pct) AS median_cu_grade_pct,
                           min(discovery_year) AS min_year, max(discovery_year) AS max_year
                    FROM deposits WHERE {where}""",
                values,
            ).fetchone()
            stats = DepositStats(
                **dict(zip((col[0] for col in cursor.description), summary))
            )
        return DepositCollection(
            mineral_id=mineral_id,
            deposits=[DepositPoint(**dict(zip(fields, row))) for row in rows],
            stats=stats,
        )

    def get_deposit(self, mineral_id: str, deposit_id: str) -> Deposit | None:
        fields = Deposit.model_fields
        with self.db.cursor() as cursor:
            row = cursor.execute(
                f"SELECT {', '.join(fields)} FROM deposits WHERE mineral_id = ? AND deposit_id = ?",
                [mineral_id, deposit_id],
            ).fetchone()
        return Deposit(**dict(zip(fields, row))) if row else None

    def regions(self, mineral_id: str) -> list[Region]:
        with self.db.cursor() as cursor:
            rows = cursor.execute(
                """SELECT region, min(lat), max(lat), avg(lat), list(lon)
                   FROM deposits WHERE mineral_id = ?
                   GROUP BY region ORDER BY count(*) DESC, region""",
                [mineral_id],
            ).fetchall()
        regions = []
        for name, south, north, lat, longitudes in rows:
            west, east, lon = _longitude_extent(longitudes)
            regions.append(
                Region(
                    mineral_id=mineral_id,
                    region=name,
                    count=len(longitudes),
                    centroid=Coordinates(lat=lat, lon=lon),
                    bbox=(west, south, east, north),
                )
            )
        return regions

    def close(self) -> None:
        self.db.close()
