"""Independent supervised and label-free learning from paired physical observations."""

import hashlib

import numpy as np
import pandas as pd
import torch
from torch import nn
from torch.nn import functional as F

from ml import engine
from ml.features import CATEGORIES, GEO_FEATURES, encode

CHANNELS = ("elevation_m", "slope_deg", "magnetic_nt", "bouguer_mgal", "freeair_mgal")
# This is the intersection of the Phase 3 physical allowlist with two
# domains, never a prefix search over the input frame (which includes IDs).
SURFACE_FEATURES = tuple(k for k in GEO_FEATURES if k.startswith(("tect_", "geo_")))
SURFACE_NUMERIC = tuple(k for k in SURFACE_FEATURES if k not in CATEGORIES)
SURFACE_COLUMNS = SURFACE_NUMERIC + tuple(
    key for key in SURFACE_FEATURES if key in CATEGORIES for _ in CATEGORIES[key]
)
SURFACE_WIDTH = 2 * len(SURFACE_COLUMNS)  # values followed by missing flags
PATCH_SIZE = 9
EMBEDDING_DIM = 64
LATENT_DIM = 96
SEED = 60317
BATCH_SIZE = 512
EPOCHS = 15
TEMPERATURE = 0.07
LEARNING_RATE = 0.002
WEIGHT_DECAY = 0.02
CLIP_SD = 6.0
THREADS = 4


def _seed(seed):
    torch.set_num_threads(THREADS)
    torch.use_deterministic_algorithms(True)
    torch.manual_seed(seed)


def _standardize(values, n_train, axes):
    """Exclude missing measurements from moments. Mask after standardization."""
    train = values[:n_train]
    valid = np.isfinite(values)
    n = np.sum(valid[:n_train], axis=axes, keepdims=True)
    values[~valid] = 0.0
    total = train.sum(axis=axes, keepdims=True, dtype=np.float64)
    mu = total / np.maximum(1, n)
    np.subtract(values, mu.astype(np.float32), out=values, where=valid)
    variance = np.square(train).sum(
        axis=axes, keepdims=True, dtype=np.float64
    ) / np.maximum(1, n)
    sigma = np.where(variance > 1e-12, np.sqrt(variance), 1.0)
    values /= sigma.astype(np.float32)
    np.clip(values, -CLIP_SD, CLIP_SD, out=values)
    return (
        values,
        valid,
        {
            "count": n.ravel().tolist(),
            "mean": mu.ravel().tolist(),
            "scale": sigma.ravel().tolist(),
        },
    )


def _surface_matrix(frame: pd.DataFrame) -> np.ndarray:
    """Encode only the explicitly allowed surface fields, without raster summaries."""
    if not frame.columns.is_unique or set(frame.columns) != set(SURFACE_FEATURES):
        raise ValueError(
            "View B requires exactly eight tectonic and fourteen geological fields"
        )
    blocks = [frame.loc[:, SURFACE_NUMERIC].to_numpy(dtype=np.float32, na_value=np.nan)]
    for field in SURFACE_FEATURES:
        if field not in CATEGORIES:
            continue
        levels = CATEGORIES[field]
        code = pd.Categorical(frame[field], categories=levels).codes
        values = (code[:, None] == np.arange(len(levels))).astype(np.float32)
        values[code < 0] = np.nan
        blocks.append(values)
    return np.concatenate(blocks, axis=1)


def prepare(
    train: pd.DataFrame, test: pd.DataFrame, patches: np.ndarray, *, surface_only=False
):
    """The frame index aligns cells to patches only and never becomes a predictor."""
    n = len(train)
    rows = train.index.append(test.index)
    if (
        not n
        or not rows.is_unique
        or not pd.api.types.is_integer_dtype(rows.dtype)
        or rows.min() < 0
        or rows.max() >= len(patches)
    ):
        raise ValueError(
            "Need disjoint canonical integer positions with a nonempty training set"
        )
    if patches.shape[1:] != (len(CHANNELS), PATCH_SIZE, PATCH_SIZE):
        raise ValueError(
            "Use native 9x9 physical patches without identifiers or derived predictors"
        )
    if surface_only:
        a, b, names = _surface_matrix(train), _surface_matrix(test), SURFACE_COLUMNS
    else:
        a, b, names = encode(
            train.loc[:, list(GEO_FEATURES)], test.loc[:, list(GEO_FEATURES)]
        )
    tab, observed, tab_stats = _standardize(np.concatenate([a, b]), n, (0,))
    tabular = torch.from_numpy(np.concatenate([tab, ~observed], axis=1))

    # Advanced indexing makes an independent copy even for the unsupervised run.
    raw = patches[rows.to_numpy(dtype=np.int64)].astype(np.float32, copy=False)
    spatial, valid, raster_stats = _standardize(raw, n, (0, 2, 3))
    spatial = torch.from_numpy(np.concatenate([spatial, valid], axis=1))
    return (
        spatial,
        tabular,
        {
            "fit_cells": n,
            "tabular_columns_before_missing_flags": names,
            "physical_channels_before_validity_flags": CHANNELS,
            "tabular": tab_stats,
            "patch": raster_stats,
            "transform": "Training-only finite population moments, z-scores clipped to ±6, "
            "missing measurements zero after centering. Constant columns use unit scale. "
            "Append one missing flag per tabular value and one validity matrix per image band.",
        },
    )


class SpatialPatchEncoder(nn.Module):
    """Residual 2D extractor of local structure, retaining both center and context."""

    def __init__(self):
        super().__init__()
        self.stem = nn.Sequential(
            nn.Conv2d(len(CHANNELS) * 2, 24, 3, stride=2), nn.SiLU()
        )
        self.block = nn.Sequential(
            nn.Conv2d(24, 24, 3, padding=1), nn.SiLU(), nn.Conv2d(24, 24, 3, padding=1)
        )
        self.readout = nn.Sequential(
            nn.Linear(72, LATENT_DIM), nn.LayerNorm(LATENT_DIM), nn.SiLU()
        )

    def forward(self, x):
        h = self.stem(x.contiguous(memory_format=torch.channels_last))
        h = F.silu(h + self.block(h))
        shape = (-2, -1)
        moments = torch.cat(
            [h.mean(shape), h.square().mean(shape), h[:, :, 1:3, 1:3].mean(shape)],
            dim=1,
        )
        return self.readout(moments)


class TabularGeoEncoder(nn.Module):
    """Residual MLP for the fixed-vocabulary physical matrix plus missing flags."""

    def __init__(self, width: int = 102, dropout: float = 0.15):
        super().__init__()
        self.stem = nn.Linear(width, LATENT_DIM)
        self.block = nn.Sequential(
            nn.LayerNorm(LATENT_DIM),
            nn.SiLU(),
            nn.Linear(LATENT_DIM, LATENT_DIM),
            nn.SiLU(),
            nn.Dropout(dropout),
            nn.Linear(LATENT_DIM, LATENT_DIM),
        )
        self.readout = nn.Sequential(nn.LayerNorm(LATENT_DIM), nn.SiLU())

    def forward(self, x):
        h = self.stem(x)
        return self.readout(h + self.block(h))


class MultimodalGeoNet(nn.Module):
    def __init__(self, width: int = 102):
        super().__init__()
        self.spatial = SpatialPatchEncoder()
        self.tabular = TabularGeoEncoder(width)
        self.fusion = nn.Sequential(
            nn.Dropout(0.2),
            nn.Linear(2 * LATENT_DIM, 64),
            nn.LayerNorm(64),
            nn.SiLU(),
            nn.Dropout(0.2),
            nn.Linear(64, 1),
        )

    def forward(self, patches, tabular):
        joined = torch.cat([self.spatial(patches), self.tabular(tabular)], dim=1)
        return self.fusion(joined).squeeze(-1)


def _projection():
    # A smooth positive output makes cosine nonnegative without clamping distances.
    return nn.Sequential(
        nn.Linear(LATENT_DIM, LATENT_DIM),
        nn.SiLU(),
        nn.Linear(LATENT_DIM, EMBEDDING_DIM),
        nn.Softplus(beta=3),
    )


class SurfaceGeologyTectonicEncoder(TabularGeoEncoder):
    """Residual View B network with a fixed disjoint input contract."""

    def __init__(self):
        super().__init__(width=SURFACE_WIDTH, dropout=0.05)


class ContrastiveGeoEncoder(nn.Module):
    def __init__(self):
        super().__init__()
        self.spatial = nn.Sequential(SpatialPatchEncoder(), _projection())
        self.tabular = nn.Sequential(
            nn.Dropout(0.05), SurfaceGeologyTectonicEncoder(), _projection()
        )

    def forward(self, patches, tabular):
        u = F.normalize(self.spatial(patches), dim=1)
        v = F.normalize(self.tabular(tabular), dim=1)
        return u, v

    def embed(self, patches, tabular):
        u, v = self(patches, tabular)
        return F.normalize((u + v) * 0.5, dim=1)


def symmetric_infonce(u, v):
    similarities = (u @ v.T) / TEMPERATURE
    pair = torch.arange(len(u), device=u.device)
    return (
        F.cross_entropy(similarities, pair) + F.cross_entropy(similarities.T, pair)
    ) * 0.5


def _optimize(model, image, tab, batches, audit, targets=None):
    model.to(memory_format=torch.channels_last)
    optimizer = torch.optim.AdamW(
        model.parameters(), lr=LEARNING_RATE, weight_decay=WEIGHT_DECAY
    )
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(
        optimizer, T_max=EPOCHS, eta_min=0.0001
    )
    losses = []
    model.train()
    for epoch in range(EPOCHS):
        ids = torch.as_tensor(batches(epoch), dtype=torch.long)
        total = 0.0
        for pos in ids.split(BATCH_SIZE):
            optimizer.zero_grad(set_to_none=True)
            output = model(image.index_select(0, pos), tab.index_select(0, pos))
            if targets is None:
                loss = symmetric_infonce(*output)
            else:
                y, w = targets
                loss = F.binary_cross_entropy_with_logits(output, y[pos], weight=w[pos])
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), max_norm=5.0)
            optimizer.step()
            total += float(loss.detach()) * len(pos)
        schedule.step()
        losses.append(total / len(ids))
        if not np.isfinite(losses[-1]):
            raise ValueError("Nonfinite PyTorch loss")
        if targets is None:
            print(
                f"Contrastive epoch {epoch + 1}/{EPOCHS} · loss {losses[-1]:.4f}",
                flush=True,
            )
    model.eval()
    digest = hashlib.sha256()
    for name, p in model.state_dict().items():
        digest.update(name.encode())
        digest.update(p.cpu().contiguous().numpy().tobytes())
    audit.update(
        {
            "model": type(model).__name__,
            "optimizer": "AdamW",
            "lr": LEARNING_RATE,
            "scheduler": "CosineAnnealingLR",
            "eta_min": 0.0001,
            "weight_decay": WEIGHT_DECAY,
            "epochs": EPOCHS,
            "batch_size": BATCH_SIZE,
            "gradient_norm_cap": 5.0,
            "epoch_losses": losses,
            "trained_weights_sha256": digest.hexdigest(),
            "parameters": sum(p.numel() for p in model.parameters()),
            "architecture": str(model),
            "torch": str(torch.__version__),
            "device": "cpu",
            "threads": THREADS,
            "deterministic_algorithms": True,
        }
    )


@torch.no_grad()
def _predict(fn, patches, tab):
    return torch.cat(
        [
            fn(patches[i : i + BATCH_SIZE], tab[i : i + BATCH_SIZE])
            for i in range(0, len(tab), BATCH_SIZE)
        ]
    ).numpy()


def fit_contrastive(geo: pd.DataFrame, patches: np.ndarray) -> tuple[np.ndarray, dict]:
    """Fit physical pairs only. Coordinate and observation fields are never accepted."""
    if len(geo) != len(patches) or set(geo.columns) != set(SURFACE_FEATURES):
        raise ValueError(
            "Supply only the 22 SURFACE_FEATURES, aligned with the full patch table"
        )
    if not geo.index.equals(pd.RangeIndex(len(geo))):
        raise ValueError("Contrastive rows must follow the canonical sorted grid")
    _seed(SEED)
    image, tab, stats = prepare(geo, geo.iloc[:0], patches, surface_only=True)
    model = ContrastiveGeoEncoder()
    audit = {
        "seed": SEED,
        "preprocessing": stats,
        "temperature": TEMPERATURE,
        "objective": "Symmetric cross-modal InfoNCE on randomly permuted paired cells, in-batch negatives.",
        "embedding": "Unit-normalized average of two unit 64-D positive Softplus projections.",
        "predictors": SURFACE_FEATURES,
        "labels_used": False,
        "view_a": CHANNELS,
        "view_b": SURFACE_FEATURES,
        "scope": "All land. Raster-only terrain and geophysics paired with tectonics, lithology and age. Disjoint measurements and missing indicators.",
    }
    rng = np.random.default_rng(SEED)
    _optimize(model, image, tab, lambda epoch: rng.permutation(len(geo)), audit)
    z = _predict(model.embed, image, tab)
    if (
        not np.isfinite(z).all()
        or np.max(np.abs(np.linalg.norm(z, axis=1) - 1)) >= 1e-4
    ):
        raise ValueError("Invalid geological vectors")
    return np.ascontiguousarray(z, dtype=np.float32), audit


def fit_supervised(
    train: pd.DataFrame, test: pd.DataFrame, patches: np.ndarray, seed: int
) -> tuple[np.ndarray, dict]:
    """Train a fresh model on a single fold. Only positions in train are sampled."""
    _seed(seed)
    image, tab, stats = prepare(train, test, patches)
    model = MultimodalGeoNet(tab.shape[1])
    _, positive_weights, prop = engine.propensity(train, test)
    y = train.y_site.to_numpy(dtype=np.float32)
    w = np.ones(len(y), dtype=np.float32)
    w[y == 1] = positive_weights
    rng = np.random.default_rng(seed)
    audit = {
        "seed": seed,
        "preprocessing": stats,
        "propensity": prop,
        "train_rows_sha256": engine.digest(engine.row_bytes(train)),
        "test_rows_sha256": engine.digest(engine.row_bytes(test)),
        "objective": "BCE with Phase 3 clipped and normalized positive observation weights. "
        "All positives plus a fresh uniform unlabeled sample without replacement each epoch.",
        "unlabeled_per_positive": engine.RATIO,
        "predictors": GEO_FEATURES,
    }

    def batch_ids(epoch):
        return rng.permutation(engine.sample(y, seed + epoch + 1))

    _optimize(
        model, image, tab, batch_ids, audit, (torch.from_numpy(y), torch.from_numpy(w))
    )
    logits = _predict(model, image[len(train) :], tab[len(train) :])
    score = torch.sigmoid(torch.from_numpy(logits)).numpy()
    if not np.isfinite(score).all():
        raise ValueError("Invalid out-of-split probabilities")
    return score, audit
