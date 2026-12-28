"""Atomically publish a validated TerraScope snapshot to a dedicated PostGIS schema.

Run with POSTGIS_DSN set (libpq URL or keyword form). Only the loader role needs
DDL and write privileges. Runtime instances should read the matching immutable
artifact directory and use a separate read-only role.
"""

import argparse
import hashlib
import json
import os
import re
from pathlib import Path

import h3
import numpy as np
import psycopg
import pyarrow.parquet as pq
from psycopg import sql
from psycopg.types.json import Jsonb

DATA = Path(__file__).resolve().parents[1] / "data"
SCHEMA = Path(__file__).with_name("sql") / "postgis_schema.sql"
SHARED = ("grid_h3_r4", "features_h3_r4", "embeddings_h3_r4")
# Insertion order follows foreign keys. Never derive SQL identifiers from a DSN.
PER_MINERAL = {
    "deposits": "deposits",
    "predictions": "predictions",
    "shap_values": "shap",
    "blind_predictions": "blind_predictions",
    "multimodal_predictions": "multimodal_predictions",
}


def _digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def artifact_hashes(data: Path) -> dict[str, str]:
    """Use exactly the same file-set and digest as the serving adapters."""
    return {
        path.relative_to(data).as_posix(): _digest(path)
        for folder in ("processed", "provenance")
        for path in (data / folder).rglob("*")
        if path.is_file()
        and not any(part.startswith(".") for part in path.relative_to(data).parts)
    }


def snapshot_version(artifacts: dict[str, str]) -> str:
    canonical = json.dumps(artifacts, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _verify_faiss(processed: Path, keys: list[str]) -> None:
    # Import only at validation time to isolate the FAISS wheel's OpenMP runtime.
    import faiss

    table = pq.read_table(processed / "embeddings_h3_r4.parquet")
    index = faiss.read_index(str(processed / "faiss_geology_h3_r4.index"))
    if (
        not isinstance(index, faiss.IndexFlatIP)
        or index.d != 64
        or index.ntotal != len(keys)
        or table["h3_index"].to_pylist() != keys
    ):
        raise ValueError("Unexpected index dimensions, type or H3 row order")
    vectors = (
        table["embedding"].combine_chunks().values.to_numpy().reshape(len(keys), 64)
    )
    if not np.array_equal(index.reconstruct_n(0, len(keys)), vectors) or not np.all(
        np.abs(np.linalg.norm(vectors, axis=1) - 1) < 1e-4
    ):
        raise ValueError("FAISS and Parquet must contain identical unit vectors")


def validate_snapshot(data: Path):
    """Refuse missing, mixed-generation or misordered inputs before touching the DB."""
    artifacts = artifact_hashes(data)
    processed = data / "processed"
    manifests = {}
    for relative in artifacts:
        path = data / relative
        if path.suffix == ".json":
            if path.name in manifests:
                raise ValueError(f"Ambiguous manifest name: {path.name}")
            manifests[path.name] = json.loads(path.read_bytes())
    minerals = sorted(
        path.stem.removeprefix("deposits_")
        for path in processed.glob("deposits_*.parquet")
    )
    if not minerals or any(not re.fullmatch(r"[a-z][a-z0-9_]*", m) for m in minerals):
        raise ValueError("Expected at least one mineral snapshot")

    def check(relative, digest):
        if relative not in artifacts or artifacts[relative] != digest:
            raise ValueError(f"Missing file or hash mismatch for {relative}")

    geo = manifests["features_h3_r4.json"]
    check("processed/grid_h3_r4.parquet", geo["grid_sha256"])
    check("processed/features_h3_r4.parquet", geo["features_sha256"])
    check("processed/tectonic_boundaries.geojson", geo["tectonic_boundaries"]["sha256"])
    grid = pq.read_table(
        processed / "grid_h3_r4.parquet", columns=["h3_index", "holdout_region"]
    )
    keys = grid["h3_index"].to_pylist()
    holdouts = [
        key
        for key, region in zip(keys, grid["holdout_region"].to_pylist(), strict=True)
        if region
    ]
    if not keys or keys != sorted(set(keys)) or len(keys) != geo["cell_count"]:
        raise ValueError("Invalid canonical grid")
    if (
        pq.read_table(processed / "features_h3_r4.parquet", columns=["h3_index"])[
            "h3_index"
        ].to_pylist()
        != keys
    ):
        raise ValueError("Feature keys differ from grid")
    for mineral in minerals:
        layers = manifests[f"layers_{mineral}.json"]
        model = manifests[f"model_xgb_{mineral}.json"]
        embedding = manifests[f"embeddings_{mineral}.json"]
        for manifest in (model, embedding, layers):
            if manifest["mineral_id"] != mineral:
                raise ValueError(f"Manifest for wrong mineral: expected {mineral}")
            for filename, digest in manifest["inputs_sha256"].items():
                directory = (
                    "processed"
                    if f"processed/{filename}" in artifacts
                    else "provenance"
                )
                check(f"{directory}/{filename}", digest)
            for filename, digest in manifest.get("artifacts_sha256", {}).items():
                check(f"processed/{filename}", digest)
        # Check the selected sidecar against its published pin before faiss.read_index.
        check(
            "processed/faiss_geology_h3_r4.index",
            embedding["artifacts_sha256"]["faiss_geology_h3_r4.index"],
        )
        for layer in layers["layers"]:
            check("processed/layers/" + layer["filename"], layer["sha256"])
        for table, stem in PER_MINERAL.items():
            path = processed / f"{stem}_{mineral}.parquet"
            if table == "deposits":
                check(
                    "processed/" + path.name,
                    manifests[f"usgs_{mineral}.json"]["parquet_sha256"],
                )
                ids = pq.read_table(path, columns=["mineral_id"])
            else:
                ids = pq.read_table(path, columns=["mineral_id", "h3_index"])
                expected = holdouts if table == "blind_predictions" else keys
                if ids["h3_index"].to_pylist() != expected:
                    raise ValueError(f"Misaligned H3 keys: {path.name}")
            if set(ids["mineral_id"].to_pylist()) != {mineral}:
                raise ValueError(f"Unexpected mineral in {path.name}")
    _verify_faiss(processed, keys)
    return minerals, artifacts, manifests


def cell_polygons(key: str) -> tuple[str, str | None]:
    """Match the two short-ring projections used by the in-memory index."""
    if not h3.is_valid_cell(key) or h3.get_resolution(key) != 4:
        raise ValueError(f"Expected H3 R4 cell: {key}")
    ring = [(lon, lat) for lat, lon in h3.cell_to_boundary(key)]
    ring.append(ring[0])

    def ewkt(points):
        return "SRID=4326;POLYGON((" + ",".join(f"{x} {y}" for x, y in points) + "))"

    if max(x for x, _ in ring) - min(x for x, _ in ring) <= 180:
        return ewkt(ring), None
    return ewkt((x % 360, y) for x, y in ring), ewkt(
        (x % 360 - 360, y) for x, y in ring
    )


def _copy(cur, table: str, path: Path) -> int:
    source = pq.ParquetFile(path)
    names = source.schema_arrow.names
    is_grid = table == "grid_h3_r4"
    if is_grid:
        position = names.index("h3_index")
        names += ["geom", "geom_wrapped"]
    relation = sql.Identifier("terrascope", table)
    projection = sql.SQL(", ").join(map(sql.Identifier, names))
    statement = sql.SQL("COPY {} ({}) FROM STDIN").format(relation, projection)
    if not is_grid:
        # Avoid text expansion and rounding of vectors, SHAP and predictor values.
        # Binary COPY requires the exact target OID of every destination column.
        cur.execute(sql.SQL("SELECT {} FROM {} LIMIT 0").format(projection, relation))
        types = [col.type_code for col in cur.description]
        statement += sql.SQL(" (FORMAT BINARY)")
    with cur.copy(statement) as copy:
        if not is_grid:
            copy.set_types(types)
        for batch in source.iter_batches(batch_size=4096):
            columns = [c.to_pylist() for c in batch.columns]
            for row in zip(*columns, strict=True):
                if is_grid:
                    row += cell_polygons(row[position])
                copy.write_row(row)
    return source.metadata.num_rows


def load(dsn: str, data_dir: Path = DATA) -> str:
    """Replace all minerals together. Every exception rolls back the entire import."""
    data = Path(data_dir)
    minerals, artifacts, manifests = validate_snapshot(data)
    digest = snapshot_version(artifacts)
    with psycopg.connect(dsn) as db, db.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('terrascope.snapshot'))")
        cur.execute(SCHEMA.read_text())
        # DELETE, unlike TRUNCATE, preserves old rows for existing MVCC readers.
        # Never CASCADE or replace objects outside this explicit allowlist.
        tables = ("snapshot_metadata", *SHARED, *PER_MINERAL)
        for table in reversed(tables):
            cur.execute(
                sql.SQL("DELETE FROM {}").format(sql.Identifier("terrascope", table))
            )
        for mineral in minerals:
            cur.execute(
                """
                INSERT INTO terrascope.snapshot_metadata
                    (mineral_id,snapshot_sha256,artifacts,manifests)
                VALUES (%s,%s,%s,%s)
            """,
                (mineral, digest, Jsonb(artifacts), Jsonb(manifests)),
            )

        paths = {table: [f"{table}.parquet"] for table in SHARED}
        for table, stem in PER_MINERAL.items():
            paths[table] = [f"{stem}_{m}.parquet" for m in minerals]
        for table, files in paths.items():
            expected = sum(
                _copy(cur, table, data / "processed" / name) for name in files
            )
            name = sql.Identifier("terrascope", table)
            cur.execute(sql.SQL("SELECT count(*) FROM {}").format(name))
            if cur.fetchone()[0] != expected:
                raise ValueError(f"PostGIS row count mismatch: {table}")
            cur.execute(sql.SQL("ANALYZE {}").format(name))
            print(f"{table}: {expected:,} rows", flush=True)
        # Catch concurrent file publication while the transaction was streaming.
        if artifact_hashes(data) != artifacts:
            raise ValueError(
                "Snapshot changed during load. Publish a stable directory and retry."
            )
    return digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", default=os.getenv("POSTGIS_DSN"))
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Check files without connecting to the database",
    )
    args = parser.parse_args()
    if args.verify_only:
        _, artifacts, _ = validate_snapshot(args.data_dir)
        print("Validated snapshot", snapshot_version(artifacts))
    else:
        if not args.dsn:
            parser.error("Set POSTGIS_DSN or supply --dsn")
        print("Committed snapshot", load(args.dsn, args.data_dir))


if __name__ == "__main__":
    main()
