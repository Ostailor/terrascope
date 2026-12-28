"""Georeferenced raster windows in canonical grid order, before any fitted transforms."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
import rasterio
from scipy.io import netcdf_file

from features import gravity, noaa
from features.common import PROCESSED, PROVENANCE, RAW, save_json, sha256

CHANNELS = ("elevation_m", "slope_deg", "magnetic_nt", "bouguer_mgal", "freeair_mgal")
SIZE = 9
RADIUS_KM = 6371.007180918475
CACHE = RAW / "patches_h3_r4.npy"
RASTERS = {
    "topography": RAW / "noaa" / noaa.ETOPO_FILE,
    "magnetic": RAW / "noaa" / f"{noaa.EMAG_STEM}_UpCont_WGS84.tif",
    "bouguer": RAW / "gravity" / "WGM2012_bouguer.tif",
    "freeair": RAW / "gravity" / "WGM2012_freeair.tif",
}


def _nodes(grid):
    """Spherical forward geodesics from centers, in each cell's own tangent frame."""
    axis = np.linspace(-50, 50, SIZE)
    east, north = np.meshgrid(axis, axis[::-1])
    angle = np.arctan2(east, north)
    arc = np.hypot(east, north) / RADIUS_KM
    lat, lon = np.deg2rad(grid[["lat", "lon"]].to_numpy(dtype=np.float64)).T[
        :, :, None, None
    ]
    sin_lat = np.sin(lat) * np.cos(arc) + np.cos(lat) * np.sin(arc) * np.cos(angle)
    phi = np.arcsin(sin_lat.clip(-1, 1))
    lam = lon + np.arctan2(
        np.sin(angle) * np.sin(arc) * np.cos(lat), np.cos(arc) - np.sin(lat) * sin_lat
    )
    return np.rad2deg(phi), (np.rad2deg(lam) + 180) % 360 - 180


def _sources(grid):
    manifest = json.loads((PROVENANCE / "features_h3_r4.json").read_text())
    path = PROCESSED / "grid_h3_r4.parquet"
    keys = ["h3_index", "lat", "lon"]
    canonical = pd.read_parquet(path, columns=keys)
    if not canonical.equals(grid[keys].reset_index(drop=True)):
        raise ValueError(
            "Raster extraction requires canonical H3 order and unmodified centers"
        )
    raw = {
        s["filename"]: s["sha256"]
        for k in ("topography", "gravity", "magnetic")
        for s in manifest["sources"][k]
    }
    files = {RAW / name: digest for name, digest in raw.items()}
    files[path] = manifest["grid_sha256"]
    for module in (gravity, noaa):
        script = Path(module.__file__)
        files[script] = manifest["code_sha256"]["features/" + script.name]
    with ThreadPoolExecutor(4) as pool:
        for source, digest in zip(files, pool.map(sha256, files), strict=True):
            if files[source] != digest:
                raise ValueError(
                    f"Source differs from published Phase 2 snapshot: {source.name}"
                )

    # Phase 2 binds the source NetCDF and ASCII bytes; also bind the conversions
    # used for native-pixel random access. The magnetic helper validates all
    # three conversion hashes and restores the TIFF if it was removed.
    noaa._magnetic_grid(RAW / "noaa" / f"{noaa.EMAG_STEM}.zip")
    if not all(RASTERS[key].exists() for key in ("bouguer", "freeair")):
        gravity.prepare()
    affine = {
        k: v
        for group in ("topography", "gravity", "magnetic")
        for k, v in manifest["methods"][group]["rasters"].items()
    }
    rasters = {}
    for name, tif in RASTERS.items():
        filename = str(tif.relative_to(RAW))
        rasters[name] = {
            "filename": filename,
            "sha256": raw.get(filename) or sha256(tif),
            **{k: affine[name][k] for k in ("shape", "affine", "crs", "nodata")},
        }
    return {
        "grid_sha256": manifest["grid_sha256"],
        "source_sha256": raw,
        "rasters": rasters,
        "code_sha256": sha256(Path(__file__)),
        "converters": {p.name: v for p, v in files.items() if p.suffix == ".py"},
    }


def _extract(grid, inputs):
    latitude, longitude = _nodes(grid)
    out = np.empty((len(grid), len(CHANNELS), SIZE, SIZE), dtype=np.float32)
    for kind, channel in zip(RASTERS, (0, 2, 3, 4), strict=True):
        with rasterio.open(RASTERS[kind]) as src:
            t = src.transform
            expected = inputs["rasters"][kind]
            if (
                list(t)[:6] != expected["affine"]
                or list(src.shape) != expected["shape"]
                or str(src.crs) != expected["crs"]
                or str(src.nodata) != expected["nodata"]
                or src.scales[0] != 1
                or src.offsets[0] != 0
            ):
                raise ValueError(
                    f"Unexpected spatial registration or packing for {kind}"
                )
            field = src.read(1, out_dtype="float32")
        field[field == src.nodata] = np.nan
        if kind in ("bouguer", "freeair"):
            source = RAW / "gravity" / f"WGM2012_{kind.capitalize()}_ponc_2min.grd"
            with netcdf_file(source, mmap=False) as dataset:
                if not np.array_equal(
                    field, dataset.variables["z"][-2:0:-1, 1:], equal_nan=True
                ):
                    raise ValueError(
                        f"Unverified {kind} conversion. Rebuild the Phase 2 gravity rasters."
                    )
        # Inverse affine then floor selects the containing pixel; this respects
        # the half-pixel shift between EMAG and WGM's gridline registration.
        i = np.floor((latitude - t.f) / t.e).astype(np.int32)
        j = np.floor((longitude - t.c) / t.a).astype(np.int32) % src.width
        if i.min() < 1 or i.max() >= src.height - 1:
            raise ValueError(f"Patch outside {kind} latitude support")
        out[:, channel] = field[i, j]
        if kind == "topography":
            meters_per_degree = 1000 * RADIUS_KM * np.pi / 180
            dx = t.a * meters_per_degree * np.cos(np.radians(t.f + (i + 0.5) * t.e))
            dy = abs(t.e) * meters_per_degree
            east = (field[i, (j + 1) % src.width] - field[i, j - 1]) / (2 * dx)
            north = (field[i - 1, j] - field[i + 1, j]) / (2 * dy)
            out[:, 1] = np.rad2deg(np.arctan(np.hypot(east, north)))
            out[:, 1][~np.isfinite(out[:, 0])] = np.nan
        del field
    return out


def load_patches(grid: pd.DataFrame) -> tuple[np.ndarray, dict]:
    """Return raw NCHW patches and serializable provenance. NaNs denote missing samples."""
    inputs = _sources(grid)
    expected = (len(grid), len(CHANNELS), SIZE, SIZE)
    sidecar = CACHE.with_suffix(".json")
    if CACHE.exists() and sidecar.exists():
        metadata = json.loads(sidecar.read_text())
        if metadata["inputs"] == inputs and metadata["sha256"] == sha256(CACHE):
            array = np.load(CACHE, allow_pickle=False)
            if array.dtype == np.float32 and array.shape == expected:
                return array, metadata
    array = _extract(grid, inputs)
    if np.isinf(array).any() or not np.isfinite(array).any(axis=(0, 2, 3)).all():
        raise ValueError("Invalid or empty raster channel")
    with TemporaryDirectory(dir=RAW) as tmp:
        staged = Path(tmp) / CACHE.name
        np.save(staged, array, allow_pickle=False)
        metadata = {
            "inputs": inputs,
            "filename": CACHE.name,
            "sha256": sha256(staged),
            "shape": list(expected),
            "dtype": "float32",
            "channels": list(CHANNELS),
            "missing_pixels": {
                key: int(np.isnan(array[:, i]).sum()) for i, key in enumerate(CHANNELS)
            },
            "spacing_km": 12.5,
            "radius_km": RADIUS_KM,
            "sampling": "9×9 north-up local tangent grid, 100 km center-to-center across each axis. "
            "Forward spherical geodesics from canonical H3 centers, nearest native pixels, "
            "longitude wrap and no gap filling. Includes coastal water.",
            "slope": "Degrees, centered ETOPO differences on adjacent native pixels, cos(latitude) "
            "longitude spacing. Missing center or neighbors produce missing slope.",
            "missing": "NaN in physical-unit cache. Standardize and mask only after splitting.",
        }
        staged.replace(CACHE)
        save_json(metadata, sidecar)
    return array, metadata
