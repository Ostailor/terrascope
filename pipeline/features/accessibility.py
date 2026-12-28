"""Natural Earth accessibility proxies, isolated from the geological covariates."""

import geopandas as gpd
import numpy as np
import pyarrow as pa
import shapely

from features.common import fetch
from features.distance import RADIUS_KM, SPACING_KM, centers, densified, distances

METHOD = {
    "bias_dist_city_km": "Distance to nearest Natural Earth populated place, all ranks.",
    "bias_dist_coast_km": "Nearest Natural Earth coastline vertex after great-circle densification.",
    "bias_abs_lat": "Absolute H3 center latitude in degrees.",
    "metric": "Haversine distance from H3 center using BallTree.",
    "sphere_radius_km": RADIUS_KM,
    "max_vertex_spacing_km": SPACING_KM,
    "limitations": "Populated places are cartographically selected, not a settlement census.",
}


def _natural_earth(group: str, layer: str) -> np.ndarray:
    name = f"ne_10m_{layer}.zip"
    path = fetch(
        f"natural_earth/{name}",
        f"https://naturalearth.s3.amazonaws.com/10m_{group}/{name}",
        citation=f"Natural Earth 1:10m {layer.replace('_', ' ')}. https://www.naturalearthdata.com/",
    )
    return gpd.read_file(f"zip://{path}", columns=[]).geometry.to_numpy()


def build(grid: pa.Table) -> pa.Table:
    query = centers(grid)
    coast = _natural_earth("physical", "coastline")
    places = _natural_earth("cultural", "populated_places")
    METHOD["source_counts"] = {"coastline": len(coast), "populated_places": len(places)}
    return pa.table(
        {
            "h3_index": grid["h3_index"],
            "bias_dist_coast_km": distances(query, densified(coast)),
            "bias_dist_city_km": distances(query, shapely.get_coordinates(places)),
            "bias_abs_lat": np.abs(grid["lat"].to_numpy()).astype(np.float32),
        }
    )
