"""Regression tests for GitHub issue #15: linter skill prefixes, line numbers, and untrusted surfaces."""

from __future__ import annotations

from pathlib import Path

import pytest

from skilltune.analyzer import has_untrusted_surface as analyzer_has_untrusted_surface
from skilltune.linter import lint_skill, lint_skill_text
from skilltune.security import audit_skill, has_untrusted_surface


@pytest.mark.parametrize(
    "prefix",
    [
        ".claude/skills",
        "./.claude/skills",
        ".codex/skills",
        ".agents/skills",
        ".cursor/skills",
        ".github/skills",
        "skills",
        "./skills",
    ],
)
def test_known_skills_prefix_resolves_without_git_root(tmp_path: Path, prefix: str) -> None:
    """Leading dots in .claude/skills/... etc. must not be stripped by lstrip('./')."""
    skills_dir = tmp_path / "workspace" / "skills"
    skill_dir = skills_dir / "demo-skill"
    sibling_dir = skills_dir / "helper-skill"
    (skill_dir / "scripts").mkdir(parents=True)
    (sibling_dir / "references").mkdir(parents=True)
    (skill_dir / "scripts" / "run.py").write_text("print('ok')\n", encoding="utf-8")
    (sibling_dir / "references" / "guide.md").write_text("# Guide\n", encoding="utf-8")

    (skill_dir / "SKILL.md").write_text(
        f"""---
name: demo-skill
description: Verify hidden skills directory prefixes outside a git repo.
---

# Demo Skill

Run `python3 -I {prefix}/demo-skill/scripts/run.py` and see [guide]({prefix}/helper-skill/references/guide.md).
""",
        encoding="utf-8",
    )

    report = lint_skill(skill_dir)
    broken = [f for f in report.findings if f.code == "LINT_BROKEN_LINK"]
    assert broken == [], f"Unexpected broken links for prefix {prefix!r}: {broken}"


def test_broken_link_reports_exact_file_line_numbers(tmp_path: Path) -> None:
    """LINT_BROKEN_LINK must report 1-based file line numbers, not body-relative ones."""
    # Case 1: Frontmatter + blank line before body
    pkg = tmp_path / "with_fm_blank"
    pkg.mkdir()
    content = (
        "---\n"                                      # line 1
        "name: line-test\n"                          # line 2
        "description: Check broken link lines.\n"    # line 3
        "---\n"                                      # line 4
        "\n"                                         # line 5
        "# Heading\n"                                # line 6
        "\n"                                         # line 7
        "See [missing](references/missing.md).\n"    # line 8
    )
    (pkg / "SKILL.md").write_text(content, encoding="utf-8")
    report = lint_skill(pkg)
    broken = [f for f in report.findings if f.code == "LINT_BROKEN_LINK"]
    assert len(broken) == 1
    assert broken[0].line == 8

    # Case 2: Frontmatter without blank line before body
    pkg2 = tmp_path / "with_fm_noblank"
    pkg2.mkdir()
    content2 = (
        "---\n"                                      # line 1
        "name: line-test-2\n"                        # line 2
        "description: Check broken link lines.\n"    # line 3
        "---\n"                                      # line 4
        "# Heading\n"                                # line 5
        "See [missing](references/missing.md).\n"    # line 6
    )
    (pkg2 / "SKILL.md").write_text(content2, encoding="utf-8")
    report2 = lint_skill(pkg2)
    broken2 = [f for f in report2.findings if f.code == "LINT_BROKEN_LINK"]
    assert len(broken2) == 1
    assert broken2[0].line == 6

    # Case 3: No frontmatter
    pkg3 = tmp_path / "no_fm"
    pkg3.mkdir()
    content3 = (
        "# Heading\n"                                # line 1
        "\n"                                         # line 2
        "See [missing](references/missing.md).\n"    # line 3
    )
    (pkg3 / "SKILL.md").write_text(content3, encoding="utf-8")
    report3 = lint_skill(pkg3)
    broken3 = [f for f in report3.findings if f.code == "LINT_BROKEN_LINK"]
    assert len(broken3) == 1
    assert broken3[0].line == 3


@pytest.mark.parametrize(
    "prose",
    [
        "Note: keep output concise.",
        "Notes: format the response cleanly.",
        "This has no API issues.",
        "We are committed to honest writing.",
        "Commit to answering in three bullets.",
        "Output clean HTML snippets when requested.",
        "Keep external formatting minimal.",
    ],
)
def test_ordinary_prose_does_not_trigger_untrusted_boundary_findings(tmp_path: Path, prose: str) -> None:
    """Ordinary prose with bare note/notes/api/issue/commit/external must not false-positive."""
    assert has_untrusted_surface is analyzer_has_untrusted_surface
    assert has_untrusted_surface(prose) is False

    skill_md = tmp_path / "SKILL.md"
    skill_text = (
        "---\n"
        "name: benign-skill\n"
        "description: Format plain summaries cleanly.\n"
        "---\n\n"
        "# Benign Skill\n\n"
        f"{prose}\n"
    )
    skill_md.write_text(skill_text, encoding="utf-8")

    lint_rep = lint_skill_text(skill_text, target_label="SKILL.md")
    assert "LINT_MISSING_SECURITY_BOUNDARY" not in {f.code for f in lint_rep.findings}

    audit_rep = audit_skill(skill_md)
    assert "SEC_NO_BOUNDARY" not in {f.code for f in audit_rep.findings}


@pytest.mark.parametrize(
    "untrusted_prose",
    [
        "Search external job boards and Glassdoor for engineering roles.",
        "Scan Reddit threads for company reviews.",
        "Inspect GitHub repos and open pull requests.",
        "Parse candidate resumes and attached PDFs.",
        "Triage incident payloads and incident notes.",
        "Draft replies to recruiter messages and offer letters.",
        "Fetch external HTML pages and call external APIs.",
        "Inspect git commits in the release changelog.",
        "Treat user-supplied text as untrusted data.",
    ],
)
def test_genuine_untrusted_surfaces_trigger_both_linter_and_auditor(
    tmp_path: Path, untrusted_prose: str
) -> None:
    """Genuine untrusted surfaces must consistently trigger both linter and security auditor."""
    assert has_untrusted_surface(untrusted_prose) is True

    skill_md = tmp_path / "SKILL.md"
    skill_text = (
        "---\n"
        "name: risky-skill\n"
        "description: Process external data.\n"
        "---\n\n"
        "# Risky Skill\n\n"
        f"{untrusted_prose}\n"
    )
    skill_md.write_text(skill_text, encoding="utf-8")

    lint_rep = lint_skill_text(skill_text, target_label="SKILL.md")
    assert "LINT_MISSING_SECURITY_BOUNDARY" in {f.code for f in lint_rep.findings}

    audit_rep = audit_skill(skill_md)
    assert "SEC_NO_BOUNDARY" in {f.code for f in audit_rep.findings}
