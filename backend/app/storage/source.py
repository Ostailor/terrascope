"""Bound inputs for shared model, layer, and FAISS serving code."""

import hashlib
import json
from abc import ABC, abstractmethod
from pathlib import Path

import numpy as np

from app.storage.catalog import verify_file


class Snapshot(ABC):
    """Read startup data from either immutable files or a single database transaction."""

    def __init__(self, directory: Path, artifacts: dict[str, str]):
        self.directory = directory
        self.artifacts = artifacts
        self.version = hashlib.sha256(
            json.dumps(artifacts, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def verify(self, path: Path, expected: str) -> None:
        key = path.relative_to(self.directory.parent).as_posix()
        if self.artifacts.get(key) != expected:
            raise ValueError(
                f"Hash mismatch for {path.name}. Rebuild the upstream snapshots."
            )

    def sidecar(self, filename: str) -> Path:
        path = self.directory / filename
        verify_file(path, self.artifacts["processed/" + filename])
        return path

    def metadata(self, path: Path) -> dict:
        return json.loads(path.read_bytes())

    def load(self, name: str, keys=None, mineral=None):
        table = self.arrays(name, mineral)
        if keys is not None and not np.array_equal(table.pop("h3_index"), keys):
            raise ValueError(f"Misaligned grid in {name}")
        if mineral and not np.all(table.pop("mineral_id") == mineral):
            raise ValueError(f"Incorrect mineral in {name}")
        return table

    @abstractmethod
    def arrays(
        self, name: str, mineral: str | None = None
    ) -> dict[str, np.ndarray]: ...

    @abstractmethod
    def site_rows(self, mineral: str) -> list[tuple]: ...

    @abstractmethod
    def check_vectors(self, keys: np.ndarray, vectors: np.ndarray) -> None: ...
