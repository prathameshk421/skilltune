"""Developer experience, batch workflow, scaffold, wizard, and README style tests."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from skilltune.cli import main as cli_main
from skilltune.linter import lint_skill
from skilltune.security import audit_skill
from skilltune.wizard import run_wizard

FIXTURES = Path(__file__).parent / "fixtures"
REPO_ROOT = Path(__file__).resolve().parent.parent


def _cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "skilltune", *args],
        cwd=str(cwd) if cwd else None,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        timeout=30,
    )


def test_bare_cli_non_tty_prints_quickstart_and_exits_zero() -> None:
    proc = _cli()
    assert proc.returncode == 0
    assert "skilltune ./my-skill" in proc.stdout
    assert "skilltune check" in proc.stdout
    assert "skilltune init" in proc.stdout
    assert "skilltune install-skill" in proc.stdout
    assert "\033[" not in proc.stdout


def test_zero_flag_shorthand_single_file_dir_auto_refresh_and_protection(tmp_path: Path) -> None:
    # Single markdown file shorthand -> <stem>.compiled + -p small alias
    src_file = tmp_path / "triage.md"
    shutil.copy2(FIXTURES / "incident_sop.md", src_file)

    r1 = _cli(str(src_file), "-p", "small", "--json")
    assert r1.returncode == 0, r1.stdout + r1.stderr
    d1 = json.loads(r1.stdout)
    expected_out = tmp_path / "triage.compiled"
    assert Path(d1["dest"]).resolve() == expected_out.resolve()
    assert d1["profile"] == "small-model"
    assert (expected_out / "SKILL.md").is_file()
    assert (expected_out / "scripts" / "validate.py").is_file()

    # Re-compiling without -f auto-refreshes prior skilltune output
    r2 = _cli(str(src_file), "-p", "fsm")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert "profile=hybrid-fsm" in r2.stdout

    # Directory shorthand -> <dir>.compiled with -p compact
    src_dir = tmp_path / "mode_skill"
    shutil.copytree(FIXTURES / "multi_mode_skill", src_dir)
    r3 = _cli(str(src_dir), "-p", "compact", "--json")
    assert r3.returncode == 0, r3.stdout + r3.stderr
    d3 = json.loads(r3.stdout)
    assert Path(d3["dest"]).resolve() == (tmp_path / "mode_skill.compiled").resolve()
    assert d3["profile"] == "compact"

    # Never overwrite an arbitrary non-skilltune non-empty .compiled directory without -f
    guarded_src = tmp_path / "custom_skill"
    shutil.copytree(FIXTURES / "multi_mode_skill", guarded_src)
    guarded_dest = tmp_path / "custom_skill.compiled"
    guarded_dest.mkdir()
    (guarded_dest / "user_notes.txt").write_text("keep me", encoding="utf-8")

    r_blocked = _cli(str(guarded_src))
    assert r_blocked.returncode == 2
    assert "not empty" in r_blocked.stderr

    r_forced = _cli(str(guarded_src), "-f")
    assert r_forced.returncode == 0, r_forced.stdout + r_forced.stderr
    assert (guarded_dest / "user_notes.txt").read_text(encoding="utf-8") == "keep me"


def test_multi_skill_batch_compile_check_lint_audit_skips_compiled_and_venv(tmp_path: Path) -> None:
    skills_dir = tmp_path / "skills"
    shutil.copytree(FIXTURES / "multi_mode_skill", skills_dir / "alpha")
    shutil.copytree(FIXTURES / "bloated_playbook", skills_dir / "beta")
    # Noise directories that must be ignored during discovery
    shutil.copytree(FIXTURES / "malicious_skill", skills_dir / "alpha.compiled")
    (skills_dir / ".venv" / "bin").mkdir(parents=True)
    (skills_dir / ".venv" / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")

    out_dir = tmp_path / "compiled_batch"
    r_comp = _cli(str(skills_dir), "-o", str(out_dir), "-p", "small", "--json")
    assert r_comp.returncode == 0, r_comp.stdout + r_comp.stderr
    payload = json.loads(r_comp.stdout)
    assert payload["batch"] is True
    assert len(payload["results"]) == 2
    assert (out_dir / "alpha" / "SKILL.md").is_file()
    assert (out_dir / "beta" / "SKILL.md").is_file()
    assert not (out_dir / "alpha.compiled").exists()

    r_check = _cli("check", str(out_dir), "--strict", "--json")
    assert r_check.returncode == 0, r_check.stdout + r_check.stderr
    assert json.loads(r_check.stdout)["passed"] is True

    r_lint = _cli("lint", str(out_dir), "--strict", "--json")
    assert r_lint.returncode == 0, r_lint.stdout + r_lint.stderr
    assert len(json.loads(r_lint.stdout)["results"]) == 2

    r_audit = _cli("audit", str(out_dir), "--fail-on", "high", "--json")
    assert r_audit.returncode == 0, r_audit.stdout + r_audit.stderr
    assert json.loads(r_audit.stdout)["passed"] is True


def test_check_auto_discovery_and_malicious_failure(tmp_path: Path) -> None:
    claude_dir = tmp_path / ".claude" / "skills"
    shutil.copytree(FIXTURES / "multi_mode_skill", claude_dir / "clean-one")

    # Pass on clean auto-discovered workspace skill when path omitted
    r_ok = _cli("check", "--json", cwd=tmp_path)
    assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr
    assert json.loads(r_ok.stdout)["passed"] is True

    # Malicious skill fails check cleanly
    r_bad = _cli("check", str(FIXTURES / "malicious_skill"))
    assert r_bad.returncode == 1
    assert "[FAIL]" in r_bad.stdout
    assert "SEC_TROJAN_UNICODE" in r_bad.stdout


def test_init_and_install_skill_pass_zero_errors_warnings_and_security(tmp_path: Path) -> None:
    # skilltune init
    pkg_dir = tmp_path / "starter-skill"
    r_init = _cli("init", str(pkg_dir), "--json")
    assert r_init.returncode == 0, r_init.stdout + r_init.stderr
    init_data = json.loads(r_init.stdout)
    assert Path(init_data["skill_md_path"]).is_file()
    assert Path(init_data["validator_path"]).is_file()

    lr = lint_skill(pkg_dir)
    ar = audit_skill(pkg_dir)
    assert lr.error_count == 0, lr.findings
    assert lr.warning_count == 0, lr.findings
    assert len(ar.findings) == 0, ar.findings

    # Generated validator enforces starter schema
    bad_out = tmp_path / "bad.md"
    bad_out.write_text("# Wrong\nOnly text.\n", encoding="utf-8")
    r_val = _cli("validate", str(pkg_dir), str(bad_out))
    assert r_val.returncode == 1

    good_out = tmp_path / "good.md"
    good_out.write_text("## Summary\nDone cleanly.\n\n## Actions\n1. Check output.\n", encoding="utf-8")
    r_val_ok = _cli("validate", str(pkg_dir), str(good_out))
    assert r_val_ok.returncode == 0, r_val_ok.stdout + r_val_ok.stderr

    # Refuses overwrite without -f
    r_dup = _cli("init", str(pkg_dir))
    assert r_dup.returncode == 2
    r_force = _cli("init", str(pkg_dir), "-f")
    assert r_force.returncode == 0

    # skilltune install-skill targets
    for flag, rel in (
        ("--claude", ".claude/skills/skilltune"),
        ("--codex", ".codex/skills/skilltune"),
        ("--agents", ".agents/skills/skilltune"),
    ):
        r_inst = _cli("install-skill", flag, cwd=tmp_path)
        assert r_inst.returncode == 0, r_inst.stdout + r_inst.stderr
        inst_dir = tmp_path / rel
        assert (inst_dir / "SKILL.md").is_file()
        assert (inst_dir / "scripts" / "validate.py").is_file()
        ilr = lint_skill(inst_dir)
        iar = audit_skill(inst_dir)
        assert ilr.error_count == 0, ilr.findings
        assert ilr.warning_count == 0, ilr.findings
        assert len(iar.findings) == 0, iar.findings

    custom_dir = tmp_path / "custom-agent-skill"
    r_cust = _cli("install-skill", "-o", str(custom_dir), "--json")
    assert r_cust.returncode == 0, r_cust.stdout + r_cust.stderr
    assert Path(json.loads(r_cust.stdout)["skill_md_path"]).is_file()


def test_wizard_scripted_flows_and_eof_exit(tmp_path: Path) -> None:
    shutil.copytree(FIXTURES / "multi_mode_skill", tmp_path / "demo-skill")

    # Flow 1: init (3), check (2), compile (1 -> small, hybrid-fsm), quit (6)
    answers = iter(["3", "wizard-made", "2", "1", "1", "1", "2", "1", "6"])
    logs: list[str] = []
    rc = run_wizard(tmp_path, input_fn=lambda _p: next(answers), print_fn=logs.append)
    assert rc == 0
    joined = "\n".join(logs)
    assert "Created starter skill" in joined
    assert "[PASS]" in joined
    assert "[OK]" in joined
    assert (tmp_path / "demo-skill.compiled" / "SKILL.md").is_file()

    # Flow 2: immediate EOF exits cleanly with 0
    def _raise_eof(_p: str) -> str:
        raise EOFError

    assert run_wizard(tmp_path, input_fn=_raise_eof, print_fn=lambda *_a: None) == 0

    # cli_main with explicit empty list exits 0 without waiting for input
    assert cli_main([]) == 0


def test_readme_follows_ste_zero_hype_style() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    low = readme.lower()
    banned_hype = (
        "seamless",
        "seamlessly",
        "robust",
        "cutting-edge",
        "effortless",
        "effortlessly",
        "leverage",
        "leveraging",
        "utilize",
        "powerful",
        "synergy",
        "harness",
        "game-changer",
        "empower",
    )
    for word in banned_hype:
        assert not re.search(rf"\b{re.escape(word)}\b", low), f"Banned hype word '{word}' found in README.md"
    assert "Method A" in readme and "skilltune install-skill" in readme
    assert "WARNING" in readme and "CAUTION" in readme
