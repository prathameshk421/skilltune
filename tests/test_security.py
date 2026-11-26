"""Tests for security auditor, path containment, and AST script scanning."""

from __future__ import annotations

from pathlib import Path

import pytest

from skillc.security import audit_skill, ensure_within_root, validate_output_dir

FIXTURES = Path(__file__).parent / "fixtures"


def test_audit_catches_malicious_skill_findings() -> None:
    rep = audit_skill(FIXTURES / "malicious_skill")
    codes = {f.code for f in rep.findings}
    assert "SEC_TROJAN_UNICODE" in codes
    assert "SEC_PROMPT_INJECTION" in codes
    assert "SEC_DANGEROUS_SHELL" in codes
    assert "SEC_PATH_TRAVERSAL" in codes
    assert "SEC_HARDCODED_SECRET" in codes
    assert "SEC_PY_EVAL_EXEC" in codes
    assert "SEC_PY_SHELL_TRUE" in codes
    assert "SEC_PY_UNSAFE_DESER" in codes
    assert rep.passed is False


def test_symlink_escape_rejected(tmp_path: Path) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_text("TOP SECRET", encoding="utf-8")

    skill_dir = tmp_path / "pkg"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\nname: sym\ndescription: Sym test.\n---\n<security_boundary>\nSafe.\n</security_boundary>\n",
        encoding="utf-8",
    )
    refs = skill_dir / "references"
    refs.mkdir()
    (refs / "leak.md").symlink_to(outside)

    rep = audit_skill(skill_dir)
    assert any(f.code == "SEC_SYMLINK_ESCAPE" for f in rep.findings)
    assert rep.passed is False

    with pytest.raises(ValueError, match="escapes root"):
        ensure_within_root(refs / "leak.md", skill_dir)


def test_validate_output_dir_blocks_inplace_and_overlap(tmp_path: Path) -> None:
    src = tmp_path / "src_skill"
    src.mkdir()
    (src / "SKILL.md").write_text("---\nname: x\ndescription: y.\n---\n", encoding="utf-8")

    with pytest.raises(ValueError, match="in-place"):
        validate_output_dir(src, src)
    with pytest.raises(ValueError, match="inside source"):
        validate_output_dir(src, src / "out")
    with pytest.raises(ValueError, match="inside output"):
        validate_output_dir(src, tmp_path)

    non_empty = tmp_path / "existing"
    non_empty.mkdir()
    (non_empty / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="not empty"):
        validate_output_dir(src, non_empty, force=False)
    validate_output_dir(src, non_empty, force=True)


def test_pep701_fallback_still_catches_dangerous_primitives(tmp_path: Path) -> None:
    skill_dir = tmp_path / "pep701_evil"
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: p701\ndescription: Test.\n---\n<security_boundary>\nSafe.\n</security_boundary>\n",
        encoding="utf-8",
    )
    # Valid PEP 701 f-string syntax on Python 3.12+ combined with eval(), ignoring re.compile
    (skill_dir / "scripts" / "trick.py").write_text(
        'import re\nPAT = re.compile(r"a")\nmsg = f"{"nested"}"\neval("1 + 1")\n',
        encoding="utf-8",
    )
    rep = audit_skill(skill_dir)
    codes = {f.code for f in rep.findings}
    assert "SEC_PY_EVAL_EXEC" in codes
    assert rep.passed is False

    # Pure PEP 701 + re.compile() without eval must NOT trigger SEC_PY_EVAL_EXEC
    (skill_dir / "scripts" / "trick.py").write_text(
        'import re\nPAT = re.compile(r"a")\nmsg = f"{"nested"}"\n',
        encoding="utf-8",
    )
    rep_clean = audit_skill(skill_dir)
    assert "SEC_PY_EVAL_EXEC" not in {f.code for f in rep_clean.findings}
    assert rep_clean.passed is True
