"""Command-line interface for skilltune."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from skilltune import __version__
from skilltune.analyzer import analyze_skill
from skilltune.compiler import compile_skill, diff_skills, validate_output
from skilltune.discovery import (
    auto_discover_workspace_skills,
    default_output_path,
    discover_skills,
    is_multi_skill_dir,
    is_prior_skilltune_output,
)
from skilltune.linter import lint_skill
from skilltune.models import CompileResult, OutputFormat, Profile, Severity
from skilltune.optimizer import optimize_ir
from skilltune.scaffold import init_skill, install_agent_skill
from skilltune.security import audit_skill
from skilltune.wizard import run_wizard

_KNOWN_COMMANDS = frozenset(
    {
        "compile",
        "check",
        "lint",
        "audit",
        "validate",
        "inspect",
        "diff",
        "init",
        "install-skill",
        "menu",
    }
)

_PROFILE_ALIASES = {
    "fsm": Profile.HYBRID_FSM,
    "hybrid-fsm": Profile.HYBRID_FSM,
    "small": Profile.SMALL_MODEL,
    "small-model": Profile.SMALL_MODEL,
    "compact": Profile.COMPACT,
}

_FORMAT_ALIASES = {
    "hybrid": OutputFormat.HYBRID_FSM,
    "hybrid-fsm": OutputFormat.HYBRID_FSM,
    "fsm": OutputFormat.HYBRID_FSM,
    "md": OutputFormat.MARKDOWN,
    "markdown": OutputFormat.MARKDOWN,
    "xml": OutputFormat.XML,
    "yaml": OutputFormat.YAML_FSM,
    "yaml-fsm": OutputFormat.YAML_FSM,
}


def _style(text: str, ansi_code: str) -> str:
    if sys.stdout.isatty() and "NO_COLOR" not in os.environ:
        return f"\033[{ansi_code}m{text}\033[0m"
    return text


def _parse_profile(raw: str) -> Profile:
    key = raw.strip().lower()
    if key in _PROFILE_ALIASES:
        return _PROFILE_ALIASES[key]
    choices = ", ".join(["fsm", "small", "compact", "hybrid-fsm", "small-model"])
    raise argparse.ArgumentTypeError(f"Unknown profile '{raw}'. Choose from: {choices}")


def _parse_format(raw: str) -> OutputFormat:
    key = raw.strip().lower()
    if key in _FORMAT_ALIASES:
        return _FORMAT_ALIASES[key]
    choices = ", ".join(["hybrid-fsm", "markdown", "xml", "yaml-fsm"])
    raise argparse.ArgumentTypeError(f"Unknown format '{raw}'. Choose from: {choices}")


def _print_json(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _print_quickstart() -> None:
    print("SkillTune (skilltune) - Compile and verify LLM skills")
    print("")
    print("Common tasks:")
    print("  skilltune ./my-skill             Compile a skill into ./my-skill.compiled")
    print("  skilltune ./my-skill -p small    Compile with tables and schemas for small models")
    print("  skilltune ./my-skill -F markdown Emit Markdown instead of Hybrid-FSM (or xml, yaml)")
    print("  skilltune .claude/skills/        Compile every skill in a folder")
    print("  skilltune check                  Run lint and security checks on workspace skills")
    print("  skilltune init ./new-skill       Create a starter skill package and validator")
    print("  skilltune install-skill          Install skilltune instructions for your coding agent")
    print("  skilltune menu                   Open interactive menu")
    print("  skilltune --help                 Show all commands and flags")


def _print_single_compile(res: CompileResult) -> None:
    diff = res.diff_report
    mode_tag = " [DRY-RUN]" if res.dry_run else ""
    ok_tag = _style("Compiled", "32")
    print(f"{ok_tag}{mode_tag}: {res.source} -> {res.dest} (profile={res.profile}, format={res.output_format})")
    if diff:
        print(
            f"  Tokens:       {diff.orig_tokens} -> {diff.compiled_tokens} "
            f"({diff.token_reduction_pct:+.1f}% reduction)"
        )
        print(
            f"  Frontmatter:  {diff.orig_frontmatter_tokens} -> {diff.compiled_frontmatter_tokens} tokens"
        )
        print(
            f"  Instructions: {diff.orig_instructions} -> {diff.compiled_instructions}"
        )
        print(f"  Constraints:  {diff.constraints_preserved_pct:.1f}% preserved")
        if diff.uncovered_lines:
            print(
                f"  Coverage:     {diff.content_coverage_pct:.1f}% "
                f"({len(diff.uncovered_lines)} source line(s) unmatched)"
            )
    if res.offloaded_files:
        print(f"  Offloaded:    {', '.join(res.offloaded_files)}")
    if res.skipped_runtime_files:
        print(f"  Skipped PII:  {', '.join(res.skipped_runtime_files)}")
    if res.banned_words:
        print(f"  Banned words: {', '.join(res.banned_words)}")
    if res.validator_path:
        print(f"  Validator:    {res.validator_path}")
    if res.lint_report:
        print(
            f"  Lint:         {res.lint_report.error_count} errors, "
            f"{res.lint_report.warning_count} warnings"
        )
    if res.audit_report:
        print(
            f"  Security:     {res.audit_report.critical_count} critical, "
            f"{res.audit_report.high_count} high, {len(res.audit_report.findings)} total"
        )
    if not res.dry_run and res.validator_path:
        print(f"  Next:         skilltune validate {res.dest} <output_file>")


def _cmd_compile(args: argparse.Namespace) -> int:
    profile: Profile = args.profile
    output_format: OutputFormat = args.output_format
    out_root = args.output if args.output is not None else default_output_path(args.source)
    auto_force = args.force or (args.output is None and is_prior_skilltune_output(out_root))

    if is_multi_skill_dir(args.source):
        if not args.dry_run:
            src_resolved = args.source.resolve()
            out_resolved = out_root.resolve()
            if out_resolved == src_resolved:
                raise ValueError(
                    "Refusing in-place compilation: output directory matches source directory"
                )
            if out_resolved.is_relative_to(src_resolved):
                raise ValueError(
                    "Refusing compilation: output directory cannot be inside source directory"
                )
            if src_resolved.is_relative_to(out_resolved):
                raise ValueError(
                    "Refusing compilation: source directory cannot be inside output directory"
                )
            if out_root.exists():
                if not out_root.is_dir():
                    raise ValueError(f"Output path exists and is not a directory: {out_root}")
                if not auto_force and any(out_root.iterdir()):
                    raise ValueError(
                        f"Output directory '{out_root}' is not empty (pass --force to overwrite)"
                    )
        children = discover_skills(args.source)
        results: list[CompileResult] = []
        for child in children:
            c_dest = out_root / child.name
            c_force = args.force or auto_force or is_prior_skilltune_output(c_dest)
            res = compile_skill(
                source=child,
                dest=c_dest,
                profile=profile,
                output_format=output_format,
                offload_lines=args.offload_lines,
                offload_tokens=args.offload_tokens,
                max_frontmatter_tokens=args.max_frontmatter_tokens,
                copy_runtime=args.copy_runtime,
                force=c_force,
                dry_run=args.dry_run,
            )
            results.append(res)

        all_ok = all(
            (not r.lint_report or r.lint_report.passed)
            and (not r.audit_report or r.audit_report.passed)
            for r in results
        )
        payload = {
            "batch": True,
            "source": str(args.source),
            "dest": str(out_root),
            "profile": profile.value,
            "output_format": output_format.value,
            "passed": all_ok,
            "results": [r.to_dict() for r in results],
        }
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

        if args.as_json:
            _print_json(payload)
        else:
            mode_tag = " [DRY-RUN]" if args.dry_run else ""
            print(
                f"Batch compiled{mode_tag}: {len(results)} skills from {args.source} -> {out_root} "
                f"(profile={profile.value})"
            )
            for r in results:
                d = r.diff_report
                tok_str = (
                    f"{d.orig_tokens}->{d.compiled_tokens} ({d.token_reduction_pct:+.1f}%)"
                    if d
                    else ""
                )
                lint_str = (
                    f"{r.lint_report.error_count}E/{r.lint_report.warning_count}W"
                    if r.lint_report
                    else ""
                )
                sec_str = (
                    f"{r.audit_report.critical_count}C/{r.audit_report.high_count}H"
                    if r.audit_report
                    else ""
                )
                name = Path(r.source).name
                print(f"  - {name}: {tok_str} | lint {lint_str} | sec {sec_str} -> {r.dest}")
            if not args.dry_run:
                print(f"  Next: skilltune check {out_root}")
        return 0 if all_ok else 1

    res = compile_skill(
        source=args.source,
        dest=out_root,
        profile=profile,
        output_format=output_format,
        offload_lines=args.offload_lines,
        offload_tokens=args.offload_tokens,
        max_frontmatter_tokens=args.max_frontmatter_tokens,
        copy_runtime=args.copy_runtime,
        force=auto_force,
        dry_run=args.dry_run,
    )
    payload = res.to_dict()

    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    if args.as_json:
        _print_json(payload)
    else:
        _print_single_compile(res)

    if res.lint_report and not res.lint_report.passed:
        return 1
    if res.audit_report and not res.audit_report.passed:
        return 1
    return 0


def _print_lint_report(rep) -> None:
    print(
        f"Lint: {rep.target} | tokens={rep.raw_tokens} "
        f"(fm={rep.frontmatter_tokens}) | instructions={rep.instruction_count}"
    )
    if not rep.findings:
        print(f"  [{_style('PASS', '32')}] 0 lint findings.")
    for f in rep.findings:
        loc = f":{f.line}" if f.line else ""
        print(f"  [{f.severity.value.upper()}] {f.code} ({f.file or 'SKILL.md'}{loc}): {f.message}")
        if f.remediation:
            print(f"    -> {f.remediation}")


def _cmd_lint(args: argparse.Namespace) -> int:
    if is_multi_skill_dir(args.path):
        reports = [lint_skill(child) for child in discover_skills(args.path)]
        all_ok = all(r.passed and (not args.strict or r.warning_count == 0) for r in reports)
        if args.as_json:
            _print_json({"batch": True, "passed": all_ok, "results": [r.to_dict() for r in reports]})
        else:
            for r in reports:
                _print_lint_report(r)
        return 0 if all_ok else 1

    rep = lint_skill(args.path)
    if args.as_json:
        _print_json(rep.to_dict())
    else:
        _print_lint_report(rep)

    if not rep.passed:
        return 1
    if args.strict and rep.warning_count > 0:
        return 1
    return 0


def _print_audit_report(rep) -> None:
    print(f"Audit: {rep.target} | files={len(rep.scanned_files)}")
    if not rep.findings:
        print(f"  [{_style('PASS', '32')}] 0 security findings.")
    for f in rep.findings:
        loc = f":{f.line}" if f.line else ""
        print(f"  [{f.severity.value.upper()}] {f.code} ({f.file or ''}{loc}): {f.message}")
        if f.remediation:
            print(f"    -> {f.remediation}")


def _cmd_audit(args: argparse.Namespace) -> int:
    fail_on = Severity(args.fail_on)
    if is_multi_skill_dir(args.path):
        reports = [audit_skill(child) for child in discover_skills(args.path)]
        failed = any(r.fails_threshold(fail_on) for r in reports)
        if args.as_json:
            _print_json(
                {
                    "batch": True,
                    "passed": not failed,
                    "results": [r.to_dict() for r in reports],
                }
            )
        else:
            for r in reports:
                _print_audit_report(r)
        return 1 if failed else 0

    rep = audit_skill(args.path)
    failed = rep.fails_threshold(fail_on)

    if args.as_json:
        _print_json(rep.to_dict())
    else:
        _print_audit_report(rep)

    return 1 if failed else 0


def _cmd_check(args: argparse.Namespace) -> int:
    fail_on = Severity(args.fail_on)
    if args.path is None:
        targets = auto_discover_workspace_skills(Path.cwd())
        if not targets:
            raise FileNotFoundError(
                "No SKILL.md found in workspace. Pass a path or run 'skilltune init'."
            )
    else:
        targets = discover_skills(args.path)

    entries: list[dict[str, object]] = []
    all_passed = True

    for tgt in targets:
        lr = lint_skill(tgt)
        ar = audit_skill(tgt)
        lint_ok = lr.passed and (not args.strict or lr.warning_count == 0)
        sec_ok = not ar.fails_threshold(fail_on)
        ok = lint_ok and sec_ok
        if not ok:
            all_passed = False
        entries.append(
            {
                "target": str(tgt),
                "passed": ok,
                "lint": lr.to_dict(),
                "audit": ar.to_dict(),
                "_lr": lr,
                "_ar": ar,
            }
        )

    if args.as_json:
        clean_entries = [
            {k: v for k, v in e.items() if not k.startswith("_")}
            for e in entries
        ]
        _print_json(
            {
                "passed": all_passed,
                "strict": args.strict,
                "fail_on": fail_on.value,
                "results": clean_entries,
            }
        )
        return 0 if all_passed else 1

    for e in entries:
        lr = e["_lr"]
        ar = e["_ar"]
        tag = _style("PASS", "32") if e["passed"] else _style("FAIL", "31")
        print(
            f"[{tag}] {e['target']} | tokens={lr.raw_tokens} (fm={lr.frontmatter_tokens}) | "
            f"lint={lr.error_count}E/{lr.warning_count}W | sec={ar.critical_count}C/{ar.high_count}H"
        )
        for f in lr.findings:
            loc = f":{f.line}" if f.line else ""
            print(f"  [LINT:{f.severity.value.upper()}] {f.code} ({f.file or 'SKILL.md'}{loc}): {f.message}")
            if f.remediation:
                print(f"    -> {f.remediation}")
        for f in ar.findings:
            loc = f":{f.line}" if f.line else ""
            print(f"  [SEC:{f.severity.value.upper()}] {f.code} ({f.file or ''}{loc}): {f.message}")
            if f.remediation:
                print(f"    -> {f.remediation}")

    return 0 if all_passed else 1


def _cmd_validate(args: argparse.Namespace) -> int:
    rc, out, err = validate_output(
        args.skill_dir,
        args.output_file,
        mode=args.mode,
        max_words=args.max_words,
        max_chars=args.max_chars,
        as_json=args.as_json,
    )
    if out.strip():
        print(out.strip())
    if err.strip():
        print(err.strip(), file=sys.stderr)
    return rc


def _cmd_inspect(args: argparse.Namespace) -> int:
    ir = analyze_skill(args.path, profile=args.profile)
    optimize_ir(ir)
    if args.as_json:
        _print_json(ir.to_dict())
    else:
        print(f"Inspect: {ir.frontmatter.name} (tokens={ir.raw_tokens}, instructions={ir.instruction_count})")
        print(f"  FSM nodes ({len(ir.fsm.nodes)}): {', '.join(n.id for n in ir.fsm.nodes)}")
        print(f"  Decision rules: {len(ir.decision_rules)}")
        print(f"  Forbidden words: {len(ir.constraints.forbidden_words)}")
        print(f"  JSON keys: {ir.constraints.json_required_keys}")
        print(f"  Offload candidates: {[r.filename for r in ir.offloaded_references]}")
        print(f"  Skipped runtime/PII: {ir.skipped_runtime_files}")
    return 0


def _cmd_diff(args: argparse.Namespace) -> int:
    rep = diff_skills(args.orig, args.compiled)
    if args.as_json:
        _print_json(rep.to_dict())
    else:
        print(f"Diff: {rep.orig_path} vs {rep.compiled_path}")
        print(f"  Tokens:        {rep.orig_tokens} -> {rep.compiled_tokens} ({rep.token_reduction_pct:+.1f}%)")
        print(f"  Frontmatter:   {rep.orig_frontmatter_tokens} -> {rep.compiled_frontmatter_tokens}")
        print(f"  Instructions:  {rep.orig_instructions} -> {rep.compiled_instructions}")
        print(f"  Lint errors:   {rep.orig_lint_errors} -> {rep.compiled_lint_errors}")
        print(f"  Lint warnings: {rep.orig_lint_warnings} -> {rep.compiled_lint_warnings}")
        print(f"  Sec findings:  {rep.orig_security_findings} -> {rep.compiled_security_findings}")
        print(f"  Constraints:   {rep.constraints_preserved_pct:.1f}% preserved")
        print(f"  Coverage:      {rep.content_coverage_pct:.1f}% source lines matched")
        if rep.missing_constraints:
            print(f"  Missing:       {', '.join(rep.missing_constraints)}")
        if rep.uncovered_lines:
            print(f"  Uncovered:     {len(rep.uncovered_lines)} line(s)")
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    skill_md, validator_py = init_skill(
        args.path,
        name=args.name,
        description=args.description,
        force=args.force,
    )
    payload = {
        "path": str(args.path),
        "skill_md_path": str(skill_md),
        "validator_path": str(validator_py),
    }
    if args.as_json:
        _print_json(payload)
    else:
        print(f"{_style('[OK]', '32')} Created starter skill at {skill_md}")
        print(f"  Validator: {validator_py}")
        print(f"  Next:      skilltune check {args.path}")
    return 0


def _cmd_install_skill(args: argparse.Namespace) -> int:
    base = Path.home() if args.is_global else Path.cwd()
    if args.output is not None:
        target_dir = args.output
    elif args.codex:
        target_dir = base / ".codex/skills/skilltune"
    elif args.agents:
        target_dir = base / ".agents/skills/skilltune"
    else:
        target_dir = base / ".claude/skills/skilltune"

    skill_md, validator_py = install_agent_skill(target_dir, force=args.force)
    payload = {
        "target_dir": str(target_dir),
        "skill_md_path": str(skill_md),
        "validator_path": str(validator_py),
    }
    if args.as_json:
        _print_json(payload)
    else:
        print(f"{_style('[OK]', '32')} Installed skilltune agent skill at {skill_md}")
        print(f"  Validator: {validator_py}")
        print(
            '  Try:       Ask your agent "Compile my skills in .claude/skills/ with skilltune using the small profile."'
        )
    return 0


def _cmd_menu(_args: argparse.Namespace) -> int:
    return run_wizard(Path.cwd())


def build_parser() -> argparse.ArgumentParser:
    epilog = (
        "Everyday workflows:\n"
        "  skilltune ./my-skill             Compile a skill into ./my-skill.compiled\n"
        "  skilltune ./my-skill -p small    Compile with small-model tables and JSON schema\n"
        "  skilltune .claude/skills/        Compile every skill in a folder\n"
        "  skilltune check                  Run lint and security checks across project skills\n"
        "  skilltune init ./new-skill       Create a new starter skill + validate.py\n"
        "  skilltune install-skill          Install skilltune instructions for Claude, Codex, or Agents\n"
        "  skilltune menu                   Open interactive menu\n"
    )
    parser = argparse.ArgumentParser(
        prog="skilltune",
        description="Compile, check, and audit LLM skills into FSM-Verified Hybrid packages.",
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"skilltune {__version__}",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_comp = sub.add_parser("compile", help="Compile a SKILL.md, directory, or skills folder.")
    p_comp.add_argument("source", type=Path)
    p_comp.add_argument("-o", "--output", type=Path, default=None)
    p_comp.add_argument(
        "-p",
        "--profile",
        type=_parse_profile,
        default=Profile.HYBRID_FSM,
        metavar="{fsm,small,compact}",
    )
    p_comp.add_argument(
        "-F",
        "--format",
        dest="output_format",
        type=_parse_format,
        default=OutputFormat.HYBRID_FSM,
        metavar="{hybrid,markdown,xml,yaml}",
        help="Target compiled skill format (default: hybrid-fsm).",
    )
    p_comp.add_argument("--offload-lines", type=int, default=20)
    p_comp.add_argument("--offload-tokens", type=int, default=260)
    p_comp.add_argument("--max-frontmatter-tokens", type=int, default=85)
    p_comp.add_argument("--copy-runtime", action="store_true")
    p_comp.add_argument("-f", "--force", action="store_true")
    p_comp.add_argument("-n", "--dry-run", action="store_true")
    p_comp.add_argument("--report", type=Path, default=None)
    p_comp.add_argument("--json", dest="as_json", action="store_true")
    p_comp.set_defaults(func=_cmd_compile)

    p_chk = sub.add_parser("check", help="Run both lint and security checks on skill(s).")
    p_chk.add_argument("path", type=Path, nargs="?", default=None)
    p_chk.add_argument("--strict", action="store_true")
    p_chk.add_argument(
        "--fail-on",
        choices=["critical", "high", "medium", "low"],
        default="high",
    )
    p_chk.add_argument("--json", dest="as_json", action="store_true")
    p_chk.set_defaults(func=_cmd_check)

    p_lint = sub.add_parser("lint", help="Lint a skill file, package directory, or skills folder.")
    p_lint.add_argument("path", type=Path)
    p_lint.add_argument("--strict", action="store_true")
    p_lint.add_argument("--json", dest="as_json", action="store_true")
    p_lint.set_defaults(func=_cmd_lint)

    p_audit = sub.add_parser("audit", help="Security audit a skill file, directory, or skills folder.")
    p_audit.add_argument("path", type=Path)
    p_audit.add_argument(
        "--fail-on",
        choices=["critical", "high", "medium", "low"],
        default="high",
    )
    p_audit.add_argument("--json", dest="as_json", action="store_true")
    p_audit.set_defaults(func=_cmd_audit)

    p_val = sub.add_parser("validate", help="Run a compiled skill's validate.py gate.")
    p_val.add_argument("skill_dir", type=Path)
    p_val.add_argument("output_file", type=Path)
    p_val.add_argument("--mode", choices=("full", "draft"), default="full")
    p_val.add_argument("--max-words", type=int, default=None)
    p_val.add_argument("--max-chars", type=int, default=None)
    p_val.add_argument("--json", dest="as_json", action="store_true")
    p_val.set_defaults(func=_cmd_validate)

    p_insp = sub.add_parser("inspect", help="Inspect extracted IR and FSM without writing files.")
    p_insp.add_argument("path", type=Path)
    p_insp.add_argument(
        "-p",
        "--profile",
        type=_parse_profile,
        default=Profile.HYBRID_FSM,
        metavar="{fsm,small,compact}",
    )
    p_insp.add_argument("--json", dest="as_json", action="store_true")
    p_insp.set_defaults(func=_cmd_inspect)

    p_diff = sub.add_parser("diff", help="Compare original vs compiled skill metrics.")
    p_diff.add_argument("orig", type=Path)
    p_diff.add_argument("compiled", type=Path)
    p_diff.add_argument("--json", dest="as_json", action="store_true")
    p_diff.set_defaults(func=_cmd_diff)

    p_init = sub.add_parser("init", help="Create a new ASD-STE100 hybrid skill package.")
    p_init.add_argument("path", type=Path, nargs="?", default=Path("my-skill"))
    p_init.add_argument("--name", type=str, default=None)
    p_init.add_argument("--description", type=str, default=None)
    p_init.add_argument("-f", "--force", action="store_true")
    p_init.add_argument("--json", dest="as_json", action="store_true")
    p_init.set_defaults(func=_cmd_init)

    p_inst = sub.add_parser(
        "install-skill",
        help="Install skilltune instructions so your coding agent can run skilltune for you.",
    )
    tgt_grp = p_inst.add_mutually_exclusive_group()
    tgt_grp.add_argument("--claude", action="store_true")
    tgt_grp.add_argument("--codex", action="store_true")
    tgt_grp.add_argument("--agents", action="store_true")
    p_inst.add_argument("--global", dest="is_global", action="store_true")
    p_inst.add_argument("-o", "--output", type=Path, default=None)
    p_inst.add_argument("-f", "--force", action="store_true")
    p_inst.add_argument("--json", dest="as_json", action="store_true")
    p_inst.set_defaults(func=_cmd_install_skill)

    p_menu = sub.add_parser("menu", help="Open the interactive skilltune wizard.")
    p_menu.set_defaults(func=_cmd_menu)

    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv:
        if argv is None and sys.stdin.isatty() and sys.stdout.isatty():
            return run_wizard(Path.cwd())
        _print_quickstart()
        return 0

    if raw_argv[0] not in _KNOWN_COMMANDS and not raw_argv[0].startswith("-"):
        raw_argv = ["compile", *raw_argv]

    parser = build_parser()
    args = parser.parse_args(raw_argv)
    try:
        return args.func(args)
    except (FileNotFoundError, ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        if getattr(args, "as_json", False):
            _print_json({"passed": False, "error": str(exc)})
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
