"""Stage a standalone FastAPI project from the current release in a new directory."""

import argparse
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INPUTS = (
    "backend/app",
    "backend/pyproject.toml",
    "backend/uv.lock",
    "data/processed",
    "data/provenance",
)


def export_api(directory: Path) -> str:
    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    with tempfile.TemporaryFile() as archive:
        subprocess.run(
            ["git", "archive", revision, "--", *INPUTS],
            cwd=ROOT,
            stdout=archive,
            check=True,
        )
        archive.seek(0)
        subprocess.run(["tar", "-xf", "-", "-C", directory], stdin=archive, check=True)
    return revision


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    directory = parser.parse_args().destination
    directory.mkdir()
    revision = export_api(directory)
    for name in ("pyproject.toml", "uv.lock"):
        (directory / "backend" / name).rename(directory / name)
    (directory / ".python-version").write_text("3.13\n")
    (directory / "index.py").write_bytes(
        (ROOT / "scripts" / "vercel_entrypoint.py").read_bytes()
    )
    print(f"Staged API at {revision[:12]} in {directory}")


if __name__ == "__main__":
    main()
