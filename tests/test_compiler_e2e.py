"""End-to-end compilation and diff tests."""

from __future__ import annotations

from pathlib import Path

from skilltune.compiler import compile_skill, diff_skills
from skilltune.models import Profile

FIXTURES = Path(__file__).parent / "fixtures"


def test_compile_e2e_multi_mode_and_bloated_playbook(tmp_path: Path) -> None:
    out_doc = tmp_path / "compiled_doc"
    res_doc = compile_skill(FIXTURES / "multi_mode_skill", out_doc, profile=Profile.SMALL_MODEL)
    assert res_doc.lint_report is not None and res_doc.lint_report.passed
    assert res_doc.audit_report is not None and res_doc.audit_report.passed
    assert (out_doc / "scripts" / "check_doc.py").is_file()
    assert (out_doc / "references" / "style-guide.md").is_file()
    assert (out_doc / "scripts" / "validate.py").is_file()

    out_pb = tmp_path / "compiled_pb"
    res_pb = compile_skill(
        FIXTURES / "bloated_playbook",
        out_pb,
        profile=Profile.COMPACT,
        offload_lines=10,
        offload_tokens=100,
    )
    assert res_pb.lint_report is not None and res_pb.lint_report.passed
    assert res_pb.audit_report is not None and res_pb.audit_report.passed
    # Runtime PII files skipped by default
    assert not (out_pb / "profile.md").exists()
    assert not (out_pb / "history.md").exists()
    assert "profile.md" in res_pb.skipped_runtime_files
    assert "history.md" in res_pb.skipped_runtime_files
    assert res_pb.diff_report is not None
    assert res_pb.diff_report.constraints_preserved_pct == 100.0

    # Independent diff matches compile diff
    d = diff_skills(FIXTURES / "bloated_playbook", out_pb)
    assert d.compiled_lint_errors == 0
    assert d.compiled_security_findings == 0


def test_dry_run_writes_no_files(tmp_path: Path) -> None:
    dest = tmp_path / "should_not_exist"
    res = compile_skill(FIXTURES / "release_gate.md", dest, dry_run=True)
    assert res.dry_run is True
    assert not dest.exists()
    assert res.diff_report is not None
