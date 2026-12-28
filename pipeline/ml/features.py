"""Phase 3 predictor contract and reversible fold-local one-hot encoding.

The metadata keys are the complete geological allowlist. Never select predictors
by prefix or infer a vocabulary from the full feature table. Geological context
follows the USGS Porphyry Copper Deposit Model (https://doi.org/10.3133/sir20105070B).
"""

import numpy as np
import pandas as pd

VERSION = "porphyry-copper-v1"

# bias_unconsolidated_cover duplicates geo_frac_unconsolidated exactly.
# Keep the physical attribute in geology and omit the alias from propensity.
BIAS_FEATURES = (
    "bias_dist_coast_km",
    "bias_dist_city_km",
    "bias_abs_lat",
    "bias_geology_unit_density",
)

DOMAINS = {
    "tectonics": "Tectonic environment",
    "geology": "Rock composition & geology",
    "age": "Geological formation age",
    "topography": "Topography & erosion",
    "magnetics": "Regional magnetic characteristics",
    "gravity": "Gravity & crustal structure",
}

# Exhaustive vocabulary of features/geology.py::_classify, independent of
# which categories happen to occur in any particular geographic split.
CATEGORIES = {
    "geo_dominant_lith": (
        "carbonate",
        "metamorphic",
        "plutonic",
        "plutonic_felsic_int",
        "plutonic_mafic",
        "sedimentary",
        "sedimentary_clastic",
        "unconsolidated",
        "volcanic",
        "volcanic_felsic_int",
        "volcanic_mafic",
    ),
    "geo_dominant_rock_class": (
        "metamorphic",
        "plutonic",
        "sedimentary",
        "unconsolidated",
        "volcanic",
    ),
}


def _field(domain: str, label: str, unit: str, description: str) -> dict[str, str]:
    return {
        "label": label,
        "domain": DOMAINS[domain],
        "unit": unit,
        "description": description,
    }


METADATA = {
    "tect_dist_boundary_km": _field(
        "tectonics",
        "Distance to a plate boundary",
        "km",
        "Proximity to any modern plate margin gives context for deformation and magmatism.",
    ),
    "tect_dist_convergent_km": _field(
        "tectonics",
        "Distance to a convergent margin",
        "km",
        "Modern convergence marks potential settings for subduction-related magmatic arcs that host porphyry copper systems.",
    ),
    "tect_dist_divergent_km": _field(
        "tectonics",
        "Distance to a divergent margin",
        "km",
        "Proximity to a rift or spreading ridge helps distinguish extensional magmatism from arc magmatism.",
    ),
    "tect_dist_transform_km": _field(
        "tectonics",
        "Distance to a transform margin",
        "km",
        "Nearby transform boundaries indicate regional shear that can influence the location of intrusions.",
    ),
    "tect_dist_orogen_km": _field(
        "tectonics",
        "Distance to an orogenic belt",
        "km",
        "Distance to a belt of crustal deformation and uplift is zero inside the mapped belt.",
    ),
    "tect_in_orogen": _field(
        "tectonics",
        "Within an orogenic belt",
        "binary",
        "A value of one places the cell center in a mountain-building belt where deformation can expose intrusive systems.",
    ),
    "tect_boundary_density_250km": _field(
        "tectonics",
        "Plate boundary density within 250 km",
        "vertices",
        "The count of densified boundary vertices indicates the extent of nearby plate margins and junctions.",
    ),
    "tect_dist_volcano_km": _field(
        "tectonics",
        "Distance to a Quaternary volcano",
        "km",
        "The nearest cataloged Holocene or Pleistocene volcano locates recent magmatism, which may overlie older intrusive systems.",
    ),
    "geo_frac_plutonic": _field(
        "geology",
        "Plutonic rock fraction",
        "fraction",
        "The share of classified area mapped as plutonic rock indicates exposure of intrusive complexes.",
    ),
    "geo_frac_volcanic": _field(
        "geology",
        "Volcanic rock fraction",
        "fraction",
        "Volcanic rocks can preserve the upper parts of a magmatic arc above concealed intrusions.",
    ),
    "geo_frac_igneous": _field(
        "geology",
        "Igneous rock fraction",
        "fraction",
        "The combined volcanic and plutonic share measures the mapped extent of magmatic activity.",
    ),
    "geo_frac_sedimentary": _field(
        "geology",
        "Sedimentary rock fraction",
        "fraction",
        "Sedimentary country rocks can host mineralization along contacts with copper-bearing intrusions.",
    ),
    "geo_frac_metamorphic": _field(
        "geology",
        "Metamorphic rock fraction",
        "fraction",
        "Exposed metamorphic rocks can indicate deep erosion or older basement cut by younger intrusions.",
    ),
    "geo_frac_unconsolidated": _field(
        "geology",
        "Unconsolidated cover fraction",
        "fraction",
        "Mapped or inferred loose sediment can conceal altered bedrock and intrusive contacts.",
    ),
    "geo_neighbor_frac_igneous": _field(
        "geology",
        "Igneous fraction in adjacent cells",
        "fraction",
        "Mean igneous exposure in the first ring of neighbors indicates whether nearby magmatic rocks extend beyond the cell.",
    ),
    "geo_age_min_ma": _field(
        "age",
        "Mean younger age bound",
        "Ma",
        "The area-weighted younger limits of mapped units help identify recent cover or younger episodes of magmatism.",
    ),
    "geo_age_max_ma": _field(
        "age",
        "Mean older age bound",
        "Ma",
        "The area-weighted older limits of mapped units give context for inherited basement and host rocks.",
    ),
    "geo_age_mid_ma": _field(
        "age",
        "Mean mapped rock age",
        "Ma",
        "The midpoint of the mapped age bounds describes the surface geology and may differ from the mineralization age.",
    ),
    "geo_age_log_ma": _field(
        "age",
        "Logarithmic mapped rock age",
        "ln(1 + age in Ma)",
        "The natural log of one plus the midpoint age emphasizes differences among younger geological units.",
    ),
    "geo_unit_diversity": _field(
        "geology",
        "Geologic unit diversity",
        "units",
        "Distinct map units in the cell and adjacent cells indicate possible rock contacts and depend on map scale.",
    ),
    "geo_dominant_lith": _field(
        "geology",
        "Dominant lithology",
        "category",
        "The most extensive classified lithology helps distinguish intrusive compositions and potential host rocks.",
    ),
    "geo_dominant_rock_class": _field(
        "geology",
        "Dominant rock class",
        "category",
        "The most extensive rock family summarizes whether the surface exposes intrusive rocks, volcanic sequences or other hosts.",
    ),
    "topo_elev_mean_m": _field(
        "topography",
        "Mean surface elevation",
        "m",
        "Mean elevation provides regional context for uplift and erosion of mineralized arcs.",
    ),
    "topo_elev_std_m": _field(
        "topography",
        "Elevation standard deviation",
        "m",
        "Elevation variability measures terrain dissection that can expose different levels of an intrusive system.",
    ),
    "topo_elev_min_m": _field(
        "topography",
        "Minimum surface elevation",
        "m",
        "The lowest sampled surface can indicate deep valleys or submerged terrain in coastal arc settings.",
    ),
    "topo_elev_max_m": _field(
        "topography",
        "Maximum surface elevation",
        "m",
        "High peaks can mark uplifted ranges or volcanic edifices associated with magmatic belts.",
    ),
    "topo_relief_m": _field(
        "topography",
        "Local relief",
        "m",
        "The elevation range indicates how much vertical section erosion may have exposed.",
    ),
    "topo_slope_mean_deg": _field(
        "topography",
        "Mean terrain slope",
        "degrees",
        "Steep terrain can influence erosion, bedrock exposure and the retention of weathered copper minerals.",
    ),
    "topo_tri": _field(
        "topography",
        "Terrain ruggedness",
        "m",
        "The mean Riley ruggedness index measures local elevation contrasts across adjacent pixels that can reflect differential erosion.",
    ),
    "geophys_mag_mean_nt": _field(
        "magnetics",
        "Mean magnetic anomaly",
        "nT",
        "Regional magnetic anomalies can reflect magnetized intrusions and their surrounding rocks.",
    ),
    "geophys_mag_std_nt": _field(
        "magnetics",
        "Magnetic anomaly standard deviation",
        "nT",
        "Variation in magnetic response can indicate contrasts between intrusive bodies and host rocks.",
    ),
    "geophys_mag_abs_max_nt": _field(
        "magnetics",
        "Peak absolute magnetic anomaly",
        "nT",
        "The largest anomaly magnitude highlights strong regional magnetization contrasts of either polarity.",
    ),
    "geophys_mag_grad_mean": _field(
        "magnetics",
        "Mean horizontal magnetic gradient",
        "nT/km",
        "Rapid lateral changes in magnetic response can delineate structures or intrusive contacts.",
    ),
    "geophys_grav_bouguer_mean_mgal": _field(
        "gravity",
        "Mean Bouguer anomaly",
        "mGal",
        "Gravity after correcting for topographic mass helps characterize regional crustal density and intrusive provinces.",
    ),
    "geophys_grav_bouguer_std_mgal": _field(
        "gravity",
        "Bouguer anomaly standard deviation",
        "mGal",
        "Local variation in the Bouguer anomaly reflects density contrasts that may accompany intrusive complexes.",
    ),
    "geophys_grav_freeair_mean_mgal": _field(
        "gravity",
        "Mean free-air anomaly",
        "mGal",
        "The free-air anomaly retains the effects of topography and can help characterize crustal support in mountain belts.",
    ),
    "geophys_grav_grad_mean": _field(
        "gravity",
        "Mean horizontal Bouguer gradient",
        "mGal/km",
        "Sharp lateral density changes can mark faults or contacts that influence magma emplacement.",
    ),
}
GEO_FEATURES = tuple(METADATA)
_NUMERIC = tuple(name for name in GEO_FEATURES if name not in CATEGORIES)


def _matrix(frame: pd.DataFrame) -> np.ndarray:
    if not frame.columns.is_unique:
        raise ValueError("Duplicate input column names")
    numeric = frame.loc[:, _NUMERIC].to_numpy(dtype=np.float32, na_value=np.nan)
    blocks = [numeric]
    for name, vocabulary in CATEGORIES.items():
        codes = pd.Categorical(frame[name], categories=vocabulary).codes
        one_hot = (codes[:, None] == np.arange(len(vocabulary))).astype(np.float32)
        # Unknown or unmapped classes have no supported indicators. Keep that
        # distinction from a measured absence in every dummy column.
        one_hot[codes < 0] = np.nan
        blocks.append(one_hot)
    return np.ascontiguousarray(np.concatenate(blocks, axis=1))


def encode(
    train: pd.DataFrame, test: pd.DataFrame
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Build matrices after splitting, with the source name for each encoded column."""
    names = list(_NUMERIC)
    for name, vocabulary in CATEGORIES.items():
        names.extend([name] * len(vocabulary))
    return _matrix(train), _matrix(test), names


def collapse(contrib: np.ndarray, names: list[str]) -> np.ndarray:
    """Sum exact margin contributions by source feature, excluding the SHAP base."""
    if (
        contrib.ndim != 2
        or contrib.shape[1] != len(names)
        or set(names) != set(GEO_FEATURES)
    ):
        raise ValueError("SHAP columns do not match the geological predictor contract")
    result = np.zeros((len(contrib), len(GEO_FEATURES)), dtype=np.float64)
    by_name = {name: i for i, name in enumerate(GEO_FEATURES)}
    for j, name in enumerate(names):
        result[:, by_name[name]] += contrib[:, j]
    return result
