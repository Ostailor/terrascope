# /// script
# requires-python = ">=3.12"
# dependencies = ["huggingface_hub>=1,<3"]
# ///
"""Publish the committed API snapshot to the signed-in user's CPU Basic Docker Space."""

import argparse
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from huggingface_hub import HfApi
from huggingface_hub.errors import HfHubHTTPError

from stage_vercel_api import ROOT, export_api

CARD = """---
title: TerraScope API
sdk: docker
app_port: 7860
---

TerraScope serves the committed copper snapshot with DuckDB and FAISS.
See [the repository](https://github.com/Ostailor/terrascope) for provenance,
usage limits and the frontend. Readiness is available at `/api/health`.
"""


def stage(directory: Path) -> None:
    revision = export_api(directory)
    source = subprocess.check_output(
        ["git", "show", f"{revision}:backend/Dockerfile"], cwd=ROOT, text=True
    )
    base, rest = source.split("FROM uv AS loader-deps")
    _, api = rest.split("FROM snapshot AS api")
    if "ENV PORT=8000\nEXPOSE 8000" not in api:
        raise ValueError("Review the API port in backend/Dockerfile")
    dockerfile = (
        base.split("# Keep the database import")[0] + "FROM snapshot AS api" + api
    )
    dockerfile = dockerfile.replace(
        "ENV PORT=8000\nEXPOSE 8000", "ENV PORT=7860\nEXPOSE 7860"
    )
    (directory / "Dockerfile").write_text(dockerfile)
    (directory / "README.md").write_text(CARD)
    print(f"Staged API at {revision[:12]}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--origin", help="Exact HTTPS frontend origin, without a trailing slash"
    )
    parser.add_argument(
        "--cors-only", action="store_true", help="Only change the origin"
    )
    args = parser.parse_args()
    if args.cors_only and not args.origin:
        parser.error("--cors-only requires --origin")
    if args.origin:
        url = urlsplit(args.origin)
        if (
            not url.hostname
            or args.origin != f"https://{url.hostname}"
            or "*" in args.origin
        ):
            parser.error("Expected an HTTPS origin without a path")

    hub = HfApi()
    repo = f"{hub.whoami()['name']}/terrascope-api"
    with tempfile.TemporaryDirectory() as tmp:
        if not args.cors_only:
            stage(Path(tmp))
            try:
                hub.create_repo(
                    repo,
                    repo_type="space",
                    space_sdk="docker",
                    private=False,
                    exist_ok=True,
                )
            except HfHubHTTPError as exc:
                if exc.response is not None and exc.response.status_code == 402:
                    raise SystemExit(
                        "Docker Spaces require an eligible Hugging Face plan. No upgrade was made."
                    ) from None
                raise
        info = hub.space_info(repo)
        runtime = hub.get_space_runtime(repo)
        if (
            info.private
            or info.sdk != "docker"
            or any(
                hw and hw != "cpu-basic"
                for hw in (runtime.hardware, runtime.requested_hardware)
            )
        ):
            raise RuntimeError("Expected a public CPU Basic Docker Space")
        variables = hub.get_space_variables(repo)
        if (
            not args.cors_only
            and getattr(variables.get("DATA_STORE_BACKEND"), "value", None) != "duckdb"
        ):
            hub.add_space_variable(repo, key="DATA_STORE_BACKEND", value="duckdb")
        origin = args.origin or getattr(
            variables.get("CORS_ORIGINS"), "value", "http://localhost:3000"
        )
        if getattr(variables.get("CORS_ORIGINS"), "value", None) != origin:
            hub.add_space_variable(repo, key="CORS_ORIGINS", value=origin)
        if not args.cors_only:
            hub.upload_folder(
                repo_id=repo,
                repo_type="space",
                folder_path=tmp,
                commit_message="Deploy TerraScope API and copper snapshot",
            )
    print(f"https://huggingface.co/spaces/{repo}")


if __name__ == "__main__":
    main()
