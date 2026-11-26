"""Tests for generated scripts/validate.py behavior and injection immunity."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

from skilltune.compiler import compile_skill
from skilltune.models import Profile

FIXTURES = Path(__file__).parent / "fixtures"


def _run_val(val_script: Path, target: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(val_script), str(target), *extra],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        timeout=20,
    )


def test_generated_validator_catches_errors_and_passes_valid_output(tmp_path: Path) -> None:
    dest = tmp_path / "incident-compiled"
    res = compile_skill(FIXTURES / "incident_sop.md", dest, profile=Profile.SMALL_MODEL)
    val_script = Path(res.validator_path)
    assert val_script.exists()

    valid_md = tmp_path / "valid.md"
    valid_md.write_text(
        """## Triage Summary
Two SEV1 incidents are active with tightest SLA 10 minutes.

## Incident Routing Table
| ID | Severity | SLA (m) | Status Page | Paged |
| :--- | :---: | :---: | :---: | :--- |
| INC-901 | SEV1 | 15 | PUBLIC_OUTAGE | @sre-primary |

## Machine Dispatch
```json
{
  "batch_id": "B1",
  "tightest_sla_minutes": 10,
  "overall_status_banner": "PUBLIC_OUTAGE",
  "all_paged_handles": ["@sre-primary"],
  "severity_counts": {"SEV1": 1},
  "suppressed_children": [],
  "incidents": [
    {"id": "INC-901", "severity": "SEV1", "sla_minutes": 15, "status_page": "PUBLIC_OUTAGE", "page": ["@sre-primary"]}
  ]
}
```
""",
        encoding="utf-8",
    )
    ok = _run_val(val_script, valid_md)
    assert ok.returncode == 0, ok.stdout + ok.stderr

    # Break H1, H2 order, forbidden word, typo'd nested key 'paged' instead of 'page', unsorted list
    bad_md = tmp_path / "bad.md"
    bad_md.write_text(
        """# Extra H1 Header
## Incident Routing Table
| Wrong | Header |
| :--- | :--- |
| A | B |

## Triage Summary
Everything looks catastrophic right now.

## Machine Dispatch
```json
{
  "batch_id": "B1",
  "tightest_sla_minutes": 10,
  "overall_status_banner": "PUBLIC_OUTAGE",
  "all_paged_handles": ["@z", "@a"],
  "severity_counts": {"SEV1": 1},
  "suppressed_children": [],
  "incidents": [
    {"id": "INC-901", "severity": "SEV1", "sla_minutes": 15, "status_page": "PUBLIC_OUTAGE", "paged": ["@sre-primary"]}
  ]
}
```
""",
        encoding="utf-8",
    )
    fail = _run_val(val_script, bad_md)
    assert fail.returncode == 1
    out = fail.stdout
    assert "NO_H1" in out
    assert "H2_ORDER" in out
    assert "FORBIDDEN_WORD" in out
    assert "catastrophic" in out
    assert "TABLE_COLUMNS" in out
    assert "JSON_NESTED_KEYS" in out
    assert "did you mean 'page'?" in out


def test_validator_draft_mode_and_cli_flag_checks(tmp_path: Path) -> None:
    dest_pb = tmp_path / "pb-compiled"
    res_pb = compile_skill(FIXTURES / "bloated_playbook", dest_pb)
    val_pb = Path(res_pb.validator_path)

    bad_draft = tmp_path / "outreach.md"
    bad_draft.write_text(
        "## Acme AI\nWe should leverage our seamless platform — reach out at support@acme.com or https://bit.ly/demo.\n"
        + (" word" * 135),
        encoding="utf-8",
    )
    res_draft = _run_val(val_pb, bad_draft, "--mode", "draft")
    assert res_draft.returncode == 1
    assert "FORBIDDEN_WORD" in res_draft.stdout
    assert "Replace 'leverage' with 'use'" in res_draft.stdout
    assert "FORBIDDEN_EM_DASH" in res_draft.stdout
    assert "FORBIDDEN_SUBSTRING" in res_draft.stdout
    assert "DRAFT_WORDS" in res_draft.stdout

    # Also test CLI flag check from multi_mode_skill
    dest_doc = tmp_path / "doc-compiled"
    res_doc = compile_skill(FIXTURES / "multi_mode_skill", dest_doc)
    val_doc = Path(res_doc.validator_path)
    bad_resume = tmp_path / "resume.md"
    bad_resume.write_text("Built container isolation with --network=none and --cap-drop=ALL.\n", encoding="utf-8")
    res_cli = _run_val(val_doc, bad_resume)
    assert res_cli.returncode == 1
    assert "FORBIDDEN_CLI_FLAG" in res_cli.stdout


def test_validator_generator_is_immune_to_code_injection(tmp_path: Path) -> None:
    dest = tmp_path / "mal-compiled"
    res = compile_skill(FIXTURES / "malicious_skill", dest)
    val_script = Path(res.validator_path)
    source = val_script.read_text(encoding="utf-8")
    # Must parse cleanly as valid Python AST and not execute injected os.system
    ast.parse(source)

    clean_out = tmp_path / "out.md"
    clean_out.write_text("Clean normal output text.\n", encoding="utf-8")
    proc = _run_val(val_script, clean_out)
    assert proc.returncode == 0
    assert "PWNED" not in proc.stdout + proc.stderr
