"""BGI WGM2012 global gravity anomalies, native 2 arc-minute samples."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import rasterio
from rasterio.transform import from_origin
from scipy.io import netcdf_file

from features.common import RAW, fetch

URL = (
    "https://api.sedoo.fr/formater-catalogue-prod/data/wget/"
    "df2dab2d-a826-4776-b49f-61e8b284c409/"
)
CITATION = (
    "Bonvalot, S., Briais, A., Kuhn, M., Peyrefitte, A., Vales, N., Biancale, R., "
    "Gabalda, G., Moreaux, G., Reinquin, F. & Sarrailh, M. (2012). Global grids: World "
    "Gravity Map (WGM2012). Bureau Gravimétrique International. https://doi.org/10.18168/bgi.23"
)
METHOD = {
    "citation": CITATION,
    "terms": "BGI supplies WGM2012 for academic purposes. https://bgi.obs-mip.fr/grids-and-models-2/",
    "units": "mGal, complete spherical Bouguer and surface free-air (Molodenski)",
    "registration": (
        "Source NetCDF grids are gridline registered at 2 arc-minute spacing. "
        "GeoTIFF pixel centers preserve source nodes, with rows reversed north-up. "
        "Drop both polar rows and the duplicate -180 longitude. "
        "Nonfinite samples remain nodata. No interpolation or gap filling."
    ),
    "coverage": "Availability in the gravity model, not density of station observations.",
}


def _fetch(key: str) -> Path:
    name = f"WGM2012_{key.capitalize()}_ponc_2min.grd"
    return fetch(f"gravity/{name}", URL + name, citation=CITATION, timeout=180)


def _convert(path: Path, output: Path) -> None:
    """Validate registration before orienting rows north-up with native samples."""
    with netcdf_file(path, mmap=False) as src:
        x, y, z = (src.variables[k] for k in ("x", "y", "z"))
        if not (
            z.dimensions == ("y", "x")
            and src.node_offset == 0
            and np.allclose(x[:], np.linspace(-180, 180, 10801), atol=1e-5, rtol=0)
            and np.allclose(y[:], np.linspace(-90, 90, 5401), atol=1e-5, rtol=0)
            and np.allclose(z[:, 0], z[:, -1], atol=1e-4, rtol=0, equal_nan=True)
            and np.isnan(z._FillValue)
            and getattr(z, "scale_factor", 1) == 1
            and getattr(z, "add_offset", 0) == 0
        ):
            raise ValueError(f"Unexpected WGM2012 grid or packing: {path.name}")
        values = z[-2:0:-1, 1:].astype("float32")
        values[~np.isfinite(values)] = np.nan
        if not np.nanmax(np.abs(values)) < 2000:
            raise ValueError(f"Unexpected WGM2012 value range: {path.name}")

    # GDAL rasterization includes polygon right edges and excludes left ones.
    # Use +180 from the antimeridian pair, allowing rounding below 0.0001 mGal. Preserve node centers.
    step = 1 / 30
    transform = from_origin(-180 + step / 2, 90 - step / 2, step, step)
    with rasterio.open(
        output,
        "w",
        driver="GTiff",
        crs="EPSG:4326",
        count=1,
        dtype="float32",
        nodata=np.nan,
        width=10800,
        height=5399,
        transform=transform,
    ) as dst:
        dst.set_band_unit(1, "mGal")
        dst.write(values, 1)


def prepare() -> dict[str, Path]:
    """Cache both BGI SEDOO grids directly, without downloading unrelated fields."""
    outputs = {
        key: RAW / "gravity" / f"WGM2012_{key}.tif" for key in ("bouguer", "freeair")
    }
    with ThreadPoolExecutor(max_workers=2) as pool:
        paths = list(pool.map(_fetch, outputs))
    with TemporaryDirectory(dir=RAW / "gravity") as tmp:
        for source, target in zip(paths, outputs.values(), strict=True):
            _convert(source, Path(tmp) / target.name)
        for target in outputs.values():
            (Path(tmp) / target.name).replace(target)
    return outputs
