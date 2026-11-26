#!/usr/bin/env python3
"""Build a standalone, zero-dependency executable zipapp archive (skilltune.pyz)."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import zipapp
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_PKG = REPO_ROOT / "src" / "skilltune"


def build_zipapp(output_path: Path) -> Path:
    """Package ``src/skilltune`` into an executable ``.pyz`` archive and smoke-test it."""
    if not SRC_PKG.is_dir():
        raise FileNotFoundError(f"Source package not found: {SRC_PKG}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        stage_dir = Path(tmp) / "app"
        pkg_dest = stage_dir / "skilltune"
        shutil.copytree(
            SRC_PKG,
            pkg_dest,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )
        zipapp.create_archive(
            source=stage_dir,
            target=output_path,
            interpreter="/usr/bin/env python3",
            main="skilltune.cli:main",
            compressed=True,
        )

    os.chmod(output_path, 0o755)

    proc = subprocess.run(
        [sys.executable, "-I", str(output_path), "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        timeout=20,
    )
    if proc.returncode != 0 or "skilltune " not in proc.stdout:
        raise RuntimeError(
            f"Zipapp smoke check failed ({proc.returncode}): {proc.stdout}{proc.stderr}"
        )
    return output_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone skilltune.pyz executable archive.")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=REPO_ROOT / "dist" / "skilltune.pyz",
        help="Destination path for built zipapp (default: dist/skilltune.pyz)",
    )
    args = parser.parse_args(argv)
    out = build_zipapp(args.output)
    print(f"Built executable zipapp: {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
