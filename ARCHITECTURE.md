# TerraScope architecture

TerraScope is Terranox's mineral exploration workbench. It serves historical porphyry copper sites, out-of-block prospectivity and explanations, blind regional experiments and geological similarity from one versioned snapshot. Change this contract and the progress log alongside any change to a shared boundary.

## Monorepo and flow

- `pipeline/` runs offline. It owns geospatial ETL, H3 feature engineering, training, inference and FAISS index generation. The first entry point is `pipeline/ingest_usgs_copper.py`.
- `data/raw/` is gitignored upstream material. Record exact URLs, UTC fetch timestamps, SHA-256 hashes, counts and coverage in tracked `data/provenance/<source>_<mineral_id>.json`. Preserve unknown values as nulls. Never invent coordinates.
- `data/processed/` holds validated Parquet snapshots and FAISS artifacts with matching cell lookup tables. Publish snapshots atomically. Serving never requires an upstream data fetch.
- `backend/` runs FastAPI on Python 3.11+ with Pydantic v2. It serves the same typed HTTP contract for every storage adapter.
- `frontend/` is a Next.js App Router application using TypeScript, Tailwind CSS and a client-only CesiumJS viewer. Read model and observation data through the API. Keep the render loop outside React and batch points in PointPrimitiveCollection. Use keyless Esri imagery by default and optionally enable Cesium ion terrain and imagery.

## Spatial and mineral invariants

The canonical prediction grid is global H3 resolution 4 (roughly 22 km edge), land cells only. Use string `h3_index` throughout feature, prediction, SHAP, uncertainty and embedding tables. Define and version the land mask before generating features. Preserve measured site coordinates and distinct observations sharing a cell. The observation schema calls its cell `h3_r4`, aliased to `h3_index` at the grid join. Use latitude then longitude for H3, longitude then latitude for Cesium. Do not silently snap coastal observations.

Use `mineral_id` in every mineral-specific record, artifact key, cache key, index namespace and query. V1 is `copper` (porphyry). Gold, lithium and nickel should require new data and configuration only. Spatial joins use (mineral_id, h3_index) within a snapshot. Observation identity is (mineral_id, deposit_id). The required copper-specific assay columns are source attributes, separate from grid features. A separate typed assay table keyed by observation and analyte can carry other elements.

## Serving boundary

`backend/app/storage/base.py` defines DataStore. Handlers depend only on this interface. Select an adapter once at startup via `DATA_STORE_BACKEND`.

- `duckdb` (default) uses `backend/app/storage/duckdb_store.py` to query `data/processed/deposits_<mineral_id>.parquet`. Similarity requests use the resident, hash-bound FAISS index and the active mineral’s observations.
- `postgis` selects `backend/app/storage/postgis_store.py` with identical method signatures. Load the dedicated PostgreSQL 16 schema, supply `POSTGIS_DSN` and use the same versioned sidecars. No HTTP or UI edits are involved.

All dataset reads take `?mineral=copper` by default. `GET /api/health` covers the whole store. `GET /api/deposits` returns lightweight points and filtered stats. Optional max_year is inclusive and excludes unknown years when set. Empty filters have no effect. `GET /api/deposits/{deposit_id}` returns one full observation. `GET /api/regions` groups observations for camera framing. Keep precise points on the client so timeline changes need no network round trips. Counts describe records, including prospects.

## Scientific contract for phases 3–7

- Model presence with positive-unlabeled (PU) and exploration-bias-aware methods. Unlabeled land has unknown mineralization. Document sampling effort and feature availability at prediction time.
- Use spatial block cross-validation and separate Leave-Region-Out evaluations for Chile, Peru, Indonesia/SW Pacific, SW USA and the Tethyan Belt. Version masks and buffers. Assign folds by cell before fitting any transform. Keep all observations of a cell together. No random train/test splits or holdout-informed tuning.
- Report capture-efficiency / success-rate curves, the fraction of withheld deposits recovered in the top 1%, 5% and 10% of land area, AUC-PR and ROC AUC. Area-weight cells and disclose background sampling, denominators and regional performance.
- Precompute global inference, SHAP values, uncertainties and embeddings offline. Target under 50 ms for globe interactions. Use live FastAPI queries for polygon aggregation, SHAP breakdowns and FAISS similarity. Version models, folds and outputs with input manifests and validate index-to-cell alignment.

## Geographic contract v2 · Phases 2–3

`pipeline/build_grid.py` enumerates every H3-R4 index from the resolution-zero parents. Keep a cell when its H3 center latitude is at least −60° and its polygon intersects Natural Earth 1:10m land or minor islands. This is an intersection mask, so some centers are offshore. Densify spherical edges into four great-circle segments and split at the antimeridian before plane overlays. The land denominator in the manifest is the union within this mask on the H3 authalic sphere. The sum of whole-cell areas includes water. Use clipped land area for every ranked budget, with the same mask in numerator and denominator.

`data/processed/grid_h3_r4.parquet` has one row per cell sorted by `h3_index` (string). `lat`, `lon` and whole-cell `area_km2` are float64 from H3. The added float64 `land_area_km2` equals whole area inland. For cells intersecting the coast, overlay the Natural Earth union in spherical cylindrical equal-area coordinates on the H3 authalic sphere. Use Richardson refinement of the great-circle edges with 64 and 128 segments per edge, increasing to 512 and 1,024 for intersections below 1 km². Require positive area no greater than the whole cell. Reject a grid whose summed land area differs from the independently computed union by over 0.001 km². No global rescaling is applied.

`country_iso3`, `country_name` and `continent` are nullable strings from Natural Earth admin 0. Assign by center containment, falling back to largest equal-area intersection when offshore, with ties resolved by later source row. Missing ISO codes remain null. Use the same policy for US admin 1 states. `spatial_block_id` is the string H3-R1 parent, fixed before any label join.

`holdout_region` is a mutually exclusive nullable string. Every site in a cell inherits that cell's mask, even on borders. Ignore the Phase 1 navigation region for evaluation. Apply any Phase 3 exclusion buffers outside the held-out cells and version them separately.

| Holdout | Natural Earth selector |
| --- | --- |
| `chile` | CHL |
| `peru` | PER |
| `indonesia_sw_pacific` | IDN, PNG, PHL, SLB, FJI, TLS, VUT |
| `sw_usa` | USA with US-AZ, US-NM, US-NV, US-UT, US-CA or US-CO |
| `tethyan_belt` | TUR, IRN, ARM, AZE, GEO, GRC, BGR, ROU, SRB, MKD, BIH, PAK, AFG |
| null | All remaining cells |

### Feature snapshot v1

`data/processed/features_h3_r4.parquet` has the identical sorted string key and row order. Geography and geoscience are shared across minerals. Attach `mineral_id` when joining observations or creating predictions. Only the post-build diagnostic step reads the selected mineral's observations. No site identifier, label, navigation region or assay enters feature generation.

Measurements and coverage use float32 unless marked otherwise. Braces below enumerate suffix alternatives. Exact column names, types, source versions and units are machine-readable in `data/provenance/features_h3_r4.json`.

| Group | Fields and interpretation |
| --- | --- |
| Tectonics | `tect_dist_{boundary,convergent,divergent,transform,orogen,volcano}_km`, `tect_in_orogen` (int8), `tect_boundary_density_250km` (int32), `tect_plate_code` (nullable string). Use present-day PB2002 classified steps and Smithsonian GVP Holocene and Pleistocene volcanoes. |
| Geology | `geo_dominant_lith`, `geo_dominant_rock_class`, `geo_map_color_hex` (nullable strings), `geo_frac_{plutonic,volcanic,igneous,sedimentary,metamorphic,unconsolidated}`, `geo_neighbor_frac_igneous`, `geo_age_{min,max,mid,log}_ma`, `geo_unit_diversity` (int16). Use Macrostrat carto units at zoom 4. |
| Terrain | `topo_elev_{mean,std,min,max}_m`, `topo_relief_m`, `topo_slope_mean_deg`, `topo_tri` (m). NOAA ETOPO 2022 surface at 60 arc-seconds. |
| Magnetics | `geophys_mag_{mean,std,abs_max}_nt` and `geophys_mag_grad_mean` (nT/km). NOAA EMAG2v3 upward continued to 4 km, 2 arc-minutes. |
| Gravity | `geophys_grav_bouguer_{mean,std}_mgal`, `geophys_grav_freeair_mean_mgal`, `geophys_grav_grad_mean` (Bouguer mGal/km). BGI WGM2012 2 arc-minute native grid nodes. |
| Exploration bias | `bias_dist_coast_km`, `bias_dist_city_km` (Natural Earth coastline and populated places), `bias_abs_lat`, `bias_geology_unit_density` (int32 distinct mapped polygon IDs in cell and one ring), `bias_unconsolidated_cover` (surface fraction alias). Reserve these for exploration effort and bias diagnostics. Avoid using the same cover variable twice. |
| Coverage | `cov_{geology,surface_map,lithology,geologic_age,topography,magnetic,gravity,freeair}` are fractions in [0,1]. Keep them separate from measured values for observation support and uncertainty. Null measurements must survive storage and joins. |

**Vectors.** Compute spherical haversine distances from centers to points or curve vertices spaced at most 2 km. Use PB2002 CCB, OCB and SUB for convergence, CRB and OSR for divergence, and CTF and OTF for transforms. Density counts unique densified vertices within 250 km across all types. Distance to an orogen is zero inside it. Preserve `NA` as the North America plate code. Only the Phase 4 display export `data/processed/tectonic_boundaries.geojson` is simplified at 0.05°. Its `boundary_type` property supports convergent, divergent, transform and other.

**Mapped surface.** Clip tile buffers, remove polygon overlaps in favor of smaller clipped units and intersect in spherical equal-area coordinates. Fractions normalize by classifiable area. Igneous sums plutonic and volcanic fractions. Mixed units use the leading recognized descriptor. Dominant color comes from the largest mapped legend by area. Ages are area-weighted younger and older bounds in Ma, their midpoint and log1p of the midpoint. Diversity counts distinct source and legend pairs over the center and its first ring. Neighbor igneous fraction averages classifiable neighbors only, excluding the center. No mapped center means no geological attributes.

`cov_surface_map` counts mapped units with a usable age or lithology, `cov_lithology` counts classifiable area and `cov_geologic_age` counts valid paired age bounds. `cov_geology` estimates mapped bedrock by excluding inferred unconsolidated cover from classifiable area. Each denominator is the full cell. A cell mapped solely as surficial deposits has no mapped bedrock but retains measured surface attributes. The cover proxy includes Quaternary generic and clastic sediments. These generalized polygons do not establish subsurface composition or cover thickness.

**Raster support.** Aggregate native samples within the full H3 footprint, including coastal water. Weight samples equally, use population standard deviations and store valid/total pixel fractions by modality. Keep missing samples masked, including EMAG2 code 999 and the 99999 nT sentinel. Centered differences require a valid center and four neighbors. Read a halo across processing stripes, wrap longitude and multiply east–west distances by cos(latitude). Slope is atan of gradient in m/m converted to degrees. Riley TRI uses the root sum of eight squared elevation differences, requiring the entire 3×3 stencil. A gradient can be null even with some valid center samples.

**Rebuilds.** Run the grid first, followed by `pipeline/build_features.py`. The `--only` option accepts one or more of `tectonics accessibility geology topography magnetic gravity` and refreshes individual caches. Run without `--only` to assemble and audit the complete snapshot. `--force` recomputes from verified raw files. Hashes of the grid, stage code, lockfile, sources and cached outputs guard reuse under `data/raw/feature_stages/`. All stages must preserve the identical ordered H3 key. Raw downloads and derived scratch rasters stay in gitignored `data/raw/`. Retain the published Parquet, GeoJSON and manifest together. Review source permissions before operational use, especially [BGI's academic-purpose notice for WGM2012](https://bgi.obs-mip.fr/grids-and-models-2/).

## Phase 3 · copper model contract v1

Run `uv run --project pipeline pipeline/train_copper.py` after the geographic and feature builds. The trainer checks the published source hashes, grid order, land denominator and site join before fitting. Keep the weighted ensemble as the specified primary model and report all controls, even when they outperform it. Do not use the five blind evaluations for model selection.

### Targets and permitted inputs

Join each mineral's observations to the canonical R4 key. `site_count` includes all USGS records. `deposit_count` counts the Phase 1 inferred status `deposit` (both grade and tonnage reported). Economic viability remains unverified. `y_site` and `y_deposit` indicate whether the respective count is positive. Train on `y_site` once per cell. Zeros represent unlabeled background. Use all four targets for evaluation.

The ordered allowlist `pipeline/ml/features.py` defines `porphyry-copper-v1`. The 37 geological attributes cover eight tectonic measurements, fourteen geology and age descriptors, seven terrain metrics and eight magnetic and gravity metrics. Each split encodes the same published geology vocabulary with 35 numeric, 11 lithology and 5 rock-class columns. Missing or unknown categories remain missing across the entire dummy group. XGBoost handles NaNs natively. No coordinate, plate code, geographic identifier, display metadata, label, coverage flag or bias field may enter this matrix. Correlated geologic variables and patterns of missing measurements may still encode regional differences.

The separate observation model receives only `bias_dist_coast_km`, `bias_dist_city_km`, `bias_abs_lat` and `bias_geology_unit_density`. Apply log1p except to absolute latitude. The alias `bias_unconsolidated_cover` duplicates the physical predictor `geo_frac_unconsolidated` and stays out of propensity. Training medians, scaling and L2 logistic regression (strength 1) are refit independently within each split. Use the resulting training-positive estimates of P(observed site | bias covariates) to clip inverse weights to [5, 150], then divide by their positive-cell mean. Background weights equal one. Publish the held-out estimates separately. This proxy conflates exploration effort with true mineral occurrence and cannot identify detection probability on its own.

### Evaluation boundaries and estimators

- Use seed 73129. Block boundaries are geographic and immutable. Assign entire H3-R1 blocks to five folds in descending occupied-cell count, seeding ties and balancing positive and total cell counts. Only this stratification uses observed counts. Each global prediction uses eight models trained without its entire block. Compute pooled metrics by ranking all out-of-block scores together, retaining individual fold metrics.
- In each outer training set, validate the fixed six-to-one sampling ratio on three inner grouped folds after excluding all five blind regions and all their buffers. Use fresh propensity fits and eight bags per inner split. The ratio and other hyperparameters are fixed before evaluation.
- Independently refit five blind ensembles. For region R exclude every member of R and each nonmember whose center is at most 150 km from any R center, using spherical haversine distance with radius 6,371.007180918475 km. Use all eligible world cells outside this exclusion. Predict and rank only R. The buffer has no role in evaluation. The global cross-validation scores and SHAP values are not blind-region estimates.
- Adapt [Mordelet and Vert's PU bagging](https://arxiv.org/abs/1010.0772) to XGBoost. Each bag uses all positive training cells and a uniform sample without replacement of six times as many unlabeled cells. Pair weighted and unweighted bags using identical rows and seeds. All XGBoost variants use histogram trees, 96 rounds, depth 4, learning rate 0.07, minimum child weight 6, row and column sampling 0.85 and 0.8, L1 0.2 and L2 4. The naive control trains on the complete split without weighting. The logistic control uses fold-local median imputation, standardization and L2 regularization.
- Sort scores descending with ascending H3 key to break ties. Divide the inclusive cumulative clipped land area by total evaluation land area. A budget accepts the longest prefix of whole cells whose cumulative share fits it. Record realized area and lift (recall / requested area fraction). High-is-good percentile equals 100 minus cumulative area percent. A Phase 5 “top X%” label uses `top_area_pct`, not the percentile. PR AUC uses average precision. Publish equal-cell and secondary clipped-area-weighted ROC AUC and average precision for both binary targets.

### Scores, uncertainty and TreeSHAP

The mean of the eight classifier probabilities is a relative prospectivity score. PU subsampling changes class prevalence, so it is not a calibrated probability of a deposit. Percentile tiers begin at 60 (Moderate), 85 (High) and 95 (Very High), with Low below 60.

Use the population standard deviation of the eight held-out probabilities as model disagreement. The data gap is the mean of one minus coverage across `cov_geology`, `cov_lithology`, `cov_geologic_age`, `cov_magnetic` and `cov_gravity`. Compute `uncertainty_score = 0.60 × min(std / 0.10, 1) + 0.40 × data_gap`. Low covers [0, 0.20), Moderate [0.20, 0.40) and High [0.40, 1]. These thresholds are fixed communication conventions. The score is a diagnostic and has no confidence-interval interpretation.

Use exact native TreeSHAP contributions with `pred_contribs=True` and `approx_contribs=False` on held-out rows only. Average contributions and base values over the same eight models. Sum dummy contributions back to each source attribute, then sum features into six domains. The base plus either set of sums must reproduce the **mean raw margin** within 0.0001. In general the logit of the mean probability differs from the mean margin. Rank global drivers by mean absolute source-feature contribution across all cells. Signed associations describe this model and carry no causal interpretation.

### Versioned outputs

All three Parquet files contain string `h3_index` and `mineral_id`. The two global files preserve grid order. Both prediction tables retain the two int32 counts, two int8 targets, float32 `exploration_propensity` and three float32 control scores prefixed with `score_`. These outputs are never reintroduced as training features.

| Path under `data/` | Contents |
| --- | --- |
| `processed/predictions_copper.parquet` | Int8 `spatial_fold`, float32 `prospectivity_score`, `prospectivity_percentile`, `mean_oob_margin`, `uncertainty_ensemble_std`, `uncertainty_data_gap`, `uncertainty_score` and string `prospectivity_tier`, `uncertainty_tier`. |
| `processed/shap_copper.parquet` | Float32 `shap_base_value`, 37 `shap_<feature>` fields and six `shap_domain_{tectonics,geology,age,topography,magnetics,gravity}` fields. |
| `processed/feature_metadata.json` | Geological field names mapped to labels, domains, units and descriptions. Shared display dictionary, version bound by the model manifest. |
| `processed/blind_predictions_copper.parquet` | Grid subsequence for non-null `holdout_region`, float32 `blind_score` and `blind_uncertainty_std`, float64 `blind_area_percentile` and `top_area_pct`, 1-based int32 `blind_rank` and boolean `in_top_{1,5,10,20}pct`. |
| `processed/blind_metrics_copper.json` | Per-region membership and buffer counts, all four model comparisons, 101-point curves, hits, recall, lift, discrimination and per-site ranks. |
| `processed/models_copper.zip` | Primary global and blind boosters in UBJSON. Split train/test and actual bag input positions are little-endian uint32 arrays indexing the hash-bound sorted grid. |
| `provenance/model_xgb_copper.json` | Input, code, dependency, membership, model and artifact hashes, seeds, transforms, parameters, thresholds, ablations, SHAP checks and rankings. The trainer stages outputs and replaces this manifest last. |

## Phase 4 · interactive map and analysis contract

### Hybrid rendering

`pipeline/build_layers.py` consumes the hash-verified geographic, feature and prediction snapshots, plus the same Natural Earth land and minor islands used by the grid. Run it after training and before starting the API. The output directory is `data/processed/layers/`. The manifest `data/provenance/layers_<mineral_id>.json` records input, code and output digests, source metadata, raster dimensions, display ramps and coverage.

All ten images are north-up 3,600 × 1,800 RGBA8 equirectangular PNGs spanning longitudes −180° to 180° and latitudes −90° to 90°. The exact H3-R4 address at each land pixel center selects its value. Coastline opacity uses a 3 × 3 sample mask. Ocean centers, latitudes below −60°, absent grid cells and null values stay transparent. The 0.1° raster is an overview. At high zoom or on narrow islands, use the canonical analysis response for geometry and quantitative values.

| Raster family | Source and scale |
| --- | --- |
| `<mineral_id>_prospectivity_{weighted_pu,pu,naive,logistic}` | Rank the four respective scores independently by the Phase 3 clipped-land rule. Opacity increases toward the highest ranks. |
| `<mineral_id>_uncertainty_{combined,epistemic,data_gap}` | Primary composite, ensemble standard deviation and mean missing fraction. The disagreement color scale saturates at 0.10. |
| `geology_{lithology,age,igneous}` | Dominant Macrostrat map-unit color, with rock-class fallback if available, log1p rock age with legend in Ma, and percent igneous fraction. Lithology swatches are examples. Colors vary by source map. |

`frontend/components/Globe.tsx` keeps one Cesium viewer alive. `frontend/lib/overlays.ts` drapes one active `SingleTileImageryProvider` raster between satellite imagery and the reference labels. Desktop preloads images sequentially after the initial render. Compact screens load on demand and keep up to three raster layers. Changes set imagery alpha (default 72%) and request a render. The USGS point collection can be hidden independently. PB2002 boundaries are fetched on demand, subdivided along arcs and colored by class in a `PolylineCollection`.

`frontend/lib/selection.ts` highlights one H3 footprint from returned longitude/latitude vertices and builds two indexed primitives for a region, one for fills and one for edges. Earth-fixed triangle fans support pentagons and dateline cells. No per-cell entity layer is built across the globe. Drawing takes precedence over point picking. Click to add a vertex, Backspace to undo, Finish, Enter or double-click to submit, and Escape to cancel. `frontend/lib/use-analysis.ts` cancels superseded requests. A target opens the point report with a return path to the polygon. Inspect AI Cell Analysis links a USGS record to the same cell report. The historical timeline filters markers only. Analysis always uses the complete published snapshot.

### API and storage

Every new read passes through `DataStore`. DuckDB loads aligned arrays at startup, keyed by H3 string and mineral, with a shared Shapely STRtree for land footprints and a site lookup by cell. Validate hashes and allowlisted layer names before serving. PostGIS uses indexed SQL intersections and the same analytical reductions. Restart the API after publishing new files. The Next.js same-origin API route handles GET and POST. The default CORS origins are localhost and 127.0.0.1 on port 3000, with JSON Content-Type permitted.

| Method and route | Contract |
| --- | --- |
| `GET /api/layers/catalog` | Mineral-scoped list of ten rasters and one tectonic vector layer, URLs, ordered legend stops, units, descriptions, model keys and global validation summary. |
| `GET /api/layers/raster/{layer_id}` | Stream the exact approved PNG with one-hour public caching. Unknown IDs return 404. |
| `GET /api/layers/tectonics` | Shared PB2002 GeoJSON with gzip negotiation and one-hour public caching. |
| `GET /api/analyze/point?lat=…&lon=…` | Resolve the requested coordinate at H3-R4. Outside the grid return HTTP 200 with `on_land=false`. Otherwise return cell center, exact boundary, clipped area, administrative fields, all model scores and ranks, selected tier, observation propensity, uncertainty, coverage, physical profile, primary margin and explanation, local records and neighboring count. A coastal cell can include water. |
| `POST /api/analyze/polygon` | JSON object with `mineral`, `model` and `coordinates` as [longitude, latitude] pairs. Return regional summaries, eight highest-scoring targets and compact ranked outlines. |

Mineral defaults to `copper`. A query mineral and body mineral must agree. The four analysis model keys are `xgb_pu_bias_aware` (default), `xgb_pu_unweighted`, `xgb_naive` and `logistic_baseline`. Model changes rerank both reports. TreeSHAP and uncertainty come exclusively from the primary weighted ensemble. The response identifies both source models. Sort the six domains and six largest source-feature impacts by absolute signed contribution. For regions, aggregate signed contributions by land area before sorting. Numeric values average over their nonmissing support. Categorical values use the area mode.

Polygon coordinates must be finite, in range, with 3–512 positions and at least three distinct vertices. Reject invalid rings, zero area, spans over 180°, no intersected land cells or more than 5,000 land cells with HTTP 422. Split antimeridian-crossing requests before submission. Selection intersects the drawn polygon with H3 boundary polygons in longitude/latitude. Include the entire mapped land area and all documented sites of each touched cell, including cells only partly inside the drawing. Regional land totals can therefore exceed the drawn area. The report uses clipped-land-weighted mean scores, percentiles, uncertainty, coverage and tier shares. P90 uses equal cells. Country counts use the ten most frequent assigned countries. Target ties use ascending H3 key. At most 1,000 highest-ranked outlines are returned with `cells_truncated` indicating a cap. All statistics use the full selection. “Unexplored Ground” means no site in the USGS snapshot. No inference about past exploration effort or mineral absence follows from that label.

## Phase 5 · Blind Discovery Challenge contract v1

### Serving the held-out results

The challenge reads the Phase 3 leave-region-out runs. No training, global raster sampling or global model inference is part of a blind request. FastAPI delegates to typed `DataStore.blind_summary` and `DataStore.blind_region` methods. Both storage adapters materialize the same verified analytical arrays and ranking tables once per app lifespan.

The store verifies the mineral and the SHA-256s of `blind_predictions_<mineral_id>.parquet`, `blind_metrics_<mineral_id>.json` and `models_<mineral_id>.zip` against `model_xgb_<mineral_id>.json`. It checks holdout membership, labels, site counts and evaluation metadata against the canonical grid and model snapshot. The buffer is the complement of the archived training and test rows for that region. Validate row hashes, disjointness, test membership and buffer totals before serving. This preserves the actual 150 km training exclusion at every border.

| GET route | Response |
| --- | --- |
| `/api/blind/summary` | Mineral, model, uncertainty source, buffer distance, method note and five regional summaries. Each includes label, centroid, bounding box, split counts and areas, discrimination and capture at 1%, 5%, 10% and 20% of clipped regional land. Pooled counts, recall and lift sum hits at the same requested budget in each region. |
| `/api/blind/region/{region_id}` | Active regional summary, 101 curve points, the four model comparisons and curves, ranked H3 cells with exact [longitude, latitude] boundaries, withheld site records and a buffer preview with boundaries and counts. |

Both routes default to `?mineral=copper&model=xgb_pu_bias_aware` and accept all Phase 4 model keys. The five region IDs are the geographic contract's holdout values. Unknown regions or unavailable minerals return 404. Invalid model names return 422. Bounding boxes use west, south, east, north. West greater than east indicates a dateline crossing.

Build and cache all 20 model–region combinations from the verified held-out scores at startup. Use the Phase 3 whole-cell ranking policy within each region. A stable descending sort on ascending H3 keys resolves ties. Sum float64 clipped areas in rank order, including the current cell. `top_area_pct` is the cumulative share in percent. A smaller value indicates earlier recovery. `blind_area_percentile` is its complement. Site rows inherit their cell's score and rank and sort by `top_area_pct`, `blind_rank`, then `deposit_id`. The top-budget flags use unrounded shares. Pooled realized area weights each region by its clipped land area. Pooled recall divides total hits by total eligible observations. Lift divides recall by the requested budget fraction.

### Blind map and reveal

- Entering the mode clears active analysis, sketch and site selection, suppresses shared site markers, labels, search, normal map picking and global overlays, and frames Chile by default. Each region starts with discoveries hidden. Only experimental counts, scores and ranks appear in the initial challenge. The summary is a deliberate opt-in to aggregate outcomes. The client receives site data before reveal, so this is visual concealment, not an access-control mechanism.
- Reuse the Cesium viewer. Draw the complete active region in two indexed primitive meshes for fills and edges. Draw the optional exclusion buffer in a second translucent steel-blue mesh pair with dashed edges. No per-cell entities. Colors distinguish the first 1%, next 4%, next 5%, next 10% and remainder. The budget filter includes only whole cells meeting the selected threshold. All Land displays all cells and uses 10% to classify revealed markers by default.
- Reveal sites in rank order over 2.2 seconds, or immediately for reduced motion. An independent point collection uses emerald and turquoise for recoveries and muted blue-gray for misses, including sites outside the highlighted land. All four recovery cards count the visible prefix. The population toggle filters markers, cards, list and chart, keeping the same land ranking. “Confirmed Deposits” selects Phase 1 `status == "deposit"`. This is a grade-and-tonnage reporting proxy. Economic viability remains unverified.
- The SVG plots recall against requested land budget, with actual whole-cell area in its tooltip. The diagonal is random search. The secondary curve is unweighted PU for the primary or logistic model and logistic for the other two. ROC AUC and average precision use the corresponding occupied-cell target. Caveats about differences in intra-arc contrast apply across the five regions.
- Pick visible markers by screen proximity and intersect the geographic click with the active H3 rings in a local tangent plane. A pre-reveal cell card hides local site information. Only the primary blind ensemble has a stored standard deviation, labeled accordingly for every model. Switch to Global Analysis exits the experiment and opens the separate global out-of-block primary TreeSHAP report. Those contributions cannot explain a blind ranking.
- The browser cache is keyed by mineral, model and region. Abort stale fetches and cancel animation frames on exit. Release blind meshes, buffer, selected outline and discovery points, then restore the requested mode and camera target.

## Multimodal models and similarity v2 · Phases 6–7

### Physical inputs and reproducibility

`pipeline/train_embeddings.py` verifies the published Phase 2 and Phase 3 inputs before running. `pipeline/ml/patches.py` uses each H3 center only to locate measurements on a north-up 9 × 9 tangent grid. Spherical forward geodesics place samples 12.5 km apart across a 100 km square with longitude wrap. Read native pixels of ETOPO 2022 surface elevation, slope from adjacent ETOPO samples, EMAG2v3 at 4 km, WGM2012 Bouguer and free-air gravity. Preserve the original registration, including WGM gridline offsets, and missing values. Coastal pixels can include water. `data/raw/patches_h3_r4.npy` is a float32 array ordered by grid row, band, north-to-south row and west-to-east column. A JSON sidecar binds the cache to source and converter hashes, registration, shape, grid order, code and array digest.

The supervised network uses `SpatialPatchEncoder` (24-channel stride-2 convolution, a two-layer residual block and a 96-dimensional readout of full and central activations) and `TabularGeoEncoder` (96-wide residual MLP, LayerNorm, SiLU and dropout). The ordered Phase 3 allowlist yields 35 numeric and 16 fixed one-hot columns. Fit finite-value means and population standard deviations independently on each training partition. Scale observed values, clip at ±6 standard deviations and set missing standardized measurements to zero. Append five spatial validity planes and 51 tabular missingness flags. The encoders receive no coordinate, identifier, administrative unit, plate code, fold, label, bias or coverage column. Missingness patterns and the physical inputs themselves can still correlate with geography and survey effort.

The PyTorch worker uses CPU, four threads, deterministic algorithms, batch size 512, gradient norm cap 5 and 15 epochs of AdamW with weight decay 0.02 and cosine learning-rate decay from 0.002 to 0.0001. The macOS arm64 FAISS and PyTorch wheels bundle separate OpenMP libraries. A spawned training worker keeps their runtimes in different processes. `pipeline/locks/phase3.uv.lock` retains the exact lockfile used for the published Phase 3 model. The current lock includes the neural, vector and PostgreSQL loader dependencies.

### Model 2 · supervised benchmark

`MultimodalGeoNet` concatenates the two encoders' outputs into a 64-hidden-unit classification head with dropout 0.2. Initialize a fresh model for each of the five spatial folds and five independent regional exclusions. Compare regenerated fold and 150 km buffer masks to the archived Phase 3 train and test positions and hashes before fitting. Reuse the split seeds, training-only logistic observation weighting and clipped positive weights. Each epoch uses every positive and a fresh uniform 6:1 unlabeled sample without replacement in weighted binary cross-entropy. The four bias fields affect training weights only. Evaluate held-out scores using the same clipped-land ranking, curves, ROC AUC and average precision for sites and deposit-status records. The neural benchmark does not replace the primary PU model, global overlays or TreeSHAP explanations.

### Model 3 · cross-modal retrieval

`ContrastiveGeoEncoder` trains independently on all paired land observations using seed 60317 and symmetric InfoNCE at temperature 0.07. The aligned pair is the positive in each direction, with other batch rows as negatives. The tabular branch applies mild feature dropout. Softplus projections produce nonnegative 64-vectors. Normalize each branch, average the two views and normalize again. The Phase 7 encoder uses the disjoint input contract below. Only the historical Phase 6 experiment supplied terrain and geophysical summaries to both branches. This is a transductive index of the observed world. Deposit labels enter only the subsequent retrieval audit.

Use a shared FAISS `IndexFlatIP` over the exact float32 vectors in canonical H3 order. The inner product is cosine similarity. The audit compares the first ten matches strictly beyond 500 km for each occupied cell to an independent cosine baseline using median-imputed, standardized and L2-normalized Phase 3 predictors. Lift uses the global occupied-cell fraction as its denominator. The coherence audit uses each land cell's single nearest match strictly beyond 1,500 km with finite-pair Pearson correlations. Distance alone does not ensure a continent change. The provenance separates distance-only landmark checks from matches additionally requiring a different mapped continent.

| Artifact under `data/` | Contract |
| --- | --- |
| `processed/embeddings_h3_r4.parquet` | String `h3_index`, fixed-size `embedding` list of 64 float32 values, one row per grid cell. |
| `processed/faiss_geology_h3_r4.index` | Exact inner-product index, FAISS position equals grid row position. |
| `processed/multimodal_predictions_copper.parquet` | Grid-aligned mineral and H3 keys, spatial fold, regional mask, global out-of-block `multimodal_score` and `blind_score` populated only in the five test regions. |
| `provenance/embeddings_copper.json` | Input, output, source, dependency and trained-parameter hashes, wheel tags, preprocessing statistics, seeds, losses, architecture, all five model benchmarks and retrieval audit. |

### Similarity serving and interface

`DuckDBParquetStore` verifies the mineral and upstream hashes at startup, reads physical Parquet row order and compares every vector against the reconstructed FAISS rows. Require finite unit vectors within 0.0001, correct width and every H3 key in order. Backend handlers use the typed `DataStore` interface. `PostGISStore` verifies every reconstructed vector against the ordered database embedding rows and checks the sidecar pin before loading. The geometry index is mineral-neutral. Observation, prospectivity and benchmark fields are scoped to `?mineral=copper` by default.

| GET route | Contract |
| --- | --- |
| `/api/similarity/cell/{h3_index}` | Reference cell, filter echo, ranked analogs, matching measurements, H3 outlines and country summary. |
| `/api/similarity/deposit/{deposit_id}` | Resolve the USGS record to its H3 cell and run the same search with the full query deposit attached. |
| `/api/similarity/compare?source_h3=…&target_h3=…` | Compare physical measurements, six domain profiles, agreement and primary TreeSHAP contributions. |
| `/api/analyze/point` | Existing land response plus optional `similar_environments` with three matches and the leading countries at 500 km. |
| `/api/models/benchmarks` | Global and five regional comparisons and retrieval diagnostics from the published provenance. |

Search defaults to 12 results, 500 km minimum great-circle distance and no country or occupancy exclusions. Allow 1–50 results and 0–15,000 km. Reject contradictory occupancy flags with 422 and missing cell or deposit keys with 404. Exclude the reference itself. Expand an exact FAISS prefix through ties and use full range search for sparse filters. Break cosine ties by ascending H3 key. The API distance floor is inclusive. Exclude Same Country compares mapped country names when the source has one. Country badges summarize up to 50 eligible neighbors, omitting unknown countries. The similarity percentile is the inclusive unfiltered global cosine CDF relative to the source, so it can change on swap. A cell without a documented USGS record is labeled unexplored only in this dataset.

For nine physical measures, compute empirical global mid-percentiles, reversing tectonic distances. The three smallest shared percentile gaps describe matching traits. The profile averages observed percentiles per domain. Agreement is 100 minus the mean absolute difference across measurements observed on both sides. Preserve unsupported values as null. Physical deltas are target minus source. The traits are descriptive. TreeSHAP explains the primary prospectivity margin separately from retrieval.

The seventh mode reuses the viewer, suppresses previous overlays and renders exact cell polygons with cyan reference, gold documented and emerald unrecorded markers. Elevated great-circle links use parabolic height and similarity-scaled opacity. Hover and selection highlight a link. A comparison isolates one connection and supports reversed orientation without inventing a reciprocal rank. Switching modes aborts requests, removes primitives and restores the previous view target. The search bar, five reference sites, site drawer, clicked cells and point-report links all enter the same workflow.

## Phase 7 · release contract

### Disjoint cross-modal training

The scientific comparison changes only the contrastive table view. Model 2 continues to use all 37 predictors and 9 × 9 patches, its original seeds, archived splits, training-only transforms and observation weights. The label-free Model 3 is fitted separately across the complete physical grid.

| View | Permitted inputs | Tensor presented to the encoder |
| --- | --- | --- |
| A · `SpatialPatchEncoder` | Elevation, slope, magnetic anomaly, Bouguer and free-air gravity | Five physical 9 × 9 windows followed by their five validity windows |
| B · `SurfaceGeologyTectonicEncoder` | Eight `tect_*` and fourteen `geo_*` fields selected exclusively from the 37-field physical allowlist | Twenty numeric and sixteen one-hot columns, plus 36 missingness flags |

Reject extra fields in the contrastive input, including any `topo_*` or `geophys_*` summaries and their null masks. View B cannot see a per-cell copy of View A. Both branches still observe related physical processes, and sampling or map boundaries may correlate with geology. The design removes direct feature duplication without promising statistical independence. Symmetric InfoNCE, the 64-dimensional normalized mean projection and FAISS cosine search retain the Phase 6 settings.

`data/provenance/history/embeddings_copper_v1.json` freezes the original experiment. The version 2 manifest's `comparison` object records the archive digest, whether the underlying data match, supervised Parquet identity, and retrieval, correlation and landmark diagnostics for both encoders and the raw control. Repeated builds always compare to the preserved Phase 6 run. The full input and artifact hashes remain authoritative. Never choose a branch or tune a model on the blind-region results.

### Snapshot publication and parity

Canonicalize the sorted mapping of relative file paths to lowercase SHA-256 digests as compact JSON and hash it for `snapshot_version`. Include nonhidden regular files below `data/processed` and `data/provenance`, including historical provenance. Keep transient output in hidden staging directories. Build in a separate checkout from the running deployment, validate and then publish the complete tree as an immutable release.

`backend/app/storage/source.py` separates snapshot reads from numerical operations. `snapshot.py` implements the shared analytical methods of `DataStore`. DuckDB uses ordered Parquet reads, an in-memory observation table and a Shapely index. PostGIS loads matching ordered SQL arrays and JSONB in one read-only repeatable-read transaction. Pooled SQL reads check their snapshot version in the same transaction as the query. Both use the same full-precision calculations, site labels, clipped land weights, model comparisons and FAISS search. Retain the layer images, plate GeoJSON, model archive and FAISS index as matching local sidecars.

`pipeline/sql/postgis_schema.sql` defines the dedicated `terrascope` namespace. Shared grid, physical features and embeddings join by H3 key. Deposits, primary and control predictions, SHAP, blind and multimodal predictions, and snapshot metadata retain mineral scope. Store point and polygon geometries in SRID 4326. Crossing grid cells use two equivalent short rings in `geom` and `geom_wrapped`. Query with parameterized WKB against both GiST indexes using `ST_Intersects`. Apply the same invalid-region and size checks as DuckDB.

`pipeline/load_postgis.py` verifies lineage, row order, mineral identity, layers, FAISS type, unit norms and vector equality before connecting. Serialize loaders with a transaction-level advisory lock. Create the extension and schema if necessary, replace only the loader-owned rows in dependency order, stream COPY batches, validate counts, analyze the tables and recheck the directory digest before commit. Any error rolls back the entire import. Use a dedicated destination. A change in generation requires restarting the API with compatible sidecars. Never mix prior in-memory scores with current database rows.

### Deployment and readiness

- `DATA_STORE_BACKEND` defaults to `duckdb`. For `postgis` supply `POSTGIS_DSN` via the runtime environment. Keep loader credentials separate from production read credentials.
- `GET /api/health` returns `status`, `ready`, `backend`, `database_ready`, `snapshot_version`, `minerals`, `deposit_count` and readiness flags for deposits, predictions, SHAP, blind, FAISS and layers. Return HTTP 503 on incomplete readiness with no-store caching. Corrupt or misaligned snapshots can also fail startup.
- `CORS_ORIGINS` overrides the comma-separated allowlist. A blank value disables direct cross-origin access. `PORT` defaults to 8000 for the backend module and image. The dynamic Next.js GET/POST handler in `frontend/app/api/[...path]/route.ts` resolves server-side `API_ORIGIN` at request time and forwards only the required headers. It does not forward cookies, client credentials or redirects.
- `backend/Dockerfile` builds separate non-root API and loader stages. `frontend/Dockerfile` enables standalone mode for Node 24, copies public Cesium runtime assets and runs as the Node user. Compose defaults to server-only loopback ports. The optional PostGIS profile waits for database health and a committed import. The checked-in Render Blueprint uses DuckDB. Hosting instructions and the data-use notice are in [README.md](README.md).

### Shareable views and guided scenarios

`frontend/lib/links.ts` validates and serializes the public mode keys `discoveries`, `timeline`, `ai`, `geology`, `uncertainty`, `blind` and `similar`. Restore after the catalog and sites are loaded, then use `history.replaceState` without adding navigation entries. Preserve the relevant model, holdout, site or H3 cell, comparison partner, layer, filters, timeline and land-budget controls. H3 links resolve a canonical center through the API. An arbitrary camera pose and unsaved polygon vertices are outside this link format. Blind links intentionally reopen before reveal.

The regular and blind headers offer Copy link and the guide. Clipboard writes require a supporting secure context, with a selectable fallback URL. The Tethyan unweighted blind run, high-ranked Andes cell and filtered Escondida search all use the same restoration path as external links. Esc dismisses the foremost UI or cancels drawing. Slash focuses the current search, including the ranked site list after a blind reveal.
