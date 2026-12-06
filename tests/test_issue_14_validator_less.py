"""Regression tests for GitHub issue #14: validator-less compiled skills."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from skilltune.analyzer import analyze_skill
from skilltune.compiler import compile_skill, validate_output
from skilltune.discovery import is_prior_skilltune_output
from skilltune.fsm import render_mermaid, synthesize_fsm
from skilltune.models import OutputFormat

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures"

_PLAIN_SKILL = """\
---
name: plain-helper
description: Helps summarize local release notes into concise bullets.
---

# Plain Helper

## Workflow

1. Read the release notes file provided by the user.
2. Group changes into Added, Changed, and Fixed sections.
"""

_VERIFICATION_RULE_ONLY_SKILL = """\
---
name: checklist-helper
description: Prepares a deployment checklist from repository files.
---

# Checklist Helper

## Workflow

1. Inspect the repository deployment configuration.
2. Draft a concise deployment checklist for the operator.

## Verification

- Confirm every environment variable listed in the checklist exists in the config template.
- Confirm rollback steps reference the current release tag.
"""


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    return subprocess.run(
        [sys.executable, "-m", "skilltune", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


@pytest.mark.parametrize(
    "fmt",
    [
        OutputFormat.HYBRID_FSM,
        OutputFormat.MARKDOWN,
        OutputFormat.XML,
        OutputFormat.YAML_FSM,
    ],
)
def test_prior_output_detection_recognizes_validator_less_formats(
    tmp_path: Path, fmt: OutputFormat
) -> None:
    src = tmp_path / "plain-helper"
    src.mkdir()
    (src / "SKILL.md").write_text(_PLAIN_SKILL, encoding="utf-8")

    dest = tmp_path / f"plain-helper-{fmt.value}.compiled"
    compile_skill(src, dest, output_format=fmt)

    assert not (dest / "scripts" / "validate.py").exists()
    assert is_prior_skilltune_output(dest) is True


def test_recompile_single_and_batch_validator_less_skills_without_force(tmp_path: Path) -> None:
    # Single validator-less skill re-compile via CLI without --force
    single_src = tmp_path / "plain-helper"
    single_src.mkdir()
    (single_src / "SKILL.md").write_text(_PLAIN_SKILL, encoding="utf-8")

    r1 = _cli(str(single_src))
    assert r1.returncode == 0, r1.stderr
    single_out = tmp_path / "plain-helper.compiled"
    assert not (single_out / "scripts" / "validate.py").exists()
    assert is_prior_skilltune_output(single_out) is True

    r2 = _cli(str(single_src))
    assert r2.returncode == 0, r2.stderr

    # Batch folder containing a validator-less skill + a constrained skill + .DS_Store
    batch_src = tmp_path / "skills"
    (batch_src / "plain").mkdir(parents=True)
    (batch_src / "plain" / "SKILL.md").write_text(_PLAIN_SKILL, encoding="utf-8")
    (batch_src / "constrained").mkdir(parents=True)
    (batch_src / "constrained" / "SKILL.md").write_text(
        (FIXTURES / "incident_sop.md").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    b1 = _cli(str(batch_src))
    assert b1.returncode == 0, b1.stderr
    batch_out = tmp_path / "skills.compiled"
    assert not (batch_out / "plain" / "scripts" / "validate.py").exists()
    assert (batch_out / "constrained" / "scripts" / "validate.py").is_file()

    # Drop a macOS .DS_Store inside batch_out and verify detection & re-compile still succeed
    (batch_out / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
    assert is_prior_skilltune_output(batch_out) is True

    b2 = _cli(str(batch_src))
    assert b2.returncode == 0, b2.stderr


def test_prior_output_detection_rejects_uncompiled_and_ds_store_only_dirs(tmp_path: Path) -> None:
    raw_skill = tmp_path / "raw-skill"
    raw_skill.mkdir()
    (raw_skill / "SKILL.md").write_text(_PLAIN_SKILL, encoding="utf-8")
    assert is_prior_skilltune_output(raw_skill) is False

    ds_only = tmp_path / "ds-only"
    ds_only.mkdir()
    (ds_only / ".DS_Store").write_bytes(b"junk")
    assert is_prior_skilltune_output(ds_only) is False


def test_validate_validator_less_skill_text_and_json(tmp_path: Path) -> None:
    src = tmp_path / "plain-helper"
    src.mkdir()
    (src / "SKILL.md").write_text(_PLAIN_SKILL, encoding="utf-8")
    dest = tmp_path / "plain-helper.compiled"
    compile_skill(src, dest)
    assert not (dest / "scripts" / "validate.py").exists()

    out_file = tmp_path / "output.md"
    out_file.write_text("# Release Notes\n\n- Added feature X.\n", encoding="utf-8")

    # Python API: text mode
    rc, stdout, stderr = validate_output(dest, out_file)
    assert rc == 0
    assert "VALIDATION SKIPPED (no deterministic validator configured for this skill)." in stdout
    assert stderr == ""

    # Python API: JSON mode
    rc_j, stdout_j, stderr_j = validate_output(dest, out_file, as_json=True)
    assert rc_j == 0
    assert stderr_j == ""
    assert json.loads(stdout_j) == {
        "passed": True,
        "skipped": True,
        "failure_count": 0,
        "failures": [],
    }

    # CLI: text mode
    r_text = _cli("validate", str(dest), str(out_file))
    assert r_text.returncode == 0, r_text.stderr
    assert "VALIDATION SKIPPED (no deterministic validator configured for this skill)." in r_text.stdout

    # CLI: JSON mode
    r_json = _cli("validate", str(dest), str(out_file), "--json")
    assert r_json.returncode == 0, r_json.stderr
    assert json.loads(r_json.stdout) == {
        "passed": True,
        "skipped": True,
        "failure_count": 0,
        "failures": [],
    }


def test_validate_missing_paths_raise_and_cli_json_includes_passed_false(tmp_path: Path) -> None:
    out_file = tmp_path / "output.md"
    out_file.write_text("hello\n", encoding="utf-8")

    missing_dir = tmp_path / "does-not-exist"
    with pytest.raises(FileNotFoundError):
        validate_output(missing_dir, out_file)

    r_missing_dir = _cli("validate", str(missing_dir), str(out_file), "--json")
    assert r_missing_dir.returncode == 2
    payload_dir = json.loads(r_missing_dir.stdout)
    assert payload_dir["passed"] is False
    assert "error" in payload_dir

    empty_dir = tmp_path / "no-skill-md"
    empty_dir.mkdir()
    with pytest.raises(FileNotFoundError):
        validate_output(empty_dir, out_file)

    r_no_skill = _cli("validate", str(empty_dir), str(out_file), "--json")
    assert r_no_skill.returncode == 2
    payload_no_skill = json.loads(r_no_skill.stdout)
    assert payload_no_skill["passed"] is False
    assert "error" in payload_no_skill

    valid_dir = tmp_path / "valid-skill"
    valid_dir.mkdir()
    (valid_dir / "SKILL.md").write_text(_PLAIN_SKILL, encoding="utf-8")
    missing_out = tmp_path / "missing.md"
    with pytest.raises(FileNotFoundError):
        validate_output(valid_dir, missing_out)

    r_missing_out = _cli("validate", str(valid_dir), str(missing_out), "--json")
    assert r_missing_out.returncode == 2
    payload_missing_out = json.loads(r_missing_out.stdout)
    assert payload_missing_out["passed"] is False
    assert "error" in payload_missing_out


@pytest.mark.parametrize(
    "fixture_name",
    ["incident_sop.md", "multi_mode_skill", "bloated_playbook"],
)
def test_fsm_verify_node_omits_validate_py_when_no_generated_validator(fixture_name: str) -> None:
    ir = analyze_skill(FIXTURES / fixture_name)
    fsm = synthesize_fsm(
        ir.sections,
        ir.decision_rules,
        has_verification_gate=True,
        has_generated_validator=False,
    )
    verify_nodes = [n for n in fsm.nodes if n.id == "VERIFY"]
    assert len(verify_nodes) == 1
    verify = verify_nodes[0]
    assert verify.label == "Run Verification Gate"
    assert verify.state_bullets == [
        "Run bundled checks and confirm verification rules until passing."
    ]
    mermaid = render_mermaid(fsm)
    assert 'VERIFY{"Run Verification Gate"}' in mermaid
    assert "validate.py" not in mermaid


def test_compile_verification_rules_only_skill_uses_generic_verify_node(tmp_path: Path) -> None:
    src = tmp_path / "checklist-helper"
    src.mkdir()
    (src / "SKILL.md").write_text(_VERIFICATION_RULE_ONLY_SKILL, encoding="utf-8")

    dest = tmp_path / "checklist-helper.compiled"
    res = compile_skill(src, dest)
    assert res.validator_path == ""
    assert not (dest / "scripts" / "validate.py").exists()

    compiled_md = (dest / "SKILL.md").read_text(encoding="utf-8")
    assert 'VERIFY{"Run Verification Gate"}' in compiled_md
    assert "validate.py" not in compiled_md
    assert "<verification_gate>" in compiled_md
