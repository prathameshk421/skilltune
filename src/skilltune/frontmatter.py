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


def _unquote(value: str) -> str:
    v = value.strip()
    if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
        inner = v[1:-1]
        if v[0] == '"':
            inner = inner.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")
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

        # Multi-line YAML list
        if rest == "":
            items: list[str] = []
            j = i + 1
            while j < len(lines):
                nxt = lines[j]
                if not nxt.strip():
                    j += 1
                    continue
                list_m = re.match(r"^\s+-\s+(.*)$", nxt)
                if list_m:
                    items.append(_unquote(list_m.group(1).strip()))
                    j += 1
                    continue
                if nxt.startswith(" ") or nxt.startswith("\t"):
                    j += 1
                    continue
                break
            if items:
                data[key] = items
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
            if (nxt.startswith(" ") or nxt.startswith("\t")) and not re.match(
                r"^\s+[A-Za-z0-9_.-]+\s*:", nxt
            ):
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


def compress_description(desc: str, max_tokens: int = 80) -> str:
    """Compress a skill description while preserving core action + trigger clause."""
    cleaned = re.sub(r"\s+", " ", (desc or "").strip())
    if not cleaned:
        return "Execute this structured workflow skill."

    if estimate_tokens(cleaned) <= max_tokens:
        return cleaned

    trigger_match = _TRIGGER_CLAUSE_RE.search(cleaned)
    trigger = ""
    core = cleaned
    if trigger_match:
        trigger = trigger_match.group(1).strip()
        core = cleaned[: trigger_match.start()].strip()

    # Shorten core to first concise sentence or clause
    core_sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", core) if s.strip()]
    core_lead = core_sentences[0] if core_sentences else core
    # Remove parenthetical lists inside core lead when compressing
    core_lead = re.sub(r"\s*\([^)]{25,}\)", "", core_lead).strip()
    core_lead = re.sub(r"\s+", " ", core_lead).rstrip(".,;:")
    if core_lead and re.search(r"[A-Za-z0-9]", core_lead):
        core_lead += "."
    else:
        core_lead = ""

    _TRAILING_STOP_WORDS = frozenset(
        {
            "a",
            "an",
            "the",
            "and",
            "or",
            "but",
            "if",
            "whether",
            "for",
            "of",
            "to",
            "in",
            "on",
            "with",
            "by",
            "from",
            "as",
            "that",
            "which",
            "who",
            "where",
            "when",
            "whenever",
        }
    )

    def _fit_words(text: str, budget: int) -> str:
        words = text.split()
        while words and estimate_tokens(" ".join(words)) > budget:
            words.pop()
        # Trim back across dangling connectors/articles or unclosed parens
        while len(words) > 3:
            last = words[-1].rstrip(",;:-/").lower()
            if last in _TRAILING_STOP_WORDS or words[-1].endswith(("(", "/", "-")):
                words.pop()
            else:
                break
        if not words:
            return ""
        out = " ".join(words).rstrip(",;:-/")
        if out.count("(") > out.count(")"):
            out = out.rsplit("(", 1)[0].rstrip(",;:-/ ")
        # Drop dangling incomplete trailing clause like ", or asks whether a company"
        if "," in out and len(out.rsplit(",", 1)[-1].split()) <= 5 and re.search(
            r",\s*(?:or\s+)?(?:asks|whether|wants|if)\b", out, re.IGNORECASE
        ):
            out = out.rsplit(",", 1)[0].strip()
        if not out.endswith((".", "!", "?")):
            out += "."
        return out

    if trigger and core_lead:
        trigger_budget = max(18, int(max_tokens * 0.45))
        core_budget = max(16, max_tokens - trigger_budget)
        short_core = _fit_words(core_lead, core_budget)
        short_trigger = _fit_words(trigger, trigger_budget)
        combined = f"{short_core} {short_trigger}".strip()
        if estimate_tokens(combined) <= max_tokens:
            return combined
        return _fit_words(combined, max_tokens)

    if trigger:
        return _fit_words(trigger, max_tokens)

    return _fit_words(core_lead, max_tokens)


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


def render_frontmatter(fm: Frontmatter) -> str:
    """Render Frontmatter back to safe YAML frontmatter text."""
    lines = ["---", f"name: {_format_yaml_scalar(fm.name)}"]
    if fm.description:
        lines.append(f"description: {_format_yaml_scalar(fm.description)}")
    for k, v in fm.extra.items():
        if isinstance(v, list):
            lines.append(f"{k}:")
            for item in v:
                lines.append(f"  - {_format_yaml_scalar(item)}")
        else:
            lines.append(f"{k}: {_format_yaml_scalar(v)}")
    lines.append("---")
    return "\n".join(lines)
