"""Optimization passes: frontmatter compression, reference offloading, and profile tuning."""

from __future__ import annotations

import re

from skillc.frontmatter import compress_description
from skillc.fsm import synthesize_fsm
from skillc.models import (
    FSMNode,
    OffloadedReference,
    Profile,
    Section,
    SkillIR,
    TableBlock,
)
from skillc.parser import slugify
from skillc.tokens import estimate_tokens

_HIGH_CRITICALITY_RE = re.compile(
    r"\b(?:security_boundary|untrusted|hard\s+red\s+flag|scam|never\s+fabricate|"
    r"forbidden|hard-banned|verify|verification\s+gate|exact\s+keys|"
    r"output\s+format|output\s+schema|classification|precedence)\b",
    re.IGNORECASE,
)

_SECONDARY_TITLE_RE = re.compile(
    r"(?:gmail|google\s+drive|when\s+fetching\s+fails|style\s+guide|"
    r"writing\s+style|examples|beyond\s+yc|sources|accelerator)",
    re.IGNORECASE,
)


def _tighten_bullet(text: str, max_chars: int = 190) -> str:
    """Compress verbose prose bullets while preserving code, thresholds, and URLs."""
    cleaned = re.sub(r"\s+", " ", text).strip()
    # Keep code/script/URL bullets intact up to generous limit
    if "`" in cleaned or "http" in cleaned or "scripts/" in cleaned:
        return cleaned
    if len(cleaned) <= max_chars:
        return cleaned
    # Cut cleanly at sentence boundary if first 1-2 sentences carry the directive
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    acc: list[str] = []
    for sent in sentences:
        candidate = " ".join([*acc, sent])
        if acc and len(candidate) > max_chars:
            break
        acc.append(sent)
    result = " ".join(acc)
    if len(result) > max_chars:
        result = result[: max_chars - 3].rsplit(" ", 1)[0] + "..."
    return result


def _is_offload_candidate(
    sec: Section,
    offload_lines: int,
    offload_tokens: int,
) -> bool:
    if sec.role in ("security", "verification", "output_format", "decision_rules"):
        return False
    if sec.title.lower() in ("preamble", "overview", "routine"):
        return False

    line_count = max(0, sec.end_line - sec.start_line + 1)
    tok_count = estimate_tokens(sec.raw_text)

    # Appendix sections (Gmail quirks, Drive uploads, fallback fetching) are always prime offload targets
    if sec.role == "appendix" and tok_count >= max(80, offload_tokens // 2):
        return True

    # Large embedded tables inside workflow/sources sections
    has_big_table = any(
        isinstance(b, TableBlock) and len(b.rows) >= 6 for b in sec.blocks
    )
    if has_big_table and tok_count >= max(120, offload_tokens // 2):
        return True

    if _SECONDARY_TITLE_RE.search(sec.title) and tok_count >= max(110, offload_tokens // 2):
        return True

    # General large section threshold (only when not purely critical safety/schema prose)
    if (line_count >= offload_lines or tok_count >= offload_tokens) and not (
        _HIGH_CRITICALITY_RE.search(sec.title)
    ):
        # Protect concise intake/workflow cores unless truly oversized
        if tok_count >= offload_tokens or line_count >= int(offload_lines * 1.4):
            return True

    return False


def _collect_offloads(
    sections: list[Section],
    offload_lines: int,
    offload_tokens: int,
) -> tuple[list[OffloadedReference], dict[str, list[str]]]:
    """Identify sections/tables to offload and map section titles -> reference filenames."""
    offloads: list[OffloadedReference] = []
    section_to_refs: dict[str, list[str]] = {}
    used_names: set[str] = set()

    def _unique_filename(base: str) -> str:
        slug = slugify(base)[:40] or "reference"
        cand = f"{slug}.md"
        idx = 2
        while cand in used_names:
            cand = f"{slug}-{idx}.md"
            idx += 1
        used_names.add(cand)
        return cand

    for sec in sections:
        if _is_offload_candidate(sec, offload_lines=offload_lines, offload_tokens=offload_tokens):
            fname = _unique_filename(sec.title)
            body = sec.raw_text
            # Include child sections inside the offloaded reference file
            if sec.children:
                parts = [body] if body else []
                for ch in sec.children:
                    parts.append(f"## {ch.title}\n\n{ch.raw_text}".strip())
                full_content = f"# {sec.title}\n\n" + "\n\n".join(parts)
            else:
                full_content = f"# {sec.title}\n\n{body}".strip()

            summary = f"Detailed guidance and reference tables for {sec.title}."
            offloads.append(
                OffloadedReference(
                    filename=fname,
                    title=sec.title,
                    summary=summary,
                    content=full_content.strip() + "\n",
                    source_section=sec.title,
                    tokens_saved=estimate_tokens(full_content),
                )
            )
            section_to_refs.setdefault(sec.title, []).append(f"references/{fname}")
            continue

        # Check children independently if parent was kept inline
        for ch in sec.children:
            if _is_offload_candidate(ch, offload_lines=offload_lines, offload_tokens=offload_tokens):
                fname = _unique_filename(ch.title)
                full_content = f"# {ch.title}\n\n{ch.raw_text}".strip()
                if ch.children:
                    sub_parts = [full_content]
                    for grand in ch.children:
                        sub_parts.append(f"## {grand.title}\n\n{grand.raw_text}".strip())
                    full_content = "\n\n".join(sub_parts)
                offloads.append(
                    OffloadedReference(
                        filename=fname,
                        title=ch.title,
                        summary=f"Reference details for {ch.title}.",
                        content=full_content.strip() + "\n",
                        source_section=ch.title,
                        tokens_saved=estimate_tokens(full_content),
                    )
                )
                section_to_refs.setdefault(sec.title, []).append(f"references/{fname}")
                section_to_refs.setdefault(ch.title, []).append(f"references/{fname}")

    return offloads, section_to_refs


def _rewrite_state_bullets(
    node: FSMNode,
    ir: SkillIR,
    section_to_refs: dict[str, list[str]],
    max_bullets: int,
) -> None:
    """Tighten node bullets, attach offloaded reference pointers, and remove partial checklists."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for b in node.state_bullets:
        # Guard against partial preflight checklists
        if "preflight_checklist" in b.lower() or "preflight checklist" in b.lower():
            continue
        tight = _tighten_bullet(b)
        key = tight.lower()
        if tight and key not in seen:
            seen.add(key)
            cleaned.append(tight)

    refs = list(node.ref_pointers)
    for ptr in section_to_refs.get(node.source_section, []):
        if ptr not in refs:
            refs.append(ptr)

    # Also attach existing static reference docs mentioned in source text
    for existing_ref in ir.existing_references:
        ref_norm = existing_ref if existing_ref.startswith("references/") else f"references/{existing_ref}"
        base_name = existing_ref.split("/")[-1]
        if any(base_name in b for b in cleaned) or node.source_section.lower() in base_name:
            if ref_norm not in refs:
                refs.append(ref_norm)

    # If this node owns an offloaded section and bullets are sparse, summarize clearly
    if refs and len(cleaned) > 3:
        cleaned = cleaned[:3]

    node.state_bullets = cleaned[:max_bullets]
    node.ref_pointers = refs


def optimize_ir(
    ir: SkillIR,
    offload_lines: int = 20,
    offload_tokens: int = 260,
    max_frontmatter_tokens: int = 85,
) -> SkillIR:
    """Apply frontmatter compression, reference offloading, FSM synthesis, and profile tuning."""
    eff_lines = offload_lines
    eff_tokens = offload_tokens
    eff_fm_tokens = max_frontmatter_tokens
    max_bullets = 5

    if ir.profile == Profile.COMPACT:
        eff_lines = min(offload_lines, 12)
        eff_tokens = min(offload_tokens, 160)
        eff_fm_tokens = min(max_frontmatter_tokens, 75)
        max_bullets = 4
    elif ir.profile == Profile.SMALL_MODEL:
        eff_fm_tokens = min(max_frontmatter_tokens, 75)
        max_bullets = 5

    # 1. Compress frontmatter description for progressive disclosure
    ir.frontmatter.description = compress_description(
        ir.frontmatter.description,
        max_tokens=eff_fm_tokens,
    )

    # 2. Offload oversized tables / auxiliary prose sections to references/
    offloads, section_to_refs = _collect_offloads(
        ir.sections,
        offload_lines=eff_lines,
        offload_tokens=eff_tokens,
    )
    ir.offloaded_references = offloads

    # Keep standalone appendix offloads discoverable from the final action or start node
    orphan_refs: list[str] = []
    assigned_refs = {r for rlist in section_to_refs.values() for r in rlist}
    for off in offloads:
        rel = f"references/{off.filename}"
        if rel not in assigned_refs:
            orphan_refs.append(rel)

    # 3. Synthesize Mermaid FSM
    ir.fsm = synthesize_fsm(
        ir.sections,
        ir.decision_rules,
        has_verification_gate=True,
    )

    # 4. Optimize state bullets and bind reference pointers
    for node in ir.fsm.nodes:
        _rewrite_state_bullets(node, ir, section_to_refs, max_bullets=max_bullets)

    # Attach any appendix-only references (e.g. Gmail/Drive guides) to the final action state
    if orphan_refs:
        action_nodes = [n for n in ir.fsm.nodes if n.kind == "action"]
        target_node = action_nodes[-1] if action_nodes else ir.fsm.nodes[0]
        for rel in orphan_refs:
            if rel not in target_node.ref_pointers:
                target_node.ref_pointers.append(rel)

    # Attach companion root docs (e.g. sources.md -> references/sources.md) to discovery/workflow state
    for existing_ref in ir.existing_references:
        ref_norm = existing_ref if existing_ref.startswith("references/") else f"references/{existing_ref}"
        attached = any(ref_norm in n.ref_pointers for n in ir.fsm.nodes)
        if not attached:
            workflow_nodes = [
                n for n in ir.fsm.nodes
                if n.kind == "action" and any(k in n.label.lower() for k in ("source", "discover", "rule", "workflow"))
            ]
            target_node = workflow_nodes[0] if workflow_nodes else next(
                (n for n in ir.fsm.nodes if n.kind == "action"), None
            )
            if target_node is not None:
                target_node.ref_pointers.append(ref_norm)

    # Ensure output template doesn't bloat SKILL.md if unusually huge
    if ir.output_template and len(ir.output_template.splitlines()) > 35:
        ir.offloaded_references.append(
            OffloadedReference(
                filename="output-template.md",
                title="Output Template",
                summary="Full example output template.",
                content=f"# Output Template\n\n```text\n{ir.output_template}\n```\n",
                source_section="Output format",
                tokens_saved=estimate_tokens(ir.output_template),
            )
        )
        ir.output_template = "Follow the exact section layout in `references/output-template.md`."

    return ir
