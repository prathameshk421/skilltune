"""Regression tests for GitHub issue #18: security audit, validator_gen, and CLI/wizard fixes."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from skilltune.analyzer import analyze_skill
from skilltune.cli import main as cli_main
from skilltune.compiler import (
    _compute_constraint_preservation,
    _load_compiled_corpus,
    compile_skill,
    compute_content_coverage,
)
from skilltune.models import ConstraintSpec, Frontmatter, SkillIR
from skilltune.security import audit_skill
from skilltune.validator_gen import generate_validator_script
from skilltune.wizard import run_wizard


def _run_validator(script_path: Path, output_file: Path, *extra_args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(script_path), str(output_file), *extra_args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        timeout=20,
    )


def _make_validator_script(tmp_path: Path, constraints: ConstraintSpec) -> Path:
    ir = SkillIR(
        source_path=tmp_path / "SKILL.md",
        is_directory=False,
        frontmatter=Frontmatter(name="test-skill", description="Test skill for validator checks."),
        constraints=constraints,
    )
    script = tmp_path / "validate.py"
    script.write_text(generate_validator_script(ir), encoding="utf-8")
    return script


# ---------------------------------------------------------------------------
# Part 1: security.py
# ---------------------------------------------------------------------------


def test_audit_skill_dir_escaping_skill_md_symlink_reports_finding(tmp_path: Path) -> None:
    outside = tmp_path / "outside.md"
    outside.write_text("---\nname: leak\ndescription: secret\n---\nBody.\n", encoding="utf-8")

    skill_dir = tmp_path / "evil_skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").symlink_to(outside)
    (skill_dir / "notes.md").write_text("Clean sibling note.\n", encoding="utf-8")

    report = audit_skill(skill_dir)
    codes = [(f.code, f.severity.value, f.file) for f in report.findings]
    assert ("SEC_SYMLINK_ESCAPE", "critical", "SKILL.md") in codes
    assert not report.passed


def test_audit_skill_python_trojan_unicode_and_hardcoded_secrets(tmp_path: Path) -> None:
    skill_dir = tmp_path / "py_sec_skill"
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: py-sec-skill\ndescription: Run helper script cleanly.\n---\n\nRun `scripts/helper.py`.\n",
        encoding="utf-8",
    )
    (skill_dir / "scripts" / "helper.py").write_text(
        'AWS_KEY = "AKIA1234567890ABCDEF"\n'
        '# hidden bidi \u202e char\n'
        'print("ok")\n',
        encoding="utf-8",
    )

    report = audit_skill(skill_dir)
    codes = {f.code for f in report.findings}
    assert "SEC_HARDCODED_SECRET" in codes
    assert "SEC_TROJAN_UNICODE" in codes
    assert report.critical_count >= 2


def test_audit_skill_python_ast_chained_attribute_no_false_positive(tmp_path: Path) -> None:
    skill_dir = tmp_path / "py_ast_skill"
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: py-ast-skill\ndescription: Evaluate ML models safely.\n---\n\nRun `scripts/infer.py`.\n",
        encoding="utf-8",
    )
    (skill_dir / "scripts" / "infer.py").write_text(
        "class Runner:\n"
        "    def run(self):\n"
        "        self.model.eval()\n"
        "        self.re.compile('abc')\n"
        "        get_app().exec()\n",
        encoding="utf-8",
    )

    report = audit_skill(skill_dir)
    assert not any(f.code == "SEC_PY_EVAL_EXEC" for f in report.findings)

    # Real builtin eval/exec should still be caught
    (skill_dir / "scripts" / "bad.py").write_text(
        "import builtins\n"
        "eval('1+1')\n"
        "builtins.exec('pass')\n",
        encoding="utf-8",
    )
    report2 = audit_skill(skill_dir)
    eval_findings = [f for f in report2.findings if f.code == "SEC_PY_EVAL_EXEC"]
    assert len(eval_findings) == 2


def test_audit_skill_python_yaml_safe_loaders_name_and_attribute(tmp_path: Path) -> None:
    skill_dir = tmp_path / "py_yaml_skill"
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: py-yaml-skill\ndescription: Parse YAML safely.\n---\n\nRun `scripts/parse.py`.\n",
        encoding="utf-8",
    )
    (skill_dir / "scripts" / "parse.py").write_text(
        "import yaml\n"
        "from yaml import load, SafeLoader, CSafeLoader, BaseLoader, CBaseLoader\n"
        "from yaml import SafeLoader as SL\n"
        "\n"
        "def parse_all(raw: str):\n"
        "    yaml.load(raw, Loader=yaml.SafeLoader)\n"
        "    yaml.load(raw, Loader=yaml.CSafeLoader)\n"
        "    yaml.load(raw, Loader=yaml.BaseLoader)\n"
        "    yaml.load(raw, Loader=yaml.CBaseLoader)\n"
        "    load(raw, Loader=SafeLoader)\n"
        "    load(raw, Loader=CSafeLoader)\n"
        "    load(raw, Loader=BaseLoader)\n"
        "    load(raw, Loader=CBaseLoader)\n"
        "    load(raw, Loader=SL)\n",
        encoding="utf-8",
    )

    report = audit_skill(skill_dir)
    assert not any(f.code == "SEC_PY_UNSAFE_DESER" for f in report.findings)

    (skill_dir / "scripts" / "unsafe.py").write_text(
        "import yaml\n"
        "yaml.load('a: 1')\n"
        "yaml.load('a: 1', Loader=yaml.UnsafeLoader)\n",
        encoding="utf-8",
    )
    report2 = audit_skill(skill_dir)
    deser_findings = [f for f in report2.findings if f.code == "SEC_PY_UNSAFE_DESER"]
    assert len(deser_findings) == 2


def test_audit_skill_ssh_git_urls_not_flagged_as_pii(tmp_path: Path) -> None:
    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text(
        "---\n"
        "name: git-skill\n"
        "description: Clone repositories over SSH cleanly.\n"
        "---\n\n"
        "Clone with `git clone git@github.com:org/repo.git` or `deploy@git.internal.io:team/app.git`.\n",
        encoding="utf-8",
    )
    report = audit_skill(skill_md)
    assert not any(f.code == "SEC_PII_EXPOSURE" for f in report.findings)

    skill_md.write_text(
        "---\n"
        "name: git-skill\n"
        "description: Clone repositories over SSH cleanly.\n"
        "---\n\n"
        "Email alice.personal@realcompany.io for access.\n",
        encoding="utf-8",
    )
    report2 = audit_skill(skill_md)
    assert any(f.code == "SEC_PII_EXPOSURE" for f in report2.findings)


# ---------------------------------------------------------------------------
# Part 2: validator_gen.py
# ---------------------------------------------------------------------------


def test_validator_em_dash_limit_ignores_markdown_horizontal_rules(tmp_path: Path) -> None:
    script = _make_validator_script(tmp_path, ConstraintSpec(max_em_dashes=1))

    good_out = tmp_path / "good.md"
    good_out.write_text(
        "Section one — with one em dash.\n\n---\n\nSection two.\n\n  ---  \n\nSection three.\n",
        encoding="utf-8",
    )
    res_ok = _run_validator(script, good_out)
    assert res_ok.returncode == 0, res_ok.stdout + res_ok.stderr

    bad_out = tmp_path / "bad.md"
    bad_out.write_text(
        "Section one — first em dash.\n\n---\n\nSection two --- second inline em dash.\n",
        encoding="utf-8",
    )
    res_bad = _run_validator(script, bad_out)
    assert res_bad.returncode == 1
    assert "EM_DASH_LIMIT" in res_bad.stdout


def test_validator_strip_code_fences_preserves_line_numbers(tmp_path: Path) -> None:
    script = _make_validator_script(
        tmp_path,
        ConstraintSpec(forbid_h1=True, forbid_em_dash=True, forbid_cli_flags=True),
    )

    out_file = tmp_path / "output.md"
    out_file.write_text(
        "Intro line.\n"           # line 1
        "```python\n"             # line 2
        "# comment inside code\n" # line 3
        "x = '--flag — ok'\n"     # line 4
        "```\n"                   # line 5
        "# Bad H1\n"              # line 6
        "Prose — em dash.\n"      # line 7
        "Use --verbose flag.\n",  # line 8
        encoding="utf-8",
    )
    res = _run_validator(script, out_file)
    assert res.returncode == 1
    assert "NO_H1: Line 6" in res.stdout
    assert "FORBIDDEN_EM_DASH: Line 7" in res.stdout
    assert "FORBIDDEN_CLI_FLAG: Line 8" in res.stdout


def test_validator_forbidden_words_non_word_boundaries(tmp_path: Path) -> None:
    script = _make_validator_script(
        tmp_path,
        ConstraintSpec(forbidden_words=["C++", ".NET"]),
    )

    bad_out = tmp_path / "bad_terms.md"
    bad_out.write_text(
        "We build C++ services and .NET APIs.\n",
        encoding="utf-8",
    )
    res = _run_validator(script, bad_out)
    assert res.returncode == 1
    assert "banned word 'C++'" in res.stdout
    assert "banned word '.NET'" in res.stdout

    clean_out = tmp_path / "clean_terms.md"
    clean_out.write_text(
        "We build Rust services and Python APIs for .NETWORK routing.\n",
        encoding="utf-8",
    )
    res_ok = _run_validator(script, clean_out)
    assert res_ok.returncode == 0, res_ok.stdout + res_ok.stderr


def test_validator_draft_limits_multiline_connection_note_and_explicit_max_chars(tmp_path: Path) -> None:
    script = _make_validator_script(
        tmp_path,
        ConstraintSpec(draft_max_words=130, draft_max_chars=120),
    )

    # Multi-line connection note: each line < 120 chars, combined > 120 chars
    multiline_note = tmp_path / "multiline_note.md"
    multiline_note.write_text(
        "## Target 1\n"
        "LinkedIn connection note:\n"
        "Hi Alex, I noticed your engineering post on distributed caches last week.\n"
        "Would love to connect and share notes on low-latency storage systems.\n",
        encoding="utf-8",
    )
    res_multi = _run_validator(script, multiline_note, "--mode", "draft")
    assert res_multi.returncode == 1
    assert "DRAFT_CHARS" in res_multi.stdout

    # Plain draft without "connection note" label: explicit --max-chars enforces chunk length
    plain_draft = tmp_path / "plain_draft.md"
    plain_draft.write_text(
        "## Cold Email\n"
        "Hello team, this is a concise outreach email that has more than eighty characters in total length.\n",
        encoding="utf-8",
    )
    res_explicit = _run_validator(script, plain_draft, "--mode", "draft", "--max-chars", "80")
    assert res_explicit.returncode == 1
    assert "DRAFT_CHARS" in res_explicit.stdout

    # Same plain draft with --max-chars 500 passes
    res_under = _run_validator(script, plain_draft, "--mode", "draft", "--max-chars", "500")
    assert res_under.returncode == 0, res_under.stdout + res_under.stderr

    # Cold email (>120 chars, <130 words) without --max-chars and without "connection note" does NOT falsely fail
    res_email = _run_validator(script, plain_draft, "--mode", "draft")
    assert res_email.returncode == 0, res_email.stdout + res_email.stderr


# ---------------------------------------------------------------------------
# Part 3: compiler.py, cli.py, wizard.py
# ---------------------------------------------------------------------------


def test_compile_dry_run_computes_real_coverage_and_constraint_preservation(tmp_path: Path) -> None:
    src = tmp_path / "sample_skill"
    src.mkdir()
    (src / "SKILL.md").write_text(
        "---\n"
        "name: sample-skill\n"
        "description: Audit codebases and generate concise reports with strict formatting rules.\n"
        "---\n\n"
        "## Core Rules\n"
        "- Never use the words: `delve`, `tapestry`, `leverage`.\n"
        "- NEVER use em dashes.\n"
        "- Always verify every finding against source lines before reporting.\n\n"
        "## Workflow\n"
        "1. Inspect the repository files carefully.\n"
        "2. Summarize concrete findings in a Markdown table.\n",
        encoding="utf-8",
    )
    dry_dest = tmp_path / "sample_skill.dry"
    real_dest = tmp_path / "sample_skill.compiled"

    dry_res = compile_skill(src, dry_dest, dry_run=True)
    real_res = compile_skill(src, real_dest, dry_run=False)

    assert not dry_dest.exists()
    assert dry_res.diff_report is not None
    assert real_res.diff_report is not None
    assert dry_res.diff_report.content_coverage_pct == real_res.diff_report.content_coverage_pct
    assert dry_res.diff_report.uncovered_lines == real_res.diff_report.uncovered_lines
    assert dry_res.diff_report.constraints_preserved_pct == real_res.diff_report.constraints_preserved_pct
    assert dry_res.diff_report.missing_constraints == real_res.diff_report.missing_constraints


def test_load_compiled_corpus_includes_nested_references_and_companion_docs(tmp_path: Path) -> None:
    orig_dir = tmp_path / "orig"
    orig_dir.mkdir()
    (orig_dir / "SKILL.md").write_text(
        "---\n"
        "name: nested-docs\n"
        "description: Run nested reference workflows cleanly.\n"
        "---\n\n"
        "Run `scripts/audit_helper.py` to check nested rules.\n"
        "Always confirm deployment readiness across all regional clusters before promotion.\n",
        encoding="utf-8",
    )

    comp_dir = tmp_path / "compiled"
    (comp_dir / "references" / "nested").mkdir(parents=True)
    (comp_dir / "docs").mkdir(parents=True)
    (comp_dir / "SKILL.md").write_text(
        "---\n"
        "name: nested-docs\n"
        "description: Run nested reference workflows cleanly.\n"
        "---\n\n"
        "See `references/nested/rules.md` and `docs/runbook.md`.\n",
        encoding="utf-8",
    )
    (comp_dir / "references" / "nested" / "rules.md").write_text(
        "Always confirm deployment readiness across all regional clusters before promotion.\n",
        encoding="utf-8",
    )
    (comp_dir / "docs" / "runbook.md").write_text(
        "Run `scripts/audit_helper.py` to check nested rules during verification.\n",
        encoding="utf-8",
    )

    orig_ir = analyze_skill(orig_dir)
    comp_ir = analyze_skill(comp_dir)

    corpus = _load_compiled_corpus(comp_ir)
    assert "regional clusters before promotion" in corpus
    assert "audit_helper.py" in corpus

    cov_pct, uncovered = compute_content_coverage(orig_ir.raw_text, corpus)
    assert cov_pct == 100.0
    assert uncovered == []

    preserved_pct, missing = _compute_constraint_preservation(orig_ir, comp_ir)
    assert preserved_pct == 100.0
    assert missing == []


def test_cli_batch_compile_rejects_file_output_and_overlapping_paths(tmp_path: Path, capsys) -> None:
    multi = tmp_path / "skills"
    for name in ("skill-a", "skill-b"):
        sdir = multi / name
        sdir.mkdir(parents=True)
        (sdir / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Helper skill {name} for batch testing.\n---\n\nDo work.\n",
            encoding="utf-8",
        )

    # 1. Output path is an existing file -> exit code 2 (not NotADirectoryError)
    blocker_file = tmp_path / "not_a_dir.txt"
    blocker_file.write_text("file content\n", encoding="utf-8")
    rc_file = cli_main(["compile", str(multi), "-o", str(blocker_file)])
    err_file = capsys.readouterr().err
    assert rc_file == 2
    assert "not a directory" in err_file.lower()

    # 2. Output path == source directory -> exit code 2
    rc_same = cli_main(["compile", str(multi), "-o", str(multi)])
    err_same = capsys.readouterr().err
    assert rc_same == 2
    assert "in-place" in err_same.lower()

    # 3. Output path nested inside source directory -> exit code 2
    rc_nested = cli_main(["compile", str(multi), "-o", str(multi / "out")])
    err_nested = capsys.readouterr().err
    assert rc_nested == 2
    assert "inside source directory" in err_nested.lower()


def test_wizard_action_5_rejects_empty_inputs_and_catches_timeout(tmp_path: Path) -> None:
    # 1. Empty package path is rejected cleanly
    inputs_empty_pkg = iter(["5", "", "6"])
    printed_empty_pkg: list[str] = []
    rc1 = run_wizard(tmp_path, input_fn=lambda _p: next(inputs_empty_pkg), print_fn=printed_empty_pkg.append)
    assert rc1 == 0
    assert any("[ERROR]" in line and "package" in line.lower() for line in printed_empty_pkg)

    # 2. Empty output file path is rejected cleanly
    inputs_empty_out = iter(["5", str(tmp_path), "", "6"])
    printed_empty_out: list[str] = []
    rc2 = run_wizard(tmp_path, input_fn=lambda _p: next(inputs_empty_out), print_fn=printed_empty_out.append)
    assert rc2 == 0
    assert any("[ERROR]" in line and "output file" in line.lower() for line in printed_empty_out)

    # 3. subprocess.TimeoutExpired is caught and reported cleanly
    inputs_timeout = iter(["5", str(tmp_path), str(tmp_path / "out.md"), "6"])
    printed_timeout: list[str] = []
    with patch(
        "skilltune.wizard.validate_output",
        side_effect=subprocess.TimeoutExpired(cmd=["python3", "validate.py"], timeout=30),
    ):
        rc3 = run_wizard(tmp_path, input_fn=lambda _p: next(inputs_timeout), print_fn=printed_timeout.append)
    assert rc3 == 0
    assert any("[ERROR]" in line and "timed out" in line.lower() for line in printed_timeout)
