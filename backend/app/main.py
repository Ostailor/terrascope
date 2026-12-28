import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BeforeValidator, Field

from app.models import (
    CellComparison,
    ModelBenchmarks,
    SimilarityFilters,
    SimilaritySearchResult,
    BlindRegion,
    BlindSummary,
    PRIMARY,
    Coordinates,
    Deposit,
    DepositCollection,
    Health,
    LayerCatalog,
    ModelKey,
    OutsideGrid,
    PointAnalysis,
    PolygonAnalysis,
    PolygonRequest,
    Region,
)
from app.storage.base import AnalysisUnavailable, DataStore, InvalidRegion
from app.storage.duckdb_store import DuckDBParquetStore
from app.storage.postgis_store import PostGISStore


def create_store() -> DataStore:
    backend = os.getenv("DATA_STORE_BACKEND", "duckdb").strip().lower()
    if backend == "duckdb":
        return DuckDBParquetStore()
    if backend == "postgis":
        return PostGISStore()
    raise ValueError(
        f"Unknown DATA_STORE_BACKEND: {backend!r}. Expected duckdb or postgis."
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    store = create_store()
    app.state.store = store
    try:
        yield
    finally:
        store.close()


def configure_cors(application: FastAPI) -> None:
    defaults = "http://localhost:3000,http://127.0.0.1:3000"
    origins = os.getenv("CORS_ORIGINS", defaults).split(",")
    application.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip().rstrip("/") for o in origins if o.strip()],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )


app = FastAPI(title="TerraScope", version="0.7.0", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=4)
configure_cors(app)


async def get_store(request: Request) -> DataStore:
    return request.app.state.store


Store = Annotated[DataStore, Depends(get_store)]


def loaded_mineral(store: Store, mineral: str = "copper") -> str:
    mineral_id = mineral.strip().lower()
    if mineral_id not in store.minerals:
        raise HTTPException(status_code=404, detail="Mineral not loaded")
    return mineral_id


Mineral = Annotated[str, Depends(loaded_mineral)]
Year = Annotated[int, Field(ge=-(2**31), le=2**31 - 1)]
MaxYear = Annotated[
    Year | None,
    BeforeValidator(lambda value: None if value == "" else value),
    Query(
        description="Inclusive discovery year cutoff. Omits undated sites when supplied."
    ),
]


@app.get("/api/health", responses={503: {"model": Health}})
def health(store: Store, response: Response) -> Health:
    """Report the active snapshot and reject traffic when any dependency is unavailable."""
    result = store.health()
    response.headers["Cache-Control"] = "no-store"
    if not result.ready:
        response.status_code = 503
    return result


@app.get("/api/deposits")
def list_deposits(
    store: Store,
    mineral: Mineral,
    max_year: MaxYear = None,
    region: str | None = None,
    status: str | None = None,
) -> DepositCollection:
    return store.list_deposits(mineral, max_year=max_year, region=region, status=status)


@app.get("/api/deposits/{deposit_id}")
def get_deposit(deposit_id: str, store: Store, mineral: Mineral) -> Deposit:
    deposit = store.get_deposit(mineral, deposit_id)
    if deposit is None:
        raise HTTPException(status_code=404, detail="Deposit not found")
    return deposit


@app.get("/api/regions")
def regions(store: Store, mineral: Mineral) -> list[Region]:
    return store.regions(mineral)


CACHE = {"Cache-Control": "public, max-age=3600"}


@app.exception_handler(AnalysisUnavailable)
async def analysis_unavailable(
    request: Request, exc: AnalysisUnavailable
) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.get("/api/layers/catalog")
def layers(store: Store, mineral: Mineral) -> LayerCatalog:
    return store.layer_catalog(mineral)


@app.get(
    "/api/layers/raster/{layer_id}",
    response_class=FileResponse,
    responses={200: {"content": {"image/png": {}}}},
)
def raster(store: Store, mineral: Mineral, layer_id: str) -> FileResponse:
    path = store.raster(mineral, layer_id)
    if path is None:
        raise HTTPException(status_code=404, detail="Unknown raster layer")
    # PNG data is already compressed, so bypass the JSON gzip middleware.
    return FileResponse(
        path, media_type="image/png", headers={**CACHE, "Content-Encoding": "identity"}
    )


@app.get(
    "/api/layers/tectonics",
    response_class=Response,
    responses={200: {"content": {"application/geo+json": {}}}},
)
def tectonics(store: Store, mineral: Mineral) -> Response:
    return Response(store.tectonics(), media_type="application/geo+json", headers=CACHE)


@app.get("/api/analyze/point")
def analyze_point(
    store: Store,
    mineral: Mineral,
    lat: Annotated[float, Query(ge=-90, le=90)],
    lon: Annotated[float, Query(ge=-180, le=180)],
    model: ModelKey = PRIMARY,
) -> PointAnalysis | OutsideGrid:
    return store.analyze_point(mineral, Coordinates(lat=lat, lon=lon), model)


@app.post("/api/analyze/polygon")
def analyze_polygon(
    store: Store, request: PolygonRequest, mineral: str | None = None
) -> PolygonAnalysis:
    if (
        mineral is not None
        and "mineral" in request.model_fields_set
        and mineral.strip().lower() != request.mineral.strip().lower()
    ):
        raise HTTPException(
            status_code=422, detail="Query and body specify different minerals."
        )
    mineral = loaded_mineral(store, request.mineral if mineral is None else mineral)
    try:
        return store.analyze_polygon(mineral, request.coordinates, request.model)
    except InvalidRegion as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get("/api/blind/summary")
def blind_summary(
    store: Store, mineral: Mineral, model: ModelKey = PRIMARY
) -> BlindSummary:
    return store.blind_summary(mineral, model)


@app.get("/api/blind/region/{region_id}")
def blind_region(
    store: Store, mineral: Mineral, region_id: str, model: ModelKey = PRIMARY
) -> BlindRegion:
    region = store.blind_region(mineral, region_id, model)
    if region is None:
        raise HTTPException(status_code=404, detail="Unknown blind region")
    return region


Filters = Annotated[SimilarityFilters, Query()]


def _validate_target(filters: SimilarityFilters) -> None:
    if filters.only_known_sites and filters.only_unexplored:
        raise HTTPException(
            status_code=422, detail="Choose either known sites or unexplored targets."
        )


@app.get("/api/similarity/cell/{h3_index}")
def similar_cell(
    store: Store, mineral: Mineral, h3_index: str, filters: Filters
) -> SimilaritySearchResult:
    _validate_target(filters)
    result = store.similar_cell(mineral, h3_index, filters)
    if result is None:
        raise HTTPException(status_code=404, detail="Cell outside the land grid")
    return result


@app.get("/api/similarity/deposit/{deposit_id}")
def similar_deposit(
    store: Store, mineral: Mineral, deposit_id: str, filters: Filters
) -> SimilaritySearchResult:
    _validate_target(filters)
    result = store.similar_deposit(mineral, deposit_id, filters)
    if result is None:
        raise HTTPException(status_code=404, detail="Deposit not found")
    return result


@app.get("/api/similarity/compare")
def compare_cells(
    store: Store, mineral: Mineral, source_h3: str, target_h3: str
) -> CellComparison:
    result = store.compare_cells(mineral, source_h3, target_h3)
    if result is None:
        raise HTTPException(status_code=404, detail="Cell outside the land grid")
    return result


@app.get("/api/models/benchmarks")
def model_benchmarks(store: Store, mineral: Mineral) -> ModelBenchmarks:
    return store.model_benchmarks(mineral)


def serve() -> None:
    """Run with the HTTP port assigned by the hosting platform."""
    import uvicorn

    port = int(os.getenv("PORT", "8000"))
    if not 1 <= port <= 65535:
        raise ValueError("PORT must be between 1 and 65535")
    uvicorn.run(app, host="0.0.0.0", port=port)


if __name__ == "__main__":
    serve()
