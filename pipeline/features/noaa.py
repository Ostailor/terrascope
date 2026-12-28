"""NOAA ETOPO 2022 surface elevation and EMAG2v3 magnetic anomaly grids."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
import pyarrow.csv as csv
import rasterio
from rasterio.transform import from_origin

from features.common import fetch, save_json, sha256

ETOPO_BASE = "https://www.ngdc.noaa.gov/mgg/global/relief/ETOPO2022/data/60s/60s_surface_elev_gtif/"
ETOPO_FILE = "ETOPO_2022_v1_60s_N90W180_surface.tif"
EMAG_BASE = "https://www.ngdc.noaa.gov/geomag/data/EMAG2/"
EMAG_STEM = "EMAG2_V3_20170530"
EMAG_CITATION = "NOAA NCEI EMAG2v3, 2017-05-30 ASCII source, https://doi.org/10.7289/V5H70CVX"
WIDTH, HEIGHT = 10800, 5400
METHOD = {
    "topography": {
        "dataset": "NOAA ETOPO 2022 v1, ice surface, 60 arc-seconds",
        "units": "m relative to EGM2008 geoid",
        "mask": "Native nodata -99999. The global surface includes ocean bathymetry.",
    },
    "magnetic": {
        "dataset": "NOAA EMAG2v3 UpCont, 4 km above WGS84 ellipsoid, 2 arc-minutes",
        "units": "nT",
        "registration": "Use the original ASCII pixel centers (10800 x 5400). "
                        "Validate each index and coordinate, rotate longitude from 0–360 "
                        "to -180–180 and order latitude north to south. No resampling.",
        "mask": "Exclude code 999, 99999 nT and nonfinite values. Retain valid zeroes and "
                "code 888 (ambiguous survey attribution at boundaries).",
        "format": EMAG_BASE + "EMAG2_readme.txt",
    },
}


def _magnetic_values(archive: Path) -> np.ndarray:
    """Stream the ~4.5 GB expanded CSV. Source records are ordered south to north."""
    columns = ["i", "j", "lon", "lat", "SeaLevel", "UpCont", "Code", "Error"]
    types = {"i": "int32", "j": "int32", "lon": "float64", "lat": "float64",
             "UpCont": "float32", "Code": "float64"}
    field = np.empty(WIDTH * HEIGHT, dtype="float32")
    pos = 0
    with ZipFile(archive) as zipped, zipped.open(EMAG_STEM + ".csv") as data:
        stream = csv.open_csv(
            data,
            read_options=csv.ReadOptions(column_names=columns, block_size=8 << 20),
            convert_options=csv.ConvertOptions(include_columns=list(types), column_types=types),
        )
        for batch in stream:
            i, j, lon, lat, anomaly, code = (col.to_numpy() for col in batch.columns)
            offsets = np.arange(pos, pos + batch.num_rows)
            if not (
                np.array_equal(i, offsets % WIDTH + 1)
                and np.array_equal(j, HEIGHT - offsets // WIDTH)
                and np.allclose(lon, (i - 0.5) / 30, rtol=0, atol=1e-6)
                and np.allclose(lat, 90 - (j - 0.5) / 30, rtol=0, atol=1e-6)
            ):
                raise ValueError(f"Unexpected EMAG2 registration in batch starting at {pos}")
            valid = np.isfinite(code) & (code != 999) & np.isfinite(anomaly) & (anomaly != 99999)
            field[pos:pos + batch.num_rows] = np.where(valid, anomaly, np.nan)
            pos += batch.num_rows
    if pos != field.size:
        raise ValueError(f"Incomplete EMAG2 grid ({pos} / {field.size})")
    return np.roll(field.reshape(HEIGHT, WIDTH)[::-1], WIDTH // 2, axis=1)


def _magnetic_grid(archive: Path) -> Path:
    """Reuse an exact, content-checked conversion of the NOAA archive."""
    output = archive.with_name(EMAG_STEM + "_UpCont_WGS84.tif")
    meta = output.with_suffix(".json")
    signature = {"archive": sha256(archive), "converter": sha256(Path(__file__))}
    if output.exists() and meta.exists():
        if json.loads(meta.read_text()) == {**signature, "derived": sha256(output)}:
            return output
    values = _magnetic_values(archive)
    with TemporaryDirectory(dir=archive.parent) as temp:
        path = Path(temp) / output.name
        with rasterio.open(
            path, "w", driver="GTiff", count=1, dtype="float32", nodata=np.nan,
            width=WIDTH, height=HEIGHT, crs="EPSG:4326", tiled=True,
            transform=from_origin(-180, 90, 1 / 30, 1 / 30),
        ) as dst:
            dst.write(values, 1)
            dst.set_band_unit(1, "nT")
        path.replace(output)
    save_json({**signature, "derived": sha256(output)}, meta)
    return output


def prepare(mode: str) -> Path:
    if mode == "topography":
        path = fetch(
            "noaa/" + ETOPO_FILE, ETOPO_BASE + ETOPO_FILE,
            citation="NOAA NCEI (2022), ETOPO 2022 surface 60s, https://doi.org/10.25921/fd45-gt74",
        )
        with rasterio.open(path) as src:
            if (src.shape != (10800, 21600) or src.count != 1 or src.nodata != -99999 or
                    not src.transform.almost_equals(from_origin(-180, 90, 1 / 60, 1 / 60))):
                raise ValueError("Unexpected NOAA ETOPO 2022 grid or nodata encoding")
        return path
    if mode == "magnetic":
        name = EMAG_STEM + ".zip"
        archive = fetch("noaa/" + name, EMAG_BASE + name, citation=EMAG_CITATION)
        return _magnetic_grid(archive)
    raise ValueError(f"Unsupported NOAA modality: {mode!r}")
