"""Structural, token-budget, and instruction-density linter for LLM skills."""

from __future__ import annotations

import re
from pathlib import Path

from skilltune.analyzer import extract_constraints
from skilltune.frontmatter import parse_frontmatter
from skilltune.fsm import validate_mermaid_fsm
from skilltune.models import Finding, LintReport, Severity, TableBlock
from skilltune.parser import (
    extract_markdown_links,
    extract_script_invocations,
    extract_xml_blocks,
    find_security_boundary_ranges,
    parse_markdown,
)
from skilltune.security import (
    ensure_within_root,
    is_runtime_or_sensitive_file,
    resolve_skill_entry,
    safe_read_text,
)
from skilltune.tokens import count_instructions, estimate_tokens

_MERMAID_FENCE_RE = re.compile(r"```mermaid\s*\n(.*?)\n```", re.DOTALL)
_UNTRUSTED_HINT_RE = re.compile(
    r"\b(?:untrusted|incidents?|commit|resume|job\s+description|job\s+board|reddit|glassdoor|notes?)\b",
    re.IGNORECASE,
)


_KNOWN_SKILLS_PREFIX_RE = re.compile(
    r"^(?:\.(?:claude|codex|agents|cursor|github)/)?skills/([^/]+)/(.+)$"
)


def _find_git_root(start: Path) -> Path | None:
    """Walk upward from ``start`` to locate the nearest directory containing ``.git``."""
    cur = start.resolve()
    for parent in (cur, *cur.parents):
        if (parent / ".git").exists():
            return parent
    return None


def _path_exists_in_skill_or_repo(target: str, root: Path) -> bool:
    """Resolve ``target`` against the skill root, repo root, or sibling skill directories."""
    target_path = Path(target)
    if target_path.is_absolute():
        return target_path.exists()

    # 1. Directly inside the skill package root
    try:
        resolved = ensure_within_root(root / target_path, root)
        if resolved.exists():
            return True
    except ValueError:
        pass

    # 2. Sibling skill path (e.g. ../other-skill/scripts/foo.py)
    if target.startswith("../"):
        try:
            sib_resolved = (root / target_path).resolve()
            if sib_resolved.exists() and root.resolve().parent in sib_resolved.parents:
                return True
        except OSError:
            pass

    # 3. Repo-root-relative path (walk up to nearest .git parent)
    git_root = _find_git_root(root)
    if git_root is not None:
        try:
            repo_candidate = ensure_within_root(git_root / target_path, git_root)
            if repo_candidate.exists():
                return True
        except ValueError:
            pass

    # 4. Known skills-directory prefix (e.g. .claude/skills/<name>/scripts/find.py)
    m_pref = _KNOWN_SKILLS_PREFIX_RE.match(target.lstrip("./"))
    if m_pref:
        skill_dir_name, inner_rel = m_pref.group(1), m_pref.group(2)
        if skill_dir_name == root.name and (root / inner_rel).exists():
            return True
        sibling_candidate = root.parent / skill_dir_name / inner_rel
        if sibling_candidate.exists():
            return True

    return False


def lint_skill_text(
    raw_text: str,
    target_label: str,
    root: Path | None = None,
    is_dir: bool = False,
) -> LintReport:
    """Lint raw SKILL.md text with optional directory-level script/reference checks."""
    findings: list[Finding] = []

    try:
        fm, body, body_start = parse_frontmatter(raw_text, fallback_name=Path(target_label).stem)
    except ValueError as exc:
        findings.append(
            Finding(
                code="LINT_INVALID_FRONTMATTER",
                severity=Severity.CRITICAL,
                message=str(exc),
                line=1,
                file="SKILL.md",
                remediation="Use safe plain YAML key/value frontmatter.",
            )
        )
        return LintReport(
            target=target_label,
            raw_tokens=estimate_tokens(raw_text),
            frontmatter_tokens=0,
            instruction_count=count_instructions(raw_text),
            findings=findings,
        )

    raw_tokens = estimate_tokens(raw_text)
    fm_tokens = estimate_tokens(fm.description) + estimate_tokens(fm.name)
    instr_count = count_instructions(raw_text)

    if not fm.had_frontmatter or not fm.description:
        findings.append(
            Finding(
                code="LINT_MISSING_FRONTMATTER",
                severity=Severity.HIGH,
                message="SKILL.md is missing YAML frontmatter or description for progressive discovery",
                line=1,
                file="SKILL.md",
                remediation="Add '---\\nname: ...\\ndescription: ...\\n---' header under 100 tokens.",
            )
        )
    elif fm_tokens > 160:
        findings.append(
            Finding(
                code="LINT_FRONTMATTER_BLOAT",
                severity=Severity.HIGH,
                message=f"Frontmatter uses ~{fm_tokens} tokens (limit 160 for progressive disclosure)",
                line=1,
                file="SKILL.md",
                remediation="Compress description under ~80 tokens keeping core action + trigger clause.",
            )
        )
    elif fm_tokens > 100:
        findings.append(
            Finding(
                code="LINT_FRONTMATTER_BLOAT",
                severity=Severity.MEDIUM,
                message=f"Frontmatter uses ~{fm_tokens} tokens (recommended <= 100)",
                line=1,
                file="SKILL.md",
                remediation="Trim secondary details out of frontmatter description.",
            )
        )

    if raw_tokens > 5000:
        findings.append(
            Finding(
                code="LINT_TOKEN_BLOAT",
                severity=Severity.HIGH,
                message=f"SKILL.md is ~{raw_tokens} tokens (>5000 triggers severe context rot)",
                line=1,
                file="SKILL.md",
                remediation="Compile with skilltune to offload tables and auxiliary prose to references/.",
            )
        )
    elif raw_tokens > 2500:
        findings.append(
            Finding(
                code="LINT_TOKEN_BLOAT",
                severity=Severity.MEDIUM,
                message=f"SKILL.md is ~{raw_tokens} tokens (recommended <= 2500)",
                line=1,
                file="SKILL.md",
                remediation="Offload large tables and detailed examples into references/*.md.",
            )
        )

    if instr_count > 300:
        findings.append(
            Finding(
                code="LINT_IFSCALE_DENSITY",
                severity=Severity.HIGH,
                message=f"Instruction load is {instr_count} (>300 exceeds IFScale reliability ceiling)",
                line=1,
                file="SKILL.md",
                remediation=(
                    "Split auxiliary rules into references/ and enforce "
                    "deterministic checks via scripts/validate.py."
                ),
            )
        )
    elif instr_count > 150:
        findings.append(
            Finding(
                code="LINT_IFSCALE_DENSITY",
                severity=Severity.MEDIUM,
                message=f"Instruction load is {instr_count} (>150 enters IFScale degradation zone)",
                line=1,
                file="SKILL.md",
                remediation="Consolidate rules into an explicit FSM and deterministic scripts.",
            )
        )

    xml_blocks, unbalanced = extract_xml_blocks(body, start_line=body_start)
    for tag, lineno in unbalanced:
        findings.append(
            Finding(
                code="LINT_UNCLOSED_XML",
                severity=Severity.HIGH,
                message=f"Unbalanced or unclosed structural XML tag <{tag}>",
                line=lineno,
                file="SKILL.md",
                remediation=f"Ensure matching <{tag}> and </{tag}> tags.",
            )
        )

    xml_by_tag: dict[str, list] = {}
    for xb in xml_blocks:
        xml_by_tag.setdefault(xb.tag, []).append(xb)

    if _UNTRUSTED_HINT_RE.search(body) and not find_security_boundary_ranges(
        body, xml_blocks=xml_blocks, start_line=body_start
    ):
        findings.append(
            Finding(
                code="LINT_MISSING_SECURITY_BOUNDARY",
                severity=Severity.HIGH,
                message="Skill handles external/untrusted data without an XML <security_boundary>",
                line=body_start,
                file="SKILL.md",
                remediation="Isolate untrusted inputs and anti-injection rules inside <security_boundary>.",
            )
        )

    # Validate Mermaid FSM + <state id="..."> alignment when present
    fsm_blocks = xml_by_tag.get("workflow_fsm", []) + xml_by_tag.get("topology", [])
    if fsm_blocks:
        fsm_nodes: set[str] = set()
        for fb in fsm_blocks:
            mf_m = _MERMAID_FENCE_RE.search(fb.content)
            mermaid_src = mf_m.group(1) if mf_m else fb.content
            fsm_findings, nodes = validate_mermaid_fsm(mermaid_src)
            for ff in fsm_findings:
                ff.line = fb.start_line
                ff.file = "SKILL.md"
                findings.append(ff)
            fsm_nodes.update(nodes)

        state_blocks = xml_by_tag.get("state", [])
        for sb in state_blocks:
            sid = sb.attrs.get("id", "").strip()
            if not sid:
                findings.append(
                    Finding(
                        code="LINT_STATE_MISMATCH",
                        severity=Severity.HIGH,
                        message="<state> block missing required id=\"...\" attribute",
                        line=sb.start_line,
                        file="SKILL.md",
                        remediation="Add id=\"<NODE_ID>\" matching a node in <workflow_fsm>.",
                    )
                )
            elif fsm_nodes and sid not in fsm_nodes:
                findings.append(
                    Finding(
                        code="LINT_STATE_MISMATCH",
                        severity=Severity.HIGH,
                        message=f'<state id="{sid}"> does not exist in <workflow_fsm>',
                        line=sb.start_line,
                        file="SKILL.md",
                        remediation="Ensure every <state id> matches a node ID in <workflow_fsm>.",
                    )
                )

    sections = parse_markdown(body, start_line=body_start)
    constraints = extract_constraints(body, sections)

    # Detect schema-omission bug (mentions JSON contract/keys without enumerating keys)
    if (
        re.search(r"single\s+(?:fenced\s+)?`?json`?\s+block|machine\s+(?:dispatch|summary)", body, re.IGNORECASE)
        and not constraints.json_required_keys
    ):
        findings.append(
            Finding(
                code="LINT_SCHEMA_INCOMPLETE",
                severity=Severity.HIGH,
                message="Skill specifies a JSON output block without listing exact top-level keys",
                line=body_start,
                file="SKILL.md",
                remediation="Enumerate exact top-level and nested item keys inside <output_schema>.",
            )
        )
    if (
        re.search(r"each\s+(?:incident|item|entry|object)\b", body, re.IGNORECASE)
        and constraints.json_required_keys
        and not constraints.json_nested_keys
        and re.search(r"`?(?:incidents|items|entries)`?", body)
        and not re.search(r"each\s+`?\w+`?\s+item\s+object\s+MUST\s+have\s+exact\s+keys", body)
    ):
        findings.append(
            Finding(
                code="LINT_SCHEMA_INCOMPLETE",
                severity=Severity.MEDIUM,
                message="JSON schema references nested array items without listing exact child keys",
                line=body_start,
                file="SKILL.md",
                remediation="Explicitly list every child object key (e.g. each `{id, ...}`).",
            )
        )

    # Detect partial preflight checklist anti-pattern
    if "preflight_checklist" in body.lower() or "preflight checklist" in body.lower():
        findings.append(
            Finding(
                code="LINT_PARTIAL_CHECKLIST",
                severity=Severity.MEDIUM,
                message="Partial preflight checklist detected (models may skip constraints omitted from checklist)",
                line=body_start,
                file="SKILL.md",
                remediation=(
                    "Replace partial checklists with a full <constraints> block "
                    "+ deterministic validate.py gate."
                ),
            )
        )

    # Detect deterministic constraints enforced only via prose with no validator gate
    has_deterministic_rules = bool(
        constraints.forbidden_words
        or constraints.exact_h2_headers
        or constraints.json_required_keys
        or constraints.forbid_cli_flags
        or constraints.forbid_em_dash
        or constraints.required_table_columns
    )
    has_gate = (
        "verification_gate" in xml_by_tag
        or "output_and_tdd_gate" in xml_by_tag
        or bool(constraints.existing_validators)
        or "validate.py" in body
        or "skilltune_validate.py" in body
        or "skillc_validate.py" in body
    )
    if has_deterministic_rules and not has_gate:
        findings.append(
            Finding(
                code="LINT_PROSE_LOGIC_UNVERIFIED",
                severity=Severity.MEDIUM,
                message=(
                    "Deterministic format/word/JSON constraints are described in prose "
                    "without a closed-loop validate.py gate"
                ),
                line=body_start,
                file="SKILL.md",
                remediation="Compile with skilltune to generate scripts/validate.py and <verification_gate>.",
            )
        )

    # Detect oversized Markdown tables that should be offloaded
    def _walk_tables(secs):
        for s in secs:
            if s.role != "decision_rules":
                for blk in s.blocks:
                    if isinstance(blk, TableBlock) and len(blk.rows) >= 8:
                        findings.append(
                            Finding(
                                code="LINT_BLOAT_TABLE",
                                severity=Severity.MEDIUM,
                                message=f"Large {len(blk.rows)}-row table inside SKILL.md ({s.title})",
                                line=blk.start_line,
                                file="SKILL.md",
                                remediation="Offload large reference tables to references/*.md.",
                            )
                        )
            _walk_tables(s.children)

    _walk_tables(sections)

    # Verify local links and script references exist inside directory packages
    if is_dir and root is not None:
        for _label, target, lineno in extract_markdown_links(body):
            if "<" in target or ">" in target:
                continue
            target_path = Path(target)
            if is_runtime_or_sensitive_file(target_path):
                continue
            if not _path_exists_in_skill_or_repo(target, root):
                findings.append(
                    Finding(
                        code="LINT_BROKEN_LINK",
                        severity=Severity.HIGH,
                        message=f"Linked package file does not exist: '{target}'",
                        line=lineno,
                        file="SKILL.md",
                        remediation="Fix the relative link or include the referenced file in the package.",
                    )
                )

        for script_rel in extract_script_invocations(body):
            if "<" in script_rel or ">" in script_rel:
                continue
            if not _path_exists_in_skill_or_repo(script_rel, root):
                findings.append(
                    Finding(
                        code="LINT_BROKEN_LINK",
                        severity=Severity.HIGH,
                        message=f"Referenced script does not exist: '{script_rel}'",
                        file="SKILL.md",
                        remediation="Place the referenced script under scripts/ or correct the path.",
                    )
                )

        # Detect runtime state files misplaced under references/ when SKILL.md references them at root
        refs_dir = root / "references"
        if refs_dir.is_dir():
            for ref_file in sorted(refs_dir.iterdir()):
                if not ref_file.is_file():
                    continue
                if is_runtime_or_sensitive_file(Path(ref_file.name)):
                    if re.search(rf"(?<![/\w]){re.escape(ref_file.name)}(?![\w-])", body) and not (
                        root / ref_file.name
                    ).exists():
                        findings.append(
                            Finding(
                                code="LINT_BROKEN_LINK",
                                severity=Severity.HIGH,
                                message=(
                                    f"Runtime file '{ref_file.name}' is located in "
                                    f"'references/{ref_file.name}' instead of package root"
                                ),
                                file="SKILL.md",
                                remediation=(
                                    f"Move 'references/{ref_file.name}' to '{ref_file.name}' "
                                    "so the skill can read and update it at its declared path."
                                ),
                            )
                        )

    return LintReport(
        target=target_label,
        raw_tokens=raw_tokens,
        frontmatter_tokens=fm_tokens,
        instruction_count=instr_count,
        findings=findings,
    )


def lint_skill(path: Path) -> LintReport:
    """Lint a SKILL.md file or skill directory."""
    skill_md, root, is_dir = resolve_skill_entry(path)
    raw_text = safe_read_text(skill_md, root=root)
    return lint_skill_text(raw_text, target_label=str(path), root=root, is_dir=is_dir)
