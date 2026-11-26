"""CLI integration tests across all skilltune subcommands."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "skilltune", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        timeout=30,
    )


def test_cli_compile_inspect_lint_audit_diff_validate(tmp_path: Path) -> None:
    dest = tmp_path / "out_incident"

    r_inspect = _cli("inspect", str(FIXTURES / "incident_sop.md"), "--json")
    assert r_inspect.returncode == 0
    insp_data = json.loads(r_inspect.stdout)
    assert insp_data["frontmatter"]["name"] == "incident-sop"

    r_compile = _cli(
        "compile",
        str(FIXTURES / "incident_sop.md"),
        "-o",
        str(dest),
        "--profile",
        "small-model",
        "--json",
    )
    assert r_compile.returncode == 0, r_compile.stdout + r_compile.stderr
    comp_data = json.loads(r_compile.stdout)
    assert comp_data["lint_report"]["passed"] is True
    assert comp_data["audit_report"]["passed"] is True

    r_lint = _cli("lint", str(dest), "--strict", "--json")
    assert r_lint.returncode == 0

    r_audit = _cli("audit", str(dest), "--fail-on", "medium", "--json")
    assert r_audit.returncode == 0

    r_diff = _cli("diff", str(FIXTURES / "incident_sop.md"), str(dest), "--json")
    assert r_diff.returncode == 0
    diff_data = json.loads(r_diff.stdout)
    assert diff_data["constraints_preserved_pct"] == 100.0

    bad_out = tmp_path / "bad_report.md"
    bad_out.write_text("# Wrong H1\n## Triage Summary\ncatastrophic\n", encoding="utf-8")
    r_val = _cli("validate", str(dest), str(bad_out), "--json")
    assert r_val.returncode == 1
    val_data = json.loads(r_val.stdout)
    assert val_data["passed"] is False
    assert val_data["failure_count"] >= 2


def test_cli_audit_fails_on_malicious_fixture() -> None:
    r_audit = _cli("audit", str(FIXTURES / "malicious_skill"), "--fail-on", "high")
    assert r_audit.returncode == 1
    assert "SEC_TROJAN_UNICODE" in r_audit.stdout
