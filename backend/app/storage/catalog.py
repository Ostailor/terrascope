"""Validated local asset catalog. Never resolve a request parameter as a path."""

import hashlib
from pathlib import Path
from urllib.parse import urlencode

from app.models import Layer, LayerCatalog, ModelMetrics, ModelSummary


def verify_file(path: Path, expected: str):
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != expected:
            raise ValueError(
                f"Hash mismatch for {path.name}. Rebuild the upstream snapshots."
            )


def catalog(
    directory: Path, mineral: str, model: dict, manifest: dict
) -> tuple[LayerCatalog, dict[str, Path]]:
    allowed = (
        {
            f"{mineral}_prospectivity_{key}"
            for key in ("weighted_pu", "pu", "naive", "logistic")
        }
        | {
            f"{mineral}_uncertainty_{key}"
            for key in ("combined", "epistemic", "data_gap")
        }
        | {"geology_lithology", "geology_age", "geology_igneous"}
    )
    layers = []
    paths = {}
    query = urlencode({"mineral": mineral})
    if manifest["mineral_id"] != mineral:
        raise ValueError("Wrong mineral in layer manifest")
    for name, expected in (
        ("grid_h3_r4.parquet", model["inputs_sha256"]["grid_h3_r4.parquet"]),
        ("features_h3_r4.parquet", model["inputs_sha256"]["features_h3_r4.parquet"]),
        (
            f"predictions_{mineral}.parquet",
            model["artifacts_sha256"][f"predictions_{mineral}.parquet"],
        ),
    ):
        if manifest["inputs_sha256"][name] != expected:
            raise ValueError(f"Layer snapshot differs from model input {name}")
    for item in manifest["layers"]:
        layer_id = item["id"]
        if (
            layer_id not in allowed
            or item["filename"] != f"{layer_id}.png"
            or layer_id in paths
        ):
            raise ValueError("Unexpected layer or filename in raster manifest")
        path = directory / "layers" / item["filename"]
        if path.resolve().parent != (directory / "layers").resolve():
            raise ValueError("Raster outside the layer directory")
        verify_file(path, item["sha256"])
        paths[layer_id] = path
        url = f"/api/layers/raster/{layer_id}?{query}"
        layers.append(Layer.model_validate({**item, "url": url}))
    if paths.keys() != allowed:
        raise ValueError("Incomplete raster manifest")
    layers.append(
        Layer(
            id="tectonics",
            mode="geology",
            sublayer="tectonics",
            title="Tectonic Plate Boundaries",
            description="PB2002 classified modern margins, simplified for display.",
            legend_stops=[
                {"value": i, "color": color, "label": label}
                for i, (color, label) in enumerate(
                    [
                        ("#ff615d", "Convergent"),
                        ("#34dbf8", "Divergent"),
                        ("#b28aff", "Transform"),
                        ("#b7c4d7", "Other"),
                    ]
                )
            ],
            unit="boundary type",
            url="/api/layers/tectonics?" + query,
        )
    )
    metrics = {}
    for name, values in model["global_cv"]["ablation"].items():
        top = values["capture"]["10"]
        metrics[name] = ModelMetrics(
            roc_auc=values["roc_auc"],
            average_precision=values["average_precision"],
            site_recall_top_10=top["site_recall"],
            deposit_recall_top_10=top["deposit_recall"],
        )
    summary = ModelSummary(
        primary_model=model["primary_model"],
        folds=model["configuration"]["folds"],
        bags_per_split=model["configuration"]["bags_per_split"],
        cell_count=model["population"]["cells"],
        models=metrics,
        disclaimer="Out-of-block relative prospectivity. Scores are not calibrated discovery probabilities. "
        "TreeSHAP and uncertainty describe the primary bias-aware PU ensemble.",
    )
    return LayerCatalog(mineral_id=mineral, layers=layers, model_summary=summary), paths
