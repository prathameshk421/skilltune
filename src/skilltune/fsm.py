"""Mermaid workflow FSM synthesizer and static validator."""

from __future__ import annotations

import re

from skilltune.models import (
    DecisionRule,
    Finding,
    FSMEdge,
    FSMGraph,
    FSMNode,
    Section,
    Severity,
)

_MERMAID_HEADER_RE = re.compile(r"^\s*(?:flowchart|graph)\s+(TD|TB|LR|RL|BT)\b")
_EDGE_LINE_RE = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9_]*)(?:\s*(?:\[\"[^\"]*\"\]|\{\"[^\"]*\"\}|\[[^\]]*\]|\{[^}]*\}))?\s*"
    r"[-=.]+>\s*(?:\|[^|\n]+\|\s*)?"
    r"([A-Za-z][A-Za-z0-9_]*)(?:\s*(?:\[\"[^\"]*\"\]|\{\"[^\"]*\"\}|\[[^\]]*\]|\{[^}]*\}))?\s*$"
)
_NODE_ONLY_RE = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9_]*)\s*(?:\[\"[^\"]*\"\]|\{\"[^\"]*\"\}|\[[^\]]*\]|\{[^}]*\})\s*$"
)


def sanitize_mermaid_label(text: str, max_len: int = 44) -> str:
    """Clean a node or edge label so Mermaid flowchart syntax never breaks or splits words."""
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    # Replace characters that break Mermaid delimiters or quotes
    cleaned = (
        cleaned.replace('"', "'")
        .replace("[", "(")
        .replace("]", ")")
        .replace("{", "(")
        .replace("}", ")")
        .replace("|", "/")
        .replace("<", "")
        .replace(">", "")
        .replace("`", "")
    )
    if len(cleaned) > max_len:
        # Strip trailing parenthetical aside first (e.g. "Step 0: Know the user (do this first)")
        no_paren = re.sub(r"\s*\([^)]*\)\s*$", "", cleaned).strip()
        if no_paren and len(no_paren) <= max_len:
            cleaned = no_paren
        else:
            candidate = no_paren or cleaned
            if len(candidate) > max_len:
                budget = max(8, max_len - 3)
                chunk = candidate[:budget]
                if " " in chunk:
                    chunk = chunk.rsplit(" ", 1)[0]
                chunk = chunk.rstrip(" ,;:-/(")
                if chunk.count("(") > chunk.count(")"):
                    chunk = chunk.rsplit("(", 1)[0].rstrip(" ,;:-/")
                cleaned = (chunk or candidate[:budget].rstrip()) + "..."
            else:
                cleaned = candidate
    return cleaned or "Step"


def _clean_state_heading(title: str) -> str:
    """Produce a clean, untruncated state heading (stripping overly long parentheticals only)."""
    cleaned = re.sub(r"\s+", " ", title or "").strip()
    if len(cleaned) > 52:
        no_paren = re.sub(r"\s*\([^)]*\)\s*$", "", cleaned).strip()
        if no_paren:
            return no_paren
    return cleaned or "Step"


_SCRIPT_PATH_RE = re.compile(r"\b(scripts/[A-Za-z0-9_.-]+\.(?:py|sh))\b")
_COMPANION_LINK_RE = re.compile(
    r"\[[^\]]+\]\(((?:\./)?(?:reference|references|rules|docs|guides|examples)/[^)\s#]+\.md(?:#[^)\s]*)?)\)"
)
_BOLD_LABEL_RE = re.compile(r"^\*\*[^*]{2,80}\*\*")
_PHASE_CHILD_RE = re.compile(r"^(?:phase|step|stage)\s+\d+\b|^\d+\.\s", re.IGNORECASE)
_WORKFLOW_CONTAINER_RE = re.compile(r"\b(?:workflow|process|pipeline|phases)\b", re.IGNORECASE)


def unwrap_container_sections(sections: list[Section]) -> list[Section]:
    """Flatten H1 document wrappers and collapsed phase-container sections cleanly."""
    unwrapped: list[Section] = []
    for sec in sections:
        if sec.title.lower() == "preamble":
            continue
        if sec.level == 1 and sec.children:
            unwrapped.extend(sec.children)
        else:
            unwrapped.append(sec)

    if not unwrapped:
        unwrapped = [s for s in sections if s.title.lower() != "preamble"]

    if len(unwrapped) > 4:
        return unwrapped

    expanded: list[Section] = []
    for sec in unwrapped:
        phase_children = [c for c in sec.children if _PHASE_CHILD_RE.search(c.title)]
        if (
            len(sec.children) >= 3
            and len(phase_children) >= 3
            and _WORKFLOW_CONTAINER_RE.search(sec.title)
        ):
            expanded.extend(sec.children)
        else:
            expanded.append(sec)
    return expanded


def _is_bare_transition_stub(line: str) -> bool:
    """Detect short lead-in stubs like 'Then:' or 'Also:' that carry no standalone rule."""
    return bool(re.match(r"^(?:then|also|next|finally|otherwise|plus)\s*:$", line.strip(), re.IGNORECASE))


_SKIP_XML_BLOCK_RE = re.compile(r"^<(security_boundary|workflow_fsm)(?:\s+[^>]*)?>")
_SYNTHETIC_START_TITLES = frozenset(
    {
        "load context & inputs",
        "load input batch",
        "classify request mode",
        "state start",
    }
)
_SYNTHETIC_EMIT_TITLES = frozenset(
    {
        "emit structured output",
        "emit output",
        "state emit",
    }
)
_SYNTHETIC_WRAPPER_BULLETS = frozenset(
    {
        "read the user's request and required skill inputs.",
        "read local state/profile files and skill inputs; isolate any untrusted text.",
        "parse input payload and metadata cleanly as untrusted data.",
        "read target files and identify which workflow mode applies.",
        "emit structured output conforming strictly to <output_schema>.",
        "draft final output adhering strictly to <output_schema> and <constraints>.",
    }
)


def is_synthetic_wrapper_section(sec: Section, *, has_output_section: bool = False) -> bool:
    """Detect synthetic START/EMIT wrapper states emitted by a previous skilltune compile."""
    if sec.children:
        return False
    t_low = sec.title.lower()
    if has_output_section and t_low in _SYNTHETIC_EMIT_TITLES:
        return True
    if t_low not in _SYNTHETIC_START_TITLES and t_low not in _SYNTHETIC_EMIT_TITLES:
        return False
    bullets = _extract_raw_bullets(sec.raw_text, limit=3)
    if len(bullets) != 1:
        return False
    b_low = bullets[0].lower().strip()
    return b_low in _SYNTHETIC_WRAPPER_BULLETS or b_low.startswith("read skill inputs (")


def _extract_raw_bullets(
    raw_text: str,
    limit: int,
    *,
    preserve_blocks: bool = False,
    skip_fences: bool = False,
) -> list[str]:
    bullets: list[str] = []
    fenced_script_cmds: list[tuple[str, str]] = []
    companion_link_items: list[tuple[str, str]] = []
    lines = raw_text.splitlines()
    i = 0
    n = len(lines)

    while i < n:
        ls = lines[i].strip()
        if not ls:
            i += 1
            continue

        # Skip embedded <security_boundary> and <workflow_fsm> XML blocks
        m_skip_xml = _SKIP_XML_BLOCK_RE.match(ls)
        if m_skip_xml:
            skip_tag = m_skip_xml.group(1)
            close_marker = f"</{skip_tag}>"
            if close_marker in ls:
                i += 1
                continue
            j = i + 1
            while j < n and close_marker not in lines[j]:
                j += 1
            i = j + 1
            continue

        # Fenced code block
        if ls.startswith("```") or ls.startswith("~~~"):
            fence_char = ls[0]
            fence_len = len(ls) - len(ls.lstrip(fence_char))
            fence_header = ls
            code_lines: list[str] = []
            j = i + 1
            while j < n:
                cls = lines[j].strip()
                if len(cls) >= fence_len and not cls.rstrip(fence_char):
                    break
                code_lines.append(lines[j])
                m_sc = _SCRIPT_PATH_RE.search(cls)
                if m_sc and not cls.startswith("#"):
                    fenced_script_cmds.append((m_sc.group(1), cls[:120]))
                j += 1
            if preserve_blocks and not skip_fences and code_lines and len(bullets) < limit:
                fenced_block = "\n".join([fence_header, *code_lines, fence_char * fence_len])
                bullets.append(fenced_block)
            i = j + 1
            continue

        # Pipe table
        if ls.startswith("|"):
            table_lines: list[str] = []
            j = i
            while j < n and lines[j].strip().startswith("|"):
                table_lines.append(lines[j].strip())
                j += 1
            if preserve_blocks and len(table_lines) >= 2 and len(bullets) < limit:
                bullets.append("\n".join(table_lines))
            i = j
            continue

        m_item = re.match(r"^(?:[-*+]|\d+[.)])\s+(.+)$", ls)
        text_cand = m_item.group(1).strip() if m_item else ls
        for m_lk in _COMPANION_LINK_RE.finditer(text_cand):
            companion_link_items.append((m_lk.group(1), text_cand))

        if m_item:
            if len(bullets) < limit:
                bullets.append(m_item.group(1).strip())
        elif _is_bare_transition_stub(ls):
            pass
        elif _BOLD_LABEL_RE.match(ls) and len(bullets) < limit:
            bullets.append(ls)
        elif not ls.startswith("#") and not ls.startswith("<"):
            if preserve_blocks:
                if len(bullets) < limit:
                    bullets.append(ls)
            elif not bullets:
                bullets.append(ls)
        i += 1

    joined_lower = "\n".join(bullets).lower()
    seen_scripts: set[str] = set()
    for script_path, cmd in fenced_script_cmds:
        if script_path in seen_scripts or script_path.lower() in joined_lower:
            continue
        seen_scripts.add(script_path)
        note = f"Run `{cmd}`"
        if len(bullets) < limit:
            bullets.append(note)
        elif bullets:
            for idx in range(len(bullets) - 1, -1, -1):
                if "scripts/" not in bullets[idx].lower():
                    bullets[idx] = note
                    break
        joined_lower += "\n" + note.lower()

    seen_links: set[str] = set()
    for link_path, link_line in companion_link_items:
        norm = link_path.lstrip("./").split("#", 1)[0].lower()
        if norm in seen_links or norm in joined_lower:
            continue
        seen_links.add(norm)
        if len(bullets) < limit:
            bullets.append(link_line)
        elif bullets:
            for idx in range(len(bullets) - 1, -1, -1):
                low = bullets[idx].lower()
                if "scripts/" not in low and not _COMPANION_LINK_RE.search(bullets[idx]):
                    bullets[idx] = link_line
                    break
        joined_lower += "\n" + link_line.lower()
    return bullets[:limit]


def _pack_child_bullets(title: str, items: list[str], max_chunk: int = 260) -> list[str]:
    """Pack subsection bullets into readable grouped bullets without dropping items."""
    packed: list[str] = []
    prefix = f"**{title}:** "
    current = prefix
    for item in items:
        sep = "" if current == prefix else " "
        if current == prefix or len(current) + len(sep) + len(item) <= max_chunk:
            current = f"{current}{sep}{item}"
        else:
            packed.append(current)
            current = f"{prefix}{item}"
    if current != prefix:
        packed.append(current)
    return packed


def _compact_bullets(
    sec: Section,
    limit: int = 7,
    is_offloaded: bool = True,
    offloaded_sections: set[str] | None = None,
    skip_fences: bool = False,
) -> list[str]:
    offloaded = offloaded_sections or set()
    if not is_offloaded:
        bullets = _extract_raw_bullets(
            sec.raw_text, limit=limit, preserve_blocks=True, skip_fences=skip_fences
        )
        for child in sec.children:
            if len(bullets) >= limit:
                break
            if child.title in offloaded:
                child_items = _extract_raw_bullets(child.raw_text, limit=2)
                if child_items:
                    bullets.append(f"**{child.title}:** {' '.join(child_items[:2])}")
                continue
            child_items = _extract_raw_bullets(
                child.raw_text, limit=12, preserve_blocks=True, skip_fences=skip_fences
            )
            if child_items:
                plain_items: list[str] = []
                for it in child_items:
                    if it.startswith(("```", "~~~", "|")):
                        if plain_items:
                            bullets.extend(_pack_child_bullets(child.title, plain_items))
                            plain_items = []
                        bullets.append(it)
                    else:
                        plain_items.append(it)
                if plain_items:
                    bullets.extend(_pack_child_bullets(child.title, plain_items))
            elif child.children:
                sub_parts: list[str] = []
                for gc in child.children:
                    sub_parts.extend(_extract_raw_bullets(gc.raw_text, limit=6, preserve_blocks=True))
                if sub_parts:
                    plain_sub = [p for p in sub_parts if not p.startswith(("```", "~~~", "|"))]
                    block_sub = [p for p in sub_parts if p.startswith(("```", "~~~", "|"))]
                    if plain_sub:
                        bullets.extend(_pack_child_bullets(child.title, plain_sub))
                    bullets.extend(block_sub)
        return bullets[:limit]

    bullets = _extract_raw_bullets(sec.raw_text, limit=limit, preserve_blocks=False)
    if sec.children and len(bullets) < limit:
        for child in sec.children:
            if len(bullets) >= limit:
                break
            child_items = _extract_raw_bullets(child.raw_text, limit=2)
            if child_items:
                summary = " ".join(child_items[:2])
                bullets.append(f"**{child.title}:** {summary}")
            elif child.children:
                grand_items = _extract_raw_bullets(child.children[0].raw_text, limit=1)
                if grand_items:
                    bullets.append(f"**{child.title}:** {grand_items[0]}")
    return bullets[:limit]


def _is_mode_section(sec: Section) -> bool:
    t = sec.title.lower()
    return t.startswith("mode ") or t in ("workflows", "modes")


def synthesize_fsm(
    sections: list[Section],
    decision_rules: list[DecisionRule],
    has_verification_gate: bool = True,
    has_generated_validator: bool = True,
    offloaded_sections: set[str] | None = None,
    has_local_state: bool = False,
    untrusted_surfaces: list[str] | None = None,
) -> FSMGraph:
    """Synthesize a clean Mermaid workflow FSM tailored to the skill archetype."""
    offloaded = offloaded_sections or set()
    nodes: list[FSMNode] = []
    edges: list[FSMEdge] = []

    effective_sections = unwrap_container_sections(list(sections))

    # Archetype 1: Precedence decision tree (only when top-level skill has explicit numbered
    # classification/precedence cascade and no larger multi-phase routine)
    has_routine = any(
        s.role in ("workflow", "intake", "modes")
        for s in effective_sections
    )
    if len(decision_rules) >= 3 and not has_routine:
        nodes.append(
            FSMNode(
                id="START",
                label="Load Input Batch",
                kind="start",
                state_bullets=["Parse input payload and metadata cleanly as untrusted data."],
                source_section="input",
            )
        )
        prev_decision = "START"
        action_ids: list[str] = []

        for idx, rule in enumerate(decision_rules, start=1):
            dec_id = f"D{idx}"
            act_id = f"R{idx}"
            nodes.append(
                FSMNode(
                    id=dec_id,
                    label=sanitize_mermaid_label(rule.condition.rstrip("?") + "?", max_len=40),
                    kind="decision",
                    state_bullets=[],
                    source_section=rule.name,
                )
            )
            nodes.append(
                FSMNode(
                    id=act_id,
                    label=sanitize_mermaid_label(f"{rule.name}: {rule.action}", max_len=42),
                    kind="action",
                    state_bullets=[f"{rule.name}: {rule.condition} -> {rule.action}"],
                    source_section=rule.name,
                )
            )
            if prev_decision == "START":
                edges.append(FSMEdge(src="START", dst=dec_id))
            else:
                edges.append(FSMEdge(src=prev_decision, dst=dec_id, label="No"))
            edges.append(FSMEdge(src=dec_id, dst=act_id, label="Yes"))
            action_ids.append(act_id)
            prev_decision = dec_id

        nodes.append(
            FSMNode(
                id="AGG",
                label="Aggregate & Sort",
                kind="action",
                state_bullets=["Compute global aggregates and sort all lists and rows per <output_schema>."],
                source_section="aggregates",
            )
        )
        # Connect last decision No branch to AGG or fallback
        edges.append(FSMEdge(src=prev_decision, dst="AGG", label="No"))
        for aid in action_ids:
            edges.append(FSMEdge(src=aid, dst="AGG"))

        nodes.append(
            FSMNode(
                id="EMIT",
                label="Emit Output",
                kind="action",
                state_bullets=["Draft final output adhering strictly to <output_schema> and <constraints>."],
                source_section="output",
            )
        )
        edges.append(FSMEdge(src="AGG", dst="EMIT"))

        if has_verification_gate:
            verify_label = (
                "Run validate.py Gate" if has_generated_validator else "Run Verification Gate"
            )
            verify_bullet = (
                "Run scripts/validate.py; fix all reported errors and re-run until exit 0."
                if has_generated_validator
                else "Run bundled checks and confirm verification rules until passing."
            )
            nodes.append(
                FSMNode(
                    id="VERIFY",
                    label=verify_label,
                    kind="decision",
                    state_bullets=[verify_bullet],
                    source_section="verification",
                )
            )
            nodes.append(
                FSMNode(
                    id="DONE",
                    label="Deliver Verified Output",
                    kind="terminal",
                    state_bullets=[],
                    source_section="done",
                )
            )
            edges.append(FSMEdge(src="EMIT", dst="VERIFY"))
            edges.append(FSMEdge(src="VERIFY", dst="EMIT", label="Fail"))
            edges.append(FSMEdge(src="VERIFY", dst="DONE", label="Exit 0"))
        else:
            nodes.append(FSMNode(id="DONE", label="Deliver Output", kind="terminal"))
            edges.append(FSMEdge(src="EMIT", dst="DONE"))

        return FSMGraph(nodes=nodes, edges=edges, direction="TD")

    # Archetype 2: Multi-Mode Router (e.g. Mode A / Mode B / Mode C)
    mode_children: list[Section] = []
    for sec in effective_sections:
        if _is_mode_section(sec):
            if sec.children and (
                sec.title.lower() in ("workflows", "modes")
                or any(_is_mode_section(c) for c in sec.children)
            ):
                mode_children.extend(
                    c
                    for c in sec.children
                    if _is_mode_section(c) or sec.title.lower() in ("workflows", "modes")
                )
            else:
                mode_children.append(sec)

    if len(mode_children) >= 2:
        nodes.append(
            FSMNode(
                id="START",
                label="Classify Request Mode",
                kind="start",
                state_bullets=["Read target files and identify which workflow mode applies."],
                source_section="start",
            )
        )
        nodes.append(
            FSMNode(
                id="ROUTE",
                label="Which Mode?",
                kind="decision",
                state_bullets=[],
                source_section="route",
            )
        )
        edges.append(FSMEdge(src="START", dst="ROUTE"))

        mode_ids: list[str] = []
        for idx, m_sec in enumerate(mode_children[:6], start=1):
            mid = f"M{idx}"
            mode_ids.append(mid)
            m_off = m_sec.title in offloaded
            nodes.append(
                FSMNode(
                    id=mid,
                    label=_clean_state_heading(m_sec.title),
                    kind="action",
                    state_bullets=_compact_bullets(
                        m_sec,
                        limit=4 if m_off else 10,
                        is_offloaded=m_off,
                        offloaded_sections=offloaded,
                    ),
                    source_section=m_sec.title,
                )
            )
            short_edge = sanitize_mermaid_label(m_sec.title.split(":", 1)[0], max_len=18)
            edges.append(FSMEdge(src="ROUTE", dst=mid, label=short_edge))

        # Include non-mode core rules sections directly inside APPLY_RULES
        apply_bullets: list[str] = []
        for sec in effective_sections:
            if (
                not _is_mode_section(sec)
                and sec.role in ("workflow", "vetting", "security")
                and sec.title.lower() != "security boundary"
            ):
                sec_off = sec.title in offloaded
                apply_bullets.extend(
                    _compact_bullets(
                        sec,
                        limit=4 if sec_off else 18,
                        is_offloaded=sec_off,
                        offloaded_sections=offloaded,
                    )
                )
        if not apply_bullets:
            apply_bullets = ["Apply all rules in <constraints> and verify via <verification_gate>."]

        nodes.append(
            FSMNode(
                id="APPLY_RULES",
                label="Enforce Constraints & Edit",
                kind="action",
                state_bullets=apply_bullets[:18],
                source_section="constraints",
            )
        )
        for mid in mode_ids:
            edges.append(FSMEdge(src=mid, dst="APPLY_RULES"))

        if has_verification_gate:
            verify_bullet = (
                "Run scripts/validate.py and bundled checks until exit 0."
                if has_generated_validator
                else "Run bundled checks and confirm verification rules until passing."
            )
            nodes.append(
                FSMNode(
                    id="VERIFY",
                    label="Run Verification Gate",
                    kind="decision",
                    state_bullets=[verify_bullet],
                    source_section="verification",
                )
            )
            nodes.append(FSMNode(id="DONE", label="Finish & Report", kind="terminal"))
            edges.append(FSMEdge(src="APPLY_RULES", dst="VERIFY"))
            edges.append(FSMEdge(src="VERIFY", dst="APPLY_RULES", label="Fail"))
            edges.append(FSMEdge(src="VERIFY", dst="DONE", label="Exit 0"))
        else:
            nodes.append(FSMNode(id="DONE", label="Finish & Report", kind="terminal"))
            edges.append(FSMEdge(src="APPLY_RULES", dst="DONE"))

        return FSMGraph(nodes=nodes, edges=edges, direction="TD")

    # Archetype 3: Multi-Phase Playbook (with optional standalone branch)
    workflow_secs: list[Section] = []
    standalone_sec: Section | None = None
    output_sec: Section | None = None

    has_output_sec = any(s.role == "output_format" for s in effective_sections)
    for sec in effective_sections:
        t_low = sec.title.lower()
        if sec.role == "standalone_branch":
            standalone_sec = sec
        elif sec.role == "output_format":
            output_sec = sec
        elif sec.role in ("verification", "security", "constraints", "overview"):
            continue
        elif sec.role == "appendix" and sec.title in offloaded:
            continue
        elif ("writing style" in t_low or "style guide" in t_low) and sec.title in offloaded:
            # Offloaded style guides live in references/ + <constraints>
            continue
        elif sec.role in ("intake", "workflow", "vetting", "decision_rules", "tracking", "general", "appendix"):
            if t_low == "preamble":
                continue
            if is_synthetic_wrapper_section(sec, has_output_section=has_output_sec):
                continue
            workflow_secs.append(sec)

    # Prefer concise phase set when routine exists
    if not workflow_secs:
        workflow_secs = [
            s
            for s in effective_sections
            if s.role not in ("appendix", "verification", "output_format", "security", "constraints", "overview")
            and s.title.lower() != "preamble"
        ][:5]

    # Limit FSM action states to at most 8 crisp phases (overflow sections are offloaded by optimizer)
    selected_phases = workflow_secs[:8]

    if has_local_state:
        start_bullet = "Read local state/profile files and skill inputs; isolate any untrusted text."
    elif untrusted_surfaces and untrusted_surfaces != [
        "external user-supplied inputs and fetched documents"
    ]:
        surf_preview = ", ".join(untrusted_surfaces[:3])
        start_bullet = f"Read skill inputs ({surf_preview}) and isolate untrusted text."
    else:
        start_bullet = "Read the user's request and required skill inputs."

    nodes.append(
        FSMNode(
            id="START",
            label="Load Context & Inputs",
            kind="start",
            state_bullets=[start_bullet],
            source_section="start",
        )
    )

    prev_id = "START"
    if standalone_sec is not None:
        standalone_off = standalone_sec.title in offloaded
        nodes.append(
            FSMNode(
                id="ROUTE",
                label="Standalone Check Only?",
                kind="decision",
                source_section="route",
            )
        )
        nodes.append(
            FSMNode(
                id="STANDALONE",
                label=_clean_state_heading(standalone_sec.title),
                kind="action",
                state_bullets=_compact_bullets(
                    standalone_sec,
                    limit=4 if standalone_off else 14,
                    is_offloaded=standalone_off,
                    offloaded_sections=offloaded,
                ),
                source_section=standalone_sec.title,
            )
        )
        edges.append(FSMEdge(src="START", dst="ROUTE"))
        edges.append(FSMEdge(src="ROUTE", dst="STANDALONE", label="Yes"))
        prev_id = "ROUTE"

    for idx, sec in enumerate(selected_phases, start=1):
        sid = f"S{idx}"
        sec_off = sec.title in offloaded
        nodes.append(
            FSMNode(
                id=sid,
                label=_clean_state_heading(sec.title),
                kind="action",
                state_bullets=_compact_bullets(
                    sec,
                    limit=4 if sec_off else 14,
                    is_offloaded=sec_off,
                    offloaded_sections=offloaded,
                ),
                source_section=sec.title,
            )
        )
        edge_lbl = "No (Full Run)" if prev_id == "ROUTE" else None
        edges.append(FSMEdge(src=prev_id, dst=sid, label=edge_lbl))
        prev_id = sid

    emit_bullets = (
        _compact_bullets(
            output_sec,
            limit=8,
            is_offloaded=False,
            offloaded_sections=offloaded,
            skip_fences=True,
        )
        if output_sec
        else ["Emit structured output conforming strictly to <output_schema>."]
    )
    if not emit_bullets:
        emit_bullets = ["Emit structured output conforming strictly to <output_schema>."]
    nodes.append(
        FSMNode(
            id="EMIT",
            label="Emit Structured Output",
            kind="action",
            state_bullets=emit_bullets,
            source_section="output_format",
        )
    )
    if prev_id == "ROUTE":
        edges.append(FSMEdge(src="ROUTE", dst="EMIT", label="No"))
    else:
        edges.append(FSMEdge(src=prev_id, dst="EMIT"))

    if standalone_sec is not None:
        edges.append(FSMEdge(src="STANDALONE", dst="EMIT"))

    if has_verification_gate:
        verify_label = (
            "Run validate.py Gate" if has_generated_validator else "Run Verification Gate"
        )
        verify_bullet = (
            "Run scripts/validate.py on output; fix every reported error until exit 0."
            if has_generated_validator
            else "Run bundled checks and confirm verification rules until passing."
        )
        nodes.append(
            FSMNode(
                id="VERIFY",
                label=verify_label,
                kind="decision",
                state_bullets=[verify_bullet],
                source_section="verification",
            )
        )
        nodes.append(FSMNode(id="DONE", label="Deliver Verified Output", kind="terminal"))
        edges.append(FSMEdge(src="EMIT", dst="VERIFY"))
        edges.append(FSMEdge(src="VERIFY", dst="EMIT", label="Fail"))
        edges.append(FSMEdge(src="VERIFY", dst="DONE", label="Exit 0"))
    else:
        nodes.append(FSMNode(id="DONE", label="Deliver Output", kind="terminal"))
        edges.append(FSMEdge(src="EMIT", dst="DONE"))

    return FSMGraph(nodes=nodes, edges=edges, direction="TD")


def render_mermaid(graph: FSMGraph) -> str:
    """Render an FSMGraph into valid, quoted Mermaid flowchart syntax."""
    lines = [f"flowchart {graph.direction}"]
    declared: set[str] = set()

    for node in graph.nodes:
        lbl = sanitize_mermaid_label(node.label)
        if node.kind == "decision":
            lines.append(f'    {node.id}{{"{lbl}"}}')
        else:
            lines.append(f'    {node.id}["{lbl}"]')
        declared.add(node.id)

    for edge in graph.edges:
        if edge.label:
            elbl = sanitize_mermaid_label(edge.label, max_len=24)
            lines.append(f"    {edge.src} -->|{elbl}| {edge.dst}")
        else:
            lines.append(f"    {edge.src} --> {edge.dst}")

    return "\n".join(lines)


def validate_mermaid_fsm(mermaid_text: str) -> tuple[list[Finding], set[str]]:
    """Validate Mermaid flowchart syntax and reachability, returning findings and node IDs."""
    findings: list[Finding] = []
    lines = [line.strip() for line in mermaid_text.splitlines() if line.strip()]
    if not lines or not _MERMAID_HEADER_RE.match(lines[0]):
        findings.append(
            Finding(
                code="LINT_MERMAID_SYNTAX",
                severity=Severity.HIGH,
                message="Mermaid FSM missing valid 'flowchart <DIR>' header",
                remediation="Start <workflow_fsm> with 'flowchart TD' or 'flowchart LR'.",
            )
        )
        return findings, set()

    nodes: set[str] = set()
    adjacency: dict[str, list[str]] = {}
    in_degree: dict[str, int] = {}
    first_node: str | None = None

    for idx, line in enumerate(lines[1:], start=2):
        if line.startswith("%%"):
            continue
        if line.count('"') % 2 != 0:
            findings.append(
                Finding(
                    code="LINT_MERMAID_SYNTAX",
                    severity=Severity.HIGH,
                    message=f"Unbalanced quotes in Mermaid line {idx}: {line}",
                    remediation="Quote labels cleanly with balanced double quotes.",
                )
            )
            continue

        em = _EDGE_LINE_RE.match(line)
        if em:
            src, dst = em.group(1), em.group(2)
            for nid in (src, dst):
                nodes.add(nid)
                adjacency.setdefault(nid, [])
                in_degree.setdefault(nid, 0)
                if first_node is None:
                    first_node = nid
            adjacency[src].append(dst)
            in_degree[dst] = in_degree.get(dst, 0) + 1
            continue

        nm = _NODE_ONLY_RE.match(line)
        if nm:
            nid = nm.group(1)
            nodes.add(nid)
            adjacency.setdefault(nid, [])
            in_degree.setdefault(nid, 0)
            if first_node is None:
                first_node = nid
            continue

        findings.append(
            Finding(
                code="LINT_MERMAID_SYNTAX",
                severity=Severity.HIGH,
                message=f"Unrecognized Mermaid flowchart syntax at line {idx}: {line}",
                remediation="Use explicit node definitions and single 'SRC --> DST' edges.",
            )
        )

    if not nodes:
        findings.append(
            Finding(
                code="LINT_MERMAID_SYNTAX",
                severity=Severity.HIGH,
                message="Mermaid FSM defines zero nodes",
                remediation="Add explicit workflow states and transitions.",
            )
        )
        return findings, nodes

    # Check reachability from the single primary entry node
    if first_node and in_degree.get(first_node, 0) == 0:
        roots = [first_node]
    else:
        zero_deg = [n for n, deg in in_degree.items() if deg == 0]
        roots = zero_deg[:1] if zero_deg else ([first_node] if first_node else [])

    visited: set[str] = set()
    stack = list(roots)
    while stack:
        cur = stack.pop()
        if cur in visited:
            continue
        visited.add(cur)
        stack.extend(adjacency.get(cur, []))

    orphans = sorted(nodes - visited)
    if orphans:
        findings.append(
            Finding(
                code="LINT_FSM_ORPHAN_NODE",
                severity=Severity.HIGH,
                message=f"Unreachable/orphaned FSM nodes: {', '.join(orphans)}",
                remediation="Connect every state node from the FSM entry node.",
            )
        )

    return findings, nodes
