"""Global spherical distances. Geometry inputs are lon/lat degrees, BallTree uses lat/lon radians."""

import numpy as np
import pyarrow as pa
import shapely
from pyproj import Geod
from sklearn.neighbors import BallTree

RADIUS_KM = 6371.0088
SPHERE = Geod(a=RADIUS_KM * 1000, f=0)
SPACING_KM = 2.0


def radians(xy: np.ndarray) -> np.ndarray:
    if not (np.abs(xy) <= [180, 90]).all() or len(xy) == 0:
        raise ValueError("Missing or invalid geographic coordinates")
    return np.deg2rad(xy[:, ::-1])


def centers(grid: pa.Table) -> np.ndarray:
    return radians(np.column_stack([grid["lon"].to_numpy(), grid["lat"].to_numpy()]))


def densified(lines, *, skip_seam=False) -> np.ndarray:
    """Retain source vertices and add great-circle samples, never bridging separate lines."""
    xy, part = shapely.get_coordinates(shapely.get_parts(lines), return_index=True)
    segments = part[1:] == part[:-1]
    if skip_seam:
        # Orogen polygons crossing 180° have an artificial edge on the split.
        segments &= ~((np.abs(xy[:-1, 0]) == 180) & (np.abs(xy[1:, 0]) == 180))
    start = xy[:-1][segments]
    end = xy[1:][segments]
    az, _, meters = SPHERE.inv(*start.T, *end.T)
    divisions = np.ceil(meters / (1000 * SPACING_KM)).astype(int)
    gaps = divisions > 1
    if not gaps.any():
        return xy
    n = divisions[gaps] - 1
    segment = np.repeat(np.flatnonzero(gaps), n)
    step = np.arange(1, len(segment) + 1) - np.repeat(n.cumsum() - n, n)
    lon, lat, _ = SPHERE.fwd(
        *start[segment].T, az[segment], meters[segment] * step / divisions[segment]
    )
    return np.vstack((xy, np.column_stack([lon, lat])))


def distances(query_rad: np.ndarray, source_xy: np.ndarray) -> np.ndarray:
    tree = BallTree(radians(source_xy), metric="haversine")
    angles, _ = tree.query(query_rad, k=1)
    return (angles[:, 0] * RADIUS_KM).astype(np.float32)
