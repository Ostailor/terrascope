"""Build a mineral-independent, geographic H3 land mask. No site data enters build()."""

from collections import Counter
from itertools import chain
from zipfile import ZipFile

import geopandas as gpd
import h3
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import shapely as shp
from shapely.affinity import translate

from features.common import PROCESSED, RAW, fetch, save_json, save_parquet, sha256, sources

GRID = PROCESSED / "grid_h3_r4.parquet"
HOLDOUTS = {
    "chile": ["CHL"],
    "peru": ["PER"],
    "indonesia_sw_pacific": ["IDN", "PNG", "PHL", "SLB", "FJI", "TLS", "VUT"],
    "tethyan_belt": [
        "TUR",
        "IRN",
        "ARM",
        "AZE",
        "GEO",
        "GRC",
        "BGR",
        "ROU",
        "SRB",
        "MKD",
        "BIH",
        "PAK",
        "AFG",
    ],
}
SW_STATES = ["US-AZ", "US-NM", "US-NV", "US-UT", "US-CA", "US-CO"]
SCHEMA = pa.schema(
    [
        pa.field("h3_index", pa.string(), nullable=False),
        pa.field("lat", pa.float64(), nullable=False),
        pa.field("lon", pa.float64(), nullable=False),
        pa.field("area_km2", pa.float64(), nullable=False),
        pa.field("land_area_km2", pa.float64(), nullable=False),
        ("country_iso3", pa.string()),
        ("country_name", pa.string()),
        ("continent", pa.string()),
        ("holdout_region", pa.string()),
        pa.field("spatial_block_id", pa.string(), nullable=False),
    ]
)


def _split_dateline(ring):
    """Handle a seam crossing and, separately, a boundary enclosing a pole."""
    xy = ring.copy()
    xy[:, 0] %= 360
    if np.ptp(xy[:, 0]) > 180:
        # A polar ring winds once around the globe. Close along the polar cap.
        xy = ring[ring[:, 0].argsort()]
        x0, y0 = xy[0]
        x1, y1 = xy[-1]
        seam = np.interp(180, [x1, x0 + 360], [y1, y0])
        pole = 90 if y0 > 0 else -90
        return shp.Polygon([(-180, seam), *xy, (180, seam), (180, pole), (-180, pole)])
    polygon = shp.Polygon(xy)
    west = shp.clip_by_rect(polygon, 0, -90, 180, 90)
    east = shp.clip_by_rect(polygon, 180, -90, 360, 90)
    return shp.union(west, translate(east, xoff=-360))


def _rings(boundaries, segments):
    """Great-circle subsegments per H3 edge before overlay in lon/lat."""
    lat, lon = np.radians(boundaries).transpose(2, 0, 1)
    vectors = np.stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)), -1)
    delta = np.roll(vectors, -1, axis=1) - vectors
    arc = vectors[:, :, None, :] + delta[:, :, None, :] * np.arange(segments)[:, None] / segments
    x, y, z = arc.reshape(len(vectors), -1, 3).transpose(2, 0, 1)
    return np.degrees(np.stack((np.arctan2(y, x), np.arctan2(z, np.hypot(x, y))), -1))


def cell_polygons(indexes: list[str], *, segments=4) -> np.ndarray:
    """Return longitude/latitude polygons, preserving order, pentagons and ±180° splits."""
    output = np.empty(len(indexes), dtype=object)
    for start in range(0, len(indexes), 10_000):
        chunk = indexes[start : start + 10_000]
        boundaries = [h3.cell_to_boundary(h) for h in chunk]
        lengths = np.fromiter(map(len, boundaries), dtype=int)
        for size in np.unique(lengths):
            rows = np.flatnonzero(lengths == size)
            rings = _rings([boundaries[i] for i in rows], segments)
            shapes = shp.polygons(rings)
            for i in np.flatnonzero(np.ptp(rings[:, :, 0], axis=1) > 180):
                shapes[i] = _split_dateline(rings[i])
            output[start + rows] = shapes
    return output


def _load(name, columns, versions, **kwargs):
    group = "cultural" if name.startswith("admin_") else "physical"
    filename = f"ne_10m_{name}.zip"
    path = fetch(
        "natural_earth/" + filename,
        f"https://naturalearth.s3.amazonaws.com/10m_{group}/{filename}",
        citation=f"Natural Earth, 1:10 million {name.replace('_', ' ')} (public domain).",
    )
    with ZipFile(path) as archive:
        version_file = next(p for p in archive.namelist() if p.endswith(".VERSION.txt"))
        versions[name] = archive.read(version_file).decode().strip()
    frame = gpd.read_file(f"zip://{path}", columns=columns, **kwargs)
    if frame.crs.to_epsg() != 4326:
        raise ValueError(f"Unexpected CRS in {filename}: {frame.crs}")
    bad = ~frame.geometry.is_valid
    if bad.any():
        frame.loc[bad, "geometry"] = frame.loc[bad, "geometry"].make_valid()
    return frame


def _project(geometry):
    """Spherical cylindrical equal area on the H3 authalic sphere, in km²."""

    def project(xy):
        lon, lat = np.radians(xy).T
        return 6371.007180918475 * np.column_stack((lon, np.sin(lat)))

    return shp.transform(geometry, project)


def _equal_area(geometry):
    return shp.area(_project(geometry))


def _land_mask(land, cells):
    # Clip only the southern fringe to the actual cell footprints. Farther north,
    # all land belongs to the intersection-selected grid by construction.
    fringe_mask = shp.box(-180, -61, 180, -59)
    fringe = land[shp.intersects(land, fringe_mask)]
    north = land[shp.bounds(land)[:, 3] >= -59]
    above = shp.clip_by_rect(shp.union_all(north), -180, -59, 180, 90)
    below = shp.intersection(shp.union_all(fringe), fringe_mask)
    cap = shp.union_all(cells[shp.intersects(cells, fringe_mask)])
    return _project(shp.union(above, shp.intersection(below, cap)))


def _subdivide(polygon):
    """Bound the cost of overlay with very large continental polygons."""
    if shp.get_num_coordinates(polygon) <= 512:
        yield polygon
        return
    x1, y1, x2, y2 = polygon.bounds
    if x2 - x1 > y2 - y1:
        mid = (x1 + x2) / 2
        rectangles = [(x1, y1, mid, y2), (mid, y1, x2, y2)]
    else:
        mid = (y1 + y2) / 2
        rectangles = [(x1, y1, x2, mid), (x1, mid, x2, y2)]
    for rect in rectangles:
        clipped = shp.clip_by_rect(polygon, *rect)
        if not clipped.is_valid:
            clipped = polygon.intersection(shp.box(*rect))
        for piece in shp.get_parts(clipped):
            if piece.area:
                yield from _subdivide(piece)


def _clipped_areas(mask, cells, indices, whole):
    """Clip projected Natural Earth geometry to the H3 authalic sphere."""
    parts = shp.get_parts(mask)
    # Full interior cells use H3's exact area instead of a polygon approximation.
    _, hits = shp.STRtree(_project(cells)).query(shp.boundary(parts), predicate="intersects")
    coast = np.unique(hits)
    print(f"Clipping {len(coast):,} coastal cells…", flush=True)
    pieces = np.asarray([piece for part in parts for piece in _subdivide(part)])
    tree = shp.STRtree(pieces)
    ids = [indices[i] for i in coast]

    def overlay(keys, segments):
        shapes = _project(cell_polygons(keys, segments=segments))
        i, j = tree.query(shapes, predicate="intersects")
        areas = shp.area(shp.intersection(shapes[i], pieces[j]))
        return np.bincount(i, weights=areas, minlength=len(keys))

    # Richardson refinement cancels the leading quadratic area error of straight
    # chords between projected great-circle vertices, without rescaling the grid.
    def refine(keys, segments):
        coarse = overlay(keys, segments)
        fine = overlay(keys, 2 * segments)
        return fine + (fine - coarse) / 3

    coastal = refine(ids, 64)
    # Minute island and grazing intersections need still smaller chords.
    tiny = np.flatnonzero(coastal < 1.0)
    if len(tiny):
        coastal[tiny] = refine([ids[i] for i in tiny], 512)
    if (coastal > whole[coast] + 1e-5).any():
        raise ValueError("Clipped land exceeds the H3 cell area")
    clipped = whole.copy()
    clipped[coast] = np.minimum(whole[coast], coastal)
    error = clipped.sum() - mask.area
    if not np.all(clipped > 0) or abs(error) > 0.001:
        raise ValueError(f"Land overlay mismatch: {error:.9g} km², smallest cell {clipped.min()}")
    return clipped


def _assign(cells, centers, admin):
    """Prefer center containment. For offshore centers, use largest mapped overlap."""
    parts, ids = shp.get_parts(admin.geometry.to_numpy(), return_index=True)
    winners = np.full(len(cells), -1, dtype=int)
    poly, pt = shp.STRtree(centers).query(parts, predicate="covers")
    np.maximum.at(winners, pt, ids[poly])
    offshore = np.flatnonzero(winners < 0)
    poly, match = shp.STRtree(cells[offshore]).query(parts, predicate="intersects")
    # Many islands can belong to one administrative feature. Measure area only
    # for cells with competing claims and aggregate all their fragments.
    pairs = np.unique(np.column_stack((offshore[match], ids[poly])), axis=0)
    winners[pairs[:, 0]] = pairs[:, 1]
    multi = np.bincount(pairs[:, 0], minlength=len(cells)) > 1
    active = multi[offshore[match]]
    overlap = Counter()
    for i, j in zip(offshore[match[active]], poly[active]):
        overlap[i, ids[j]] += _equal_area(cells[i].intersection(parts[j]))
    for i, row in sorted(overlap, key=lambda pair: (overlap[pair], pair)):
        winners[i] = row
    return winners


def _field(frame, indices, column):
    values = frame[column].to_numpy()
    return [None if i < 0 or values[i] == "-99" else values[i] for i in indices]


def build():
    versions = {}
    physical = [_load(name, [], versions) for name in ("land", "minor_islands")]
    land = shp.get_parts(np.concatenate([layer.geometry.to_numpy() for layer in physical]))
    countries = _load("admin_0_countries", ["ISO_A3_EH", "NAME_EN", "CONTINENT"], versions)
    states = _load(
        "admin_1_states_provinces", ["iso_3166_2", "adm0_a3"], versions, where="adm0_a3 = 'USA'"
    )
    by_code = {code: region for region, codes in HOLDOUTS.items() for code in codes}
    if set(by_code) - set(countries.ISO_A3_EH) or set(SW_STATES) - set(states.iso_3166_2):
        raise ValueError("Missing a holdout boundary in the Natural Earth release")

    print("Enumerating H3 resolution 4 and intersecting with Natural Earth…", flush=True)
    world = sorted(chain.from_iterable(h3.cell_to_children(h, 4) for h in h3.get_res0_cells()))
    if len(world) != h3.get_num_cells(4):
        raise ValueError("Incomplete global cell enumeration")
    centers = np.asarray([h3.cell_to_latlng(h) for h in world])
    keep = centers[:, 0] >= -60
    indices = np.asarray(world)[keep]
    cells = cell_polygons(indices.tolist())
    if not shp.is_valid(cells).all():
        raise ValueError("Invalid H3 polygon")
    _, matches = shp.STRtree(cells).query(land, predicate="intersects")
    selected = np.unique(matches)
    cells = cells[selected]
    indices = indices[selected].tolist()
    lat, lon = centers[keep][selected].T
    points = shp.points(lon, lat)

    print(f"Assigning administrative areas for {len(cells):,} cells…", flush=True)
    admins = _assign(cells, points, countries)
    iso = _field(countries, admins, "ISO_A3_EH")
    holdouts = [by_code.get(code) for code in iso]
    us = np.flatnonzero(np.array(iso, dtype=object) == "USA")
    state_ids = _assign(cells[us], points[us], states)
    for i, code in zip(us, _field(states, state_ids, "iso_3166_2")):
        if code in SW_STATES:
            holdouts[i] = "sw_usa"

    mask = _land_mask(land, cells)
    whole = np.array([h3.cell_area(h, unit="km^2") for h in indices])
    clipped = _clipped_areas(mask, cells, indices, whole)
    table = pa.Table.from_arrays(
        [
            indices,
            lat,
            lon,
            whole,
            clipped,
            iso,
            _field(countries, admins, "NAME_EN"),
            _field(countries, admins, "CONTINENT"),
            holdouts,
            [h3.cell_to_parent(h, 1) for h in indices],
        ],
        schema=SCHEMA,
    )
    land_area = mask.area
    print(f"Natural Earth area within grid {land_area:,.1f} km²", flush=True)
    save_parquet(table, GRID)
    save_json(
        {
            "sources": sources(),
            "grid_sha256": sha256(GRID),
            "land_area_km2": land_area,
            "method": {
                "version": 2,
                "natural_earth_10m_versions": versions,
                "h3_versions": h3.versions(),
                "selection": "All R4 centers >= -60° latitude whose footprints intersect land or minor islands. "
                "Each edge has four great-circle subsegments in longitude/latitude, split at ±180°.",
                "area_km2": "Whole H3 area. Land area separately uses the union of Natural Earth land and minor "
                "islands within the grid on a spherical equal-area projection (R = 6371.00718 km).",
                "land_area_km2": "H3 authalic-sphere cylindrical equal-area intersection with unioned Natural Earth land and minor islands. Interior cells use exact H3 area. Coastal edges use Richardson refinement of 64- and 128-segment great-circle overlays (512 and 1024 below 1 km²).",
                "administration": "Admin 0 country and US admin 1 state by center, else largest intersecting "
                "area for offshore centers. Ties favor later source row. ISO_A3_EH, null for "
                "unavailable ISO codes. Minor islands absent from admin polygons may be null.",
                "holdout_country_iso3": HOLDOUTS,
                "sw_usa_state_codes": SW_STATES,
                "spatial_block_id": "H3 resolution 1 parent",
            },
        },
        RAW / "grid_metadata.json",
    )
    return table


def audit_join(grid, mineral_id="copper"):
    """Read observations only after the geographic artifact is finalized."""
    deposits = PROCESSED / f"deposits_{mineral_id}.parquet"
    if not deposits.exists():
        print(f"No {mineral_id} snapshot available for post-build audit.")
        return
    rows = pq.read_table(deposits, columns=["name", "country", "lat", "lon", "h3_r4"]).to_pylist()
    keys = set(grid["h3_index"].to_pylist())
    missed = [row for row in rows if row["h3_r4"] not in keys]
    print(f"USGS {mineral_id} observations joined: {len(rows) - len(missed)}/{len(rows)}")
    for row in missed:
        print("Outside land mask:", row)


if __name__ == "__main__":
    audit_join(build())
