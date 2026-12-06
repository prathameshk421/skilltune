"""Safe YAML frontmatter parsing, rendering, and description compression."""

from __future__ import annotations

import re
from typing import Any

from skilltune.models import Frontmatter
from skilltune.tokens import estimate_tokens

_DANGEROUS_YAML_TAG_RE = re.compile(
    r"(?:^|\s)!!(?:python/|binary|js/|ruby/|perl/|php/|map|omap|pairs|set)\S*",
    re.IGNORECASE,
)
_SLUG_RE = re.compile(r"[^a-z0-9-]+")
_TRIGGER_CLAUSE_RE = re.compile(
    r"((?:Use|Trigger|Invoke|Run)\s+(?:whenever|when|for|if)\b.+)$",
    re.IGNORECASE,
)


def _strip_bom_and_normalize(text: str) -> str:
    if text.startswith("\ufeff"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _slugify(name: str) -> str:
    cleaned = _SLUG_RE.sub("-", name.lower().strip()).strip("-")
    return cleaned or "skill"


_DOUBLE_QUOTE_ESCAPE_MAP = {
    '"': '"',
    "\\": "\\",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}
_DOUBLE_QUOTE_ESCAPE_RE = re.compile(r'\\(["\\nrt])')
_ABBREV_RE = re.compile(
    r"(?:^|[\s(\[\"'`])(?:e\.g|i\.e|vs|etc|cf|al|dr|no|mr|mrs|ms|prof|sr|jr|st|fig|eq|vol)\.$",
    re.IGNORECASE,
)


def _unquote(value: str) -> str:
    v = value.strip()
    if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
        inner = v[1:-1]
        if v[0] == '"':
            inner = _DOUBLE_QUOTE_ESCAPE_RE.sub(
                lambda m: _DOUBLE_QUOTE_ESCAPE_MAP[m.group(1)], inner
            )
        else:
            inner = inner.replace("''", "'")
        return inner
    return v


def _parse_scalar(value: str) -> Any:
    v = value.strip()
    if not v:
        return ""
    if v in ("true", "True"):
        return True
    if v in ("false", "False"):
        return False
    if v in ("null", "Null", "~"):
        return None
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1].strip()
        if not inner:
            return []
        return [_unquote(part.strip()) for part in inner.split(",") if part.strip()]
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    return _unquote(v)


def _parse_simple_yaml(yaml_text: str) -> dict[str, Any]:
    """Parse a safe subset of YAML frontmatter without executing arbitrary tags."""
    if _DANGEROUS_YAML_TAG_RE.search(yaml_text):
        raise ValueError("Unsafe YAML tag detected in frontmatter")

    data: dict[str, Any] = {}
    lines = yaml_text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue

        match = re.match(r"^([A-Za-z0-9_.-]+)\s*:\s*(.*)$", raw)
        if not match:
            i += 1
            continue

        key, rest = match.group(1), match.group(2).strip()

        # Block scalar (| or > with optional chomping indicator)
        if rest in ("|", "|-", ">", ">-"):
            fold = rest.startswith(">")
            chomp_strip = rest.endswith("-")
            block_lines: list[str] = []
            i += 1
            base_indent: int | None = None
            while i < len(lines):
                nxt = lines[i]
                if nxt.strip() == "":
                    block_lines.append("")
                    i += 1
                    continue
                indent = len(nxt) - len(nxt.lstrip(" "))
                if indent == 0:
                    break
                if base_indent is None:
                    base_indent = indent
                block_lines.append(nxt[min(indent, base_indent):])
                i += 1
            while block_lines and block_lines[-1] == "":
                block_lines.pop()
            if fold:
                joined = " ".join(line.strip() if line.strip() else "\n" for line in block_lines)
                joined = re.sub(r" *\n *", "\n", joined)
                value_str = re.sub(r" +", " ", joined).strip()
            else:
                value_str = "\n".join(block_lines)
            if not chomp_strip and value_str:
                value_str = value_str.rstrip("\n")
            data[key] = value_str
            continue

        # Multi-line YAML list (indented or column-0) or nested mapping
        if rest == "":
            j = i + 1
            while j < len(lines) and (not lines[j].strip() or lines[j].lstrip().startswith("#")):
                j += 1
            if j < len(lines) and re.match(r"^\s*-\s+(.*)$", lines[j]):
                items: list[str] = []
                while j < len(lines):
                    nxt = lines[j]
                    if not nxt.strip() or nxt.lstrip().startswith("#"):
                        j += 1
                        continue
                    list_m = re.match(r"^\s*-\s+(.*)$", nxt)
                    if list_m:
                        items.append(_unquote(list_m.group(1).strip()))
                        j += 1
                        continue
                    if nxt.startswith(" ") or nxt.startswith("\t"):
                        j += 1
                        continue
                    break
                data[key] = items
                i = j
                continue

            if j < len(lines) and (lines[j].startswith(" ") or lines[j].startswith("\t")):
                sub_raw: list[str] = []
                while j < len(lines):
                    nxt = lines[j]
                    if not nxt.strip():
                        sub_raw.append("")
                        j += 1
                        continue
                    if nxt.startswith(" ") or nxt.startswith("\t"):
                        sub_raw.append(nxt.replace("\t", "  "))
                        j += 1
                        continue
                    break
                non_empty = [ln for ln in sub_raw if ln.strip()]
                if non_empty:
                    min_indent = min(len(ln) - len(ln.lstrip(" ")) for ln in non_empty)
                    dedented = "\n".join(
                        ln[min_indent:] if len(ln) >= min_indent else "" for ln in sub_raw
                    )
                    sub_map = _parse_simple_yaml(dedented)
                    data[key] = sub_map if sub_map else ""
                    i = j
                    continue

            data[key] = ""
            i += 1
            continue

        # Multi-line plain folded scalar continuation
        val_parts = [rest]
        j = i + 1
        while j < len(lines):
            nxt = lines[j]
            if not nxt.strip():
                break
            if nxt.startswith(" ") or nxt.startswith("\t"):
                val_parts.append(nxt.strip())
                j += 1
            else:
                break
        if len(val_parts) > 1:
            data[key] = _unquote(" ".join(val_parts))
            i = j
            continue

        data[key] = _parse_scalar(rest)
        i += 1

    return data


def parse_frontmatter(text: str, fallback_name: str = "skill") -> tuple[Frontmatter, str, int]:
    """Parse YAML frontmatter from a SKILL.md document.

    Returns ``(Frontmatter, body_text, body_start_line)``.
    """
    normalized = _strip_bom_and_normalize(text)
    lines = normalized.split("\n")

    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() in ("---", "..."):
                yaml_lines = lines[1:idx]
                yaml_raw = "\n".join(yaml_lines)
                parsed = _parse_simple_yaml(yaml_raw)
                name = str(parsed.pop("name", "") or "").strip() or _slugify(fallback_name)
                desc = str(parsed.pop("description", "") or "").strip()
                body = "\n".join(lines[idx + 1 :])
                if body.startswith("\n"):
                    body = body[1:]
                    start_line = idx + 3
                else:
                    start_line = idx + 2
                return (
                    Frontmatter(
                        name=name,
                        description=desc,
                        extra=parsed,
                        raw_text=yaml_raw,
                        had_frontmatter=True,
                    ),
                    body,
                    start_line,
                )

    # Fallback when frontmatter is absent
    title_name = _slugify(fallback_name)
    desc_guess = ""
    for line in lines[:20]:
        s = line.strip()
        if s.startswith("# "):
            title_name = _slugify(s[2:].strip())
        elif s and not s.startswith("#") and not desc_guess:
            desc_guess = s
            break
    return (
        Frontmatter(
            name=title_name,
            description=desc_guess,
            extra={},
            raw_text="",
            had_frontmatter=False,
        ),
        normalized,
        1,
    )


_PROTECTED_SENTENCE_RE = re.compile(
    r"^(?:(?:Use|Trigger|Invoke|Run)\s+(?:whenever|when|for|if)\b|(?:Not|Do\s+not\s+use|Don't\s+use)\s+for\b)",
    re.IGNORECASE,
)


def _strip_parentheticals(text: str, *, keep_skill_refs: bool = False) -> str:
    """Remove parenthetical asides cleanly without breaking sentence grammar."""
    if keep_skill_refs:
        out = re.sub(r"\s*\((?!use\s+[a-z0-9_-]+\b)[^)]*\)", "", text, flags=re.IGNORECASE)
    else:
        out = re.sub(r"\s*\([^)]*\)", "", text)
    out = re.sub(r"\s+([.,;!?])", r"\1", out)
    return re.sub(r"\s+", " ", out).strip()


def _split_sentences(text: str) -> list[str]:
    """Split text into complete sentences without breaking inside parentheticals or abbreviations."""
    n = len(text)
    if not text.strip():
        return []

    parts: list[str] = []
    start = 0
    paren_depth = 0
    i = 0
    while i < n:
        ch = text[i]
        if ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth = max(0, paren_depth - 1)
        elif ch in ".!?" and paren_depth == 0:
            k = i + 1
            while k < n and text[k].isspace():
                k += 1
            if k > i + 1 and k < n and (text[k].isupper() or text[k] in "\"'`("):
                seg_so_far = text[start : i + 1]
                if ch != "." or not _ABBREV_RE.search(seg_so_far):
                    seg = seg_so_far.strip()
                    if seg:
                        parts.append(seg)
                    start = k
                    i = k
                    continue
        i += 1

    tail = text[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def compress_description(desc: str, max_tokens: int = 80) -> str:
    """Compress a skill description using whole sentences while preserving trigger and scope clauses.

    Never truncates mid-sentence or drops protected ``Use when/whenever ...`` or ``Not for ...``
    clauses. If keeping the lead sentence and all protected clauses still exceeds ``max_tokens``,
    returns the intact whole-sentence text so the linter can emit a bloat warning instead of
    emitting broken grammar.
    """
    cleaned = re.sub(r"\s+", " ", (desc or "").strip())
    if not cleaned:
        return "Execute this structured workflow skill."

    if estimate_tokens(cleaned) <= max_tokens:
        return cleaned

    sentences = _split_sentences(cleaned)
    if len(sentences) == 1:
        # Try removing parenthetical asides first
        no_parens = _strip_parentheticals(sentences[0], keep_skill_refs=True)
        if no_parens and estimate_tokens(no_parens) <= max_tokens:
            return no_parens
        # If there is an inline trigger clause inside a single sentence, keep lead + trigger intact
        trigger_match = _TRIGGER_CLAUSE_RE.search(no_parens or cleaned)
        if trigger_match and trigger_match.start() > 0:
            lead = (no_parens or cleaned)[: trigger_match.start()].strip()
            trig = trigger_match.group(1).strip()
            if lead and not lead.endswith((".", "!", "?")):
                lead = lead.rstrip(",;:") + "."
            combined = f"{lead} {trig}".strip()
            return combined
        return no_parens or cleaned

    protected_indices = {
        idx for idx, s in enumerate(sentences) if _PROTECTED_SENTENCE_RE.match(s)
    }

    # Step 1: Strip parenthetical asides from non-protected sentences first
    step1 = [
        s if idx in protected_indices else _strip_parentheticals(s)
        for idx, s in enumerate(sentences)
    ]
    step1_text = " ".join(s for s in step1 if s)
    if estimate_tokens(step1_text) <= max_tokens:
        return step1_text

    # Step 2: Keep first non-protected lead sentence + all protected trigger/Not-for sentences
    lead_idx = next((idx for idx in range(len(sentences)) if idx not in protected_indices), None)
    kept_indices = sorted(protected_indices | ({lead_idx} if lead_idx is not None else set()))
    step2 = [step1[idx] for idx in kept_indices if step1[idx]]
    step2_text = " ".join(step2)
    if estimate_tokens(step2_text) <= max_tokens:
        return step2_text

    # Step 3: Strip non-skill-reference parentheticals from protected sentences too
    step3 = [
        _strip_parentheticals(step1[idx], keep_skill_refs=True)
        for idx in kept_indices
        if step1[idx]
    ]
    step3_text = " ".join(s for s in step3 if s)
    if estimate_tokens(step3_text) <= max_tokens:
        return step3_text

    # Step 4: Cannot fit budget without cutting a protected clause or mid-sentence;
    # keep the clean whole-sentence result intact so the linter warns instead of corrupting it.
    return step3_text or step2_text or cleaned


def _format_yaml_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, int):
        return str(value)
    text = str(value)
    needs_quotes = (
        not text
        or "\n" in text
        or ": " in text
        or text.endswith(":")
        or text.startswith(("#", "-", "[", "{", "*", "&", "!", "|", ">", "@", "`", "'", '"'))
        or "#" in text
    )
    if needs_quotes:
        escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    return text


def _render_yaml_entry(lines: list[str], key: str, value: Any, indent: int = 0) -> None:
    prefix = " " * indent
    if isinstance(value, dict):
        if not value:
            lines.append(f"{prefix}{key}: {{}}")
        else:
            lines.append(f"{prefix}{key}:")
            for sub_k, sub_v in value.items():
                _render_yaml_entry(lines, str(sub_k), sub_v, indent=indent + 2)
    elif isinstance(value, list):
        lines.append(f"{prefix}{key}:")
        for item in value:
            lines.append(f"{prefix}  - {_format_yaml_scalar(item)}")
    else:
        lines.append(f"{prefix}{key}: {_format_yaml_scalar(value)}")


def render_frontmatter(fm: Frontmatter) -> str:
    """Render Frontmatter back to safe YAML frontmatter text."""
    lines = ["---", f"name: {_format_yaml_scalar(fm.name)}"]
    if fm.description:
        lines.append(f"description: {_format_yaml_scalar(fm.description)}")
    for k, v in fm.extra.items():
        _render_yaml_entry(lines, str(k), v, indent=0)
    lines.append("---")
    return "\n".join(lines)
