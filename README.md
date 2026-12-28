# TerraScope

**[Live Demo](https://terrascope-flax.vercel.app/)** · [Blind Discovery](https://terrascope-flax.vercel.app/?mode=blind&region=tethyan_belt&model=xgb_pu_unweighted) · [Andes AI Analysis](https://terrascope-flax.vercel.app/?mode=ai&h3=84b22e5ffffffff) · [Escondida Geology Search](https://terrascope-flax.vercel.app/?mode=similar&deposit=usgs-copper-6fe57a263c576b3f&min_distance_km=1500&only_unexplored=true)

**How much land would you have to search to rediscover a known copper district?** TerraScope ranks prospective ground on a 3D globe, hides discoveries for blind regional tests, and retrieves distant geological analogs. Every score, explanation and comparison resolves to a real H3 cell and a versioned data snapshot.

[Quickstart](#quickstart) · [Guided demo](#guided-demo) · [Results](#what-the-models-recovered) · [Architecture](ARCHITECTURE.md) · [Release evidence](PROGRESS.md#phase-7--complete) · [Hosting](#hosting)

![The Tethyan Belt after revealing the withheld deposits, with regional ranks, recovery by area and an interactive capture curve](docs/release/blind-reveal.png)

*With the Tethyan Belt and its 150 km buffer excluded from training, unweighted PU XGBoost recovered 47 of 102 deposit-status records in the highest-ranked 10% of the region's mapped land. That is 4.61 times the nominal area budget.*

## Guided demo

Use the live links above or choose **? → Guided Exploration Scenarios** in the app. The links below open a local instance after [quickstart](#quickstart). **Copy link** shares the current origin and selection.

1. [Blind Discovery · Tethyan Belt](http://localhost:3000/?mode=blind&region=tethyan_belt&model=xgb_pu_unweighted) — Inspect the ranked hexagons, set a search budget, then reveal actual discoveries. Toggle **Confirmed Deposits** to reproduce the example above. Shared challenges start hidden.
2. [Predict Anywhere · High-Potential Andes](http://localhost:3000/?mode=ai&h3=84b22e5ffffffff) — Inspect a Chilean cell in the 98.68th percentile with no USGS records. Check the signed TreeSHAP drivers and missing-data indicators before interpreting the score.
3. [Geology Search · Escondida](http://localhost:3000/?mode=similar&deposit=usgs-copper-6fe57a263c576b3f&min_distance_km=1500&only_unexplored=true) — Follow the arcs to cells at least 1,500 km away without recorded sites. **Compare** opens physical measurements, six domain profiles and global prospectivity explanations.

| [Inspect a cell](docs/release/phase7-1440-andes.png) | [Follow its analogs](docs/release/phase7-1440-escondida.png) |
| --- | --- |
| ![Andean cell analysis](docs/release/phase7-1440-andes.png) | ![Escondida geological analogs](docs/release/phase7-1440-escondida.png) |

Drag to rotate, scroll or pinch to zoom, and press **/** to search. **Esc** closes the active menu, report or drawing tool. The seven dock modes cover historical discoveries, the timeline, predictions, geology, uncertainty, blind evaluation and similarity. Use **Analyze Region** to draw a polygon and double-click to finish.

## What the models recovered

The published snapshot contains **2,393 USGS sites in 67 countries**, including 853 deposit-status records. The 82,850 H3-R4 cells cover 134.48 million km² of clipped land north of the Antarctic cutoff. No site coordinates were moved. Of these cells, 1,415 contain sites and 589 contain deposit-status records.

Every model used the same five spatial folds over 481 H3-R1 blocks and five independent leave-region-out runs. Each regional run excluded the entire holdout plus every other land-cell center within 150 km. Global ROC AUC and average precision (AP) use occupied cells. Regional AUC and AP average the five regions equally. Top-10% recovery counts individual sites or deposit records in whole cells that fit the **clipped land** budget.

| Model | Global AUC | Global AP | Global sites @10% | Mean blind AUC | Mean blind AP | Blind sites @10% | Blind deposits @10% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Logistic regression | 0.876 | 0.112 | 62.8% | 0.754 | 0.181 | 228 | 66 |
| Naive XGBoost | 0.910 | 0.161 | 72.5% | 0.803 | 0.222 | 300 | 112 |
| Unweighted PU XGBoost | 0.911 | 0.160 | 72.3% | 0.809 | 0.226 | 300 | 106 |
| Bias-aware PU XGBoost · primary | 0.898 | 0.129 | 66.0% | 0.776 | 0.196 | 280 | 90 |
| Multimodal PyTorch | 0.883 | 0.111 | 61.3% | 0.745 | 0.184 | 281 | 83 |

The five blind regions are Chile, Peru, the Tethyan Belt, Indonesia/SW Pacific and the southwestern US. Each ranks its own land. Summed over 1,001 sites and 371 deposit-status records, inverse weighting recovered **76 vs 64 sites** at 1% versus unweighted PU, then **280 vs 300** at 10%. The primary model was fixed in advance. Inspect the [full regional ablation](PROGRESS.md#prospectivity--same-spatial-experiments) or open **?** to change region and target.

### A controlled retrieval experiment

For each of 1,415 occupied cells, the audit asks how many of the ten nearest geological matches more than 500 km away also have a USGS record. The global occupied-cell rate is 1.71%. The audit evaluates historical co-occurrence, separate from the supervised blind tests.

| Representation | Occupied neighbors / 14,150 | Precision@10 | Lift |
| --- | ---: | ---: | ---: |
| Original contrastive encoder · overlapping inputs | 842 | 5.95% | 3.48× |
| Standardized 37-predictor cosine baseline | 1,382 | 9.77% | 5.72× |
| Released contrastive encoder · disjoint inputs | 1,416 | 10.01% | 5.86× |

The original encoder could learn elevation and gravity from both branches. The released version pairs geophysics and terrain patches with 22 surface-geology and tectonic attributes. Nearest-neighbor correlation beyond 1,500 km rose from 0.21 to 0.56 for convergent distance and 0.10 to 0.30 for igneous fraction. The advantage over the raw control was just 34 matches. No statistical superiority is implied. [Audit, code hashes and training lineage](data/provenance/embeddings_copper.json)

## Architecture

```mermaid
flowchart LR
  S[USGS and Earth observations] --> P[Offline ETL and H3 grid]
  P --> M[Spatial CV, blind runs, TreeSHAP and contrastive learning]
  M --> F[Parquet, JSON, PNG and GeoJSON]
  M --> I[64-D FAISS IndexFlatIP]
  F --> D[DuckDB default]
  F --> L[Transactional snapshot loader]
  L --> G[PostgreSQL 16 and PostGIS]
  D --> R[DataStore]
  G --> R
  I --> R
  R --> A[FastAPI]
  A --> N[Next.js same-origin proxy]
  N --> C[CesiumJS globe]
```

Offline inference keeps serving independent of training. The globe uses ten precomputed raster surfaces and batched geometry for exact selections. The API checks snapshot integrity at startup, keeps FAISS resident and computes region membership with Shapely or indexed PostGIS intersections. A polygon report sums the full clipped land of every touched cell. [API and schema contracts](ARCHITECTURE.md)

## Quickstart

The checked-in processed data and manifests are sufficient to serve the app. Both local and Docker paths use DuckDB by default. Use a WebGL 2 browser with network access for Esri satellite imagery. No API key is needed. For optional ion terrain and imagery, set the public, browser-scoped token in [frontend/.env.example](frontend/.env.example) via `frontend/.env.local` before building.

### Local

Use [uv](https://docs.astral.sh/uv/), Python 3.13, Node 24 and npm. From the repository root, open two terminals.

```sh
uv run --project backend --frozen uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

```sh
cd frontend
npm ci
npm run typecheck
npm run build
npm run start -- --hostname 127.0.0.1
```

Open [the globe](http://localhost:3000), [interactive API docs](http://127.0.0.1:8000/docs) or [readiness](http://localhost:3000/api/health). For development use `npm run dev` instead of build and start. The frontend server reads `API_ORIGIN` on each request. The backend also supports `cd backend && uv run python -m app.main` with `PORT` set by the environment.

### Docker Compose

Use a current Docker Compose v2 installation. Free ports 3000 and 8000 or override the published ports using [.env.example](.env.example).

```sh
docker compose up --build -d --wait
```

To run the bundled PostGIS stack, provide a strong `POSTGRES_PASSWORD` through the environment or an ignored `.env` file. Retain it for the named volume. The supplied PostGIS image uses linux/amd64, including emulation on Apple Silicon.

```sh
export DATA_STORE_BACKEND=postgis
docker compose --profile postgis up --build -d --wait --wait-timeout 300
```

The profile runs the snapshot loader before the API. Stop it with `docker compose --profile postgis down`. For an external database, provision PostgreSQL 16 with PostGIS and set `POSTGIS_DSN` before the following commands.

```sh
uv run --project pipeline pipeline/load_postgis.py --verify-only
uv run --project pipeline pipeline/load_postgis.py
DATA_STORE_BACKEND=postgis docker compose up --build -d --wait
```

**The loader replaces the contents of its dedicated `terrascope` tables in one transaction.** Use a dedicated database and back up any existing data before loading. Give the loader DDL and write access. Use a read-only runtime role with schema usage and table SELECT access for external production deployments. Keep the release's sidecars mounted or bundled and restart the API after loading a new version.

## Hosting

Before sharing a public link, review data redistribution and deployment permissions, particularly the WGM2012 notice below. The API has no built-in user authentication. Put an access-controlled HTTPS gateway in front of private deployments. CORS only determines which browser origins can read cross-origin responses.

### Live demo on Vercel Hobby

The personal demo runs at $0/month within [Hobby limits](https://vercel.com/docs/plans/hobby). Two projects serve the [FastAPI backend](https://terrascope-api-iota.vercel.app/api/health) and the [Next.js frontend](https://terrascope-flax.vercel.app/). The first API request after inactivity can take several seconds while DuckDB and FAISS load.

1. Create a FastAPI project and a Next.js project. Use `frontend` as the Next.js root and Node 24. Set the API project's production variables to `DATA_STORE_BACKEND=duckdb` and `CORS_ORIGINS` equal to the frontend HTTPS origin. Set the frontend's server-side `API_ORIGIN` to the API HTTPS origin. Omit trailing slashes and leave `NEXT_STANDALONE` unset.
2. From the repository root, stage the committed snapshot and deploy both projects. Replace the project names if deploying a fork. The API staging script preserves the snapshot paths and excludes raw downloads.

   ```sh
   work=$(mktemp -d)
   python3 scripts/stage_vercel_api.py "$work/api"
   mkdir "$work/web"
   git archive HEAD frontend | tar -xf - -C "$work/web"
   (cd "$work/api" && npx vercel deploy --project terrascope-api --prod --archive=tgz)
   (cd "$work/web" && npx vercel deploy --project terrascope --prod)
   ```

3. Check `/api/health` on both hosts for HTTP 200 and `ready: true`. The API logs peak process RSS in KiB on each health check.

### Hugging Face Docker Spaces

[CPU Basic](https://huggingface.co/docs/hub/spaces-overview) includes 16 GB RAM and 2 vCPUs at no hourly charge. Creating a Docker Space requires a paid plan, so this path only works with an eligible account. After signing in with write access, run `uv run scripts/deploy_hf_space.py --origin https://<frontend-host>` with the actual frontend origin. The helper publishes the API stage on port 7860. Verify readiness before switching Vercel's `API_ORIGIN` and redeploying the frontend.

### Render and Vercel

1. Make the full snapshot available with its manifests in an authorized Git repository. The [Render Blueprint](render.yaml) builds from the repository root with [backend/Dockerfile](backend/Dockerfile), serves DuckDB and uses `/api/health`. It selects the Standard plan, which can incur charges.
2. In Render, choose **New → Blueprint**, connect the repository and select the release branch. Set `CORS_ORIGINS` to your exact intended frontend HTTPS origin, or the comma-separated set of trusted origins. Verify `https://<api-host>/api/health` reports `ready: true`. [Render Blueprints](https://render.com/docs/infrastructure-as-code) · [Docker on Render](https://render.com/docs/docker)
3. In Vercel, import the same repository, set the root directory to `frontend/`, choose Next.js with Node 24, and set the server-side `API_ORIGIN` to `https://<api-host>` without a path. Keep the default npm install and build commands. The install hook copies the Cesium runtime. Leave `NEXT_STANDALONE` unset for Vercel. [Vercel monorepos](https://vercel.com/docs/monorepos) · [Environment variables](https://vercel.com/docs/environment-variables)
4. Deploy the frontend, reconcile the final hostname with the API allowlist and check `/api/health` through the frontend. Open a guided scenario, copy its URL and verify it in a second browser. Service credentials stay server-side.

For single-host deployment, bind the Compose frontend behind an HTTPS reverse proxy. Keep database and API ports private. The default loopback bindings support a proxy on the same host.

## Reproduce the results

Run in a separate checkout when serving a published snapshot. Refreshing the sources changes provenance timestamps and can invalidate downstream pins. The first run downloads several GB of real inputs into gitignored `data/raw/`. Inspect a changed upstream release before updating pins. The Phase 6 comparison manifest is preserved under `data/provenance/history/`.

```sh
uv sync --project pipeline --frozen
uv run --project pipeline pipeline/ingest_usgs_copper.py
uv run --project pipeline pipeline/build_grid.py
uv run --project pipeline pipeline/build_features.py
uv run --project pipeline pipeline/train_copper.py
uv run --project pipeline pipeline/build_layers.py
uv run --project pipeline pipeline/train_embeddings.py
uv run --project pipeline pipeline/load_postgis.py --verify-only
```

Run the full verification suite with a disposable loaded PostGIS DSN in `TERRASCOPE_TEST_POSTGIS_DSN` for live parity. Without it, the live database cases skip explicitly. Install Ruff on PATH or use `uvx ruff`.

```sh
uv run --project pipeline python -m unittest discover -s pipeline -v
uv run --project backend pytest backend/tests -ra
ruff check pipeline backend
(cd frontend && npm run typecheck && npm run build)
docker compose config --quiet
docker compose --profile postgis config --quiet
```

With both production servers running, use the [Chrome audit](frontend/scripts/release-check.js). It exercises all modes, scenarios, keyboard actions and link restoration. The result records HTTP and console errors. Local evidence is written under `output/playwright/`.

```sh
mkdir -p output/playwright
npx --yes @playwright/cli -s=release open about:blank --browser=chrome
for size in "1440 900" "1280 800" "390 844"
do
  npx --yes @playwright/cli -s=release resize ${size% *} ${size#* }
  npx --yes @playwright/cli -s=release run-code --filename=frontend/scripts/release-check.js
done
npx --yes @playwright/cli -s=release close
```

## Sources and limitations

- [Magnin et al., USGS 2025](https://doi.org/10.5066/P14CCESQ) supplies the coordinates. The release retains 2,393 sites after removing one duplicate. [Singer et al., USGS 2008](https://doi.org/10.3133/ofr20081155) supplies 197 conservatively matched discovery years (8.23%). [Observation manifest](data/provenance/usgs_copper.json)
- Site status follows the [USGS reporting convention](https://pubs.usgs.gov/sir/2010/5090/z/sir20105090z.pdf). Both grade and tonnage reported indicate a deposit, neither indicates a prospect, and partial reports remain unclassified. These categories do not establish economic viability. Unlabeled ground can be mineralized.
- [Natural Earth](https://www.naturalearthdata.com/), [PB2002](https://doi.org/10.1029/2001GC000252), [Smithsonian GVP](https://volcano.si.edu/database/webservices.cfm) and [Macrostrat](https://doi.org/10.1029/2018GC007467) provide geography, tectonics, volcanism and surface geology. Generalized map units and modern boundaries can differ from buried or ancient environments.
- [ETOPO 2022](https://doi.org/10.25921/fd45-gt74), [EMAG2v3](https://doi.org/10.7289/V5H70CVX) and [WGM2012](https://doi.org/10.18168/bgi.23) supply terrain and geophysics. **[BGI supplies WGM2012 for academic purposes](https://bgi.obs-mip.fr/grids-and-models-2/).** Confirm permission for other uses. Review separate imagery and map-source terms before redistribution. [Feature lineage](data/provenance/features_h3_r4.json) · [Layer lineage](data/provenance/layers_copper.json)
- [Positive-unlabeled bagging](https://arxiv.org/abs/1010.0772) changes class prevalence. Prospectivity is a ranking, not a calibrated discovery probability. TreeSHAP explains the primary global model's margin. Uncertainty combines model disagreement with data gaps. No model here measures resource size or commercial feasibility.
- Discovery effort varies by region. The [blind evaluations](data/processed/blind_metrics_copper.json) test geographic transfer with present-day features. They cannot establish an unbiased historical discovery rate. Area metrics use clipped land, and raster summaries can include coastal water.

## Extend to another mineral

1. Define the mineral system and a stable `mineral_id` such as `gold` or `lithium`. Ingest independently verified observations with source-specific assay units, status semantics and provenance. Keep the shared identity and coordinate columns and map `h3_r4` to the existing grid. Keep copper-specific assay fields null for other systems. Add separate analyte records and display metadata where needed.
2. Review the predictor vocabulary and validation regions for that deposit type. Version the new configuration and evaluation protocol before fitting. Fit mineral-specific labels, exploration propensity, predictions, SHAP, blind ranks and layers. Use the common geographic index only where its physical inputs and grid version are compatible.
3. Parameterize the copper-specific training entry points, audits, region masks and UI labels. Publish matching `_<mineral_id>` files with all hashes and benchmarks, then load both stores and test no cross-mineral mixing. Enable the selector only after validation. The current release ships copper only.

See [ARCHITECTURE.md](ARCHITECTURE.md) for storage contracts and [PROGRESS.md](PROGRESS.md) for the release audit.
