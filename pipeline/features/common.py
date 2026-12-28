"""Content-checked raw files and atomic publication for the offline pipeline."""

import hashlib
import json
import os
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

import pyarrow as pa
import pyarrow.parquet as pq
import requests

DATA = Path(__file__).resolve().parents[2] / "data"
RAW = DATA / "raw"
PROCESSED = DATA / "processed"
PROVENANCE = DATA / "provenance"
for directory in (RAW, PROCESSED, PROVENANCE):
    directory.mkdir(parents=True, exist_ok=True)
_records = {}
_lock = Lock()


def utc() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save_json(obj, path: Path) -> None:
    content = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(content.encode())
    os.replace(f.name, path)


def save_parquet(table: pa.Table, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        pq.write_table(table, tmp, compression="zstd")
        if not pq.read_table(tmp).equals(table):
            raise ValueError(f"Parquet round-trip verification failed: {path.name}")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def sources() -> list[dict]:
    with _lock:
        return [_records[k] for k in sorted(_records)]


def reset_sources() -> None:
    with _lock:
        _records.clear()


def register(
    path: Path, url: str, *, citation: str, downloaded_at: str | None = None
) -> Path:
    """Register a completed download, including for specialist source clients."""
    entry = {
        "filename": str(path.relative_to(RAW)),
        "url": url,
        "citation": citation,
        "downloaded_at": downloaded_at or utc(),
        "bytes": path.stat().st_size,
        "sha256": sha256(path),
    }
    save_json(entry, Path(str(path) + ".source.json"))
    with _lock:
        _records[entry["filename"]] = entry
    return path


def fetch(
    name: str,
    url: str,
    *,
    citation: str,
    timeout: float = 90,
    retries: int = 4,
    headers: dict | None = None,
    allow_empty: bool = False,
) -> Path:
    """Resume interrupted identity transfers with an HTTP validator, never trust a bare path."""
    dest = RAW / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    meta = Path(str(dest) + ".source.json")
    if dest.exists() and meta.exists():
        entry = json.loads(meta.read_text())
        if entry["url"] == url and entry["sha256"] == sha256(dest):
            with _lock:
                _records[entry["filename"]] = {**entry, "citation": citation}
            return dest

    part = Path(str(dest) + ".part")
    state = Path(str(part) + ".json")
    for attempt in range(retries):
        opts = {
            "User-Agent": "TerraScope/0.2 (geoscience research)",
            "Accept-Encoding": "identity",
            **(headers or {}),
        }
        if part.exists() and state.exists():
            previous = json.loads(state.read_text())
            if previous.get("url") == url and previous.get("validator"):
                opts.update(
                    {
                        "Range": f"bytes={part.stat().st_size}-",
                        "If-Range": previous["validator"],
                    }
                )
        try:
            with requests.get(
                url, stream=True, headers=opts, timeout=(25, timeout)
            ) as response:
                response.raise_for_status()
                if "text/html" in response.headers.get("Content-Type", ""):
                    raise ValueError(f"Unexpected HTML at {url}")
                add = response.status_code == 206
                if add:
                    match = re.fullmatch(
                        r"bytes (\d+)-(\d+)/(\d+)",
                        response.headers.get("Content-Range", ""),
                    )
                    if (
                        not match
                        or "Range" not in opts
                        or int(match[1]) != part.stat().st_size
                    ):
                        raise ValueError(f"Invalid partial response for {url}")
                validator = response.headers.get("ETag") or response.headers.get(
                    "Last-Modified"
                )
                if response.headers.get("Content-Encoding", "identity") != "identity":
                    validator = None
                save_json({"url": url, "validator": validator}, state)
                with part.open("ab" if add else "wb") as out:
                    for chunk in response.iter_content(1 << 20):
                        out.write(chunk)
                if add and part.stat().st_size != int(match[3]):
                    raise IOError(f"Incomplete download of {name}")
                if not allow_empty and part.stat().st_size == 0:
                    raise ValueError(f"Empty file returned by {url}")
            part.replace(dest)
            state.unlink(missing_ok=True)
            return register(dest, url, citation=citation)
        except (OSError, ValueError, requests.RequestException) as exc:
            if isinstance(exc, requests.HTTPError):
                if exc.response.status_code == 416:
                    state.unlink(missing_ok=True)
                elif exc.response.status_code in (400, 401, 403, 404, 410):
                    raise
            if attempt == retries - 1:
                raise
            time.sleep(2**attempt)
    raise ValueError("retries must be positive")
