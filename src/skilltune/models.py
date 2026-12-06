"""Typed intermediate representation and report models for skilltune."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Literal


class Severity(str, Enum):
    """Severity levels for lint and security findings."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class Profile(str, Enum):
    """Target compilation profile."""

    HYBRID_FSM = "hybrid-fsm"
    SMALL_MODEL = "small-model"
    COMPACT = "compact"


class OutputFormat(str, Enum):
    """Compiled SKILL.md serialization format."""

    HYBRID_FSM = "hybrid-fsm"
    MARKDOWN = "markdown"
    XML = "xml"
    YAML_FSM = "yaml-fsm"


@dataclass
class Frontmatter:
    """Parsed YAML frontmatter metadata."""

    name: str
    description: str
    extra: dict[str, Any] = field(default_factory=dict)
    raw_text: str = ""
    had_frontmatter: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ParagraphBlock:
    """Prose paragraph block."""

    text: str
    start_line: int
    end_line: int
    kind: Literal["paragraph"] = "paragraph"


@dataclass
class ListBlock:
    """Ordered or unordered Markdown list."""

    items: list[str]
    ordered: bool
    start_line: int
    end_line: int
    raw_text: str = ""
    kind: Literal["list"] = "list"


@dataclass
class TableBlock:
    """Markdown pipe-delimited table."""

    headers: list[str]
    rows: list[list[str]]
    start_line: int
    end_line: int
    raw_text: str = ""
    kind: Literal["table"] = "table"


@dataclass
class CodeBlock:
    """Fenced Markdown code block."""

    language: str
    code: str
    start_line: int
    end_line: int
    kind: Literal["code"] = "code"


@dataclass
class XmlBlock:
    """Semantic XML tag block (e.g. ``<security_boundary>``)."""

    tag: str
    attrs: dict[str, str]
    content: str
    start_line: int
    end_line: int
    kind: Literal["xml"] = "xml"


@dataclass
class BlockquoteBlock:
    """Markdown blockquote block."""

    text: str
    start_line: int
    end_line: int
    kind: Literal["blockquote"] = "blockquote"


MarkdownBlock = (
    ParagraphBlock
    | ListBlock
    | TableBlock
    | CodeBlock
    | XmlBlock
    | BlockquoteBlock
)


@dataclass
class Section:
    """Hierarchical Markdown or XML section."""

    level: int
    title: str
    slug: str
    start_line: int
    end_line: int
    blocks: list[MarkdownBlock] = field(default_factory=list)
    children: list[Section] = field(default_factory=list)
    raw_text: str = ""
    role: str = "general"

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": self.level,
            "title": self.title,
            "slug": self.slug,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "role": self.role,
            "blocks": [asdict(b) for b in self.blocks],
            "children": [c.to_dict() for c in self.children],
        }


@dataclass
class DecisionRule:
    """Single ordered classification or threshold rule."""

    order: int
    name: str
    condition: str
    action: str
    fields: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FSMNode:
    """Node in the synthesized workflow finite state machine."""

    id: str
    label: str
    kind: Literal["start", "decision", "action", "terminal"]
    state_bullets: list[str] = field(default_factory=list)
    source_section: str = ""
    ref_pointers: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FSMEdge:
    """Directed transition between two FSM nodes."""

    src: str
    dst: str
    label: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FSMGraph:
    """Mermaid-renderable workflow FSM."""

    nodes: list[FSMNode] = field(default_factory=list)
    edges: list[FSMEdge] = field(default_factory=list)
    direction: str = "TD"

    def to_dict(self) -> dict[str, Any]:
        return {
            "direction": self.direction,
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
        }


@dataclass
class ConstraintSpec:
    """Deterministic output and style invariants extracted from a skill."""

    forbid_h1: bool = False
    exact_h2_headers: list[str] = field(default_factory=list)
    required_sections: list[str] = field(default_factory=list)
    forbidden_words: list[str] = field(default_factory=list)
    word_replacements: dict[str, str] = field(default_factory=dict)
    forbidden_substrings: list[str] = field(default_factory=list)
    forbid_em_dash: bool = False
    draft_forbid_em_dash: bool = False
    max_em_dashes: int | None = None
    forbid_cli_flags: bool = False
    required_table_columns: list[str] = field(default_factory=list)
    require_single_json_block: bool = False
    json_required_keys: list[str] = field(default_factory=list)
    json_nested_keys: dict[str, list[str]] = field(default_factory=dict)
    json_sorted_list_fields: list[str] = field(default_factory=list)
    max_words: int | None = None
    draft_max_words: int | None = None
    draft_max_chars: int | None = None
    draft_max_sentence_words: int | None = None
    check_forbidden_in_code: bool = False
    existing_validators: list[str] = field(default_factory=list)

    def has_active_checks(self) -> bool:
        """Return True if at least one deterministic check will be enforced by validate.py."""
        return bool(
            self.forbid_h1
            or self.exact_h2_headers
            or self.required_sections
            or self.forbidden_words
            or self.forbidden_substrings
            or self.forbid_em_dash
            or self.draft_forbid_em_dash
            or self.max_em_dashes is not None
            or self.forbid_cli_flags
            or self.required_table_columns
            or self.require_single_json_block
            or self.json_required_keys
            or self.max_words is not None
            or self.draft_max_words is not None
            or self.draft_max_chars is not None
            or self.draft_max_sentence_words is not None
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class OffloadedReference:
    """Documentation offloaded to ``references/<filename>``."""

    filename: str
    title: str
    summary: str
    content: str
    source_section: str
    tokens_saved: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SkillIR:
    """Complete intermediate representation of a skill package."""

    source_path: Path
    is_directory: bool
    frontmatter: Frontmatter
    untrusted_surfaces: list[str] = field(default_factory=list)
    security_rules: list[str] = field(default_factory=list)
    fsm: FSMGraph = field(default_factory=FSMGraph)
    decision_rules: list[DecisionRule] = field(default_factory=list)
    core_constraints: list[str] = field(default_factory=list)
    constraints: ConstraintSpec = field(default_factory=ConstraintSpec)
    output_template: str = ""
    output_rules: list[str] = field(default_factory=list)
    verification_rules: list[str] = field(default_factory=list)
    scripts: list[str] = field(default_factory=list)
    existing_references: list[str] = field(default_factory=list)
    offloaded_references: list[OffloadedReference] = field(default_factory=list)
    skipped_runtime_files: list[str] = field(default_factory=list)
    raw_tokens: int = 0
    instruction_count: int = 0
    profile: Profile = Profile.HYBRID_FSM
    output_format: OutputFormat = OutputFormat.HYBRID_FSM
    sections: list[Section] = field(default_factory=list)
    overview_text: str = ""
    raw_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_path": str(self.source_path),
            "is_directory": self.is_directory,
            "frontmatter": self.frontmatter.to_dict(),
            "untrusted_surfaces": self.untrusted_surfaces,
            "security_rules": self.security_rules,
            "fsm": self.fsm.to_dict(),
            "decision_rules": [r.to_dict() for r in self.decision_rules],
            "core_constraints": self.core_constraints,
            "constraints": self.constraints.to_dict(),
            "output_template": self.output_template,
            "output_rules": self.output_rules,
            "scripts": self.scripts,
            "existing_references": self.existing_references,
            "offloaded_references": [r.to_dict() for r in self.offloaded_references],
            "skipped_runtime_files": self.skipped_runtime_files,
            "raw_tokens": self.raw_tokens,
            "instruction_count": self.instruction_count,
            "profile": self.profile.value,
            "output_format": self.output_format.value,
        }


@dataclass
class Finding:
    """Single lint or security audit finding."""

    code: str
    severity: Severity
    message: str
    line: int | None = None
    file: str | None = None
    remediation: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["severity"] = self.severity.value
        return d


@dataclass
class LintReport:
    """Structural and instruction-efficiency lint report."""

    target: str
    raw_tokens: int
    frontmatter_tokens: int
    instruction_count: int
    findings: list[Finding] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for f in self.findings if f.severity in (Severity.CRITICAL, Severity.HIGH))

    @property
    def warning_count(self) -> int:
        return sum(1 for f in self.findings if f.severity in (Severity.MEDIUM, Severity.LOW))

    @property
    def passed(self) -> bool:
        return self.error_count == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "raw_tokens": self.raw_tokens,
            "frontmatter_tokens": self.frontmatter_tokens,
            "instruction_count": self.instruction_count,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "passed": self.passed,
            "findings": [f.to_dict() for f in self.findings],
        }


@dataclass
class AuditReport:
    """Security audit report for a skill directory or file."""

    target: str
    scanned_files: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    @property
    def critical_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == Severity.CRITICAL)

    @property
    def high_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == Severity.HIGH)

    @property
    def passed(self) -> bool:
        return self.critical_count == 0 and self.high_count == 0

    def fails_threshold(self, fail_on: Severity) -> bool:
        order = {
            Severity.CRITICAL: 4,
            Severity.HIGH: 3,
            Severity.MEDIUM: 2,
            Severity.LOW: 1,
            Severity.INFO: 0,
        }
        threshold = order[fail_on]
        return any(order[f.severity] >= threshold for f in self.findings)

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "scanned_files": self.scanned_files,
            "critical_count": self.critical_count,
            "high_count": self.high_count,
            "passed": self.passed,
            "findings": [f.to_dict() for f in self.findings],
        }


@dataclass
class DiffReport:
    """Comparison metrics between original and compiled skill packages."""

    orig_path: str
    compiled_path: str
    orig_tokens: int
    compiled_tokens: int
    token_reduction_pct: float
    orig_frontmatter_tokens: int
    compiled_frontmatter_tokens: int
    orig_instructions: int
    compiled_instructions: int
    orig_lint_errors: int
    compiled_lint_errors: int
    orig_lint_warnings: int
    compiled_lint_warnings: int
    orig_security_findings: int
    compiled_security_findings: int
    constraints_preserved_pct: float
    missing_constraints: list[str] = field(default_factory=list)
    content_coverage_pct: float = 100.0
    uncovered_lines: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CompileResult:
    """Output artifact summary and diagnostics from compilation."""

    source: str
    dest: str
    profile: str
    dry_run: bool
    skill_md_path: str
    validator_path: str
    output_format: str = "hybrid-fsm"
    written_files: list[str] = field(default_factory=list)
    offloaded_files: list[str] = field(default_factory=list)
    copied_scripts: list[str] = field(default_factory=list)
    skipped_runtime_files: list[str] = field(default_factory=list)
    banned_words: list[str] = field(default_factory=list)
    lint_report: LintReport | None = None
    audit_report: AuditReport | None = None
    diff_report: DiffReport | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "dest": self.dest,
            "profile": self.profile,
            "output_format": self.output_format,
            "dry_run": self.dry_run,
            "skill_md_path": self.skill_md_path,
            "validator_path": self.validator_path,
            "written_files": self.written_files,
            "offloaded_files": self.offloaded_files,
            "copied_scripts": self.copied_scripts,
            "skipped_runtime_files": self.skipped_runtime_files,
            "banned_words": self.banned_words,
            "lint_report": self.lint_report.to_dict() if self.lint_report else None,
            "audit_report": self.audit_report.to_dict() if self.audit_report else None,
            "diff_report": self.diff_report.to_dict() if self.diff_report else None,
        }
