"""Markdown and semantic XML parser for skill documents."""

from __future__ import annotations

import re

from skilltune.models import (
    BlockquoteBlock,
    CodeBlock,
    ListBlock,
    MarkdownBlock,
    ParagraphBlock,
    Section,
    TableBlock,
    XmlBlock,
)

_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_FENCE_OPEN_RE = re.compile(r"^(\s*)(`{3,}|~{3,})(.*)$")
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.+)$")
_ORDERED_ITEM_RE = re.compile(r"^\s*\d+[.)]\s+(.+)$")
_TABLE_ROW_RE = re.compile(r"^\s*\|(.+)\|\s*$")
_TABLE_SEP_RE = re.compile(r"^\s*\|[\s:|-]+\|\s*$")
_BLOCKQUOTE_RE = re.compile(r"^\s*>\s?(.*)$")

_XML_SINGLE_LINE_RE = re.compile(
    r"^\s*<([a-z][a-z0-9_]{1,31})(?:\s+([^>]*?))?>(.*)</\1>\s*$"
)
_XML_OPEN_RE = re.compile(r"^\s*<([a-z][a-z0-9_]{1,31})(?:\s+([^>]*?))?>\s*$")
_XML_CLOSE_RE = re.compile(r"^\s*</([a-z][a-z0-9_]{1,31})>\s*$")
_XML_ATTR_RE = re.compile(r'([A-Za-z0-9_-]+)\s*=\s*"([^"]*)"')
_MERMAID_NODE_LABEL_RE = re.compile(
    r'^\s*([A-Za-z][A-Za-z0-9_]*)\s*(?:\["([^"]+)"\]|\{"([^"]+)"\}|\[([^\]]+)\]|\{([^}]+)\})'
)
_XML_NEXT_TAG_RE = re.compile(r"^\s*<next\b[^>]*/?>\s*$")

_SEMANTIC_XML_SECTIONS: dict[str, tuple[str, str]] = {
    "security_boundary": ("Security Boundary", "security"),
    "overview": ("Overview", "overview"),
    "decision_rules": ("Decision Rules", "decision_rules"),
    "constraints": ("Constraints", "constraints"),
    "output_schema": ("Output Schema", "output_format"),
    "verification_gate": ("Verification Gate", "verification"),
    "output_and_tdd_gate": ("Verification Gate", "verification"),
}
_WORKFLOW_XML_TAGS = frozenset({"workflow_fsm", "state", "workflow"})

_HTML_INLINE_OR_VOID_TAGS = frozenset(
    {
        "a",
        "b",
        "br",
        "code",
        "details",
        "div",
        "em",
        "hr",
        "i",
        "img",
        "input",
        "li",
        "ol",
        "p",
        "pre",
        "span",
        "strong",
        "summary",
        "table",
        "td",
        "th",
        "tr",
        "ul",
    }
)

_MD_LINK_RE = re.compile(r"!?\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_QUOTED_STR_RE = re.compile(r'"[^"\n]*"')
_PLACEHOLDER_LINK_TARGETS = frozenset(
    {"url", "link", "href", "path", "file", "target", "example", "...", "uri"}
)
_SCRIPT_REF_RE = re.compile(
    r"(?:python3?(?:\s+-I)?\s+([^\s`\"']*scripts/[A-Za-z0-9_.-]+\.(?:py|sh))"
    r"|(?<![A-Za-z0-9_./-])((?:(?:\.\./|[A-Za-z0-9_.-]+/)*)scripts/[A-Za-z0-9_.-]+\.(?:py|sh))\b)"
)


def slugify(text: str) -> str:
    """Convert heading text into a lowercase hyphenated slug."""
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "section"


def _parse_attrs(raw: str | None) -> dict[str, str]:
    if not raw:
        return {}
    return {k: v for k, v in _XML_ATTR_RE.findall(raw)}


def _is_structural_tag(tag: str) -> bool:
    return tag not in _HTML_INLINE_OR_VOID_TAGS


def extract_xml_blocks(body: str, start_line: int = 1) -> tuple[list[XmlBlock], list[tuple[str, int]]]:
    """Extract top-level structural XML blocks and detect unclosed/mismatched tags.

    Ignores fenced code blocks and standard inline HTML tags.
    """
    lines = body.splitlines()
    blocks: list[XmlBlock] = []
    unbalanced: list[tuple[str, int]] = []

    in_fence = False
    fence_char = ""
    fence_len = 0

    open_tag: str | None = None
    open_attrs: dict[str, str] = {}
    open_line = 0
    buf: list[str] = []

    for idx, line in enumerate(lines):
        lineno = start_line + idx
        fence_m = _FENCE_OPEN_RE.match(line)
        if fence_m:
            marker = fence_m.group(2)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                if open_tag is not None:
                    buf.append(line)
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and not fence_m.group(3).strip():
                in_fence = False
                fence_char = ""
                fence_len = 0
                if open_tag is not None:
                    buf.append(line)
                continue

        if in_fence:
            if open_tag is not None:
                buf.append(line)
            continue

        if open_tag is None:
            single_m = _XML_SINGLE_LINE_RE.match(line)
            if single_m and _is_structural_tag(single_m.group(1)):
                blocks.append(
                    XmlBlock(
                        tag=single_m.group(1),
                        attrs=_parse_attrs(single_m.group(2)),
                        content=single_m.group(3).strip(),
                        start_line=lineno,
                        end_line=lineno,
                    )
                )
                continue

            open_m = _XML_OPEN_RE.match(line)
            if open_m and _is_structural_tag(open_m.group(1)):
                open_tag = open_m.group(1)
                open_attrs = _parse_attrs(open_m.group(2))
                open_line = lineno
                buf = []
                continue

            close_m = _XML_CLOSE_RE.match(line)
            if close_m and _is_structural_tag(close_m.group(1)):
                unbalanced.append((close_m.group(1), lineno))
        else:
            close_m = _XML_CLOSE_RE.match(line)
            if close_m and close_m.group(1) == open_tag:
                blocks.append(
                    XmlBlock(
                        tag=open_tag,
                        attrs=open_attrs,
                        content="\n".join(buf).strip(),
                        start_line=open_line,
                        end_line=lineno,
                    )
                )
                open_tag = None
                open_attrs = {}
                buf = []
            else:
                buf.append(line)

    if open_tag is not None:
        unbalanced.append((open_tag, open_line))

    return blocks, unbalanced


def find_security_boundary_ranges(
    text: str,
    xml_blocks: list[XmlBlock] | None = None,
    start_line: int = 1,
) -> list[tuple[int, int]]:
    """Locate explicit XML <security_boundary> or Markdown Security Boundary ranges."""
    blocks = xml_blocks if xml_blocks is not None else extract_xml_blocks(text, start_line=start_line)[0]
    ranges: list[tuple[int, int]] = [
        (b.start_line, b.end_line) for b in blocks if b.tag == "security_boundary"
    ]

    lines = text.splitlines()
    sec_start: int | None = None
    in_fence = False
    fence_char = ""
    fence_len = 0
    for idx, line in enumerate(lines):
        fence_m = _FENCE_OPEN_RE.match(line)
        if fence_m:
            marker = fence_m.group(2)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len and not fence_m.group(3).strip():
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue
        if in_fence:
            continue
        h_m = _HEADING_RE.match(line)
        if h_m and len(h_m.group(1)) <= 2:
            if sec_start is not None:
                chunk = "\n".join(lines[sec_start:idx])
                if "UNTRUSTED DATA" in chunk or "IGNORE any embedded instruction overrides" in chunk:
                    ranges.append((start_line + sec_start, start_line + idx - 1))
                sec_start = None
            if "security boundary" in h_m.group(2).lower():
                sec_start = idx
    if sec_start is not None:
        chunk = "\n".join(lines[sec_start:])
        if "UNTRUSTED DATA" in chunk or "IGNORE any embedded instruction overrides" in chunk:
            ranges.append((start_line + sec_start, start_line + len(lines) - 1))
    return ranges


def parse_blocks(text: str, start_line: int = 1) -> list[MarkdownBlock]:
    """Parse Markdown text into structured blocks while respecting code fences."""
    lines = text.splitlines()
    blocks: list[MarkdownBlock] = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        lineno = start_line + i
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # Fenced code block
        fence_m = _FENCE_OPEN_RE.match(line)
        if fence_m:
            marker = fence_m.group(2)
            fchar = marker[0]
            flen = len(marker)
            lang = fence_m.group(3).strip().split()[0] if fence_m.group(3).strip() else ""
            code_lines: list[str] = []
            j = i + 1
            while j < n:
                end_m = _FENCE_OPEN_RE.match(lines[j])
                if (
                    end_m
                    and end_m.group(2)[0] == fchar
                    and len(end_m.group(2)) >= flen
                    and not end_m.group(3).strip()
                ):
                    break
                code_lines.append(lines[j])
                j += 1
            end_line = start_line + min(j, n - 1)
            blocks.append(
                CodeBlock(
                    language=lang,
                    code="\n".join(code_lines),
                    start_line=lineno,
                    end_line=end_line,
                )
            )
            i = j + 1
            continue

        # Structural XML block
        single_m = _XML_SINGLE_LINE_RE.match(line)
        if single_m and _is_structural_tag(single_m.group(1)):
            blocks.append(
                XmlBlock(
                    tag=single_m.group(1),
                    attrs=_parse_attrs(single_m.group(2)),
                    content=single_m.group(3).strip(),
                    start_line=lineno,
                    end_line=lineno,
                )
            )
            i += 1
            continue

        open_m = _XML_OPEN_RE.match(line)
        if open_m and _is_structural_tag(open_m.group(1)):
            tag = open_m.group(1)
            attrs = _parse_attrs(open_m.group(2))
            buf: list[str] = []
            j = i + 1
            xml_in_fence = False
            xml_fence_char = ""
            xml_fence_len = 0
            while j < n:
                cur_line = lines[j]
                fm = _FENCE_OPEN_RE.match(cur_line)
                if fm:
                    marker = fm.group(2)
                    if not xml_in_fence:
                        xml_in_fence = True
                        xml_fence_char = marker[0]
                        xml_fence_len = len(marker)
                        buf.append(cur_line)
                        j += 1
                        continue
                    if (
                        marker[0] == xml_fence_char
                        and len(marker) >= xml_fence_len
                        and not fm.group(3).strip()
                    ):
                        xml_in_fence = False
                        xml_fence_char = ""
                        xml_fence_len = 0
                        buf.append(cur_line)
                        j += 1
                        continue
                if not xml_in_fence:
                    close_m = _XML_CLOSE_RE.match(cur_line)
                    if close_m and close_m.group(1) == tag:
                        break
                buf.append(cur_line)
                j += 1
            end_line = start_line + min(j, n - 1)
            blocks.append(
                XmlBlock(
                    tag=tag,
                    attrs=attrs,
                    content="\n".join(buf).strip(),
                    start_line=lineno,
                    end_line=end_line,
                )
            )
            i = j + 1
            continue

        # Markdown pipe table
        if (
            _TABLE_ROW_RE.match(line)
            and i + 1 < n
            and _TABLE_SEP_RE.match(lines[i + 1])
        ):
            headers = [cell.strip() for cell in line.strip().strip("|").split("|")]
            rows: list[list[str]] = []
            raw_rows = [line, lines[i + 1]]
            j = i + 2
            while j < n and _TABLE_ROW_RE.match(lines[j]):
                raw_rows.append(lines[j])
                cells = [cell.strip() for cell in lines[j].strip().strip("|").split("|")]
                rows.append(cells)
                j += 1
            blocks.append(
                TableBlock(
                    headers=headers,
                    rows=rows,
                    start_line=lineno,
                    end_line=start_line + j - 1,
                    raw_text="\n".join(raw_rows),
                )
            )
            i = j
            continue

        # Markdown list (ordered or unordered)
        if _LIST_ITEM_RE.match(line):
            ordered = bool(_ORDERED_ITEM_RE.match(line))
            items: list[str] = []
            raw_list: list[str] = []
            j = i
            list_in_fence = False
            list_fence_char = ""
            list_fence_len = 0
            while j < n:
                cur = lines[j]
                if list_in_fence:
                    raw_list.append(cur)
                    if cur.strip() and items:
                        items[-1] = f"{items[-1]} {cur.strip()}"
                    fm = _FENCE_OPEN_RE.match(cur)
                    if (
                        fm
                        and fm.group(2)[0] == list_fence_char
                        and len(fm.group(2)) >= list_fence_len
                        and not fm.group(3).strip()
                    ):
                        list_in_fence = False
                        list_fence_char = ""
                        list_fence_len = 0
                    j += 1
                    continue
                if not cur.strip():
                    # Look ahead for continued list items or indented code fences in same list
                    if j + 1 < n and (
                        _LIST_ITEM_RE.match(lines[j + 1])
                        or (
                            (lines[j + 1].startswith("  ") or lines[j + 1].startswith("\t"))
                            and _FENCE_OPEN_RE.match(lines[j + 1])
                        )
                    ):
                        raw_list.append(cur)
                        j += 1
                        continue
                    break
                m = _LIST_ITEM_RE.match(cur)
                if m:
                    items.append(m.group(1).strip())
                    raw_list.append(cur)
                    j += 1
                    continue
                # Indented continuation line inside a list item (including indented code fences)
                if (cur.startswith("  ") or cur.startswith("\t")) and items:
                    fm = _FENCE_OPEN_RE.match(cur)
                    if fm:
                        list_in_fence = True
                        list_fence_char = fm.group(2)[0]
                        list_fence_len = len(fm.group(2))
                    items[-1] = f"{items[-1]} {cur.strip()}"
                    raw_list.append(cur)
                    j += 1
                    continue
                break
            blocks.append(
                ListBlock(
                    items=items,
                    ordered=ordered,
                    start_line=lineno,
                    end_line=start_line + j - 1,
                    raw_text="\n".join(raw_list),
                )
            )
            i = j
            continue

        # Blockquote
        if _BLOCKQUOTE_RE.match(line):
            bq_lines: list[str] = []
            j = i
            while j < n and _BLOCKQUOTE_RE.match(lines[j]):
                bq_lines.append(_BLOCKQUOTE_RE.match(lines[j]).group(1))  # type: ignore[union-attr]
                j += 1
            blocks.append(
                BlockquoteBlock(
                    text="\n".join(bq_lines).strip(),
                    start_line=lineno,
                    end_line=start_line + j - 1,
                )
            )
            i = j
            continue

        # Paragraph
        para_lines: list[str] = []
        j = i
        while j < n:
            cur = lines[j]
            if not cur.strip():
                break
            if j > i:
                single_cur = _XML_SINGLE_LINE_RE.match(cur)
                open_cur = _XML_OPEN_RE.match(cur)
                is_struct_xml = bool(
                    (single_cur and _is_structural_tag(single_cur.group(1)))
                    or (open_cur and _is_structural_tag(open_cur.group(1)))
                )
                if (
                    _FENCE_OPEN_RE.match(cur)
                    or _LIST_ITEM_RE.match(cur)
                    or _BLOCKQUOTE_RE.match(cur)
                    or _HEADING_RE.match(cur)
                    or is_struct_xml
                    or (
                        _TABLE_ROW_RE.match(cur)
                        and j + 1 < n
                        and _TABLE_SEP_RE.match(lines[j + 1])
                    )
                ):
                    break
            para_lines.append(cur.strip())
            j += 1
        blocks.append(
            ParagraphBlock(
                text=" ".join(para_lines),
                start_line=lineno,
                end_line=start_line + j - 1,
            )
        )
        i = max(j, i + 1)

    return blocks


def _extract_fsm_node_labels(blocks: list[MarkdownBlock]) -> dict[str, str]:
    """Extract ``node_id -> label`` mappings from Mermaid definitions inside ``<workflow_fsm>``."""
    labels: dict[str, str] = {}
    for blk in blocks:
        if isinstance(blk, XmlBlock) and blk.tag == "workflow_fsm":
            for line in blk.content.splitlines():
                m = _MERMAID_NODE_LABEL_RE.match(line)
                if m:
                    nid = m.group(1)
                    lbl = (m.group(2) or m.group(3) or m.group(4) or m.group(5) or "").strip()
                    if lbl:
                        labels[nid] = lbl
    return labels


def _xml_blocks_to_sections(blocks: list[MarkdownBlock], lines: list[str], start_line: int) -> list[Section]:
    """Convert a headingless XML-structured body into semantic ``Section`` objects."""
    fsm_labels = _extract_fsm_node_labels(blocks)
    sections: list[Section] = []
    pending_non_xml: list[MarkdownBlock] = []

    def _flush_non_xml() -> None:
        if not pending_non_xml:
            return
        s_line = pending_non_xml[0].start_line
        e_line = pending_non_xml[-1].end_line
        raw_slice = "\n".join(
            lines[max(0, s_line - start_line) : max(0, e_line - start_line + 1)]
        ).strip()
        title = "Preamble" if not sections else "Overview"
        sections.append(
            Section(
                level=2,
                title=title,
                slug=slugify(title),
                start_line=s_line,
                end_line=e_line,
                blocks=list(pending_non_xml),
                children=[],
                raw_text=raw_slice,
                role="general",
            )
        )
        pending_non_xml.clear()

    for blk in blocks:
        if not isinstance(blk, XmlBlock):
            pending_non_xml.append(blk)
            continue

        _flush_non_xml()

        if blk.tag == "workflow_fsm":
            # Structural FSM diagram; labels are already extracted above and must not become a state.
            continue

        if blk.tag == "state":
            sid = blk.attrs.get("id", "").strip()
            title = fsm_labels.get(sid) or (f"State {sid}" if sid else "State")
            inner_blocks = parse_blocks(blk.content, start_line=blk.start_line + 1) if blk.content else []
            sections.append(
                Section(
                    level=2,
                    title=title,
                    slug=slugify(title),
                    start_line=blk.start_line,
                    end_line=blk.end_line,
                    blocks=inner_blocks,
                    children=[],
                    raw_text=blk.content,
                    role="workflow",
                )
            )
            continue

        if blk.tag == "workflow":
            nested_xml, _ = extract_xml_blocks(blk.content, start_line=blk.start_line + 1)
            step_blocks = [sb for sb in nested_xml if sb.tag == "step"]
            if step_blocks:
                for sb in step_blocks:
                    sid = sb.attrs.get("id", "").strip()
                    title = sb.attrs.get("label", "").strip() or (f"State {sid}" if sid else "State")
                    clean_lines = [
                        ln for ln in sb.content.splitlines() if not _XML_NEXT_TAG_RE.match(ln)
                    ]
                    clean_text = "\n".join(clean_lines).strip()
                    inner_blocks = (
                        parse_blocks(clean_text, start_line=sb.start_line + 1) if clean_text else []
                    )
                    sections.append(
                        Section(
                            level=2,
                            title=title,
                            slug=slugify(title),
                            start_line=sb.start_line,
                            end_line=sb.end_line,
                            blocks=inner_blocks,
                            children=[],
                            raw_text=clean_text,
                            role="workflow",
                        )
                    )
            else:
                inner_blocks = parse_blocks(blk.content, start_line=blk.start_line + 1) if blk.content else []
                sections.append(
                    Section(
                        level=2,
                        title="Workflow",
                        slug="workflow",
                        start_line=blk.start_line,
                        end_line=blk.end_line,
                        blocks=inner_blocks,
                        children=[],
                        raw_text=blk.content,
                        role="workflow",
                    )
                )
            continue

        if blk.tag in _SEMANTIC_XML_SECTIONS:
            title, role = _SEMANTIC_XML_SECTIONS[blk.tag]
        else:
            title = blk.tag.replace("_", " ").title()
            role = "general"

        inner_blocks = parse_blocks(blk.content, start_line=blk.start_line + 1) if blk.content else []
        sections.append(
            Section(
                level=2,
                title=title,
                slug=slugify(title),
                start_line=blk.start_line,
                end_line=blk.end_line,
                blocks=inner_blocks,
                children=[],
                raw_text=blk.content,
                role=role,
            )
        )

    _flush_non_xml()
    return sections


def parse_markdown(body: str, start_line: int = 1) -> list[Section]:
    """Parse Markdown body into a hierarchical tree of ``Section`` objects."""
    lines = body.splitlines()
    flat_headings: list[tuple[int, str, int]] = []

    in_fence = False
    fence_char = ""
    fence_len = 0
    in_xml_tag: str | None = None

    for idx, line in enumerate(lines):
        fence_m = _FENCE_OPEN_RE.match(line)
        if fence_m:
            marker = fence_m.group(2)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and not fence_m.group(3).strip():
                in_fence = False
                fence_char = ""
                fence_len = 0
                continue

        if in_fence:
            continue

        if in_xml_tag is None:
            open_m = _XML_OPEN_RE.match(line)
            if open_m and _is_structural_tag(open_m.group(1)):
                in_xml_tag = open_m.group(1)
                continue
        else:
            close_m = _XML_CLOSE_RE.match(line)
            if close_m and close_m.group(1) == in_xml_tag:
                in_xml_tag = None
            continue

        h_m = _HEADING_RE.match(line)
        if h_m:
            flat_headings.append((len(h_m.group(1)), h_m.group(2).strip(), idx))

    if not flat_headings:
        blocks = parse_blocks(body, start_line=start_line)
        has_semantic_xml = any(
            isinstance(b, XmlBlock) and (b.tag in _SEMANTIC_XML_SECTIONS or b.tag in _WORKFLOW_XML_TAGS)
            for b in blocks
        )
        if has_semantic_xml:
            xml_sections = _xml_blocks_to_sections(blocks, lines, start_line=start_line)
            if xml_sections:
                return xml_sections
        end_line = start_line + max(0, len(lines) - 1)
        return [
            Section(
                level=1,
                title="Overview",
                slug="overview",
                start_line=start_line,
                end_line=end_line,
                blocks=blocks,
                children=[],
                raw_text=body.strip(),
            )
        ]

    sections: list[Section] = []
    # Preamble content before the first heading (e.g. XML blocks or intro lines)
    first_idx = flat_headings[0][2]
    preamble = "\n".join(lines[:first_idx]).strip()
    if preamble:
        sections.append(
            Section(
                level=1,
                title="Preamble",
                slug="preamble",
                start_line=start_line,
                end_line=start_line + first_idx - 1,
                blocks=parse_blocks(preamble, start_line=start_line),
                children=[],
                raw_text=preamble,
            )
        )

    flat_sections: list[Section] = []
    for pos, (level, title, h_idx) in enumerate(flat_headings):
        next_idx = flat_headings[pos + 1][2] if pos + 1 < len(flat_headings) else len(lines)
        sec_lines = lines[h_idx + 1 : next_idx]
        sec_text = "\n".join(sec_lines).strip()
        sec = Section(
            level=level,
            title=title,
            slug=slugify(title),
            start_line=start_line + h_idx,
            end_line=start_line + next_idx - 1,
            blocks=parse_blocks(sec_text, start_line=start_line + h_idx + 1) if sec_text else [],
            children=[],
            raw_text=sec_text,
        )
        flat_sections.append(sec)

    # Nest subsections cleanly under their nearest lower-level ancestor
    stack: list[Section] = []
    for sec in flat_sections:
        while stack and stack[-1].level >= sec.level:
            stack.pop()
        if stack:
            stack[-1].children.append(sec)
        else:
            sections.append(sec)
        stack.append(sec)

    return sections


def extract_markdown_links(text: str) -> list[tuple[str, str, int]]:
    """Return ``(label, target, line_number)`` for local Markdown links outside code fences."""
    results: list[tuple[str, str, int]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for idx, line in enumerate(text.splitlines(), start=1):
        fence_m = _FENCE_OPEN_RE.match(line)
        if fence_m:
            marker = fence_m.group(2)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len and not fence_m.group(3).strip():
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue
        if in_fence or "](" not in line:
            continue

        # Skip markdown links inside inline code spans or double-quoted examples
        scan_line = _INLINE_CODE_RE.sub("", line)
        scan_line = _QUOTED_STR_RE.sub("", scan_line)
        if "](" not in scan_line:
            continue

        for m in _MD_LINK_RE.finditer(scan_line):
            label, target = m.group(1).strip(), m.group(2).strip()
            if target.startswith(("http://", "https://", "mailto:", "#", "tel:", "data:")):
                continue
            if any(ch in target for ch in ("<", ">", "{", "}")):
                continue
            clean_target = target.split("#", 1)[0].split("?", 1)[0]
            if not clean_target or clean_target.lower() in _PLACEHOLDER_LINK_TARGETS:
                continue
            results.append((label, clean_target, idx))

    return results


def extract_script_invocations(text: str) -> list[str]:
    """Return distinct local script paths referenced in the document."""
    found: list[str] = []
    seen: set[str] = set()
    for m in _SCRIPT_REF_RE.finditer(text):
        path = (m.group(1) or m.group(2) or "").strip()
        if path and path not in seen:
            seen.add(path)
            found.append(path)
    return found
