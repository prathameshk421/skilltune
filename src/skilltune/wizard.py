"""Interactive terminal wizard for zero-memorization skilltune workflows."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

from skilltune.compiler import compile_skill, validate_output
from skilltune.discovery import (
    auto_discover_workspace_skills,
    default_output_path,
    discover_skills,
    is_multi_skill_dir,
    is_prior_skilltune_output,
)
from skilltune.linter import lint_skill
from skilltune.models import OutputFormat, Profile
from skilltune.scaffold import init_skill, install_agent_skill
from skilltune.security import audit_skill


def _resolve_profile(raw: str) -> Profile:
    choice = raw.strip().lower()
    mapping = {
        "": Profile.SMALL_MODEL,
        "1": Profile.HYBRID_FSM,
        "fsm": Profile.HYBRID_FSM,
        "hybrid-fsm": Profile.HYBRID_FSM,
        "2": Profile.SMALL_MODEL,
        "small": Profile.SMALL_MODEL,
        "small-model": Profile.SMALL_MODEL,
        "3": Profile.COMPACT,
        "compact": Profile.COMPACT,
    }
    return mapping.get(choice, Profile.SMALL_MODEL)


def _resolve_format(raw: str) -> OutputFormat:
    choice = raw.strip().lower()
    mapping = {
        "": OutputFormat.HYBRID_FSM,
        "1": OutputFormat.HYBRID_FSM,
        "hybrid": OutputFormat.HYBRID_FSM,
        "hybrid-fsm": OutputFormat.HYBRID_FSM,
        "2": OutputFormat.MARKDOWN,
        "md": OutputFormat.MARKDOWN,
        "markdown": OutputFormat.MARKDOWN,
        "3": OutputFormat.XML,
        "xml": OutputFormat.XML,
        "4": OutputFormat.YAML_FSM,
        "yaml": OutputFormat.YAML_FSM,
        "yaml-fsm": OutputFormat.YAML_FSM,
    }
    return mapping.get(choice, OutputFormat.HYBRID_FSM)


def _pick_targets(
    discovered: list[Path],
    input_fn: Callable[[str], str],
    print_fn: Callable[..., None],
    prompt: str,
) -> list[Path]:
    if discovered:
        raw = input_fn(f"{prompt} [1-{len(discovered)}, 'all', or path] (default all): ").strip()
        if not raw or raw.lower() == "all":
            return discovered
        if raw.isdigit():
            idx = int(raw) - 1
            if 0 <= idx < len(discovered):
                return [discovered[idx]]
        return discover_skills(Path(raw))

    raw = input_fn(f"{prompt} [path]: ").strip()
    if not raw:
        raise ValueError("No skill path provided.")
    return discover_skills(Path(raw))


def run_wizard(
    cwd: Path,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[..., None] = print,
) -> int:
    """Run an interactive menu-driven workflow over skills in ``cwd``."""
    try:
        while True:
            discovered = auto_discover_workspace_skills(cwd)
            print_fn("\n=== SkillTune Interactive Menu ===")
            if discovered:
                print_fn("Detected skills:")
                for idx, sk in enumerate(discovered, start=1):
                    print_fn(f"  {idx}) {sk}")
            else:
                print_fn("Detected skills: none in current folder")

            print_fn("\nActions:")
            print_fn("  1) Compile skill(s) to .compiled packages")
            print_fn("  2) Check skill(s) (lint + security)")
            print_fn("  3) Create a new starter skill (init)")
            print_fn("  4) Install skilltune for your coding agent")
            print_fn("  5) Validate a generated output file")
            print_fn("  6) Quit (q)")

            try:
                action = input_fn("\nChoose [1-6]: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print_fn("")
                return 0

            if action in ("6", "q", "quit", "exit"):
                return 0

            try:
                if action == "1":
                    targets = _pick_targets(discovered, input_fn, print_fn, "Select skill(s)")
                    prof_raw = input_fn(
                        "Profile: 1) fsm  2) small [recommended]  3) compact [default 2]: "
                    )
                    profile = _resolve_profile(prof_raw)
                    fmt_raw = input_fn(
                        "Format: 1) hybrid-fsm [default]  2) markdown  3) xml  4) yaml-fsm [default 1]: "
                    )
                    output_format = _resolve_format(fmt_raw)
                    for tgt in targets:
                        dest = default_output_path(tgt)
                        eff_force = is_prior_skilltune_output(dest)
                        if is_multi_skill_dir(tgt):
                            for child in discover_skills(tgt):
                                c_dest = dest / child.name
                                c_force = eff_force or is_prior_skilltune_output(c_dest)
                                res = compile_skill(
                                    child,
                                    c_dest,
                                    profile=profile,
                                    output_format=output_format,
                                    force=c_force,
                                )
                                tok = res.diff_report
                                delta = f"{tok.token_reduction_pct:+.1f}%" if tok else ""
                                print_fn(f"[OK] {child.name} -> {c_dest} ({delta})")
                        else:
                            res = compile_skill(
                                tgt,
                                dest,
                                profile=profile,
                                output_format=output_format,
                                force=eff_force,
                            )
                            tok = res.diff_report
                            delta = f"{tok.token_reduction_pct:+.1f}%" if tok else ""
                            print_fn(f"[OK] {tgt} -> {dest} ({delta})")
                elif action == "2":
                    targets = _pick_targets(discovered, input_fn, print_fn, "Select skill(s)")
                    for tgt in targets:
                        for item in discover_skills(tgt):
                            lr = lint_skill(item)
                            ar = audit_skill(item)
                            status = "PASS" if (lr.passed and ar.passed) else "FAIL"
                            print_fn(
                                f"[{status}] {item} | lint={lr.error_count}E/{lr.warning_count}W | "
                                f"sec={ar.critical_count}C/{ar.high_count}H"
                            )
                elif action == "3":
                    raw_dir = input_fn("Target folder [my-skill]: ").strip() or "my-skill"
                    skill_md, val_py = init_skill(cwd / raw_dir)
                    print_fn(f"[OK] Created starter skill at {skill_md} (validator: {val_py})")
                elif action == "4":
                    print_fn("Install target:")
                    print_fn("  1) Claude Code (.claude/skills/skilltune) [default]")
                    print_fn("  2) Codex (.codex/skills/skilltune)")
                    print_fn("  3) Antigravity / Agents (.agents/skills/skilltune)")
                    print_fn("  4) Global Claude (~/.claude/skills/skilltune)")
                    tchoice = input_fn("Choose [1-4 or custom path]: ").strip()
                    target_map = {
                        "": cwd / ".claude/skills/skilltune",
                        "1": cwd / ".claude/skills/skilltune",
                        "2": cwd / ".codex/skills/skilltune",
                        "3": cwd / ".agents/skills/skilltune",
                        "4": Path.home() / ".claude/skills/skilltune",
                    }
                    inst_dir = target_map.get(tchoice, Path(tchoice))
                    skill_md, _ = install_agent_skill(inst_dir, force=True)
                    print_fn(f"[OK] Installed skilltune agent skill at {skill_md}")
                elif action == "5":
                    pkg_raw = input_fn("Compiled package folder: ").strip()
                    if not pkg_raw:
                        raise ValueError("No compiled package folder provided.")
                    out_raw = input_fn("Output file to check: ").strip()
                    if not out_raw:
                        raise ValueError("No output file provided.")
                    rc, out, err = validate_output(Path(pkg_raw), Path(out_raw))
                    if out.strip():
                        print_fn(out.strip())
                    if err.strip():
                        print_fn(err.strip())
                    print_fn(f"Exit code: {rc}")
                else:
                    print_fn("Enter 1-6 or q to quit.")
            except (FileNotFoundError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
                print_fn(f"[ERROR] {exc}")
    except (EOFError, KeyboardInterrupt):
        print_fn("")
        return 0
