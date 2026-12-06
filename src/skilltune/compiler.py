"""Skill compiler orchestrator, package diffing, and validator runner."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from skilltune.analyzer import analyze_skill, analyze_skill_text
from skilltune.emitter import emit_skill_md
from skilltune.frontmatter import parse_frontmatter
from skilltune.linter import lint_skill, lint_skill_text
from skilltune.models import CompileResult, DiffReport, Finding, OutputFormat, Profile, Severity, SkillIR
from skilltune.optimizer import optimize_ir
from skilltune.parser import extract_script_invocations
from skilltune.security import (
    audit_skill,
    ensure_within_root,
    is_runtime_or_sensitive_file,
    resolve_skill_entry,
    run_validator_safely,
    safe_read_text,
    validate_output_dir,
)
from skilltune.tokens import count_instructions, estimate_tokens
from skilltune.validator_gen import generate_validator_script

_COMPANION_ASSET_DIRS = frozenset(
    {
        "references",
        "reference",
        "rules",
        "docs",
        "guides",
        "examples",
        "templates",
        "assets",
        "lib",
        "schemas",
    }
)


def _normalize_coverage_tokens(text: str) -> list[str]:
    """Normalize Markdown text into lowercase alphanumeric words for coverage matching."""
    cleaned = re.sub(r"[`*_#>~|]", " ", text.lower())
    cleaned = re.sub(r"[^a-z0-9./:@_-]+", " ", cleaned)
    return [w.strip(".,;:!?()[]{}\"'") for w in cleaned.split() if w.strip(".,;:!?()[]{}\"'")]


def compute_content_coverage(orig_text: str, compiled_corpus: str) -> tuple[float, list[str]]:
    """Verify source lines appear in compiled SKILL.md or references/ via 6-word sliding window."""
    try:
        _, orig_body, _ = parse_frontmatter(orig_text, fallback_name="skill")
    except ValueError:
        orig_body = orig_text

    corpus_tokens = _normalize_coverage_tokens(compiled_corpus)
    corpus_joined = " ".join(corpus_tokens)
    corpus_windows: set[tuple[str, ...]] = set()
    if len(corpus_tokens) >= 6:
        for i in range(len(corpus_tokens) - 5):
            corpus_windows.add(tuple(corpus_tokens[i : i + 6]))

    checked = 0
    uncovered: list[str] = []
    in_fence = False
    in_skip_xml: str | None = None

    for raw_line in orig_body.splitlines():
        ls = raw_line.strip()
        if not ls:
            continue
        if in_skip_xml is not None:
            if f"</{in_skip_xml}>" in ls:
                in_skip_xml = None
            continue
        if not in_fence:
            m_skip = re.match(r"^<(workflow_fsm|security_boundary)(?:\s+[^>]*)?>", ls)
            if m_skip:
                tag = m_skip.group(1)
                if f"</{tag}>" not in ls:
                    in_skip_xml = tag
                continue
        if ls.startswith("```") or ls.startswith("~~~"):
            in_fence = not in_fence
            continue
        if not in_fence:
            if ls.startswith("#") or ls.startswith("<") or re.match(r"^[-*_]{3,}$", ls):
                continue
            if re.match(r"^\|[\s:|-]+\|$", ls):
                continue
            if "preflight_checklist" in ls.lower() or "preflight checklist" in ls.lower():
                continue

        # Strip leading list markers before tokenizing
        line_no_bullet = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", ls)
        tokens = _normalize_coverage_tokens(line_no_bullet)
        if len(tokens) < 3:
            continue

        checked += 1
        matched = False
        if len(tokens) >= 6:
            for i in range(len(tokens) - 5):
                if tuple(tokens[i : i + 6]) in corpus_windows:
                    matched = True
                    break
        else:
            phrase = " ".join(tokens)
            if phrase in corpus_joined:
                matched = True

        if not matched:
            uncovered.append(ls[:120])

    if checked == 0:
        return 100.0, []

    pct = round(100.0 * (checked - len(uncovered)) / checked, 1)
    return pct, uncovered


def _load_compiled_corpus(comp_ir: SkillIR) -> str:
    comp_corpus = comp_ir.raw_text
    comp_root = comp_ir.source_path if comp_ir.source_path.is_dir() else comp_ir.source_path.parent
    if comp_ir.is_directory or comp_ir.source_path.name == "SKILL.md":
        for dirname in sorted(_COMPANION_ASSET_DIRS):
            asset_dir = comp_root / dirname
            if asset_dir.is_dir():
                for rf in sorted(asset_dir.rglob("*.md")):
                    if not rf.is_file():
                        continue
                    rel = rf.relative_to(comp_root)
                    if is_runtime_or_sensitive_file(rel):
                        continue
                    comp_corpus += "\n" + safe_read_text(rf, root=comp_root)
    return comp_corpus


def _compute_constraint_preservation(
    orig_ir: SkillIR,
    comp_ir: SkillIR,
    comp_corpus: str | None = None,
) -> tuple[float, list[str]]:
    """Measure % of deterministic constraints and referenced scripts retained in compiled skill."""
    orig = orig_ir.constraints
    comp = comp_ir.constraints

    checks: list[tuple[str, bool]] = []
    for w in orig.forbidden_words:
        comp_words = {cw.lower() for cw in comp.forbidden_words}
        checks.append((f"forbidden_word:{w}", w.lower() in comp_words))

    for sub in orig.forbidden_substrings:
        comp_subs = {cs.lower() for cs in comp.forbidden_substrings}
        checks.append((f"forbidden_substring:{sub}", sub.lower() in comp_subs))

    for h2 in orig.exact_h2_headers:
        checks.append((f"exact_h2:{h2}", h2 in comp.exact_h2_headers))

    for sec in orig.required_sections:
        comp_secs = {cs.lower() for cs in comp.required_sections}
        checks.append((f"required_section:{sec}", sec.lower() in comp_secs))

    for col in orig.required_table_columns:
        checks.append((f"table_col:{col}", col in comp.required_table_columns))

    for jk in orig.json_required_keys:
        checks.append((f"json_key:{jk}", jk in comp.json_required_keys))

    for parent, children in orig.json_nested_keys.items():
        comp_children = comp.json_nested_keys.get(parent, [])
        for ck in children:
            checks.append((f"json_nested_key:{parent}.{ck}", ck in comp_children))

    if orig.forbid_h1:
        checks.append(("forbid_h1", comp.forbid_h1))
    if orig.forbid_em_dash:
        checks.append(("forbid_em_dash", comp.forbid_em_dash))
    if orig.draft_forbid_em_dash:
        checks.append(("draft_forbid_em_dash", comp.draft_forbid_em_dash or comp.forbid_em_dash))
    if orig.forbid_cli_flags:
        checks.append(("forbid_cli_flags", comp.forbid_cli_flags))
    if orig.draft_max_words:
        checks.append((f"draft_max_words:{orig.draft_max_words}", comp.draft_max_words == orig.draft_max_words))
    if orig.draft_max_chars:
        checks.append((f"draft_max_chars:{orig.draft_max_chars}", comp.draft_max_chars == orig.draft_max_chars))

    # Also verify script invocations in SKILL.md survived into compiled SKILL.md or companion docs
    corpus = comp_corpus if comp_corpus is not None else _load_compiled_corpus(comp_ir)

    for inv in extract_script_invocations(orig_ir.raw_text):
        script_name = Path(inv).name
        checks.append((f"script_ref:{script_name}", script_name in corpus))

    if not checks:
        return 100.0, []

    missing = [label for label, ok in checks if not ok]
    pct = round(100.0 * (len(checks) - len(missing)) / len(checks), 1)
    return pct, missing


def diff_skills(orig_path: Path, compiled_path: Path) -> DiffReport:
    """Compare token efficiency, instruction density, lint, security, and constraint coverage."""
    orig_ir = analyze_skill(orig_path)
    comp_ir = analyze_skill(compiled_path)

    orig_lint = lint_skill(orig_path)
    comp_lint = lint_skill(compiled_path)
    orig_audit = audit_skill(orig_path)
    comp_audit = audit_skill(compiled_path)

    reduction = 0.0
    if orig_ir.raw_tokens > 0:
        reduction = round(100.0 * (orig_ir.raw_tokens - comp_ir.raw_tokens) / orig_ir.raw_tokens, 1)

    preserved_pct, missing = _compute_constraint_preservation(orig_ir, comp_ir)
    coverage_pct, uncovered_lines = compute_content_coverage(
        orig_ir.raw_text, _load_compiled_corpus(comp_ir)
    )

    return DiffReport(
        orig_path=str(orig_path),
        compiled_path=str(compiled_path),
        orig_tokens=orig_ir.raw_tokens,
        compiled_tokens=comp_ir.raw_tokens,
        token_reduction_pct=reduction,
        orig_frontmatter_tokens=orig_lint.frontmatter_tokens,
        compiled_frontmatter_tokens=comp_lint.frontmatter_tokens,
        orig_instructions=orig_ir.instruction_count,
        compiled_instructions=comp_ir.instruction_count,
        orig_lint_errors=orig_lint.error_count,
        compiled_lint_errors=comp_lint.error_count,
        orig_lint_warnings=orig_lint.warning_count,
        compiled_lint_warnings=comp_lint.warning_count,
        orig_security_findings=len(orig_audit.findings),
        compiled_security_findings=len(comp_audit.findings),
        constraints_preserved_pct=preserved_pct,
        missing_constraints=missing,
        content_coverage_pct=coverage_pct,
        uncovered_lines=uncovered_lines,
    )


def _safe_copy_package_assets(
    src_root: Path,
    dest_root: Path,
    copy_runtime: bool,
) -> tuple[list[str], list[str], list[str]]:
    """Copy scripts/ and references/ safely from ``src_root`` to ``dest_root``."""
    written: list[str] = []
    copied_scripts: list[str] = []
    skipped_runtime: list[str] = []

    for item in sorted(src_root.rglob("*")):
        rel = item.relative_to(src_root)
        if rel.name == "SKILL.md" and len(rel.parts) == 1:
            continue

        is_runtime = is_runtime_or_sensitive_file(rel)
        if is_runtime:
            if not copy_runtime:
                if item.is_file() or item.is_symlink():
                    skipped_runtime.append(rel.as_posix())
                continue

        if item.is_symlink():
            ensure_within_root(item, src_root)
        if not item.is_file():
            continue

        # Preserve runtime state files (e.g. profile.md, history.md, state/*) at their exact relative path
        if is_runtime:
            target_rel = rel
        # Map root companion .md docs (e.g. sources.md) into references/
        elif rel.parts[0] == "scripts":
            target_rel = rel
            copied_scripts.append(target_rel.as_posix())
        elif rel.parts[0] in _COMPANION_ASSET_DIRS:
            target_rel = rel
        elif len(rel.parts) == 1 and item.suffix.lower() == ".md":
            target_rel = Path("references") / rel.name
        elif copy_runtime:
            target_rel = rel
        else:
            continue

        dest_file = ensure_within_root(dest_root / target_rel, dest_root)
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, dest_file)
        written.append(target_rel.as_posix())

    return written, copied_scripts, skipped_runtime


_KNOWN_SKILL_ROOT_PARENTS = frozenset({".claude", ".codex", ".agents", ".cursor", ".github"})


def _validator_invocation_path(dest: Path, validator_rel: str) -> str:
    """Return a repo-root-safe validator path when dest sits under a known skills directory."""
    parts = dest.resolve().parts
    for idx in range(len(parts) - 2):
        if parts[idx] in _KNOWN_SKILL_ROOT_PARENTS and parts[idx + 1] == "skills":
            skill_sub = "/".join(parts[idx:])
            return f"{skill_sub}/{validator_rel}"
    return validator_rel


def compile_skill(
    source: Path,
    dest: Path,
    *,
    profile: Profile = Profile.HYBRID_FSM,
    output_format: OutputFormat = OutputFormat.HYBRID_FSM,
    offload_lines: int = 20,
    offload_tokens: int = 260,
    max_frontmatter_tokens: int = 85,
    copy_runtime: bool = False,
    force: bool = False,
    dry_run: bool = False,
) -> CompileResult:
    """Compile a SKILL.md file or skill directory into an FSM-Verified Hybrid package."""
    _skill_md, src_root, is_dir = resolve_skill_entry(source)
    if not dry_run:
        validate_output_dir(source, dest, force=force)

    ir = analyze_skill(source, profile=profile)
    ir.output_format = output_format
    optimize_ir(
        ir,
        offload_lines=offload_lines,
        offload_tokens=offload_tokens,
        max_frontmatter_tokens=max_frontmatter_tokens,
    )

    emit_validator = ir.constraints.has_active_checks()
    validator_rel = ""
    validator_cmd_path = ""
    validator_code = ""
    if emit_validator:
        validator_rel = "scripts/validate.py"
        if is_dir and (src_root / "scripts" / "validate.py").exists():
            validator_rel = "scripts/skilltune_validate.py"
        validator_cmd_path = _validator_invocation_path(dest, validator_rel)
        validator_code = generate_validator_script(ir)

    compiled_md = emit_skill_md(
        ir,
        validator_rel_path=validator_cmd_path,
        output_format=output_format,
    )

    if dry_run:
        dry_lint = lint_skill_text(compiled_md, target_label=str(dest), is_dir=False)
        orig_lint = lint_skill(source)
        orig_tokens = ir.raw_tokens
        comp_tokens = estimate_tokens(compiled_md)
        reduction = round(100.0 * (orig_tokens - comp_tokens) / orig_tokens, 1) if orig_tokens else 0.0
        orig_audit = audit_skill(source)

        dry_corpus_parts = [compiled_md]
        for ref in ir.offloaded_references:
            dry_corpus_parts.append(ref.content)
        if is_dir:
            for item in sorted(src_root.rglob("*.md")):
                rel = item.relative_to(src_root)
                if rel.name == "SKILL.md" and len(rel.parts) == 1:
                    continue
                if is_runtime_or_sensitive_file(rel):
                    continue
                if item.is_symlink():
                    try:
                        ensure_within_root(item, src_root)
                    except ValueError:
                        continue
                if not item.is_file():
                    continue
                if rel.parts[0] in _COMPANION_ASSET_DIRS or len(rel.parts) == 1:
                    dry_corpus_parts.append(safe_read_text(item, root=src_root))
        dry_corpus = "\n".join(dry_corpus_parts)

        dry_comp_ir = analyze_skill_text(
            compiled_md,
            source_path=dest,
            profile=profile,
            fallback_name=dest.name or ir.frontmatter.name,
        )
        preserved_pct, missing = _compute_constraint_preservation(
            ir, dry_comp_ir, comp_corpus=dry_corpus
        )
        coverage_pct, uncovered_lines = compute_content_coverage(ir.raw_text, dry_corpus)

        dry_diff = DiffReport(
            orig_path=str(source),
            compiled_path=str(dest),
            orig_tokens=orig_tokens,
            compiled_tokens=comp_tokens,
            token_reduction_pct=reduction,
            orig_frontmatter_tokens=orig_lint.frontmatter_tokens,
            compiled_frontmatter_tokens=dry_lint.frontmatter_tokens,
            orig_instructions=ir.instruction_count,
            compiled_instructions=count_instructions(compiled_md),
            orig_lint_errors=orig_lint.error_count,
            compiled_lint_errors=dry_lint.error_count,
            orig_lint_warnings=orig_lint.warning_count,
            compiled_lint_warnings=dry_lint.warning_count,
            orig_security_findings=len(orig_audit.findings),
            compiled_security_findings=0,
            constraints_preserved_pct=preserved_pct,
            missing_constraints=missing,
            content_coverage_pct=coverage_pct,
            uncovered_lines=uncovered_lines,
        )
        if dry_diff.uncovered_lines:
            sample = "; ".join(dry_diff.uncovered_lines[:3])
            dry_lint.findings.append(
                Finding(
                    code="COMPILE_CONTENT_DROPPED",
                    severity=Severity.MEDIUM,
                    message=(
                        f"{len(dry_diff.uncovered_lines)} source line(s) not matched in compiled "
                        f"output ({dry_diff.content_coverage_pct:.1f}% coverage): {sample}"
                    ),
                    file="SKILL.md",
                    remediation="Review uncovered lines or adjust offload thresholds so no rules are lost.",
                )
            )
        return CompileResult(
            source=str(source),
            dest=str(dest),
            profile=profile.value,
            output_format=output_format.value,
            dry_run=True,
            skill_md_path=str(dest / "SKILL.md"),
            validator_path=str(dest / validator_rel) if emit_validator else "",
            written_files=[],
            offloaded_files=[f"references/{r.filename}" for r in ir.offloaded_references],
            copied_scripts=list(ir.scripts),
            skipped_runtime_files=list(ir.skipped_runtime_files),
            banned_words=list(ir.constraints.forbidden_words),
            lint_report=dry_lint,
            audit_report=orig_audit,
            diff_report=dry_diff,
        )

    dest.mkdir(parents=True, exist_ok=True)
    written_files: list[str] = []
    offloaded_files: list[str] = []
    copied_scripts: list[str] = []
    skipped_runtime = list(ir.skipped_runtime_files)

    if is_dir:
        copied_w, copied_s, skipped_r = _safe_copy_package_assets(
            src_root=src_root,
            dest_root=dest,
            copy_runtime=copy_runtime,
        )
        written_files.extend(copied_w)
        copied_scripts.extend(copied_s)
        skipped_runtime = skipped_r

    # Write offloaded references (avoid overwriting if collision with existing user doc)
    for ref in ir.offloaded_references:
        ref_rel = Path("references") / ref.filename
        ref_rel_str = ref_rel.as_posix()
        ref_dest = ensure_within_root(dest / ref_rel, dest)
        ref_dest.parent.mkdir(parents=True, exist_ok=True)
        ref_dest.write_text(ref.content, encoding="utf-8")
        offloaded_files.append(ref_rel_str)
        if ref_rel_str not in written_files:
            written_files.append(ref_rel_str)

    # Write generated validator script with executable permissions only when checks are active
    val_dest_str = ""
    if emit_validator:
        val_dest = ensure_within_root(dest / validator_rel, dest)
        val_dest.parent.mkdir(parents=True, exist_ok=True)
        val_dest.write_text(validator_code, encoding="utf-8")
        os.chmod(val_dest, 0o755)
        written_files.append(validator_rel)
        val_dest_str = str(val_dest)

    # Write compiled SKILL.md
    skill_dest = ensure_within_root(dest / "SKILL.md", dest)
    skill_dest.write_text(compiled_md, encoding="utf-8")
    written_files.append("SKILL.md")

    # Verify compiled package end-to-end
    lint_report = lint_skill(dest)
    audit_report = audit_skill(dest)
    diff_report = diff_skills(source, dest)

    if diff_report.uncovered_lines:
        sample = "; ".join(diff_report.uncovered_lines[:3])
        lint_report.findings.append(
            Finding(
                code="COMPILE_CONTENT_DROPPED",
                severity=Severity.MEDIUM,
                message=(
                    f"{len(diff_report.uncovered_lines)} source line(s) not matched in compiled "
                    f"output ({diff_report.content_coverage_pct:.1f}% coverage): {sample}"
                ),
                file="SKILL.md",
                remediation="Review uncovered lines or adjust offload thresholds so no rules are lost.",
            )
        )

    return CompileResult(
        source=str(source),
        dest=str(dest),
        profile=profile.value,
        output_format=output_format.value,
        dry_run=False,
        skill_md_path=str(skill_dest),
        validator_path=val_dest_str,
        written_files=sorted(set(written_files)),
        offloaded_files=offloaded_files,
        copied_scripts=copied_scripts,
        skipped_runtime_files=skipped_runtime,
        banned_words=list(ir.constraints.forbidden_words),
        lint_report=lint_report,
        audit_report=audit_report,
        diff_report=diff_report,
    )


def validate_output(
    skill_dir: Path,
    output_file: Path,
    *,
    mode: str = "full",
    max_words: int | None = None,
    max_chars: int | None = None,
    as_json: bool = False,
) -> tuple[int, str, str]:
    """Run a compiled skill package's validator against a generated output file."""
    extra_args = ["--mode", mode]
    if max_words is not None:
        extra_args.extend(["--max-words", str(max_words)])
    if max_chars is not None:
        extra_args.extend(["--max-chars", str(max_chars)])
    if as_json:
        extra_args.append("--json")
    return run_validator_safely(skill_dir, output_file, extra_args=extra_args)
