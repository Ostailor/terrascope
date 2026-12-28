"""Surface geologic units from the Macrostrat integrated cartographic compilation."""

import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import product

import h3
import mapbox_vector_tile
import numpy as np
import pyarrow as pa
import shapely

from features.common import fetch

ZOOM = 4
N = 1 << ZOOM
CITATION = "Macrostrat carto, zoom 4. Peters et al. (2018), https://doi.org/10.1029/2018GC007467."


def _download(tile):
    x, y = tile
    path = f"carto/{ZOOM}/{x}/{y}.mvt"
    return fetch(
        f"macrostrat/{path}",
        f"https://tiles.macrostrat.org/{path}",
        citation=CITATION,
        allow_empty=True,
    )


def _layer(path):
    return mapbox_vector_tile.decode(
        path.read_bytes(), default_options={"y_coord_down": True}
    ).get("units", {})


# The lith_type1 tag alone is often generic (e.g. "igneous" on basalts)
# or includes subordinate lithologies. Read the primary published text first.
ROCK = re.compile(
    r"(?P<metamorphic>\b(?:metamorph\w*|meta[- ]?(?:igneous|sedimentary)|\w*gneiss\w*|\w*schist\w*|marble|phyllite|amphibolite|slate|quartzite))"
    r"|(?P<plutonic>\b(?:plutonic|intrusi\w*|granit\w*|granodiorit\w*|gabbro\w*|diorit\w*|tonalit\w*|syenit\w*|peridotit\w*|anorthosit\w*))"
    r"|(?P<volcanic>\b(?:volcanic(?!lastic)|extrusive|rhyolit\w*|basalt\w*|andesit\w*|dacit\w*|tuff\w*|lava|ignimbrite|trachyte))"
    r"|(?P<unconsolidated>\b(?:alluv\w*|unconsolidated|regolith|loess|till\b|dune|colluvi\w*))"
    r"|(?P<carbonate>\b(?:carbonate\w*|limestone\w*|dolostone|dolomite|chalk))"
    r"|(?P<sedimentary_clastic>\b(?:siliciclastic|clastic|sand\w*|shale|mud\w*|clay\w*|silt\w*|conglomerate|greywacke|flysch))"
    r"|(?P<sedimentary>\b(?:sediment\w*|evaporite|coal|chert))"
)
FELSIC = re.compile(
    r"\b(felsic|intermediate|granit|granodiorit|tonalit|diorit|andesit|rhyolit|dacit)"
)
MAFIC = re.compile(r"\b((ultra)?mafic|basalt|gabbro|peridotit)")
FALLBACK = {
    "siliciclastic": "sedimentary_clastic",
    "carbonate": "carbonate",
    "sedimentary": "sedimentary",
    "organic": "sedimentary",
    "evaporite": "sedimentary",
    "chemical": "sedimentary",
    "regolith": "unconsolidated",
    "plutonic": "plutonic",
    "volcanic": "volcanic",
    "metamorphic": "metamorphic",
    "metaigneous": "metamorphic",
    "metasedimentary": "metamorphic",
}


def _classify(p):
    lith = p.get("lith", "").strip().lower()
    primary = (lith or p.get("name", "").lower()).split("minor")[0]
    match = ROCK.search(primary)
    category = match.lastgroup if match else FALLBACK.get(p.get("lith_type1"))
    if not category:
        return None, None
    if category in ("plutonic", "volcanic"):
        felsic, mafic = FELSIC.search(primary), MAFIC.search(primary)
        suffix = (
            "" if bool(felsic) == bool(mafic) else "_felsic_int" if felsic else "_mafic"
        )
        return category + suffix, category
    if category in ("sedimentary_clastic", "sedimentary", "carbonate"):
        # Explicit Quaternary clastic/generic sediments are a cover proxy,
        # not a diagnosis of consolidation or actual cover thickness.
        if category != "carbonate" and p.get("best_age_bottom", float("inf")) <= 2.588:
            return "unconsolidated", "unconsolidated"
        return category, "sedimentary"
    return category, category


def _cea(coords):
    """Cylindrical equal area on the unit sphere, scaled to 0..1."""
    x, y = coords.T
    return np.column_stack((x / 360 + 0.5, (1 - np.sin(np.radians(y))) * 0.5))


def _ordinate(y):
    # sin(latitude) = tanh(mercator_y) with y increasing south.
    return (1 - np.tanh(np.pi * (1 - 2 * y))) * 0.5


def _intersections(layer, tile, cells, references):
    """Return aligned cell indexes, metadata and disjoint equal-area weights."""
    x, y = tile
    extent = layer["extent"]

    def project(coords):
        u, v = coords.T / extent
        return np.column_stack(((x + u) / N, _ordinate((y + v) / N)))

    bounds = shapely.box(x / N, _ordinate(y / N), (x + 1) / N, _ordinate((y + 1) / N))
    features = layer["features"]
    tags = [f["properties"] for f in features]
    for tag in tags:
        if tag["source_id"] not in references:
            references[tag["source_id"]] = {
                k: v for k, v in tag.items() if k.startswith("ref_") and v
            }
    # Tile buffers must not be counted twice across seams.
    geom = np.array(
        [shapely.geometry.shape(f["geometry"]) for f in features], dtype=object
    )
    geom = shapely.transform(geom, project)
    bad = ~shapely.is_valid(geom)
    geom[bad] = shapely.make_valid(geom[bad], method="structure", keep_collapsed=False)
    geom = shapely.intersection(geom, bounds)

    # The level-of-detail simplification introduces small overlaps. Preserve
    # smaller polygons and subtract their footprint from broader units first.
    tree = shapely.STRtree(geom)
    a, b = tree.query(geom, predicate="intersects")
    keep = a < b
    a, b = a[keep], b[keep]
    overlap = shapely.relate_pattern(geom[a], geom[b], "2********")
    size = shapely.area(geom)
    for i, j in zip(a[overlap], b[overlap]):
        if size[i] < size[j]:
            i, j = j, i
        geom[i] = geom[i].difference(tree.geometries[j])

    c, g = tree.query(cells, predicate="intersects")
    areas = shapely.area(shapely.intersection(cells[c], geom[g]))
    good = areas > 0
    return c[good], np.asarray(tags, dtype=object)[g[good]], areas[good]


METHOD = {
    "source": CITATION,
    "map": "https://macrostrat.org/docs/data-services",
    "selection": "Zoom 4 units tiles through row 11 (includes cells extending south of 60 S). "
    "Cartographic generalization and source-map scale affect all statistics. "
    "Exclude water, ice and placeholders without lithology or numerical age.",
    "overlay": "Equal-area spherical cylindrical intersections of densified, antimeridian-split H3 cells "
    "with MVT polygons clipped to their tile. Repair invalid geometry. Resolve simplification overlaps "
    "in favor of smaller clipped units. Include all mapped geology in each whole cell, including "
    "any mapped submarine portions along coasts.",
    "coverage": "Fractions of total cell area. cov_surface_map = mapped geological units, cov_lithology = "
    "classifiable lithology, cov_geology = mapped bedrock proxy (classifiable excluding inferred unconsolidated cover), "
    "cov_geologic_age = valid paired best_age_top/best_age_bottom.",
    "lithology": "Use first recognized rock descriptor in lith (name fallback) then lith_type1. "
    "Mixed units reflect the leading description, not measured proportions. Fractions use "
    "classifiable mapped area only. Dominant lithology and rock class are separate area modes. "
    "Igneous is volcanic plus plutonic. Cover is explicit surficial units or Quaternary generic/clastic "
    "sediments, a proxy for cover rather than a measure of consolidation.",
    "age": "Area-weighted mean of mapped younger and older unit bounds separately (Ma), "
    "their midpoint, then log1p of the midpoint. Omit units without valid age bounds.",
    "color": "Unmodified hex color of the largest mapped legend by combined area.",
    "neighborhood": "Use canonical grid neighbors in grid_disk(h,1). Mean igneous fraction excludes "
    "center and nulls. Diversity counts distinct source/legend IDs across center and neighbors. "
    "Survey density counts distinct source/map polygon IDs over the same footprint, deduplicating "
    "tile seams. Only cov_surface_map=0 implies all geological attributes are null. Measured surface cover and ages can exist without exposed bedrock.",
}


def _summarize(units, cell_area):
    mapped = classified = age_area = young = old = 0.0
    lith = Counter()
    rock = Counter()
    legends = Counter()
    colors = {}
    for tag, weight in units:
        mapped += weight
        key = tag["source_id"], tag["legend_id"]
        legends[key] += weight
        colors[key] = tag.get("color")
        top, bottom = tag.get("best_age_top"), tag.get("best_age_bottom")
        if top is not None and bottom is not None and 0 <= top <= bottom:
            age_area += weight
            young += top * weight
            old += bottom * weight
        kind, family = _classify(tag)
        if family is not None:
            lith[kind] += weight
            rock[family] += weight
            classified += weight

    def coverage(area):
        if area > cell_area * (1 + 1e-6):
            raise ValueError(f"Overlapping geology coverage: {area / cell_area}")
        return np.clip(area / cell_area, 0, 1)

    summary = {
        "cov_surface_map": coverage(mapped),
        "cov_lithology": coverage(classified),
        "cov_geology": coverage(classified - rock["unconsolidated"]),
        "cov_geologic_age": coverage(age_area),
    }
    if legends:
        color = colors[max(legends, key=legends.get)]
        if color and re.fullmatch(r"#[a-fA-F0-9]{6}", color):
            summary["geo_map_color_hex"] = color
    if age_area:
        mid = (young + old) / (2 * age_area)
        summary.update(
            geo_age_min_ma=young / age_area,
            geo_age_max_ma=old / age_area,
            geo_age_mid_ma=mid,
            geo_age_log_ma=np.log1p(mid),
        )
    if classified:
        summary["geo_dominant_lith"] = max(lith, key=lith.get)
        summary["geo_dominant_rock_class"] = max(rock, key=rock.get)
        rock["igneous"] = rock["plutonic"] + rock["volcanic"]
        for k in (
            "igneous",
            "plutonic",
            "volcanic",
            "sedimentary",
            "metamorphic",
            "unconsolidated",
        ):
            summary["geo_frac_" + k] = rock[k] / classified
        summary["bias_unconsolidated_cover"] = summary["geo_frac_unconsolidated"]
    return summary


def _neighborhoods(indexes, fragments, rows):
    lookup = {h: i for i, h in enumerate(indexes)}
    for i, h in enumerate(indexes):
        if not fragments[i]:
            continue
        neighbors = [lookup[n] for n in h3.grid_disk(h, 1) if n in lookup]
        observed = [
            rows[j]["geo_frac_igneous"]
            for j in neighbors
            if i != j and "geo_frac_igneous" in rows[j]
        ]
        if observed:
            rows[i]["geo_neighbor_frac_igneous"] = sum(observed) / len(observed)
        tags = [p for j in neighbors for p, _ in fragments[j]]
        rows[i]["geo_unit_diversity"] = len(
            {(p["source_id"], p["legend_id"]) for p in tags}
        )
        rows[i]["bias_geology_unit_density"] = len(
            {(p["source_id"], p["map_id"]) for p in tags}
        )


def _table(indexes, rows):
    types = {
        "geo_dominant_lith": pa.string(),
        "geo_dominant_rock_class": pa.string(),
        "geo_map_color_hex": pa.string(),
        "geo_unit_diversity": pa.int16(),
        "bias_geology_unit_density": pa.int32(),
    }
    for col in (
        "geo_frac_plutonic",
        "geo_frac_volcanic",
        "geo_frac_igneous",
        "geo_frac_sedimentary",
        "geo_frac_metamorphic",
        "geo_frac_unconsolidated",
        "geo_neighbor_frac_igneous",
        "geo_age_min_ma",
        "geo_age_max_ma",
        "geo_age_mid_ma",
        "geo_age_log_ma",
        "bias_unconsolidated_cover",
        "cov_surface_map",
        "cov_lithology",
        "cov_geology",
        "cov_geologic_age",
    ):
        types[col] = pa.float32()
    return pa.table(
        {
            "h3_index": indexes,
            **{
                name: pa.array([row.get(name) for row in rows], type=typ)
                for name, typ in types.items()
            },
        }
    )


def build(grid: pa.Table) -> pa.Table:
    from build_grid import cell_polygons

    indexes = grid["h3_index"].to_pylist()
    cells = shapely.transform(cell_polygons(indexes), _cea)
    tree = shapely.STRtree(cells)
    fragments = [[] for _ in indexes]
    references = {}

    def process(tile):
        path = _download(tile)
        layer = _layer(path)
        if not layer.get("features"):
            return ()
        x, y = tile
        tile_box = shapely.box(
            x / N, _ordinate(y / N), (x + 1) / N, _ordinate((y + 1) / N)
        )
        ids = tree.query(tile_box, predicate="intersects")
        if not len(ids):
            return ()
        c, tags, areas = _intersections(layer, tile, cells[ids], references)
        return zip(ids[c], tags, areas)

    with ThreadPoolExecutor(4) as pool:
        for tile in pool.map(process, product(range(N), range(12))):
            for i, p, weight in tile:
                if _classify(p)[0] is not None or (
                    "best_age_top" in p and "best_age_bottom" in p
                ):
                    fragments[i].append((p, weight))
    METHOD["source_maps"] = dict(sorted(references.items()))
    print(f"geology: {sum(map(len, fragments)):,} unit intersections", flush=True)
    rows = [_summarize(u, area) for u, area in zip(fragments, shapely.area(cells))]
    _neighborhoods(indexes, fragments, rows)
    return _table(grid["h3_index"], rows)
