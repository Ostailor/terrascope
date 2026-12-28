"""Stream native, unresampled rasters into H3 pixel-center statistics with a one-pixel halo."""

from pathlib import Path

import numpy as np
import pyarrow as pa
import rasterio
import shapely
from rasterio.features import rasterize
from rasterio.windows import Window

from build_grid import cell_polygons

KM_PER_DEG = np.pi * 6371.0088 / 180
METHOD = {
    "footprint": "Native pixel centers in full H3 cells (including water in coastal cells), "
    "unweighted by latitude. Population standard deviation. No imputation.",
    "coverage": "Valid pixel count / all pixel centers in cell. Off-grid and nodata are missing.",
    "gradient": "Centered differences in both axes at valid centers with all four axial "
    "neighbors valid. Sphere radius 6371.0088 km, dx scaled by cos(latitude), "
    "wrap longitude only. Magnetic nT/km, Bouguer mGal/km.",
    "terrain": "Slope in degrees = atan(gradient in m/m). Riley TRI in m = sqrt(sum of "
    "eight squared neighbor differences), averaged over complete 3x3 windows.",
}


def _mean(total, count):
    return np.divide(
        total, count, out=np.full_like(total, np.nan, dtype=float), where=count > 0
    )


def _derivatives(halo, transform, terrain):
    """Use NaN propagation to exclude every incomplete stencil, including the center."""
    center = halo[1:-1, 1:-1]
    lat = transform.f + (np.arange(len(center)) + 0.5) * transform.e
    dx = KM_PER_DEG * transform.a * np.cos(np.radians(lat[:, None]))
    dy = KM_PER_DEG * abs(transform.e)
    east = (halo[1:-1, 2:] - halo[1:-1, :-2]) / (2 * dx)
    north = (halo[:-2, 1:-1] - halo[2:, 1:-1]) / (2 * dy)
    grad = np.hypot(east, north)
    grad[~np.isfinite(center)] = np.nan
    if not terrain:
        return {"gradient": grad}
    tri = np.zeros_like(center)
    h, w = center.shape
    for r in range(3):
        for c in range(3):
            if (r, c) != (1, 1):
                tri += np.square(halo[r : r + h, c : c + w] - center)
    return {"slope": np.degrees(np.arctan(grad / 1000)), "tri": np.sqrt(tri)}


def _read_halo(src, start, end):
    # Include adjacent stripes but never wrap from one pole to the other.
    first, last = max(0, start - 1), min(end + 1, src.height)
    block = src.read(
        1,
        window=Window(0, first, src.width, last - first),
        masked=True,
        out_dtype="float64",
    ).filled(np.nan)
    block[~np.isfinite(block)] = np.nan
    block *= src.scales[0]
    block += src.offsets[0]
    if start == 0 or end == src.height:
        block = np.pad(
            block,
            ((int(start == 0), int(end == src.height)), (0, 0)),
            constant_values=np.nan,
        )
    return np.pad(block, ((0, 0), (1, 1)), mode="wrap")


def summarize(path: Path, polygons, kind: str, stripe=192):
    n = len(polygons)
    tree = shapely.STRtree(polygons)
    totals, counts = {}, {}
    pixels = np.zeros(n, dtype=np.int64)
    minval, maxval = np.full(n, np.inf), np.full(n, -np.inf)
    squares = np.zeros(n)
    with rasterio.open(path) as src:
        t = src.transform
        if (
            not np.isclose(t.a * src.width, 360)
            or abs(src.bounds.left + 180) > t.a
            or t.e >= 0
            or t.b != 0
            or t.d != 0
            or src.count != 1
            or src.bounds.top < 85
            or src.bounds.bottom > -61
        ):
            raise ValueError(
                f"Expected global north-up lon/lat raster in {path}: {src.profile}"
            )
        info = {
            "shape": list(src.shape),
            "crs": str(src.crs),
            "affine": list(t)[:6],
            "nodata": str(src.nodata),
            "unit_scale": src.scales[0],
            "offset": src.offsets[0],
        }
        print(f"  {kind}: {src.width} × {src.height}, {src.crs}", flush=True)
        for first in range(0, src.height, stripe):
            last = min(src.height, first + stripe)
            window = Window(0, first, src.width, last - first)
            bounds = shapely.box(*src.window_bounds(window))
            cells = np.sort(tree.query(bounds))
            if not cells.size:
                continue
            transform = src.window_transform(window)
            labels = rasterize(
                ((polygons[i], int(i)) for i in cells),
                out_shape=(last - first, src.width),
                fill=-1,
                transform=transform,
                dtype="int32",
                all_touched=False,
            )
            active = labels >= 0
            pixels += np.bincount(labels[active], minlength=n)
            halo = _read_halo(src, first, last)
            fields = {"value": halo[1:-1, 1:-1]}
            if kind != "freeair":
                fields.update(_derivatives(halo, transform, kind == "topography"))
            for key, values in fields.items():
                valid = active & np.isfinite(values)
                idx, x = labels[valid], values[valid]
                if key not in totals:
                    totals[key], counts[key] = np.zeros(n), np.zeros(n, dtype=np.int64)
                counts[key] += np.bincount(idx, minlength=n)
                totals[key] += np.bincount(idx, weights=x, minlength=n)
                if key == "value":
                    np.minimum.at(minval, idx, x)
                    np.maximum.at(maxval, idx, x)
                    squares += np.bincount(idx, weights=x * x, minlength=n)
    if not np.all(pixels > 0):
        raise ValueError(f"{kind}: {np.sum(pixels == 0)} cells outside native grid")
    result = {k: _mean(totals[k], counts[k]) for k in totals}
    valid = counts["value"]
    minval[valid == 0] = maxval[valid == 0] = np.nan
    variance = _mean(squares, valid) - np.square(result["value"])
    result.update(
        std=np.sqrt(np.maximum(variance, 0)), min=minval, max=maxval, cov=valid / pixels
    )
    info.update(
        pixel_count=int(pixels.sum()),
        valid_pixel_count=int(valid.sum()),
        min_cell_pixels=int(pixels.min()),
        max_cell_pixels=int(pixels.max()),
    )
    return result, info


def build(grid, stage):
    if stage == "gravity":
        from features import gravity

        paths, source_method = gravity.prepare(), gravity.METHOD
    else:
        from features import noaa

        paths, source_method = {stage: noaa.prepare(stage)}, noaa.METHOD[stage]
    method = {"source": source_method, "aggregation": METHOD, "rasters": {}}
    polygons = cell_polygons(grid["h3_index"].to_pylist())
    cols = {}
    for kind, path in paths.items():
        r, method["rasters"][kind] = summarize(path, polygons, kind)
        if kind == "topography":
            cols.update(
                topo_elev_mean_m=r["value"],
                topo_elev_std_m=r["std"],
                topo_elev_min_m=r["min"],
                topo_elev_max_m=r["max"],
                topo_relief_m=r["max"] - r["min"],
                topo_slope_mean_deg=r["slope"],
                topo_tri=r["tri"],
                cov_topography=r["cov"],
            )
        elif kind == "magnetic":
            cols.update(
                geophys_mag_mean_nt=r["value"],
                geophys_mag_std_nt=r["std"],
                geophys_mag_abs_max_nt=np.maximum(np.abs(r["min"]), np.abs(r["max"])),
                geophys_mag_grad_mean=r["gradient"],
                cov_magnetic=r["cov"],
            )
        elif kind == "bouguer":
            cols.update(
                geophys_grav_bouguer_mean_mgal=r["value"],
                geophys_grav_bouguer_std_mgal=r["std"],
                geophys_grav_grad_mean=r["gradient"],
                cov_gravity=r["cov"],
            )
        elif kind == "freeair":
            cols.update(geophys_grav_freeair_mean_mgal=r["value"], cov_freeair=r["cov"])
        else:
            raise ValueError(kind)
    features = {
        k: pa.array(x, type=pa.float32(), from_pandas=True) for k, x in cols.items()
    }
    return pa.table({"h3_index": grid["h3_index"], **features}), method
