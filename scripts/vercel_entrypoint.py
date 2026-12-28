"""FastAPI entrypoint copied to the root of the standalone Vercel project."""

import resource
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))
from app.main import app  # noqa: E402


@app.middleware("http")
async def log_health_memory(request, call_next):
    response = await call_next(request)
    if request.url.path == "/api/health":
        # Linux reports ru_maxrss in KiB. Keep diagnostics in function logs.
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        print(f"TerraScope peak RSS {peak} KiB", flush=True)
    return response
