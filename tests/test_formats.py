"""Tests for selectable compiled SKILL.md output formats (-F / --format)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from skilltune.cli import main as cli_main
from skilltune.compiler import compile_skill
from skilltune.models import OutputFormat, Profile

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_compile_all_four_output_formats_clean_lint_and_security(tmp_path: Path) -> None:
    src = FIXTURES / "bloated_playbook"

    res_hybrid = compile_skill(src, tmp_path / "out_hybrid", profile=Profile.SMALL_MODEL)
    md_hybrid = (tmp_path / "out_hybrid" / "SKILL.md").read_text(encoding="utf-8")
    assert res_hybrid.output_format == "hybrid-fsm"
    assert "<workflow_fsm>" in md_hybrid
    assert "```mermaid" in md_hybrid
    assert res_hybrid.lint_report is not None and res_hybrid.lint_report.error_count == 0
    assert res_hybrid.audit_report is not None and len(res_hybrid.audit_report.findings) == 0

    res_md = compile_skill(
        src,
        tmp_path / "out_md",
        profile=Profile.SMALL_MODEL,
        output_format=OutputFormat.MARKDOWN,
    )
    md_pure = (tmp_path / "out_md" / "SKILL.md").read_text(encoding="utf-8")
    assert res_md.output_format == "markdown"
    assert "## Security Boundary" in md_pure
    assert "## Workflow" in md_pure
    assert "## Constraints" in md_pure
    assert "## Verification Gate" in md_pure
    assert "<workflow_fsm>" not in md_pure
    assert "```mermaid" not in md_pure
    assert "<security_boundary>" not in md_pure
    assert res_md.lint_report is not None and res_md.lint_report.error_count == 0
    assert res_md.audit_report is not None and len(res_md.audit_report.findings) == 0
    assert res_md.diff_report is not None and res_md.diff_report.constraints_preserved_pct >= 95.0

    res_xml = compile_skill(
        src,
        tmp_path / "out_xml",
        profile=Profile.SMALL_MODEL,
        output_format=OutputFormat.XML,
    )
    md_xml = (tmp_path / "out_xml" / "SKILL.md").read_text(encoding="utf-8")
    assert res_xml.output_format == "xml"
    assert "<workflow>" in md_xml and "</workflow>" in md_xml
    assert "<step id=" in md_xml
    assert "```mermaid" not in md_xml
    assert res_xml.lint_report is not None and res_xml.lint_report.error_count == 0
    assert res_xml.audit_report is not None and len(res_xml.audit_report.findings) == 0

    res_yaml = compile_skill(
        src,
        tmp_path / "out_yaml",
        profile=Profile.SMALL_MODEL,
        output_format=OutputFormat.YAML_FSM,
    )
    md_yaml = (tmp_path / "out_yaml" / "SKILL.md").read_text(encoding="utf-8")
    assert res_yaml.output_format == "yaml-fsm"
    assert "## Workflow FSM" in md_yaml
    assert "```yaml" in md_yaml
    assert "states:" in md_yaml
    assert "## Security Boundary" in md_yaml
    assert "```mermaid" not in md_yaml
    assert res_yaml.lint_report is not None and res_yaml.lint_report.error_count == 0
    assert res_yaml.audit_report is not None and len(res_yaml.audit_report.findings) == 0
    assert res_yaml.diff_report is not None and res_yaml.diff_report.constraints_preserved_pct >= 95.0


def test_cli_format_flags_and_generated_validator(tmp_path: Path, capsys) -> None:
    src = FIXTURES / "incident_sop.md"
    out_md = tmp_path / "cli_md"
    rc = cli_main([str(src), "-o", str(out_md), "-p", "small", "-F", "md", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["output_format"] == "markdown"
    text = (out_md / "SKILL.md").read_text(encoding="utf-8")
    assert "## Security Boundary" in text
    assert "<constraints>" not in text

    # Generated scripts/validate.py enforces H2 headers, table columns, and JSON keys
    bad_out = tmp_path / "bad.md"
    bad_out.write_text("just plain text\n", encoding="utf-8")
    p_bad = subprocess.run(
        [sys.executable, "-I", str(out_md / "scripts" / "validate.py"), str(bad_out)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        shell=False,
        timeout=20,
    )
    assert p_bad.returncode == 1

    good_out = tmp_path / "out.md"
    good_out.write_text(
        """## Triage Summary
Resolved cleanly.

## Incident Routing Table
| ID | Severity | SLA (m) | Status Page | Paged |
| :--- | :--- | :---: | :--- | :--- |
| INC-1 | P1 | 15 | No | @oncall |

## Machine Dispatch
```json
{
  "batch_id": "B-1",
  "tightest_sla_minutes": 15,
  "overall_status_banner": false,
  "all_paged_handles": ["@oncall"],
  "severity_counts": {"P1": 1},
  "suppressed_children": [],
  "incidents": [{"id": "INC-1", "severity": "P1", "sla_minutes": 15, "status_page": false, "page": "@oncall"}]
}
```
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "-I", str(out_md / "scripts" / "validate.py"), str(good_out)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        shell=False,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
