"""Release packaging, zipapp, version CLI, and workflow structure checks."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from skilltune import __version__

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_cli_version_flag_outputs_package_version() -> None:
    for flag in ("--version", "-V"):
        proc = subprocess.run(
            [sys.executable, "-m", "skilltune", flag],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=20,
        )
        assert proc.returncode == 0
        assert f"skilltune {__version__}" in proc.stdout


def test_changelog_and_license_and_py_typed_exist() -> None:
    assert (REPO_ROOT / "LICENSE").is_file()
    assert (REPO_ROOT / "src" / "skilltune" / "py.typed").is_file()
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{__version__}]" in changelog


def test_zipapp_builder_produces_isolated_working_binary(tmp_path: Path) -> None:
    builder = REPO_ROOT / "scripts" / "build_zipapp.py"
    zipapp_path = tmp_path / "skilltune.pyz"

    build_proc = subprocess.run(
        [sys.executable, str(builder), "--output", str(zipapp_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        timeout=30,
    )
    assert build_proc.returncode == 0, build_proc.stdout + build_proc.stderr
    assert zipapp_path.is_file()

    # Run standalone archive in isolated mode (-I) to scaffold and check a skill
    skill_dir = tmp_path / "zip-skill"
    r_init = subprocess.run(
        [sys.executable, "-I", str(zipapp_path), "init", str(skill_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        timeout=20,
    )
    assert r_init.returncode == 0, r_init.stdout + r_init.stderr

    r_check = subprocess.run(
        [sys.executable, "-I", str(zipapp_path), "check", str(skill_dir), "--strict"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        timeout=20,
    )
    assert r_check.returncode == 0, r_check.stdout + r_check.stderr


def test_github_workflows_present_with_least_privilege_and_smoke_checks() -> None:
    ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    rel_yml = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")

    assert "contents: read" in ci_yml
    assert "windows-latest" in ci_yml
    assert "macos-latest" in ci_yml
    assert "--no-deps dist/*.whl" in ci_yml
    assert "build_zipapp.py" in ci_yml

    assert "contents: read" in rel_yml
    assert "attest-build-provenance" in rel_yml
    assert "SHA256SUMS.txt" in rel_yml
    assert "--no-deps dist/*.whl" in rel_yml
    assert "gh-action-pypi-publish" in rel_yml
