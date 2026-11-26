"""Command-line interface for skillc."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from skillc.analyzer import analyze_skill
from skillc.compiler import compile_skill, diff_skills, validate_output
from skillc.linter import lint_skill
from skillc.models import Profile, Severity
from skillc.optimizer import optimize_ir
from skillc.security import audit_skill, run_validator_safely


def _print_json(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _cmd_compile(args: argparse.Namespace) -> int:
    profile = Profile(args.profile)
    res = compile_skill(
        source=args.source,
        dest=args.output,
        profile=profile,
        offload_lines=args.offload_lines,
        offload_tokens=args.offload_tokens,
        max_frontmatter_tokens=args.max_frontmatter_tokens,
        copy_runtime=args.copy_runtime,
        force=args.force,
        dry_run=args.dry_run,
    )
    payload = res.to_dict()

    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    if args.as_json:
        _print_json(payload)
    else:
        diff = res.diff_report
        mode_tag = " [DRY-RUN]" if res.dry_run else ""
        print(f"Compiled{mode_tag}: {res.source} -> {res.dest} (profile={res.profile})")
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
        if res.offloaded_files:
            print(f"  Offloaded:    {', '.join(res.offloaded_files)}")
        if res.skipped_runtime_files:
            print(f"  Skipped PII:  {', '.join(res.skipped_runtime_files)}")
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

    if res.lint_report and not res.lint_report.passed:
        return 1
    if res.audit_report and not res.audit_report.passed:
        return 1
    return 0


def _cmd_lint(args: argparse.Namespace) -> int:
    rep = lint_skill(args.path)
    if args.as_json:
        _print_json(rep.to_dict())
    else:
        print(
            f"Lint: {rep.target} | tokens={rep.raw_tokens} "
            f"(fm={rep.frontmatter_tokens}) | instructions={rep.instruction_count}"
        )
        if not rep.findings:
            print("  [PASS] 0 lint findings.")
        for f in rep.findings:
            loc = f":{f.line}" if f.line else ""
            print(f"  [{f.severity.value.upper()}] {f.code} ({f.file or 'SKILL.md'}{loc}): {f.message}")
            if f.remediation:
                print(f"    -> {f.remediation}")

    if not rep.passed:
        return 1
    if args.strict and rep.warning_count > 0:
        return 1
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    rep = audit_skill(args.path)
    fail_on = Severity(args.fail_on)
    failed = rep.fails_threshold(fail_on)

    if args.as_json:
        _print_json(rep.to_dict())
    else:
        print(f"Audit: {rep.target} | files={len(rep.scanned_files)}")
        if not rep.findings:
            print("  [PASS] 0 security findings.")
        for f in rep.findings:
            loc = f":{f.line}" if f.line else ""
            print(f"  [{f.severity.value.upper()}] {f.code} ({f.file or ''}{loc}): {f.message}")
            if f.remediation:
                print(f"    -> {f.remediation}")

    return 1 if failed else 0


def _cmd_validate(args: argparse.Namespace) -> int:
    if args.as_json:
        extra = ["--mode", args.mode, "--json"]
        if args.max_words is not None:
            extra.extend(["--max-words", str(args.max_words)])
        if args.max_chars is not None:
            extra.extend(["--max-chars", str(args.max_chars)])
        rc, out, err = run_validator_safely(args.skill_dir, args.output_file, extra_args=extra)
        if out.strip():
            print(out.strip())
        if err.strip():
            print(err.strip(), file=sys.stderr)
        return rc

    rc, out, err = validate_output(
        args.skill_dir,
        args.output_file,
        mode=args.mode,
        max_words=args.max_words,
        max_chars=args.max_chars,
    )
    if out.strip():
        print(out.strip())
    if err.strip():
        print(err.strip(), file=sys.stderr)
    return rc


def _cmd_inspect(args: argparse.Namespace) -> int:
    ir = analyze_skill(args.path, profile=Profile(args.profile))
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
        if rep.missing_constraints:
            print(f"  Missing:       {', '.join(rep.missing_constraints)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skillc",
        description="Compile, lint, and audit LLM skills into FSM-Verified Hybrid packages.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_comp = sub.add_parser("compile", help="Compile a SKILL.md or skill directory.")
    p_comp.add_argument("source", type=Path)
    p_comp.add_argument("-o", "--output", type=Path, required=True)
    p_comp.add_argument(
        "--profile",
        choices=[p.value for p in Profile],
        default=Profile.HYBRID_FSM.value,
    )
    p_comp.add_argument("--offload-lines", type=int, default=20)
    p_comp.add_argument("--offload-tokens", type=int, default=260)
    p_comp.add_argument("--max-frontmatter-tokens", type=int, default=85)
    p_comp.add_argument("--copy-runtime", action="store_true")
    p_comp.add_argument("--force", action="store_true")
    p_comp.add_argument("--dry-run", action="store_true")
    p_comp.add_argument("--report", type=Path, default=None)
    p_comp.add_argument("--json", dest="as_json", action="store_true")
    p_comp.set_defaults(func=_cmd_compile)

    p_lint = sub.add_parser("lint", help="Lint a skill file or package directory.")
    p_lint.add_argument("path", type=Path)
    p_lint.add_argument("--strict", action="store_true")
    p_lint.add_argument("--json", dest="as_json", action="store_true")
    p_lint.set_defaults(func=_cmd_lint)

    p_audit = sub.add_parser("audit", help="Security audit a skill file or package directory.")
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
        "--profile",
        choices=[p.value for p in Profile],
        default=Profile.HYBRID_FSM.value,
    )
    p_insp.add_argument("--json", dest="as_json", action="store_true")
    p_insp.set_defaults(func=_cmd_inspect)

    p_diff = sub.add_parser("diff", help="Compare original vs compiled skill metrics.")
    p_diff.add_argument("orig", type=Path)
    p_diff.add_argument("compiled", type=Path)
    p_diff.add_argument("--json", dest="as_json", action="store_true")
    p_diff.set_defaults(func=_cmd_diff)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (FileNotFoundError, ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        if getattr(args, "as_json", False):
            _print_json({"error": str(exc)})
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
