# TerraScope progress

**7/7 phases complete.** [Release validation](#phase-7--complete) · [Quickstart](README.md#quickstart) · [Current architecture](ARCHITECTURE.md)

Earlier entries describe their original snapshots. Phase 7 supersedes the Phase 6 embedding audit and the original PostGIS stub.

## Phase 1 · complete

- [x] Contracts and quickstart — `ARCHITECTURE.md`, `README.md`, `.gitignore`.
- [x] Pinned USGS ETL — `pipeline/ingest_usgs_copper.py`, `pipeline/pyproject.toml`, `pipeline/uv.lock`, `pipeline/test_ingest.py`. Outputs are `data/processed/deposits_copper.parquet` and `data/provenance/usgs_copper.json`.
- [x] API — `backend/app/main.py`, `backend/app/models.py`, `backend/app/storage/base.py`, `backend/app/storage/duckdb_store.py`, `backend/app/storage/postgis_store.py`, `docker-compose.postgis.yml`, `backend/tests/test_api.py`.
- [x] Client — `frontend/app/page.tsx`, `frontend/app/globals.css`, `frontend/components/Globe.tsx`, `frontend/lib/scene.ts`, `frontend/lib/labels.ts`, `frontend/lib/data.ts`, `frontend/scripts/copy-cesium.mjs`. Search, overview, details, status filters, fly-to and timeline live in `frontend/components/Header.tsx`, `frontend/components/Drawer.tsx` and `frontend/components/Dock.tsx`.

### Verification · 2026-12-27

Commands run from the repository root unless stated otherwise. Tested with Python 3.13.3 for the API, Node 24.22.1 and npm 11.19.1.

| Command or check | Result |
| --- | --- |
| `uv run --project pipeline pipeline/ingest_usgs_copper.py` | 2,394 source rows → 2,393 unique sites, 67 countries. Repeated ingestion produced identical Parquet SHA-256. |
| `uv run --project pipeline python -m unittest discover -s pipeline -v` | 4 passed, including direct comparison of names and coordinates to the downloaded CSV, hashes, H3 and schema. |
| `uv run --project backend pytest backend/tests` | 8 passed against real data in 0.23 s. |
| `curl -fsS http://127.0.0.1:8000/api/health` | HTTP 200, ok, duckdb, copper, 2,393. |
| `curl -fsS 'http://127.0.0.1:8000/api/deposits?mineral=copper'` | HTTP 200, 2,393 points, 67 countries, medians 165 Mt and 0.39% Cu, 1540–2005. |
| `POSTGRES_PASSWORD=validation-only docker compose -f docker-compose.postgis.yml config --quiet` | Configuration passed. Container was not started. |
| In `frontend/`, `npm ci && npm run build && npm run typecheck` | Postinstall copied Cesium assets. Production compilation, all 4 static generation steps and TypeScript passed. |
| Chrome via Playwright | Inspected desktop and mobile layouts, clicked a site, searched Escondida (1981, H3 84b220bffffffff), tried all six presets, toggled labels and prospects, played timeline at 2× and included undated sites. Production console showed no errors. A single 1.75 s Indonesia flight sampled 60 browser animation callbacks/s at 1536 × 960. This is not a sustained GPU benchmark. |

Top ten country counts from the manifest were Canada 305, United States 243, China 221, Mongolia 197, Iran 184, Philippines 139, Russia 120, Turkey 111, Australia 95 and Chile 86.

### Local servers

In separate terminals from the repository root, run `uv run --project backend uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000` and `cd frontend && npm ci && npm run dev`. For production after building, use `cd frontend && npm run start -- --hostname 127.0.0.1`. See [quickstart](README.md).

### Limits

The primary USGS release lacks discovery years. Conservative 2008 matches cover 197 sites (8.23%, 1540–2005). The remaining 2,196 stay null. Inferred status gives 853 deposits, 1,510 prospects and 30 unclassified. Only 851 sites (35.56%) have paired numeric grade and tonnage. The 18 geographic groups approximate regions for navigation. They need review before spatial validation. Esri requires network access. Optional ion credentials were unavailable for live testing. PostGIS is a stub. FAISS and model outputs are deferred.

## Phase 2 · complete

- [x] Geographic grid, 481 H3-R1 blocks and five fixed holdout masks — `pipeline/build_grid.py` → `data/processed/grid_h3_r4.parquet`.
- [x] Independent stages — `pipeline/build_features.py`, `pipeline/features/common.py`, `pipeline/features/distance.py`, `pipeline/features/tectonics.py`, `pipeline/features/accessibility.py`, `pipeline/features/geology.py`, `pipeline/features/noaa.py`, `pipeline/features/gravity.py`, `pipeline/features/raster.py`. Outputs are `data/processed/features_h3_r4.parquet` and `data/processed/tectonic_boundaries.geojson` (1,486 lines, 236,254 bytes).
- [x] Audit — `pipeline/features/diagnostics.py` and `pipeline/test_features.py`. The [manifest](data/provenance/features_h3_r4.json) records 207 source files including 192 Macrostrat tiles, plus the USGS diagnostic lineage. It includes per-column non-null percentages globally and by holdout, numeric coverage fractions and sample counts.

### Reproduce from the repository root · 2026-12-27

```sh
uv run --project pipeline pipeline/build_grid.py
uv run --project pipeline pipeline/build_features.py --force
uv run --project pipeline pipeline/build_features.py
uv run --project pipeline pipeline/test_features.py
uv run --project pipeline python -m unittest discover -s pipeline -v
ruff check pipeline
```

All 11 Phase 2 tests and all 4 ingestion tests passed. Ruff passed. Grid generation took 4.14 s. Forced feature extraction from cached raw sources took 60.11 s and reproduced both Parquet hashes and the GeoJSON hash. The next run verified all six stage caches in 2.13 s. Independent H3 pixel assignment reproduced native raster means at four sites within 0.001 in each field's units.

| USGS site | H3 cell | Mean elevation (m) | Convergent boundary (km) | Magnetic support |
| --- | --- | ---: | ---: | ---: |
| Escondida | `84b220bffffffff` | 2,577.65 | 233.37 | 100% |
| Grasberg | `84728e1ffffffff` | 2,926.19 | 308.56 | 93.38% |
| Bingham Canyon | `8426961ffffffff` | 1,430.07 | 840.62 | 100% |
| Safford | `8448ea5ffffffff` | 1,170.87 | 672.93 | 100% |

The grid and feature keys align exactly across **82,850 rows**. The feature table has 52 attributes plus the key. Natural Earth land occupies 134,477,406 km² of 148,434,893 km² in whole-cell footprints. All 2,393 USGS sites joined without snapping, representing 1,415 distinct cells. No coastal or island misses. Natural Earth lacks administrative coverage for 327 cells and usable ISO codes for 477.

### Holdouts and coverage

Percentages count cells with any valid support, including partial cells. Site counts include prospects and partial reports. The deposits column uses Phase 1's inferred status. Cell-based masks can cross political borders, so the counts differ from a direct country filter.

| Geography | Cells | USGS sites | Deposits | USGS cells | Surface map | Classified lithology | Bedrock proxy | Magnetic |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Global | 82,850 | 2,393 | 853 | 1,415 | 97.83% | 96.94% | 90.78% | 93.03% |
| Chile | 597 | 80 | 65 | 45 | 98.66% | 98.66% | 97.82% | 87.44% |
| Peru | 668 | 60 | 45 | 41 | 99.40% | 99.40% | 95.36% | 86.38% |
| Indonesia / SW Pacific | 2,559 | 274 | 81 | 153 | 91.87% | 91.79% | 90.89% | 92.18% |
| SW USA | 949 | 116 | 78 | 66 | 100% | 100% | 99.89% | 100% |
| Tethyan Belt | 2,751 | 471 | 102 | 214 | 99.67% | 94.95% | 94.95% | 88.30% |

Tectonics, topography, gravity and geographic accessibility have 100% cell coverage. All fields together within each group are present for 96.86% of geology rows, 92.60% of magnetic rows and 96.94% of bias rows. Across all cells, the mean fraction covered is 91.08% for surface geology, 77.39% for classified bedrock and 89.93% for magnetics. EMAG2 has 5,777 entirely missing and 5,820 partially covered cells. Its gradient requires a complete stencil. All eight coverage indicators are populated.

### Geological signal

Each distinct USGS cell contributes once. All land includes those cells. Omit nulls per feature. The manifest also compares against the 81,435 other land cells and separately reports 589 cells with an inferred deposit.

| Feature | USGS mean | Land mean | USGS median | Land median |
| --- | ---: | ---: | ---: | ---: |
| Convergent distance (km) | 676.46 | 1,346.20 | 428.29 | 1,157.10 |
| Inside orogen | 47.00% | 16.11% | 0 | 0 |
| Elevation (m) | 1,171.40 | 557.88 | 957.57 | 329.55 |
| Relief (m) | 1,329.52 | 614.64 | 1,164.05 | 275.66 |
| Igneous fraction | 49.32% | 22.31% | 48.28% | 0% |
| Bouguer anomaly (mGal) | 34.06 | 69.81 | 37.49 | 80.61 |
| Within-cell magnetic SD (nT) | 53.72 | 43.77 | 38.06 | 25.05 |

The one-sided Mann–Whitney comparison of convergent distance against all other cells gives p ≈ 1.84 × 10⁻¹⁷². Spatial autocorrelation and exploration effort limit its interpretation. Within the 169 blocks containing both groups, the median paired difference is −17.26 km (one-sided Wilcoxon p = 0.073). The global association is strong, while within-block evidence is inconclusive. Evaluate transfer to unseen regions in Phase 3.

The map is generalized and present-day plate boundaries may differ from those at formation. Raster aggregates include coastal water. Coverage represents available samples or mapped area, not survey quality. The GVP Pleistocene catalog is preliminary. [BGI](https://bgi.obs-mip.fr/grids-and-models-2/) supplies WGM2012 for academic purposes. Review permission before commercial use.

## Phase 3 · complete

- [x] Added float64 clipped land area to `pipeline/build_grid.py` and audited it in `pipeline/features/diagnostics.py` and `pipeline/test_features.py`. The 82,850 positive areas sum to 134,477,405.68591675 km², within 0.5 m² of the independent land union. Whole-cell areas and the feature Parquet hash are unchanged.
- [x] `pipeline/ml/features.py`, `pipeline/ml/spatial.py`, `pipeline/ml/engine.py`, `pipeline/ml/metrics.py`, `pipeline/ml/evaluation.py` and `pipeline/train_copper.py` implement 37 physical predictors, four separate observation covariates, five grouped folds, buffered regional tests and exact out-of-block explanations.
- [x] Published [global predictions](data/processed/predictions_copper.parquet), [TreeSHAP](data/processed/shap_copper.parquet), [predictor dictionary](data/processed/feature_metadata.json), [blind predictions](data/processed/blind_predictions_copper.parquet), [blind metrics](data/processed/blind_metrics_copper.json), [boosters and training row lists](data/processed/models_copper.zip) and [model provenance](data/provenance/model_xgb_copper.json).

### Verification · 2026-12-27

From the repository root, the grid, six feature stages and 15 earlier tests passed before training. Both complete training runs (26.00 s and 25.91 s) produced byte-identical processed files. The provenance timestamp records the latest run. The 10 new tests replayed all 80 primary boosters, independently checked buffers using spherical chord distances, reproduced the Peru fit and verified scores, area budgets, curves, lineage and SHAP. The combined suite passed 25/25 in 6.015 s. Ruff passed.

```sh
uv run --project pipeline pipeline/build_grid.py
uv run --project pipeline pipeline/build_features.py
uv run --project pipeline python -m unittest discover -s pipeline -p 'test_[fi]*.py' -v
uv run --project pipeline pipeline/train_copper.py
uv run --project pipeline pipeline/test_models.py
uv run --project pipeline python -m unittest discover -s pipeline -v
ruff check pipeline
```

### Four-model comparison

Each of 481 blocks appears in exactly one test fold. Every fold has 283 occupied cells. Of 82,850 cells, 1,415 contain sites, 589 contain a deposit-status record and 81,435 are unlabeled. Each outer training set had a separate three-fold check of the preselected 6:1 background ratio outside all five blind regions and buffers. Inner ROC AUC ranged from 0.892 to 0.908. No blind results informed model selection.

AUC and average precision (AP) use one vote per cell. “Deposit” refers to the Phase 1 grade-and-tonnage status. Recovery columns give the percentage of individual sites or deposits captured at 1%, 5%, 10% and 20% of clipped land, respectively. The manifest also contains area-weighted discrimination, full 101-point curves, counts, lift, realized budgets and fold-level results.

| Evaluation | Model | Site AUC | Site AP | Deposit AUC | Deposit AP | Sites @ 1 / 5 / 10 / 20 (%) | Deposits @ 1 / 5 / 10 / 20 (%) |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| Global | Logistic | 0.8764 | 0.1125 | 0.8706 | 0.0591 | 11.6 / 43.0 / 62.8 / 84.0 | 12.5 / 46.1 / 65.2 / 84.4 |
| Global | Naive XGB | 0.9100 | 0.1609 | 0.9093 | 0.0828 | 17.3 / 51.3 / 72.5 / 89.0 | 18.4 / 54.0 / 73.4 / 88.5 |
| Global | PU | 0.9108 | 0.1600 | 0.9100 | 0.0817 | 17.1 / 50.7 / 72.3 / 88.9 | 17.6 / 54.3 / 73.2 / 88.4 |
| Global | Weighted PU | 0.8979 | 0.1290 | 0.8863 | 0.0478 | 14.3 / 45.7 / 66.0 / 86.8 | 10.9 / 39.9 / 62.4 / 85.7 |
| Chile | Logistic | 0.8363 | 0.2644 | 0.8583 | 0.2662 | 2.5 / 12.5 / 20.0 / 36.2 | 3.1 / 13.8 / 23.1 / 38.5 |
| Chile | Naive XGB | 0.8213 | 0.2396 | 0.8364 | 0.2373 | 1.2 / 8.8 / 20.0 / 37.5 | 1.5 / 10.8 / 24.6 / 41.5 |
| Chile | PU | 0.8313 | 0.2375 | 0.8464 | 0.2315 | 2.5 / 8.8 / 17.5 / 38.8 | 3.1 / 10.8 / 21.5 / 41.5 |
| Chile | Weighted PU | 0.7563 | 0.1761 | 0.7731 | 0.1711 | 1.2 / 7.5 / 15.0 / 37.5 | 1.5 / 9.2 / 18.5 / 41.5 |
| Peru | Logistic | 0.8412 | 0.2053 | 0.8152 | 0.1227 | 3.3 / 13.3 / 26.7 / 48.3 | 0.0 / 6.7 / 17.8 / 42.2 |
| Peru | Naive XGB | 0.8979 | 0.3154 | 0.8832 | 0.2004 | 3.3 / 18.3 / 40.0 / 71.7 | 2.2 / 15.6 / 33.3 / 71.1 |
| Peru | PU | 0.9008 | 0.3340 | 0.8812 | 0.2166 | 3.3 / 28.3 / 40.0 / 60.0 | 4.4 / 26.7 / 31.1 / 57.8 |
| Peru | Weighted PU | 0.8896 | 0.2843 | 0.8689 | 0.1762 | 5.0 / 18.3 / 30.0 / 63.3 | 4.4 / 17.8 / 22.2 / 62.2 |
| Indonesia / SW Pacific | Logistic | 0.7556 | 0.1506 | 0.7364 | 0.0396 | 4.7 / 10.2 / 19.3 / 41.6 | 2.5 / 7.4 / 14.8 / 30.9 |
| Indonesia / SW Pacific | Naive XGB | 0.7905 | 0.1582 | 0.8009 | 0.0948 | 1.8 / 8.0 / 14.2 / 35.4 | 2.5 / 11.1 / 17.3 / 30.9 |
| Indonesia / SW Pacific | PU | 0.7969 | 0.1782 | 0.8052 | 0.0852 | 5.5 / 10.9 / 15.3 / 33.6 | 6.2 / 11.1 / 16.0 / 37.0 |
| Indonesia / SW Pacific | Weighted PU | 0.7787 | 0.1541 | 0.7805 | 0.0723 | 2.9 / 9.5 / 15.3 / 32.8 | 2.5 / 8.6 / 13.6 / 39.5 |
| SW USA | Logistic | 0.5590 | 0.0731 | 0.5593 | 0.0472 | 0.0 / 0.0 / 1.7 / 19.8 | 0.0 / 0.0 / 1.3 / 19.2 |
| SW USA | Naive XGB | 0.6810 | 0.1030 | 0.7055 | 0.0770 | 0.0 / 5.2 / 19.0 / 35.3 | 0.0 / 6.4 / 25.6 / 39.7 |
| SW USA | PU | 0.6905 | 0.1059 | 0.7126 | 0.0809 | 0.0 / 6.0 / 18.1 / 32.8 | 0.0 / 7.7 / 23.1 / 38.5 |
| SW USA | Weighted PU | 0.6622 | 0.0958 | 0.6963 | 0.0722 | 0.0 / 6.0 / 14.7 / 25.0 | 0.0 / 7.7 / 17.9 / 29.5 |
| Tethyan Belt | Logistic | 0.7763 | 0.2129 | 0.7810 | 0.0809 | 7.9 / 18.9 / 29.9 / 53.7 | 12.7 / 24.5 / 29.4 / 52.9 |
| Tethyan Belt | Naive XGB | 0.8265 | 0.2933 | 0.8123 | 0.1397 | 11.9 / 30.1 / 42.3 / 60.1 | 14.7 / 35.3 / 46.1 / 55.9 |
| Tethyan Belt | PU | 0.8230 | 0.2766 | 0.8133 | 0.1204 | 9.6 / 29.7 / 42.3 / 63.7 | 12.7 / 35.3 / 46.1 / 66.7 |
| Tethyan Belt | Weighted PU | 0.7927 | 0.2680 | 0.7702 | 0.1182 | 13.6 / 28.9 / 40.6 / 56.5 | 21.6 / 36.3 / 42.2 / 52.9 |

### Blind discovery · weighted PU

A separate 150 km exclusion surrounds each region. Buffer counts below cover only non-region cells. Each regional training run excluded both the region and its own buffer. Recovered sites inherit the rank of the cell they occupy.

| Region | Test cells | Sites | Deposits | Occupied cells | Buffer cells | Buffer sites | Buffer deposits | Occupied cells recovered @ 1 / 5 / 10 / 20 (%) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Chile | 597 | 80 | 65 | 45 | 435 | 46 | 22 | 2.2 / 11.1 / 20.0 / 46.7 |
| Peru | 668 | 60 | 45 | 41 | 301 | 13 | 8 | 7.3 / 24.4 / 39.0 / 70.7 |
| Indonesia / SW Pacific | 2,559 | 274 | 81 | 153 | 215 | 2 | 0 | 2.6 / 8.5 / 15.7 / 32.0 |
| SW USA | 949 | 116 | 78 | 66 | 317 | 15 | 11 | 0.0 / 3.0 / 12.1 / 21.2 |
| Tethyan Belt | 2,751 | 471 | 102 | 214 | 745 | 2 | 0 | 5.6 / 20.6 / 36.0 / 54.2 |

Pooling hits after ranking each region separately gives the following totals. Regions with more records contribute more to this summary.

| Model | Sites @ 1 / 5 / 10 / 20 (of 1,001) | Deposits (of 371) | Occupied cells (of 519) |
| --- | --- | --- | --- |
| Logistic | 54 / 135 / 228 / 448 | 17 / 43 / 66 / 138 | 24 / 64 / 113 / 218 |
| Naive XGB | 64 / 188 / 300 / 494 | 19 / 64 / 112 / 172 | 19 / 77 / 143 / 253 |
| PU | 64 / 201 / 300 / 497 | 22 / 70 / 106 / 181 | 21 / 84 / 143 / 250 |
| Weighted PU | 76 / 186 / 280 / 453 | 27 / 64 / 90 / 164 | 20 / 74 / 134 / 229 |

Inverse weighting raised pooled top-1% site hits from 64 to 76 relative to unweighted PU. Most of the gain came from the Tethyan Belt. At 10%, the weighted ensemble recovered 280 sites (2.80× lift) versus 300 for unweighted PU. It also had lower site ROC AUC in every blind region. SW USA recovered zero sites at 1% for all four models. The weighted ensemble remains the requested primary model. Scores reflect the PU sampling regime and cannot establish economic viability or the probability of discovery.

For the weighted ensemble, Grasberg fell within the top 18.30% of its regional land area, Escondida 34.14%, Safford 36.29% and Bingham Canyon 48.23%. These ranks and all other site outcomes are in the blind recovery tables.

### Global explanation and uncertainty

The maximum absolute difference between mean raw margin and the reconstructed contribution sum was 1.71 × 10⁻⁶ (limit 10⁻⁴). The largest out-of-block effects by mean absolute contribution across cells were as follows.

| Feature | Mean absolute SHAP (log-odds) |
| --- | ---: |
| `geo_neighbor_frac_igneous` | 0.4234 |
| `topo_elev_max_m` | 0.4068 |
| `tect_dist_orogen_km` | 0.3898 |
| `tect_dist_convergent_km` | 0.2578 |
| `geophys_mag_grad_mean` | 0.2437 |
| `geo_frac_volcanic` | 0.1888 |
| `topo_elev_std_m` | 0.1727 |
| `geophys_grav_freeair_mean_mgal` | 0.1597 |
| `topo_slope_mean_deg` | 0.1433 |
| `geo_unit_diversity` | 0.1270 |

Uncertainty tiers contain 62,247 Low, 16,353 Moderate and 4,250 High cells. Missingness can remain informative to trees even after excluding coverage flags. Observation propensity is an imperfect proxy for sampling effort. Modern tectonics, generalized maps and incomplete historical surveys limit transferability. Retain the Phase 2 WGM2012 academic-purpose caveat for any operational use.

## Phase 4 · complete

- [x] Ten reproducible overlays — `pipeline/build_layers.py`, `pipeline/test_layers.py`, `data/processed/layers/*.png` and [layer provenance](data/provenance/layers_copper.json).
- [x] Five typed endpoints — `backend/app/main.py`, `backend/app/models.py`, `backend/app/storage/{base,duckdb_store,postgis_store,analysis,catalog}.py`, `backend/tests/test_analysis.py`. Added H3, NumPy and Shapely to `backend/pyproject.toml` and refreshed `backend/uv.lock`.
- [x] Cesium layers and interaction — `frontend/app/page.tsx`, `frontend/lib/{analysis,data,labels,overlays,scene,selection,use-analysis}.ts`, `frontend/components/{AnalysisDrawer,Dock,Drawer,Globe,Header,Layers,MapTools}.tsx`, `frontend/components/{analysis,layers}.css`. Historical Discoveries, Discovery Timeline, AI Predictions, Geological Layers and Model Uncertainty are enabled.

### Verification · 2026-12-27

Run the first block from the repository root. Start the two servers in separate terminals using the commands below.

```sh
uv run --project pipeline pipeline/build_layers.py
uv run --project pipeline python -m unittest discover -s pipeline -v
uv run --project backend pytest backend/tests
ruff check pipeline backend
(cd frontend && npm run typecheck && npm run build)
```

```sh
uv run --project backend uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

```sh
cd frontend && npm run start -- --hostname 127.0.0.1
```

Repeated raster builds produced identical SHA-256s for all ten RGBA PNGs. Tests covered 3,600 × 1,800 dimensions, real H3 pixel colors, missing values, Pacific water and the southern cutoff. A total of 1,537,988 land pixel centers sample 80,420 grid cells. The remaining 2,430 coastal and island cells have no pixel center on land at this resolution and remain queryable. The pipeline passed 28/28 tests in 6.667 s, the backend passed 38/38 in 1.98 s, Ruff passed, and both TypeScript and the Next.js production build passed.

Warm HTTP timings on this machine used 30 sequential loopback requests per endpoint after one warmup, with gzip accepted. These samples exclude startup and the browser proxy.

| API operation | Median | p95 |
| --- | ---: | ---: |
| Catalog | 0.54 ms | 0.74 ms |
| Escondida point | 0.68 ms | 0.78 ms |
| Northern Chile, 85 cells | 1.01 ms | 1.30 ms |
| Large polygon, 1,219 cells | 6.75 ms | 7.21 ms |

Chrome via Playwright at 1440 × 900 reported zero console errors in the production checks. The 13 preloaded dock switches took 17.3–24.0 ms from click to the second animation callback. A 1.8 s Chilean Andes flight averaged 60 browser animation callbacks/s. These local measurements exclude cold tile loads and do not guarantee GPU frame rates on other devices.

| Visual interaction | Observed result |
| --- | --- |
| All four prospectivity models | Heatmaps, selected model and validation values changed together. Show Known Deposits restored the beacons. The opacity control changed from 72% to 71% and back. |
| Geology and uncertainty | Inspected Macrostrat colors, age, igneous fraction and PB2002 lines. Verified combined uncertainty, model disagreement and coverage gap. |
| Click anywhere | Northern Chile cell `84b22e5ffffffff` at 25.8277° S, 69.1288° W showed a highlighted H3 cell, 98.68 percentile, no USGS sites and six signed TreeSHAP contributions. Clicking the Pacific returned a non-land message. |
| Deposit and timeline | Escondida opened cell `84b220bffffffff` with two sites and a 91.92 percentile. Timeline toggled 197 dated / 2,393 total records and played and paused. |
| Polygon | Verified Escape, Finish and double-click. A four-vertex Chile–Argentina–Bolivia selection returned HTTP 200 with 139 hexes, 227,133.46 km² of intersected-cell land, 57 sites and 98 high or very high cells without sites. Model switching reranked targets. Target selection, return to region, geology shortcut and Clear Polygon worked. |
| Compact layout | Inspected the 390 × 844 historical globe, AI heatmap and layer controls. |

Local visual evidence from the verification session is under `output/playwright/` (gitignored), including `phase4-ai.png`, `phase4-geology.png`, `phase4-gap.png`, `phase4-cell.png`, `phase4-drivers.png`, `phase4-escondida.png` and `phase4-region.png`. Keyless Esri imagery was tested. Optional ion terrain remains unverified. Review the Phase 2 BGI academic-use notice before commercial use.

## Phase 5 · complete

- [x] Blind summary and regional reports — `backend/app/main.py`, `backend/app/models.py`, `backend/app/storage/{base,duckdb_store,postgis_store,analysis,geometry,blind}.py` and `backend/tests/test_blind.py`. Reused the published Phase 3 models, rankings and metrics. No replacement model artifacts were generated.
- [x] Challenge controls, live reveal, regional comparison, interactive curve and ranked list — `frontend/app/page.tsx`, `frontend/components/{Dock,Globe,BlindChallenge,CaptureCurve}.tsx`, `frontend/components/{blind,curve}.css` and `frontend/lib/{analysis,data,blind,use-blind,blind-map,scene,selection}.ts`.
- [x] Audited all five regions and four models. All 30,096 cell rankings and 4,004 site assignments matched independent ordering and area calculations. All 20 × 101 curve points and budget hit counts matched the Phase 3 metrics. The primary site table also matched the stored per-site rankings. Buffer tests compared membership with the archived training rows. All 1,001 sites, 371 deposit-status records and 519 occupied cells are accounted for.

### Verification · 2026-12-27

Run from the repository root. Start the two local services in separate terminals.

```sh
uv run --project pipeline python -m unittest discover -s pipeline -v
uv run --project backend pytest backend/tests
ruff check pipeline backend
(cd frontend && npm run typecheck && npm run build)
```

```sh
uv run --project backend uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

```sh
cd frontend && npm run start -- --hostname 127.0.0.1
```

Pipeline 28/28 passed in 6.722 s. Backend 66/66 passed in 4.72 s, including 28 new blind tests. Ruff, TypeScript and production build passed. No frontend dependencies were added.

The following measurements use the primary model with gzip and a persistent loopback HTTP connection to FastAPI. Each endpoint had one warmup and 20 timed requests through receipt of the compressed body. Times exclude client decompression, JSON parsing and the Next.js proxy.

| Response | Gzipped bytes | Median ms | p95 ms |
| --- | ---: | ---: | ---: |
| Summary | 3,961 | 0.62 | 0.91 |
| Chile | 155,399 | 7.31 | 7.53 |
| Peru | 148,233 | 6.48 | 6.83 |
| Tethyan Belt | 619,392 | 24.34 | 24.90 |
| Indonesia / SW Pacific | 553,702 | 21.52 | 21.82 |
| SW USA | 214,785 | 8.98 | 9.37 |

### Chrome verification

Playwright inspected the production app at 1536 × 988 with zero console errors. The following screenshots are local, gitignored files under `output/playwright/`. Additional development checks covered SW USA, Indonesia / SW Pacific, 1280 × 720 and a 390 × 844 viewport.

| Check | Verified outcome | Screenshot |
| --- | --- | --- |
| Chile, before reveal | 597 cells, zero global site labels or ranked rows. The protocol showed 80 withheld sites, 65 deposits, 46 buffer sites and 2,267 training sites. | `phase5-blind-before.png` |
| Buffer and budget | The dashed 150 km buffer toggled independently. Top 10% isolated 52 cells covering 9.87% of clipped Chilean land. | `phase5-buffer.png`, `phase5-budget.png` |
| Hidden hex selection | Cell 84b2205ffffffff opened at rank 217, top 42.0%, with no site identity or count disclosed. | `phase5-blind-hex.png` |
| Chile, weighted PU | Animated hits reached 1, 6, 12 and 30 of 80 at the four budgets. Hit and miss markers were visible. Picking a marker opened Buey Muerto (Antucoya), rank 12. Hide cleared the chart and table. Reduced-motion replay completed immediately. | `phase5-blind-revealed.png` |
| Peru, unweighted PU | 24/60 sites at 10% (40.0%, 4.00×). Verified pointer hover, keyboard inspection and the 9.87% realized area. Top 10%, 5%, 1%, deposit-only and all filters returned 24, 17, 2, 45 and 60 rows. | `phase5-peru-unweighted.png` |
| Tethyan Belt, unweighted PU | Confirmed Deposits recovered 47/102 at 10% (46.1%, 4.61×). | `phase5-tethyan-revealed.png` |
| Five-region benchmark | All-site unweighted PU totals were 64, 201, 300 and 497 of 1,001. Clicking a region row returned to its experiment. | `phase5-summary.png` |
| Ranked list and global analysis | Search and selection flew to Antamina, rank 244, top 37.3% of Peru. The explicit switch opened its global primary report, with separate TreeSHAP values. | `phase5-site.png`, `phase5-global-analysis.png` |
| Teardown | Returned to AI Predictions and Historical Discoveries with no blind overlay, restoring 2,393 sites. Also checked Timeline (197 dated sites), Geology and Uncertainty. | `phase5-exit-ai.png`, `phase5-exit-history.png` |

## Phase 6 · complete

- [x] Real raster patch extraction, neural training, embedding index, and model evaluation — `pipeline/ml/{patches,neural,retrieval}.py`, `pipeline/train_embeddings.py`, `pipeline/test_patches.py`, `pipeline/test_embeddings.py` and the historical lockfile check in `pipeline/test_models.py`. The gitignored `data/raw/patches_h3_r4.npy` cache contains 82,850 × 5 × 9 × 9 raw float32 measurements, with 675,819 missing magnetic pixels preserved as NaNs. Extraction took 5.48 s cold and 1.37 s after hash validation on a warm cache.
- [x] Published [embedding vectors](data/processed/embeddings_h3_r4.parquet), [FAISS index](data/processed/faiss_geology_h3_r4.index), [neural predictions](data/processed/multimodal_predictions_copper.parquet) and [complete provenance](data/provenance/embeddings_copper.json).
- [x] Backend — `backend/app/storage/{base,duckdb_store,postgis_store,similarity}.py`, `backend/app/{main,models}.py`, `backend/tests/test_similarity.py` and uv dependencies. The loader validates every FAISS vector against its physical Parquet position.
- [x] All seven modes are live — `frontend/app/page.tsx`, `frontend/components/{Dock,Header,Globe,Drawer,AnalysisDrawer,SimilarityView,SimilarityDrawer,Comparison,Benchmarks}.tsx`, `frontend/lib/{analysis,data,analogs,use-analogs,similarity,scene,selection}.ts`, and corresponding drawer, comparison, benchmark and orbit styles.

### Reproduce and verify · 2026-12-28 UTC

Use the Phase 2 cached raster sources, published Phase 3 snapshot and model archive. Run from the repository root.

```sh
uv run --project pipeline pipeline/train_embeddings.py
uv run --project pipeline python -m unittest discover -s pipeline -v
uv run --project backend pytest backend/tests
ruff check pipeline backend
(cd frontend && npm run typecheck && npm run build)
```

For local serving, use the two Phase 5 server commands. Open [TerraScope](http://localhost:3000) and choose Similar Locations. The question-mark button opens Model Architecture & Benchmarks.

- Python 3.13.3 on Apple Silicon. uv installed PyTorch 2.16.0 (`cp313-cp313-macosx_14_0_arm64`) and FAISS CPU 1.16.1 (`cp310-abi3-macosx_15_0_arm64`). The old training lock is preserved in `pipeline/locks/phase3.uv.lock`. On this machine importing both native OpenMP runtimes together caused a crash. The final trainer isolates PyTorch in a spawned worker.
- Two end-to-end CPU runs took 47.49 and 47.89 seconds. All three processed artifact SHA-256s were identical. The provenance matched except for the timestamp, including all model weight hashes. The contrastive loss declined from 2.5840 to 0.6340 over 15 epochs.
- All 39 pipeline tests passed in 11.00 s. All 92 backend tests passed in 7.35 s. Ruff, TypeScript and the production build passed. Maximum L2 norm error was 1.79 × 10⁻⁷. Independent NumPy checks over 33 queries found maximum FAISS cosine error of 1.78 × 10⁻⁷. All ten supervised split memberships matched the archived Phase 3 train/test rows.
- The neural model is a separate benchmark. The primary Phase 3 PU ensemble continues to supply operational rankings and explanations. The BGI academic-use constraint on the input gravity products remains relevant.

### Prospectivity · same spatial experiments

AUC and average precision (AP) count occupied cells. Recovery columns are percentages of individual records captured at 1%, 5%, 10% and 20% of clipped land. Deposit status follows Phase 1. The neural model scored all 82,850 cells out of block, with separate blind predictions on 7,524 regional cells.

| Evaluation | Model | Site AUC | Site AP | Deposit AUC | Deposit AP | Sites @ 1 / 5 / 10 / 20 (%) | Deposits @ 1 / 5 / 10 / 20 (%) |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| Global | Logistic | 0.8764 | 0.1125 | 0.8706 | 0.0591 | 11.6 / 43.0 / 62.8 / 84.0 | 12.5 / 46.1 / 65.2 / 84.4 |
| Global | Naive XGB | 0.9100 | 0.1609 | 0.9093 | 0.0828 | 17.3 / 51.3 / 72.5 / 89.0 | 18.4 / 54.0 / 73.4 / 88.5 |
| Global | PU XGB | 0.9108 | 0.1600 | 0.9100 | 0.0817 | 17.1 / 50.7 / 72.3 / 88.9 | 17.6 / 54.3 / 73.2 / 88.4 |
| Global | Weighted PU XGB | 0.8979 | 0.1290 | 0.8863 | 0.0478 | 14.3 / 45.7 / 66.0 / 86.8 | 10.9 / 39.9 / 62.4 / 85.7 |
| Global | Multimodal NN | 0.8827 | 0.1107 | 0.8666 | 0.0398 | 11.8 / 35.9 / 61.3 / 85.1 | 10.9 / 29.0 / 53.9 / 82.8 |
| Chile | Logistic | 0.8363 | 0.2644 | 0.8583 | 0.2662 | 2.5 / 12.5 / 20.0 / 36.2 | 3.1 / 13.8 / 23.1 / 38.5 |
| Chile | Naive XGB | 0.8213 | 0.2396 | 0.8364 | 0.2373 | 1.2 / 8.8 / 20.0 / 37.5 | 1.5 / 10.8 / 24.6 / 41.5 |
| Chile | PU XGB | 0.8313 | 0.2375 | 0.8464 | 0.2315 | 2.5 / 8.8 / 17.5 / 38.8 | 3.1 / 10.8 / 21.5 / 41.5 |
| Chile | Weighted PU XGB | 0.7563 | 0.1761 | 0.7731 | 0.1711 | 1.2 / 7.5 / 15.0 / 37.5 | 1.5 / 9.2 / 18.5 / 41.5 |
| Chile | Multimodal NN | 0.6738 | 0.1427 | 0.6895 | 0.1407 | 1.2 / 7.5 / 13.8 / 22.5 | 1.5 / 9.2 / 16.9 / 27.7 |
| Peru | Logistic | 0.8412 | 0.2053 | 0.8152 | 0.1227 | 3.3 / 13.3 / 26.7 / 48.3 | 0.0 / 6.7 / 17.8 / 42.2 |
| Peru | Naive XGB | 0.8979 | 0.3154 | 0.8832 | 0.2004 | 3.3 / 18.3 / 40.0 / 71.7 | 2.2 / 15.6 / 33.3 / 71.1 |
| Peru | PU XGB | 0.9008 | 0.3340 | 0.8812 | 0.2166 | 3.3 / 28.3 / 40.0 / 60.0 | 4.4 / 26.7 / 31.1 / 57.8 |
| Peru | Weighted PU XGB | 0.8896 | 0.2843 | 0.8689 | 0.1762 | 5.0 / 18.3 / 30.0 / 63.3 | 4.4 / 17.8 / 22.2 / 62.2 |
| Peru | Multimodal NN | 0.8595 | 0.2933 | 0.8405 | 0.1626 | 5.0 / 21.7 / 30.0 / 51.7 | 2.2 / 13.3 / 24.4 / 46.7 |
| Indonesia / SW Pacific | Logistic | 0.7556 | 0.1506 | 0.7364 | 0.0396 | 4.7 / 10.2 / 19.3 / 41.6 | 2.5 / 7.4 / 14.8 / 30.9 |
| Indonesia / SW Pacific | Naive XGB | 0.7905 | 0.1582 | 0.8009 | 0.0948 | 1.8 / 8.0 / 14.2 / 35.4 | 2.5 / 11.1 / 17.3 / 30.9 |
| Indonesia / SW Pacific | PU XGB | 0.7969 | 0.1782 | 0.8052 | 0.0852 | 5.5 / 10.9 / 15.3 / 33.6 | 6.2 / 11.1 / 16.0 / 37.0 |
| Indonesia / SW Pacific | Weighted PU XGB | 0.7787 | 0.1541 | 0.7805 | 0.0723 | 2.9 / 9.5 / 15.3 / 32.8 | 2.5 / 8.6 / 13.6 / 39.5 |
| Indonesia / SW Pacific | Multimodal NN | 0.7863 | 0.1682 | 0.7960 | 0.0674 | 1.5 / 15.3 / 25.2 / 34.3 | 1.2 / 14.8 / 24.7 / 35.8 |
| SW USA | Logistic | 0.5590 | 0.0731 | 0.5593 | 0.0472 | 0.0 / 0.0 / 1.7 / 19.8 | 0.0 / 0.0 / 1.3 / 19.2 |
| SW USA | Naive XGB | 0.6810 | 0.1030 | 0.7055 | 0.0770 | 0.0 / 5.2 / 19.0 / 35.3 | 0.0 / 6.4 / 25.6 / 39.7 |
| SW USA | PU XGB | 0.6905 | 0.1059 | 0.7126 | 0.0809 | 0.0 / 6.0 / 18.1 / 32.8 | 0.0 / 7.7 / 23.1 / 38.5 |
| SW USA | Weighted PU XGB | 0.6622 | 0.0958 | 0.6963 | 0.0722 | 0.0 / 6.0 / 14.7 / 25.0 | 0.0 / 7.7 / 17.9 / 29.5 |
| SW USA | Multimodal NN | 0.6349 | 0.1069 | 0.6553 | 0.0857 | 4.3 / 7.8 / 11.2 / 25.0 | 2.6 / 5.1 / 7.7 / 24.4 |
| Tethyan Belt | Logistic | 0.7763 | 0.2129 | 0.7810 | 0.0809 | 7.9 / 18.9 / 29.9 / 53.7 | 12.7 / 24.5 / 29.4 / 52.9 |
| Tethyan Belt | Naive XGB | 0.8265 | 0.2933 | 0.8123 | 0.1397 | 11.9 / 30.1 / 42.3 / 60.1 | 14.7 / 35.3 / 46.1 / 55.9 |
| Tethyan Belt | PU XGB | 0.8230 | 0.2766 | 0.8133 | 0.1204 | 9.6 / 29.7 / 42.3 / 63.7 | 12.7 / 35.3 / 46.1 / 66.7 |
| Tethyan Belt | Weighted PU XGB | 0.7927 | 0.2680 | 0.7702 | 0.1182 | 13.6 / 28.9 / 40.6 / 56.5 | 21.6 / 36.3 / 42.2 / 52.9 |
| Tethyan Belt | Multimodal NN | 0.7721 | 0.2078 | 0.7469 | 0.0634 | 5.5 / 26.3 / 36.1 / 51.2 | 3.9 / 24.5 / 34.3 / 47.1 |

At 10% of global land the neural network recovered 1,468/2,393 sites (61.3%) and 460/853 deposit records (53.9%). Across the five separately ranked blind regions it recovered 281/1,001 sites and 83/371 deposits. Weighted PU XGBoost recovered 280 and 90, respectively. Unweighted PU XGBoost recovered 300 and 106. The neural network did not improve global discrimination over the tree models.

### Retrieval and geological coherence

All 1,415 occupied cells were queried for ten matches strictly farther than 500 km. Global occupied-cell prevalence was 1.71%. Counts below are query–neighbor pairs, not independent discoveries.

| Representation | Occupied matches / 14,150 | Precision@10 | Lift |
| --- | ---: | ---: | ---: |
| Cross-modal contrastive, 64 dimensions | 842 | 5.95% | 3.48× |
| Standardized physical predictors | 1,382 | 9.77% | 5.72× |

The learned space exceeds random occupancy but the raw baseline retrieves more documented copper cells. The two physical views share terrain and gravity information. The learned matches agree most closely on those properties. Occupancy is also affected by historical exploration and reporting.

| Nearest neighbor beyond 1,500 km | Finite pairs | Pearson r |
| --- | ---: | ---: |
| Convergent distance | 82,850 | 0.2065 |
| Igneous fraction | 78,342 | 0.0992 |
| Mean elevation | 82,850 | 0.9557 |
| Bouguer gravity | 82,850 | 0.9180 |

Of the 82,850 directed nearest-neighbor pairs, 54,606 had distinct mapped continents. The trainer prints five distant and five explicitly different-continent matches per reference. The first different-continent matches are shown here.

| Reference | Analog country | H3 cell | Distance km | Cosine | USGS sites in cell |
| --- | --- | --- | ---: | ---: | ---: |
| Escondida | United States of America | `8426b63ffffffff` | 8,575 | 0.97147 | 0 |
| Grasberg | Colombia | `8466f1bffffffff` | 16,363 | 0.99076 | 0 |
| Bingham Canyon | People's Republic of China | `8420f37ffffffff` | 10,984 | 0.98661 | 0 |

### Warm API performance

Fifty serial FastAPI loopback requests per route after warmup, gzip accepted, through receipt of the response body, excluding browser proxy and JSON parsing. The isolated live FAISS enrichment step measured 0.39 ms p95. The whole point response includes the existing analysis and TreeSHAP fields as well.

| Route / condition | Median ms | p95 ms |
| --- | ---: | ---: |
| Escondida cell | 1.46 | 1.77 |
| Escondida deposit | 1.99 | 2.40 |
| 1,500 km, outside country, no recorded sites | 1.36 | 1.65 |
| 50 known cells | 3.65 | 4.02 |
| 50 matches beyond 15,000 km, outside country | 5.66 | 6.71 |
| Enriched point | 1.46 | 2.63 |
| Escondida / Bingham Canyon comparison | 1.37 | 1.85 |
| Unified benchmarks | 0.97 | 1.14 |

### Chrome verification

Playwright verified these flows at 1536 × 988 without console errors. Screenshots are local under gitignored `output/playwright/`.

| Check | Observed result | Evidence |
| --- | --- | --- |
| Escondida | Twelve connections. First match was a US cell 8,575 km away with 97.1% cosine similarity. All five landmark buttons and a separate Pebble search changed the source correctly. | `phase6-similar-escondida.png` |
| Filters | Selected the 1,500 km threshold, unexplored only and exclude same country. All 12 results lacked a USGS record. Global and known-only controls also worked. | `phase6-similar-unexplored.png`, `phase6-known.png` |
| Comparison | Six SVG axes, nine physical rows, six TreeSHAP rows, swap, hover and flights to matches. | `phase6-compare.png`, `phase6-compare-metrics.png`, `phase6-target.png` |
| Deposit handoff | Find Similar Geology opened the same Escondida reference. | `phase6-site.png`, `phase6-site-handoff.png` |
| Predict Anywhere | Cell 84b22e5ffffffff showed three live matches. Compare framed the 573 km link to Bolivia. Explore All Analogs preserved the source. A separate map click in Similar Locations started a cell search in Bolivia. | `phase6-predict-anywhere-similar.png`, `phase6-point-compare.png`, `phase6-point-orbit.png` |
| Methodology and cleanup | The benchmark dialog showed global and regional metrics, including Peru deposit results. Returning to Blind Challenge restored hidden Chile and the AI globe restored its raster without arcs. | `phase6-benchmarks.png`, `phase6-exit-blind.png`, `phase6-exit-ai.png` |


## Phase 7 · complete

Final integration and release checks completed on 2026-12-28 UTC. The validated snapshot is `641285a8024d29092e6ed8bc7d33751948cb655fd2b7e90d3153bfbcd690d2c5`. The local production app and API run on ports 3000 and 8000. No public endpoint was provisioned.

- [x] Separate terrain and geophysics from geology and tectonics in contrastive training. Reproduce the supervised predictions and rebuild the embeddings and exact FAISS index.
- [x] Implement and verify all DataStore methods against both storage engines, including the 150 km exclusions and the FAISS sidecar.
- [x] Build and run both container profiles, validate the hosting configuration and document the deployment path.
- [x] Restore shareable views and provide three guided scenarios, keyboard controls and copy feedback.
- [x] Run all Python suites, Ruff, TypeScript, production builds, live parity and the Chrome release audit.

### Retrieval before and after

`pipeline/ml/neural.py` now routes only the 22 approved surface fields into `SurfaceGeologyTectonicEncoder`. The raster encoder receives five measured bands and their masks. `pipeline/train_embeddings.py` and `pipeline/ml/retrieval.py` compare the new vectors with the [frozen Phase 6 run](data/provenance/history/embeddings_copper_v1.json) and an independent standardized control in the [release manifest](data/provenance/embeddings_copper.json). `pipeline/test_embeddings.py` rejects forbidden surface columns, verifies the actual tensor widths and masks and checks the old and new lineage.

Two complete CPU builds reproduced identical SHA-256s for the vector Parquet, FAISS index and neural predictions. The supervised prediction hash also matched Phase 6. All predictors, seeds, evaluation memberships and supervision for that benchmark stayed fixed. The five-model comparison in the Phase 6 section remains current.

The retrieval denominator is 14,150 directed neighbor pairs (1,415 occupied cells × 10 neighbors beyond 500 km). Correlations use the nearest neighbor beyond 1,500 km for all 82,850 land cells with finite data per attribute.

| Representation | Hits | Precision@10 | Lift | Convergent r | Igneous r | Elevation r | Bouguer r |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Phase 6 · overlapping | 842 | 5.95% | 3.48× | 0.207 | 0.099 | 0.956 | 0.918 |
| Phase 7 · disjoint | 1,416 | 10.01% | 5.86× | 0.556 | 0.301 | 0.756 | 0.816 |
| Standardized physical | 1,382 | 9.77% | 5.72× | 0.827 | 0.973 | 0.919 | 0.893 |

The disjoint run recovered 574 additional occupied neighbors over Phase 6 and 34 over the raw baseline. It shifted agreement toward tectonics and igneous geology, while terrain and gravity remained strongly associated. Standardized features still produced the strongest correlations on all four attributes. This audit uses observed historical occupancy and does not validate a discovery probability.

For different-continent checks, require both a separation above 1,500 km and distinct mapped continents. The ordinary distance-only search can stay within a continent. For example, Escondida’s nearest distance-only match is in Peru, 1,618 km away. The first five matches for each rule are in the manifest. The table shows the first true cross-continental result.

| Source | Representation | Country | H3 key | Distance km | Cosine |
| --- | --- | --- | --- | ---: | ---: |
| Escondida | Phase 6 · overlapping | United States | `8426b63ffffffff` | 8,575 | 0.97147 |
| Escondida | Phase 7 · disjoint | United States | `84298cbffffffff` | 8,625 | 0.93097 |
| Escondida | Standardized physical | United States | `8429813ffffffff` | 8,530 | 0.96275 |
| Grasberg | Phase 6 · overlapping | Colombia | `8466f1bffffffff` | 16,363 | 0.99076 |
| Grasberg | Phase 7 · disjoint | Costa Rica | `8466b41ffffffff` | 15,495 | 0.95194 |
| Grasberg | Standardized physical | Costa Rica | `8466b41ffffffff` | 15,495 | 0.95888 |
| Bingham Canyon | Phase 6 · overlapping | China | `8420f37ffffffff` | 10,984 | 0.98661 |
| Bingham Canyon | Phase 7 · disjoint | China | `8440dcbffffffff` | 11,004 | 0.84035 |
| Bingham Canyon | Standardized physical | Argentina | `84b2e1dffffffff` | 9,166 | 0.92705 |

### Release checks

| Command or check | Verified outcome |
| --- | --- |
| `uv run --project pipeline pipeline/train_embeddings.py` | Two matching releases. 82,850 × 64 normalized vectors, exact row alignment with FAISS, unchanged supervised output. |
| `uv run --project pipeline pipeline/load_postgis.py` with a disposable `POSTGIS_DSN` | Atomic import completed in 73.81 s. A prior concurrent snapshot change triggered rollback before publication. |
| `uv run --project pipeline python -m unittest discover -s pipeline -v` | 43/43 passed in 24.673 s. |
| `uv run --project backend pytest backend/tests -ra` with `TERRASCOPE_TEST_POSTGIS_DSN` | 120/120 passed in 26.07 s, zero skips. All eight PostGIS contract and live checks passed. |
| `ruff check pipeline backend` | Passed. |
| `cd frontend && npm run typecheck && npm run build` | Passed. Both the local production server and the standalone Docker server served the runtime proxy. |
| `docker compose config --quiet` and `docker compose --profile postgis config --quiet` | Passed. |
| `docker compose --profile postgis build` | FastAPI, loader and Next.js images built. API UID 10001 and frontend UID 1000. |
| Isolated Compose launches, DuckDB and PostGIS | Both reached healthy status with matching snapshot IDs, six artifact flags true and database ready. Checked static Cesium files byte for byte, raster, deposits, point, polygon, blind and FAISS requests. |
| `render.yaml` | Blueprint schema validated. Render and Vercel hosting instructions are in the README. |

The live database ran PostgreSQL 16.16 and PostGIS 3.7.0. All 82,850 primary polygons and 28 seam counterparts were valid. A Chile intersection plan used both GiST indexes. SQL/Parquet parity included numerical arrays, 2,393 observations, 7,524 blind cells, all 20 model–region responses, four model variants, dateline queries, search and comparison. The temporary databases, containers and test volumes were removed after validation.

Storage and packaging files include `pipeline/sql/postgis_schema.sql`, `pipeline/load_postgis.py`, `backend/app/storage/{source,snapshot,postgis_store,duckdb_store}.py`, `backend/tests/test_postgis_store.py`, `backend/Dockerfile`, `frontend/Dockerfile`, `frontend/app/api/[...path]/route.ts`, `docker-compose.yml`, `docker-compose.postgis.yml` and `render.yaml`.

### Production browser audit

The [release script](frontend/scripts/release-check.js) ran in Chrome via Playwright against Next.js production and FastAPI. See the [reproduction commands](README.md#reproduce-the-results). Every viewport exercised seven modes and three guided scenarios, then loaded the three scenario URLs, a deposit and a comparison directly. Tests checked the seven pressed states, timeline, hidden blind results, high-ranked Andes report, three landmark filters, 12 unrecorded-site matches, six comparison axes, copy toast, Slash search, Escape dismissal, cancellation of polygon drawing and clean return to historical mode.

| Viewport | Responses | HTTP ≥400 | Network failures | Aborted | Console or page errors |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1440 × 900 | 5,826 | 0 | 0 | 0 | 0 |
| 1280 × 800 | 5,390 | 0 | 0 | 0 | 0 |
| 390 × 844 | 2,917 | 0 | 0 | 0 | 0 |

The unweighted Tethyan blind URL restored the 10% budget, buffer and deposit-only filter with outcomes hidden. Reveal then recovered 47/102 deposits (46.1%). The Andes scenario opened `84b22e5ffffffff` with no recorded sites, a 98th-percentile display and exact TreeSHAP. Escondida restored the 1,500 km minimum and unexplored-only filter.

**Release screenshots** · [Globe](docs/release/phase7-1440-discoveries.png) · [Guided scenarios](docs/release/phase7-1440-guide.png) · [Blind reveal](docs/release/blind-reveal.png) · [Andes](docs/release/phase7-1440-andes.png) · [Escondida](docs/release/phase7-1440-escondida.png) · [Comparison](docs/release/phase7-1440-comparison.png) · [1280 × 800](docs/release/phase7-1280-tethyan.png) · [390 × 844](docs/release/phase7-390-guide.png)

All additional per-mode screenshots and local audit logs are under gitignored `output/playwright/`. The demo uses keyless Esri imagery. An ion credential and a public deployment were outside this validation. BGI's academic-purpose notice remains a deployment consideration.

### Repository and final readiness

`pipeline/load_postgis.py --verify-only` and the running DuckDB health endpoint returned the release digest above. All six artifact groups and the database were ready. `git diff --cached --check` passed. The initial release has 160 staged files, with no untracked or unstaged changes at handoff. Raw downloads, local Python environments, secrets, browser logs and build directories are excluded. No commit, push or cloud deployment was made.
