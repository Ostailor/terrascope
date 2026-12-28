"""PB2002 boundary and province geometry with Smithsonian GVP volcanism."""

import json
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import pyarrow as pa
import shapely
from shapely.geometry import mapping, shape
from sklearn.neighbors import BallTree

from features.common import PROCESSED, fetch
from features.distance import RADIUS_KM, SPACING_KM, centers, densified, distances, radians

PB_RELEASE = "339b0c56563c118307b1f4542703047f5f698fae"
PB_CREDIT = (
    "Bird (2003), PB2002, https://doi.org/10.1029/2001GC000252. "
    "Hugo Ahlenius / Nordpil, https://github.com/fraxen/tectonicplates. "
    "ODC-By 1.0 https://opendatacommons.org/licenses/by/1-0/"
)
# Table 2 and §126 of Bird (2003). A single plate pair can have several slip regimes.
CLASSES = {
    "convergent": ["CCB", "OCB", "SUB"],
    "divergent": ["CRB", "OSR"],
    "transform": ["CTF", "OTF"],
}
METHOD = {
    "boundary_classes": CLASSES,
    "input": "PB2002 steps give classified boundary geometry. Use STEPCLASS because slip regimes can vary within a single plate pair.",
    "metric": "BallTree haversine from H3 center to nearest point or densified great-circle vertex.",
    "sphere_radius_km": RADIUS_KM,
    "max_vertex_spacing_km": SPACING_KM,
    "tect_boundary_density_250km": "Count of unique densified all-type boundary vertices within 250 km, not length.",
    "tect_plate_code": "Center intersects PB2002 plate polygon after make_valid. Ambiguous or absent codes are null.",
    "tect_dist_orogen_km": "Zero where the H3 center is inside or on PB2002 orogens. Outside, distance to the rim, omitting artificial antimeridian edges.",
    "tect_dist_volcano_km": "Nearest Holocene or Pleistocene GVP volcano regardless of tectonic setting. Pleistocene list is preliminary.",
    "geojson": "Join adjacent steps within each class. Simplify at 0.05 degrees only for display.",
}


def _bird(name: str) -> list[dict]:
    filename = f"PB2002_{name}.json"
    path = fetch(
        f"tectonics/{filename}",
        f"https://raw.githubusercontent.com/fraxen/tectonicplates/{PB_RELEASE}/GeoJSON/{filename}",
        citation=PB_CREDIT,
    )
    return json.loads(path.read_bytes())["features"]


def _volcanoes() -> np.ndarray:
    points = []
    counts = {}
    for period in ("Holocene", "Pleistocene"):
        path = fetch(
            f"tectonics/GVP_{period}.geojson",
            "https://webservices.volcano.si.edu/geoserver/GVP-VOTW/ows?service=WFS&version=1.0.0"
            f"&request=GetFeature&typeName=GVP-VOTW:Smithsonian_VOTW_{period}_Volcanoes"
            "&outputFormat=application/json&propertyName=Volcano_Number,GeoLocation",
            citation=(
                f"Smithsonian Global Volcanism Program, Volcanoes of the World, {period} WFS "
                "https://volcano.si.edu/database/webservices.cfm"
            ),
        )
        data = json.loads(path.read_bytes())
        rows = data["features"]
        if len(rows) != data["numberMatched"] or not rows:
            raise ValueError(f"Incomplete {period} volcano catalog")
        counts[period] = len(rows)
        points.extend(row["geometry"]["coordinates"] for row in rows)
    METHOD["volcano_counts"] = counts
    return np.asarray(points)


def _boundaries() -> dict[str, list]:
    # The source splits five steps at the antimeridian. Preserve these pieces.
    rows = _bird("steps")
    codes = {code: kind for kind, codes in CLASSES.items() for code in codes}
    groups = {kind: [] for kind in CLASSES}
    for row in rows:
        kind = codes[row["properties"]["STEPCLASS"]]
        groups[kind].append(shape(row["geometry"]))
    ids = {row["properties"]["SEQNUM"] for row in rows}
    if len(ids) != 5819:
        raise ValueError("Incomplete PB2002 step inventory")
    METHOD["step_ids"] = len(ids)
    METHOD["step_pieces_by_class"] = dict(Counter(row["properties"]["STEPCLASS"] for row in rows))
    return groups


def _export(groups: dict[str, list]) -> None:
    features = []
    for kind, lines in groups.items():
        joined = shapely.line_merge(shapely.MultiLineString(lines))
        for part in shapely.get_parts(joined):
            line = part.simplify(0.05)
            if not line.is_valid or np.any(
                np.abs(np.diff(shapely.get_coordinates(line)[:, 0])) > 180
            ):
                raise ValueError("Bad boundary geometry or unintended antimeridian bridge")
            features.append(
                {
                    "type": "Feature",
                    "properties": {"boundary_type": kind},
                    "geometry": mapping(line),
                }
            )
    output = {"type": "FeatureCollection", "attribution": PB_CREDIT, "features": features}
    with NamedTemporaryFile(dir=PROCESSED, mode="w", delete=False) as tmp:
        json.dump(output, tmp, separators=(",", ":"), allow_nan=False)
    Path(tmp.name).replace(PROCESSED / "tectonic_boundaries.geojson")


def _plates(x: np.ndarray, y: np.ndarray) -> pa.Array:
    codes = np.full(len(x), None, dtype=object)
    hits = np.zeros(len(x), dtype=int)
    plates = _bird("plates")
    METHOD["plate_features"] = len(plates)
    METHOD["plate_count"] = len({row["properties"]["Code"] for row in plates})
    for row in plates:
        geom = shapely.make_valid(shape(row["geometry"]))
        mask = shapely.intersects_xy(geom, x, y)
        codes[mask] = row["properties"]["Code"]
        hits[mask] += 1
    codes[hits != 1] = None
    return pa.array(codes, type=pa.string())


def build(grid: pa.Table) -> pa.Table:
    query = centers(grid)
    x = grid["lon"].to_numpy()
    y = grid["lat"].to_numpy()
    output = {"h3_index": grid["h3_index"]}
    groups = _boundaries()
    all_vertices = []
    for kind, lines in groups.items():
        vertices = densified(lines)
        output[f"tect_dist_{kind}_km"] = distances(query, vertices)
        all_vertices.append(vertices)
    output["tect_dist_boundary_km"] = np.minimum.reduce(
        [output[f"tect_dist_{kind}_km"] for kind in groups]
    )
    unique = np.unique(np.vstack(all_vertices), axis=0)
    tree = BallTree(radians(unique), metric="haversine")
    density = tree.query_radius(query, r=250 / RADIUS_KM, count_only=True)
    output["tect_boundary_density_250km"] = density.astype(np.int32)

    zones = [shape(row["geometry"]) for row in _bird("orogens")]
    METHOD["orogen_count"] = len(zones)
    orogens = shapely.union_all(zones)
    inside = shapely.intersects_xy(orogens, x, y)
    rim = densified(orogens.boundary, skip_seam=True)
    distance = distances(query, rim)
    distance[inside] = 0.0
    output["tect_dist_orogen_km"] = distance
    output["tect_in_orogen"] = inside.astype(np.int8)
    output["tect_dist_volcano_km"] = distances(query, _volcanoes())
    output["tect_plate_code"] = _plates(x, y)
    _export(groups)
    return pa.table(output)
