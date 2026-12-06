"""Optimization passes: frontmatter compression, reference offloading, and profile tuning."""

from __future__ import annotations

import re

from skilltune.frontmatter import compress_description
from skilltune.fsm import is_synthetic_wrapper_section, synthesize_fsm, unwrap_container_sections
from skilltune.models import (
    FSMNode,
    OffloadedReference,
    Profile,
    Section,
    SkillIR,
    TableBlock,
)
from skilltune.parser import slugify
from skilltune.tokens import estimate_tokens

_HIGH_CRITICALITY_RE = re.compile(
    r"\b(?:security_boundary|untrusted|hard\s+red\s+flag|scam|never\s+fabricate|"
    r"forbidden|hard-banned|verify|verification\s+gate|exact\s+keys|"
    r"output\s+format|output\s+schema|classification|precedence|core\s+rules|non-negotiable)\b",
    re.IGNORECASE,
)

_SECONDARY_TITLE_RE = re.compile(
    r"(?:gmail|google\s+drive|when\s+fetching\s+fails|style\s+guide|"
    r"writing\s+style|examples|beyond\s+yc|sources|accelerator)",
    re.IGNORECASE,
)

_LOCAL_COMPANION_LINK_RE = re.compile(
    r"\[[^\]]+\]\(((?:\./)?(?:reference|references|rules|docs|guides|examples)/[^)\s#]+\.md)(?:#[^)\s]*)?\)"
)


def _extract_local_companion_paths(text: str) -> list[str]:
    """Return unique normalized relative companion .md paths linked from Markdown text."""
    seen: set[str] = set()
    out: list[str] = []
    for m in _LOCAL_COMPANION_LINK_RE.finditer(text):
        rel = m.group(1).lstrip("./")
        if rel not in seen:
            seen.add(rel)
            out.append(rel)
    return out


def _fence_for_text(text: str, char: str = "`", min_len: int = 3) -> str:
    """Return a code-fence delimiter longer than any run of ``char`` inside ``text``."""
    runs = re.findall(rf"{re.escape(char)}+", text)
    longest = max((len(r) for r in runs), default=0)
    return char * max(min_len, longest + 1)


def _first_paragraph_outside_fences(text: str) -> str:
    """Return the first paragraph of ``text`` without splitting inside fenced code blocks."""
    out: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    for ln in text.strip().splitlines():
        ls = ln.strip()
        if fence_char is None:
            if not ls:
                if out:
                    break
                continue
            if ls.startswith("```") or ls.startswith("~~~"):
                fence_char = ls[0]
                fence_len = len(ls) - len(ls.lstrip(fence_char))
            out.append(ln)
        else:
            out.append(ln)
            if len(ls) >= fence_len and not ls.rstrip(fence_char):
                fence_char = None
                fence_len = 0
    return "\n".join(out).strip()


def _rebase_offloaded_links(content: str) -> str:
    """Rebase root-relative links inside offloaded ``references/<file>.md``."""
    rebased = re.sub(
        r"\]\((?:\./)?((?:reference|rules|docs|guides|examples)/[^)\s]+)\)",
        r"](../\1)",
        content,
    )
    return re.sub(
        r"\]\((?:\./)?references/([^)\s]+)\)",
        r"](\1)",
        rebased,
    )


def _full_section_text(sec: Section) -> str:
    """Recursively assemble full Markdown text of ``sec`` including its children."""
    parts = [sec.raw_text] if sec.raw_text else []
    for ch in sec.children:
        hashes = "#" * min(4, ch.level)
        parts.append(f"{hashes} {ch.title}\n\n{_full_section_text(ch)}".strip())
    return "\n\n".join(parts).strip()


def _has_large_table(sec: Section) -> bool:
    if any(isinstance(b, TableBlock) and len(b.rows) >= 6 for b in sec.blocks):
        return True
    return any(_has_large_table(ch) for ch in sec.children)


def _tighten_bullet(text: str, max_chars: int = 230, *, keep_trailing_colon: bool = False) -> str:
    """Compress verbose prose bullets while preserving code, thresholds, and URLs."""
    stripped = text.strip()
    if stripped.startswith(("```", "~~~", "|")):
        return stripped
    cleaned = re.sub(r"\s+", " ", stripped).strip()
    if cleaned.endswith(":") and not keep_trailing_colon:
        cleaned = cleaned[:-1].strip()
    limit = 300 if ("`" in cleaned or "http" in cleaned or "scripts/" in cleaned) else max_chars
    if len(cleaned) <= limit:
        return cleaned
    raw_parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    # Merge numbered/lettered prefixes ("**1.", "**A.", "4.") and unbalanced bold spans with the next clause
    sentences: list[str] = []
    idx = 0
    while idx < len(raw_parts):
        part = raw_parts[idx]
        while idx + 1 < len(raw_parts) and (
            re.search(r"(?:^|\*\*|\s)(?:\d+|[A-Za-z])\.$", part)
            or part.count("**") % 2 == 1
        ):
            idx += 1
            part = f"{part} {raw_parts[idx]}"
        sentences.append(part)
        idx += 1
    acc: list[str] = []
    for sent in sentences:
        candidate = " ".join([*acc, sent])
        if acc and len(candidate) > limit:
            break
        acc.append(sent)
    result = " ".join(acc)
    if len(result) > limit:
        result = result[: limit - 3].rsplit(" ", 1)[0] + "..."
    return result


def _is_offload_candidate(
    sec: Section,
    offload_lines: int,
    offload_tokens: int,
) -> bool:
    if sec.role in ("security", "verification", "output_format", "decision_rules", "modes", "constraints", "overview"):
        return False
    if sec.title.lower() in ("preamble", "overview", "routine"):
        return False

    full_text = _full_section_text(sec)
    line_count = len(full_text.splitlines())
    tok_count = estimate_tokens(full_text)

    # Preserve single-hop progressive disclosure: never double-offload an index/workflow
    # section that already links to local companion .md files unless it is massive.
    companion_links = _extract_local_companion_paths(full_text)
    if companion_links and not _has_large_table(sec):
        if len(companion_links) >= 2 and tok_count < max(offload_tokens * 3, 750):
            return False
        if tok_count < max(offload_tokens * 2, 550):
            return False

    if sec.role == "appendix" and tok_count >= max(65, offload_tokens // 3):
        return True

    if sec.role == "vetting":
        # Never offload core scam/vetting thresholds unless purely an oversized secondary table
        return _has_large_table(sec) and tok_count >= max(offload_tokens * 2, 500)

    if _has_large_table(sec) and tok_count >= max(120, offload_tokens // 2):
        return True

    if _SECONDARY_TITLE_RE.search(sec.title) and tok_count >= max(110, offload_tokens // 2):
        return True

    if (line_count >= offload_lines or tok_count >= offload_tokens) and not (
        _HIGH_CRITICALITY_RE.search(sec.title)
    ):
        if tok_count >= offload_tokens or (
            line_count >= int(offload_lines * 1.4) and tok_count >= int(offload_tokens * 0.85)
        ):
            return True

    return False


def _clean_ref_filename(base: str, used_names: set[str]) -> str:
    stripped = re.sub(r"\s*\([^)]*\)", "", base).strip()
    slug = slugify(stripped or base)
    if len(slug) > 36 and "-" in slug[:36]:
        slug = slug[:36].rsplit("-", 1)[0]
    else:
        slug = slug[:36]
    slug = slug.strip("-") or "reference"
    cand = f"{slug}.md"
    idx = 2
    while cand in used_names:
        cand = f"{slug}-{idx}.md"
        idx += 1
    used_names.add(cand)
    return cand


def _collect_offloads(
    sections: list[Section],
    offload_lines: int,
    offload_tokens: int,
    reserved_names: set[str] | None = None,
) -> tuple[list[OffloadedReference], dict[str, list[str]], set[str]]:
    """Identify sections/tables to offload and map section titles -> reference filenames."""
    offloads: list[OffloadedReference] = []
    section_to_refs: dict[str, list[str]] = {}
    used_names: set[str] = set(reserved_names or ())

    effective = unwrap_container_sections(sections)

    for sec in effective:
        if _is_offload_candidate(sec, offload_lines=offload_lines, offload_tokens=offload_tokens):
            fname = _clean_ref_filename(sec.title, used_names)
            full_content = _rebase_offloaded_links(f"# {sec.title}\n\n{_full_section_text(sec)}".strip())
            offloads.append(
                OffloadedReference(
                    filename=fname,
                    title=sec.title,
                    summary=f"Detailed guidance and reference tables for {sec.title}.",
                    content=full_content + "\n",
                    source_section=sec.title,
                    tokens_saved=estimate_tokens(full_content),
                )
            )
            section_to_refs.setdefault(sec.title, []).append(f"references/{fname}")
            continue

        for ch in sec.children:
            if _is_offload_candidate(ch, offload_lines=offload_lines, offload_tokens=offload_tokens):
                fname = _clean_ref_filename(ch.title, used_names)
                full_content = _rebase_offloaded_links(f"# {ch.title}\n\n{_full_section_text(ch)}".strip())
                offloads.append(
                    OffloadedReference(
                        filename=fname,
                        title=ch.title,
                        summary=f"Reference details for {ch.title}.",
                        content=full_content + "\n",
                        source_section=ch.title,
                        tokens_saved=estimate_tokens(full_content),
                    )
                )
                section_to_refs.setdefault(sec.title, []).append(f"references/{fname}")
                section_to_refs.setdefault(ch.title, []).append(f"references/{fname}")

    return offloads, section_to_refs, used_names


def _is_emitted_node(node: FSMNode) -> bool:
    if node.kind == "terminal" or node.id == "VERIFY":
        return False
    if node.kind == "decision" and not node.state_bullets and not node.ref_pointers:
        return False
    return True


def _rewrite_state_bullets(
    node: FSMNode,
    ir: SkillIR,
    section_to_refs: dict[str, list[str]],
    max_bullets: int,
    offloaded_sections: set[str] | None = None,
) -> None:
    """Tighten node bullets, attach offloaded reference pointers, and remove partial checklists."""
    offloaded = offloaded_sections or set()
    node_is_offloaded = bool(node.source_section and node.source_section in offloaded)

    refs = list(node.ref_pointers)
    if node.source_section:
        for ptr in section_to_refs.get(node.source_section, []):
            if ptr not in refs:
                refs.append(ptr)

    cleaned: list[str] = []
    seen: set[str] = set()
    bullet_char_limit = 230 if node_is_offloaded else 320
    raw_bullets = node.state_bullets
    for idx, b in enumerate(raw_bullets):
        if "preflight_checklist" in b.lower() or "preflight checklist" in b.lower():
            continue
        next_is_block = (
            idx + 1 < len(raw_bullets)
            and raw_bullets[idx + 1].lstrip().startswith(("```", "~~~", "|"))
        )
        tight = _tighten_bullet(
            b,
            max_chars=bullet_char_limit,
            keep_trailing_colon=next_is_block,
        )
        key = tight.lower()
        if tight and key not in seen:
            seen.add(key)
            cleaned.append(tight)

    # Attach existing static reference docs only to real non-terminal/non-decision nodes
    if node.source_section and len(node.source_section) >= 3 and node.kind not in ("terminal", "decision"):
        for existing_ref in ir.existing_references:
            ref_norm = (
                existing_ref if existing_ref.startswith("references/") else f"references/{existing_ref}"
            )
            base_name = existing_ref.split("/")[-1].lower()
            if any(base_name in b.lower() for b in cleaned) or (
                node.source_section.lower() in base_name
            ):
                if ref_norm not in refs:
                    refs.append(ref_norm)

    if node_is_offloaded:
        eff_max = min(4, max_bullets)
    elif ir.profile == Profile.COMPACT:
        eff_max = max_bullets
    else:
        eff_max = max(max_bullets, 18)

    node.state_bullets = cleaned[:eff_max]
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
    max_bullets = 6

    if ir.profile == Profile.COMPACT:
        eff_lines = min(offload_lines, 12)
        eff_tokens = min(offload_tokens, 160)
        eff_fm_tokens = min(max_frontmatter_tokens, 75)
        max_bullets = 4
    elif ir.profile == Profile.SMALL_MODEL:
        eff_fm_tokens = min(max_frontmatter_tokens, 80)
        max_bullets = 7

    ir.frontmatter.description = compress_description(
        ir.frontmatter.description,
        max_tokens=eff_fm_tokens,
    )

    reserved = {r.split("/")[-1] for r in ir.existing_references}
    offloads, section_to_refs, used_names = _collect_offloads(
        ir.sections,
        offload_lines=eff_lines,
        offload_tokens=eff_tokens,
        reserved_names=reserved,
    )
    ir.offloaded_references = offloads

    offloaded_sections = {r.source_section for r in offloads}

    has_generated_validator = ir.constraints.has_active_checks()
    has_gate = (
        has_generated_validator
        or bool(ir.constraints.existing_validators)
        or bool(ir.verification_rules)
    )
    has_local_state = bool(ir.skipped_runtime_files) or bool(
        re.search(r"\b(?:profile\.md|history\.md|state/)\b", ir.raw_text, re.IGNORECASE)
    )
    ir.fsm = synthesize_fsm(
        ir.sections,
        ir.decision_rules,
        has_verification_gate=has_gate,
        has_generated_validator=has_generated_validator,
        offloaded_sections=offloaded_sections,
        has_local_state=has_local_state,
        untrusted_surfaces=ir.untrusted_surfaces,
    )

    for node in ir.fsm.nodes:
        _rewrite_state_bullets(
            node,
            ir,
            section_to_refs,
            max_bullets=max_bullets,
            offloaded_sections=offloaded_sections,
        )

    # Offload any overflow workflow/mode sections that did not fit into FSM phases
    represented_sections = {n.source_section for n in ir.fsm.nodes if n.source_section}
    effective_secs = unwrap_container_sections(ir.sections)
    has_output_sec = any(s.role == "output_format" for s in effective_secs)
    overflow_candidates: list[Section] = []
    for sec in effective_secs:
        if (
            sec.role == "modes"
            and sec.children
            and (
                sec.title.lower() in ("workflows", "modes")
                or any(c.title.lower().startswith("mode ") for c in sec.children)
            )
        ):
            overflow_candidates.extend(sec.children)
        else:
            overflow_candidates.append(sec)

    for sec in overflow_candidates:
        if (
            sec.title in offloaded_sections
            or sec.title in represented_sections
            or sec.role in (
                "security",
                "verification",
                "output_format",
                "decision_rules",
                "constraints",
                "overview",
            )
            or sec.title.lower() == "preamble"
            or is_synthetic_wrapper_section(sec, has_output_section=has_output_sec)
        ):
            continue
        full_text = _full_section_text(sec)
        if not full_text:
            continue
        fname = _clean_ref_filename(sec.title, used_names)
        full_content = _rebase_offloaded_links(f"# {sec.title}\n\n{full_text}".strip())
        offloads.append(
            OffloadedReference(
                filename=fname,
                title=sec.title,
                summary=f"Detailed guidance for {sec.title}.",
                content=full_content + "\n",
                source_section=sec.title,
                tokens_saved=estimate_tokens(full_content),
            )
        )
        offloaded_sections.add(sec.title)

    # Offload oversized overview text so it is preserved without bloating SKILL.md
    if ir.overview_text and estimate_tokens(ir.overview_text) > eff_tokens:
        ov_fname = _clean_ref_filename("overview", used_names)
        ov_content = _rebase_offloaded_links(f"# Overview\n\n{ir.overview_text}".strip())
        offloads.append(
            OffloadedReference(
                filename=ov_fname,
                title="Overview",
                summary="Extended overview and context.",
                content=ov_content + "\n",
                source_section="Overview",
                tokens_saved=estimate_tokens(ov_content),
            )
        )
        first_para = _first_paragraph_outside_fences(ir.overview_text)
        ir.overview_text = f"{first_para}\n\nRead `references/{ov_fname}` for full overview details."

    # Ensure EVERY offloaded ref and existing static reference is linked in an emitted node
    emitted_nodes = [n for n in ir.fsm.nodes if _is_emitted_node(n)]
    emitted_refs = {r for n in emitted_nodes for r in n.ref_pointers}
    fallback_nodes = [n for n in emitted_nodes if n.kind == "action"] or emitted_nodes

    for off in offloads:
        rel = f"references/{off.filename}"
        if rel not in emitted_refs and fallback_nodes:
            target = fallback_nodes[-1]
            target.ref_pointers.append(rel)
            emitted_refs.add(rel)

    unlinked_existing: list[str] = []
    for existing_ref in ir.existing_references:
        ref_norm = (
            existing_ref if existing_ref.startswith("references/") else f"references/{existing_ref}"
        )
        if ref_norm not in emitted_refs:
            unlinked_existing.append(ref_norm)

    if unlinked_existing and fallback_nodes:
        workflow_nodes = [
            n
            for n in fallback_nodes
            if any(
                k in n.label.lower()
                for k in ("source", "discover", "rule", "workflow", "enforce", "constraint")
            )
        ]
        target = workflow_nodes[0] if workflow_nodes else fallback_nodes[0]
        if len(unlinked_existing) <= 6:
            for ref_norm in unlinked_existing:
                target.ref_pointers.append(ref_norm)
                emitted_refs.add(ref_norm)
        else:
            # Cap dense companion directories to avoid LINT_TOKEN_BLOAT in compiled SKILL.md
            ranked = sorted(
                unlinked_existing,
                key=lambda r: (
                    0 if r.lower().endswith(".md") else 1,
                    r.count("/"),
                    len(r),
                    r,
                ),
            )
            for ref_norm in ranked[:4]:
                target.ref_pointers.append(ref_norm)
                emitted_refs.add(ref_norm)
            remaining = len(unlinked_existing) - 4
            target.state_bullets.append(
                f"Inspect {remaining} additional companion files under references/ as needed."
            )

    if ir.output_template and len(ir.output_template.splitlines()) > 35:
        tpl_fname = _clean_ref_filename("output template", used_names)
        tpl_fence = _fence_for_text(ir.output_template)
        ir.offloaded_references.append(
            OffloadedReference(
                filename=tpl_fname,
                title="Output Template",
                summary="Full example output template.",
                content=f"# Output Template\n\n{tpl_fence}text\n{ir.output_template}\n{tpl_fence}\n",
                source_section="Output format",
                tokens_saved=estimate_tokens(ir.output_template),
            )
        )
        ir.output_template = f"Follow the exact section layout in `references/{tpl_fname}`."

    return ir
