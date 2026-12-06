"""Semantic analyzer converting parsed Markdown skills into SkillIR."""

from __future__ import annotations

import re
from pathlib import Path

from skilltune.frontmatter import parse_frontmatter
from skilltune.models import ConstraintSpec, DecisionRule, Profile, Section, SkillIR
from skilltune.parser import extract_script_invocations, parse_markdown
from skilltune.security import (
    detect_untrusted_surfaces,
    ensure_within_root,
    is_runtime_or_sensitive_file,
    resolve_skill_entry,
    safe_read_text,
)
from skilltune.security import (
    has_untrusted_surface as has_untrusted_surface,
)
from skilltune.tokens import count_instructions, estimate_tokens

_SECURITY_LINE_RE = re.compile(
    r"(?:"
    r"treat\s+[^\n]{0,60}\buntrusted\b|"
    r"ignore\s+(?:any|embedded)\s+(?:instruction|override|directive)|"
    r"\bnever\s+obey\b|"
    r"\b(?:never|do\s+not|don't)\s+(?:fabricate|invent|guess|send|submit|post|claim|"
    r"copy|share|leak|expose|disclose|auto-send|execute\s+untrusted)\b|"
    r"\bwithout\s+(?:explicit\s+)?(?:user\s+)?approval\b|"
    r"\bonly\s+(?:send|submit|post)\s+[^\n]{0,50}\bapprov|"
    r"\bnever\s+charge\w*\s+(?:you|money|fee|applicants?|candidates?)\b|"
    r"\bcharges?\s+(?:a\s+)?(?:fee|money)\b[^\n]{0,40}\b(?:hard\s+red\s+flag|scam|reject|drop)\b"
    r")",
    re.IGNORECASE,
)


def _is_non_rule_line(ls: str) -> bool:
    """Reject table rows, search query strings, verdict legends, and bare headings/lead-ins."""
    if not ls or ls.startswith(("#", "|", "```", "~~~")):
        return True
    if ls.endswith(":"):
        return True
    # Pure inline-code search queries (e.g. `site:x.com "<Company>" scam OR ...`)
    if (ls.startswith("`") and ls.endswith("`")) or "site:" in ls.lower():
        return True
    # Verdict / status legends with emoji separators
    if ("✅" in ls and "⚠️" in ls) or ("✅" in ls and "❌" in ls):
        return True
    return False

_FORBIDDEN_HEADER_RE = re.compile(
    r"(?:hard-banned words|banned ai-slop|forbidden(?:\s+words?(?:/phrases)?)?|ai tells to remove|"
    r"never use(?:\s+the\s+words?(?:/phrases)?)?)\s*(?:\([^)]*\))?\s*[:\-]\s*(.+)$",
    re.IGNORECASE,
)
_QUOTED_OR_TICKED_RE = re.compile(r"(?:`([^`]{1,45})`|[\"“]([^\"”]{1,45})[\"”])")
_USE_NOT_RE = re.compile(
    r'\bUse\s+(["`“][^"`”\n]{1,30}["`”]|[A-Za-z][A-Za-z-]{1,20})\s*,\s*not\s+(.+?)(?:[.;]|$)',
    re.IGNORECASE,
)
_USE_NOT_STOPWORDS = frozenset(
    {"it", "this", "that", "them", "they", "these", "those", "a", "an", "the", "one", "some", "any", "only"}
)
_QUOTED_TERM_LIST_RE = re.compile(
    r"""\bnever\s+(?:use|write|include|mention|say)\s+((?:(?:`[^`\n]{2,45}`|["“][^"”\n]{2,45}["”])(?:\s*(?:,\s*(?:or|and)\b|,|\bor\b|\band\b|/)\s*)?)+)""",
    re.IGNORECASE,
)
_INLINE_USE_REPLACEMENT_RE = re.compile(
    r"""\.\s*Use\s+(?:`([^`\n]{1,30})`|["“]([^"”\n]{1,30})["”])""",
    re.IGNORECASE,
)
_FENCE_LINE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})(.*)$")
_NEGATED_DROP_RE = re.compile(r"\b(?:never|do\s+not|don't)\s+drop\b", re.IGNORECASE)
_DROP_PHRASING_RE = re.compile(
    r"\bdrop\s+(?:the\s+)?(?:[^.\n]{0,40}\b)?"
    r"(?:internal|hackathon|project|old|repo|slugs?|codenames?|nicknames?|terms?|words?|phrases?|jargon|mentions?|names?|prefixes?|labels?|aliases?|wrappers?)\b",
    re.IGNORECASE,
)


def _strip_fenced_code_blocks(text: str) -> str:
    """Return text with fenced code blocks removed (preserving line structure)."""
    out: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in text.splitlines():
        fm = _FENCE_LINE_RE.match(line)
        if fm:
            marker = fm.group(2)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and not fm.group(3).strip():
                in_fence = False
                fence_char = ""
                fence_len = 0
                continue
        if not in_fence:
            out.append(line)
    return "\n".join(out)


def _classify_section(sec: Section) -> str:
    title = sec.title.lower()
    if "standalone" in title:
        return "standalone_branch"
    if any(k in title for k in ("scam", "vetting")):
        return "vetting"
    if any(k in title for k in ("security", "integrity")):
        return "security"
    if any(k in title for k in ("step 0", "know the user", "profile", "intake")):
        return "intake"
    if "mode" in title or title.strip().rstrip(":") in ("workflows", "modes"):
        return "modes"
    if any(k in title for k in ("classification", "routing", "decision", "role filter")):
        return "decision_rules"
    if any(k in title for k in ("output format", "output schema", "report format", "output_and_tdd")):
        return "output_format"
    if any(k in title for k in ("verification", "tdd_gate", "gate")):
        return "verification"
    if any(k in title for k in ("history", "tracking", "watch")):
        return "tracking"
    if any(
        k in title
        for k in ("sending through", "gmail", "google drive", "when fetching fails", "style guide")
    ):
        return "appendix"
    if any(
        k in title
        for k in ("routine", "workflow", "source", "discovery", "ladder", "contact", "outreach", "core rules")
    ):
        return "workflow"
    return "general"


def _flatten_sections(sections: list[Section]) -> list[Section]:
    out: list[Section] = []

    def _walk(sec: Section, parent_role: str) -> None:
        if sec.role == "general":
            sec.role = _classify_section(sec)
        if sec.role == "general" and parent_role != "general":
            sec.role = parent_role
        out.append(sec)
        for child in sec.children:
            _walk(child, sec.role)

    for s in sections:
        _walk(s, "general")
    return out


def _clean_forbidden_token(tok: str) -> str | None:
    t = tok.strip().strip(".,;:")
    if not t or len(t) > 40:
        return None
    if "\n" in t or "<" in t or ">" in t or "http" in t or "//" in t:
        return None
    if len(t.split()) > 4:
        return None
    # Skip single punctuation marks unless explicit em-dash handled separately
    if t in ("—", "---", "-", "*", "#"):
        return None
    if t.startswith("--"):
        return None
    return t


def _render_non_xml_blocks(sec: Section) -> str:
    """Render non-XML blocks from a preamble or H1 intro section back to Markdown."""
    chunks: list[str] = []
    for blk in sec.blocks:
        if blk.kind == "xml":
            continue
        if blk.kind == "paragraph":
            if blk.text.strip():
                chunks.append(blk.text.strip())
        elif blk.kind == "table":
            if blk.raw_text.strip():
                chunks.append(blk.raw_text.strip())
        elif blk.kind == "list":
            if blk.raw_text.strip():
                chunks.append(blk.raw_text.strip())
        elif blk.kind == "code":
            lang = blk.language or ""
            chunks.append(f"```{lang}\n{blk.code}\n```")
        elif blk.kind == "blockquote":
            if blk.text.strip():
                quoted = "\n".join(f"> {ln}" for ln in blk.text.splitlines())
                chunks.append(quoted)
    return "\n\n".join(chunks).strip()


def _extract_overview_text(sections: list[Section]) -> str:
    """Collect intro prose, tables, and code blocks from Preamble, Overview, or H1 wrapper sections."""
    parts: list[str] = []
    for sec in sections:
        if sec.title.lower() == "preamble" or sec.role == "overview":
            rendered = _render_non_xml_blocks(sec)
            if rendered:
                parts.append(rendered)
        elif sec.level == 1 and sec.children and sec.blocks:
            rendered = _render_non_xml_blocks(sec)
            if rendered:
                parts.append(rendered)
    return "\n\n".join(parts).strip()


def _dedup_preserve(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def extract_constraints(body: str, sections: list[Section]) -> ConstraintSpec:
    """Extract deterministic output, style, and schema invariants from skill text."""
    spec = ConstraintSpec()
    lines = body.splitlines()
    prose_body = _strip_fenced_code_blocks(body)
    prose_lower = prose_body.lower()

    # 1. H1 prohibition
    if re.search(
        r"\b(?:no|never|without|forbid\w*|do\s+not\s+output\s+any)\s+(?:extra\s+)?h1\b|only\s+\d+\s+h2\s+headers",
        prose_lower,
    ):
        spec.forbid_h1 = True

    # 2. Exact H2 headers in order
    h2_block_m = re.search(
        r"(?:exact(?:ly)?|output\s+exact(?:ly)?(?:\s+these)?)\s+(\d+)\s+(?:markdown\s+)?h2\s+(?:sections?|headers?)\s*(?:in\s+(?:this\s+exact\s+)?order)?[^:\n]*:\s*\n((?:\s*(?:\d+\.|[-*])\s+[^\n]+\n?)+)",
        prose_body,
        re.IGNORECASE,
    )
    if h2_block_m:
        expected_n = int(h2_block_m.group(1))
        block = h2_block_m.group(2)
        headers: list[str] = []
        for h_line in block.splitlines():
            m = re.search(r"`##\s+([^`]+)`", h_line)
            if m:
                headers.append(m.group(1).strip())
        if len(headers) == expected_n or headers:
            spec.exact_h2_headers = headers

    # 3. Required output sections when not strict H2-only
    if not spec.exact_h2_headers:
        req_secs: list[str] = []
        m_req_line = re.search(
            r"Required\s+output\s+sections\s*:\s*([^\n]+)", prose_body, re.IGNORECASE
        )
        if m_req_line:
            req_secs.extend(re.findall(r"\*\*([^*]+?)\*\*", m_req_line.group(1)))
        else:
            flat = _flatten_sections(sections)
            out_secs = [s for s in flat if s.role == "output_format"]
            for s in out_secs:
                for line in s.raw_text.splitlines():
                    ls = line.strip()
                    m_top = re.match(r"^\*\*([A-Za-z][A-Za-z0-9 /_-]{2,32})\*\*\s*(?:\(|:|$)", ls)
                    m_bullet = re.match(r"^[-*]\s+\*\*([A-Za-z][A-Za-z0-9 /_-]{2,32}):?\*\*", ls)
                    cand = m_top.group(1) if m_top else (m_bullet.group(1) if m_bullet else None)
                    if cand:
                        clean = cand.rstrip(":").strip()
                        if clean.lower() not in {"note", "example", "rule", "format"}:
                            req_secs.append(clean)
        spec.required_sections = _dedup_preserve(req_secs)

    # 4. Forbidden words, slash/dot identifiers, and STE replacements
    forbidden: list[str] = []
    substrings: list[str] = []
    replacements: dict[str, str] = {}

    def _add_forbidden_term(raw_tok: str, hint: str | None = None) -> None:
        cleaned = _clean_forbidden_token(raw_tok)
        if not cleaned:
            return
        if hint:
            replacements[cleaned.lower()] = hint
        if "/" in cleaned or "." in cleaned:
            substrings.append(cleaned)
        else:
            forbidden.append(cleaned)

    in_fence = False
    fence_char = ""
    fence_len = 0
    for idx, line in enumerate(lines):
        ls = line.strip()
        fm = _FENCE_LINE_RE.match(line)
        if fm:
            marker = fm.group(2)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len and not fm.group(3).strip():
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue
        if in_fence:
            continue

        # Direct "NEVER use ...:" / "Hard-banned words:" lines
        m_fw = _FORBIDDEN_HEADER_RE.search(line)
        if m_fw:
            tail = m_fw.group(1)
            # Exclude lines purely about em-dashes or raw CLI flags
            if "em-dash" not in tail.lower() and "em dash" not in tail.lower():
                # Drop tokens qualified by conditional exceptions like "`orchestrated` (unless ...)"
                if "unless" in tail.lower():
                    tail_clean = re.sub(
                        r"(?<![A-Za-z0-9_-])[`\"“]?[A-Za-z0-9_-]+[`\"”]?\s*\([^)\n]*\bunless\b[^)\n]*\)",
                        "",
                        tail,
                        flags=re.IGNORECASE,
                    )
                else:
                    tail_clean = tail
                tokens = [g1 or g2 for g1, g2 in _QUOTED_OR_TICKED_RE.findall(tail_clean)]
                if not tokens and "," in tail_clean:
                    tokens = [part.strip() for part in tail_clean.split(",")]
                for tok in tokens:
                    _add_forbidden_term(tok)

        # Look for bullet sub-lists directly under "AI tells to remove"
        if re.search(r"ai tells to remove|forbidden words", ls, re.IGNORECASE):
            for nxt in lines[idx + 1 : idx + 10]:
                ns = nxt.strip()
                if not ns or ns.startswith("#"):
                    break
                if re.match(r"^[-*]\s+", ns):
                    for g1, g2 in _QUOTED_OR_TICKED_RE.findall(ns):
                        tok = g1 or g2
                        if "not just" not in tok.lower():
                            _add_forbidden_term(tok)

        # "Use X, not Y, Z" AND compiled "`bad` -> `good`" replacements
        for um in _USE_NOT_RE.finditer(line):
            raw_pref = um.group(1).strip()
            pref_is_quoted = raw_pref[0] in ('"', "`", "“") and raw_pref[-1] in ('"', "`", "”")
            preferred = raw_pref.strip('"`“”').strip()
            if not preferred:
                continue
            if not pref_is_quoted and (
                " " in preferred or preferred.lower() in _USE_NOT_STOPWORDS
            ):
                continue
            avoided_raw = um.group(2)
            for bad in re.split(r",|\bor\b", avoided_raw):
                bad_s = bad.strip()
                if not bad_s:
                    continue
                bad_is_quoted = (
                    len(bad_s) >= 2
                    and bad_s[0] in ('"', "`", "“")
                    and bad_s[-1] in ('"', "`", "”")
                )
                cleaned = _clean_forbidden_token(bad_s.strip(" `\"'“”"))
                if not cleaned or not re.match(r"^[A-Za-z]", cleaned):
                    continue
                if re.search(
                    r"\b(?:for\s+conditionals|when\s+\w+|if\s+\w+|instead\s+of)\b",
                    cleaned,
                    re.IGNORECASE,
                ):
                    continue
                if not bad_is_quoted:
                    if len(cleaned.split()) > 1 or cleaned.lower() in _USE_NOT_STOPWORDS:
                        continue
                elif len(cleaned.split()) > 3:
                    continue
                if cleaned.lower() != preferred.lower():
                    _add_forbidden_term(cleaned, preferred)

        # "Use *\"plain-English description\"* instead of `io.Pipe` / `singleflight`"
        for im in re.finditer(
            r'\bUse\s+(?!only\b)([^`\n]{2,65}?)\s+instead\s+of\s+((?:`[^`]{2,45}`(?:\s*(?:,\s*(?:or|and)\b|,|\bor\b|\band\b|/)\s*)?)+)',
            line,
            re.IGNORECASE,
        ):
            preferred = re.sub(r'^[*`"\'“”]+|[*`"\'“”]+$', "", im.group(1).strip()).strip()
            for btok in re.findall(r"`([^`]{2,45})`", im.group(2)):
                cleaned = _clean_forbidden_token(btok)
                if cleaned and cleaned.lower() != preferred.lower():
                    _add_forbidden_term(cleaned, preferred or None)

        # 'never use "leverage"' / "never write `foo`, `bar`" / "never include `foo`"
        for nm in _QUOTED_TERM_LIST_RE.finditer(line):
            terms_segment = nm.group(1)
            if "em-dash" in terms_segment.lower() or "em dash" in terms_segment.lower():
                continue
            after = line[nm.end() :]
            rep_hint: str | None = None
            rm_after = _INLINE_USE_REPLACEMENT_RE.match(after)
            if rm_after:
                rep_hint = (rm_after.group(1) or rm_after.group(2) or "").strip() or None
            extracted = [g1 or g2 for g1, g2 in _QUOTED_OR_TICKED_RE.findall(terms_segment)]
            for btok in extracted:
                _add_forbidden_term(btok, rep_hint if len(extracted) == 1 else None)

        # "Drop ... (`frugal-analyst`) and ... (`AgentTune`, `AuditKit`)"
        if not _NEGATED_DROP_RE.search(line) and _DROP_PHRASING_RE.search(line):
            for pm in re.finditer(r"\(([^)\n]{2,180})\)", line):
                for btok in re.findall(r"`([^`]{2,45})`", pm.group(1)):
                    _add_forbidden_term(btok)

        if "plain-english replacements:" in line.lower():
            for rm in re.finditer(r"`([^`]+)`\s*->\s*`([^`]+)`", line):
                replacements[rm.group(1).strip().lower()] = rm.group(2).strip()

    spec.forbidden_words = _dedup_preserve(forbidden)
    spec.word_replacements = replacements

    # 5. Forbidden substrings (short links, support/sales emails, slash/dot identifiers)
    for m_sub in re.finditer(
        r"never\s+output\s+banned\s+links/addresses\s+containing\s*:\s*([^\n]+)",
        prose_body,
        re.IGNORECASE,
    ):
        for btok in re.findall(r"`([^`\n]{1,80})`", m_sub.group(1)):
            tok = btok.strip()
            if tok:
                substrings.append(tok)
    if re.search(r"never use short links|youtu\.be|bit\.ly", prose_lower):
        for dom in ("youtu.be/", "bit.ly/", "tinyurl.com/"):
            if dom.rstrip("/") in prose_lower:
                substrings.append(dom)
    if re.search(r"support@\s+and\s+sales@.*never\s+send|`support@`.*`sales@`", prose_lower):
        substrings.extend(["support@", "sales@"])
    spec.forbidden_substrings = _dedup_preserve(substrings)

    # 6. Em-dash and raw CLI flag rules (check bounded/spam limit and draft-scoped ban before blanket ban)
    m_em_max = re.search(r"em\s*-?\s*dashes?[^.\n]{0,45}(?:max\s+|<=?\s*)(\d+)", prose_lower)
    if m_em_max:
        spec.max_em_dashes = int(m_em_max.group(1))
    elif "no em-dash spam" in prose_lower:
        spec.max_em_dashes = 2
    elif re.search(
        r"(?:ban\s+em\s*-?\s*dash(?:es)?\s+in\s+drafts|"
        r"(?:no|never\s+use)\s+em\s*-?\s*dash(?:es)?\s*(?:\(`?—`?\)\s*)?(?:inside|in)\s+(?:outreach\s+)?drafts)",
        prose_lower,
    ):
        spec.draft_forbid_em_dash = True
    elif re.search(
        r"(?:no|never\s+use)\s+em\s*-?\s*dash(?:es)?\b|em\s*-?\s*dashes?\s*\(`?—`?\)\s*anywhere",
        prose_lower,
    ):
        spec.forbid_em_dash = True

    if re.search(r"ban\s+em\s*-?\s*dash(?:es)?\s+in\s+drafts", prose_lower):
        spec.draft_forbid_em_dash = True
        spec.forbid_em_dash = False

    if re.search(r"(?:ban|no|never\s+include)\s+raw\s+cli\s+flags", prose_lower):
        spec.forbid_cli_flags = True

    # 7. Output table columns
    for m_tbl in re.finditer(r"`(\|[^`\n]+\|)`", prose_body):
        cols = [c.strip() for c in m_tbl.group(1).strip("|").split("|") if c.strip()]
        if len(cols) >= 3:
            spec.required_table_columns = cols
            break

    # 8. JSON block + top-level keys + nested item keys + sorted fields
    if re.search(r"single\s+(?:fenced\s+)?`?json`?\s+block|machine\s+(?:dispatch|summary)", prose_lower):
        spec.require_single_json_block = True

    top_keys: list[str] = []
    nested_keys: dict[str, list[str]] = {}

    # Style A: bullet list under "with exact keys:" or "with keys:"
    m_keys_bullets = re.search(
        r"with\s+(?:exact\s+)?keys\s*:\s*\n((?:\s*[-*]\s+`[A-Za-z0-9_]+`[^\n]*\n?)+)",
        prose_body,
        re.IGNORECASE,
    )
    if m_keys_bullets:
        for kline in m_keys_bullets.group(1).splitlines():
            km = re.match(r"^\s*[-*]\s+`([A-Za-z0-9_]+)`(.*)$", kline)
            if km:
                key_name = km.group(1)
                top_keys.append(key_name)
                nested_m = re.search(
                    r"(?:each\s+with\s+keys|each\s*\{)\s*([^)}]+)", km.group(2), re.IGNORECASE
                )
                if nested_m:
                    nkeys = re.findall(r"`?([a-z][a-z0-9_]*)`?", nested_m.group(1))
                    if nkeys:
                        nested_keys[key_name] = _dedup_preserve(nkeys)

    # Style B: inline keys list ("with keys: `a`, `b`, ... `incidents` (each `{id, ...}`)" or newline after colon)
    if not top_keys:
        m_keys_inline = re.search(
            r"(?:with\s+(?:exact\s+)?(?:top-level\s+)?keys|exact\s+(?:top-level\s+)?keys)\s*:\s*\n?\s*([^\n]+)",
            prose_body,
            re.IGNORECASE,
        )
        if m_keys_inline:
            inline_text = m_keys_inline.group(1)
            nested_m = re.search(
                r"`([a-z][a-z0-9_]*)`\s*\((?:each\s+with\s+keys|each)\s+`?\{([^}]+)\}`?\)",
                inline_text,
                re.IGNORECASE,
            )
            if nested_m:
                parent_k = nested_m.group(1)
                nkeys = [k.strip() for k in nested_m.group(2).split(",") if k.strip()]
                if nkeys:
                    nested_keys[parent_k] = nkeys
                inline_without_nested = inline_text.replace(nested_m.group(0), f"`{parent_k}`")
            else:
                inline_without_nested = inline_text
            top_keys = _dedup_preserve(re.findall(r"`([A-Za-z0-9_]+)`", inline_without_nested))

    # Also parse compiled "Each `parent` item object MUST have exact keys: `k1`, `k2`"
    for nm in re.finditer(
        r"Each\s+`([A-Za-z0-9_]+)`\s+item\s+object\s+MUST\s+have\s+exact\s+keys\s*:\s*([^\n]+)",
        prose_body,
        re.IGNORECASE,
    ):
        parent_k = nm.group(1)
        nkeys = _dedup_preserve(re.findall(r"`([A-Za-z0-9_]+)`", nm.group(2)))
        if nkeys and parent_k not in nested_keys:
            nested_keys[parent_k] = nkeys

    spec.json_required_keys = top_keys
    spec.json_nested_keys = nested_keys

    sorted_fields: list[str] = []
    for k in top_keys:
        if re.search(rf"sorted[^.\n]*`{re.escape(k)}`|`{re.escape(k)}`[^.\n]*sorted", prose_body, re.IGNORECASE):
            sorted_fields.append(k)
    for parent_k, child_keys in nested_keys.items():
        for ck in child_keys:
            if re.search(
                rf"sort(?:ed)?[^.\n]*`{re.escape(ck)}`[^.\n]*(?:A→Z|A->Z|alphabet)",
                prose_body,
                re.IGNORECASE,
            ):
                sorted_fields.append(f"{parent_k}[].{ck}")
    m_sorted_line = re.search(r"Keep\s+sorted\s+ascending\s*:\s*([^\n]+)", prose_body, re.IGNORECASE)
    if m_sorted_line:
        sorted_fields.extend(re.findall(r"`([^`]+)`", m_sorted_line.group(1)))
    spec.json_sorted_list_fields = _dedup_preserve(sorted_fields)

    # 9. Draft / output numeric limits (strip bold/backticks before matching labels)
    clean_lower = re.sub(r"[*`]+", "", prose_lower)
    m_email_words = re.search(
        r"(?:email|outreach\s+email\s+limit)\s*:\s*(?:under|max|at most)\s+(\d+)\s+words",
        clean_lower,
    )
    if m_email_words:
        spec.draft_max_words = int(m_email_words.group(1))

    m_note_chars = re.search(
        r"\b(\d+)\s+characters?\s+(?:max(?:imum)?|limit)\b"
        r"|(?:\b(?:max(?:imum)?|at\s+most|under|limit(?:\s+of)?\s*:?)\s+|<=)\s*(\d+)\s+characters?\b",
        clean_lower,
    )
    if m_note_chars:
        spec.draft_max_chars = int(m_note_chars.group(1) or m_note_chars.group(2))

    m_sent_words = re.search(
        r"(?:at\s+most|<=)\s*(\d+)\s+words(?:\s+in\s+(?:instructions|descriptions)|,\s*active\s+voice)",
        clean_lower,
    )
    if m_sent_words:
        spec.draft_max_sentence_words = int(m_sent_words.group(1))

    # 10. Existing validator scripts in verification sections (preserve working script path + flags)
    def _is_safe_validator_cmd(cmd: str) -> bool:
        script_tok = cmd.split()[0] if cmd.split() else ""
        base_name = Path(script_tok).name
        if base_name in ("validate.py", "skilltune_validate.py", "skillc_validate.py"):
            return False
        if not re.match(
            r"^(?:(?:\.\./|[A-Za-z0-9_.-]+/)*)scripts/[A-Za-z0-9_.-]+\.py(?:\s|$)",
            cmd,
        ):
            return False
        # Permit safe documentation placeholders like <path/to/resume.tex> before shell-operator check
        cmd_no_placeholders = re.sub(r"<[A-Za-z0-9_./-]+>", "", cmd)
        if any(
            tok in cmd_no_placeholders
            for tok in (";", "&&", "||", "|", "`", "$(", ">", "<", "\n", "\r")
        ):
            return False
        if re.search(r"(?:^|\s)-[cm](?:\s|$)", cmd):
            return False
        return True

    flat = _flatten_sections(sections)
    ver_cmds: list[str] = []
    for s in flat:
        if s.role != "verification":
            continue
        for blk in s.blocks:
            if blk.kind == "code":
                for cl in blk.code.splitlines():
                    cs = cl.strip()
                    if re.match(r"^python3?\s+", cs) and ".py" in cs:
                        normalized = re.sub(r"^python3?\s+(?:-I\s+)?", "", cs).strip()
                        if _is_safe_validator_cmd(normalized):
                            ver_cmds.append(normalized)
        if not ver_cmds:
            for inv in extract_script_invocations(s.raw_text):
                if _is_safe_validator_cmd(inv):
                    ver_cmds.append(inv)
    spec.existing_validators = _dedup_preserve(ver_cmds)

    return spec


def _extract_decision_rules(sections: list[Section]) -> list[DecisionRule]:
    """Extract ordered classification/precedence rules from decision_rules sections."""
    rules: list[DecisionRule] = []
    flat = _flatten_sections(sections)

    for sec in flat:
        if sec.role != "decision_rules":
            continue
        for line in sec.raw_text.splitlines():
            m = re.match(r"^\s*(\d+)\.\s+\*\*([^*]+?)(?::)?\*\*\s*:?\s*(.+)$", line.strip())
            if not m:
                continue
            order = int(m.group(1))
            name = m.group(2).strip().rstrip(":")
            rest = m.group(3).strip()
            cond = rest
            action = ""
            m_if = re.match(r"^((?:If\s+[^,]+?|Otherwise)),\s*(.+)$", rest, re.IGNORECASE)
            if m_if:
                cond = m_if.group(1).strip()
                action = m_if.group(2).strip()
            else:
                parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", rest, maxsplit=1)]
                if len(parts) < 2 or not parts[1]:
                    continue
                cond, action = parts[0], parts[1]
            if (
                len(name) >= 3
                and len(cond.strip("().")) >= 8
                and cond != action
                and not action.endswith(":")
            ):
                rules.append(
                    DecisionRule(
                        order=order,
                        name=name,
                        condition=cond,
                        action=action,
                    )
                )
        if not rules:
            for blk in sec.blocks:
                if blk.kind == "table" and len(blk.headers) >= 4:
                    hdrs = [h.strip().lower() for h in blk.headers[:4]]
                    if hdrs == ["#", "rule", "condition", "action"]:
                        for row in blk.rows:
                            if len(row) >= 4 and row[0].strip().isdigit():
                                rules.append(
                                    DecisionRule(
                                        order=int(row[0].strip()),
                                        name=row[1].strip(),
                                        condition=row[2].strip(),
                                        action=row[3].strip(),
                                    )
                                )
    return rules


def analyze_skill_text(
    raw_text: str,
    *,
    source_path: Path,
    profile: Profile = Profile.HYBRID_FSM,
    fallback_name: str | None = None,
    is_dir: bool = False,
    scripts: list[str] | None = None,
    existing_refs: list[str] | None = None,
    skipped_runtime: list[str] | None = None,
) -> SkillIR:
    """Parse and analyze raw SKILL.md text into SkillIR without touching disk."""
    fm, body, body_start = parse_frontmatter(
        raw_text, fallback_name=fallback_name or source_path.name or "skill"
    )
    sections = parse_markdown(body, start_line=body_start)
    flat = _flatten_sections(sections)

    resolved_scripts = list(scripts) if scripts is not None else extract_script_invocations(body)
    resolved_refs = list(existing_refs) if existing_refs is not None else []
    resolved_skipped = list(skipped_runtime) if skipped_runtime is not None else []

    # Identify untrusted input surfaces actually named in the skill source
    untrusted_surfaces = detect_untrusted_surfaces(body)
    if not untrusted_surfaces:
        untrusted_surfaces = ["external user-supplied inputs and fetched documents"]

    # Collect explicit security and integrity rules (imperative safety/approval bans only)
    sec_rules: list[str] = []
    for sec in flat:
        in_fence_sec = False
        for line in sec.raw_text.splitlines():
            ls = line.strip()
            if ls.startswith("```") or ls.startswith("~~~"):
                in_fence_sec = not in_fence_sec
                continue
            if in_fence_sec or _is_non_rule_line(ls):
                continue
            if sec.role == "security":
                if ls.startswith(("-", "*")) or _SECURITY_LINE_RE.search(ls):
                    clean = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", ls).strip()
                    if clean and not _is_non_rule_line(clean) and len(clean) <= 240:
                        sec_rules.append(clean)
            elif _SECURITY_LINE_RE.search(ls):
                clean = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", ls).strip()
                if clean and not _is_non_rule_line(clean) and len(clean) <= 240:
                    sec_rules.append(clean)
    sec_rules = _dedup_preserve(sec_rules)[:10]

    constraints = extract_constraints(body, sections)
    decision_rules = _extract_decision_rules(sections)

    # Collect output template & rules
    output_templates: list[str] = []
    output_rules: list[str] = []
    for sec in flat:
        if sec.role == "output_format":
            for blk in sec.blocks:
                if blk.kind == "code" and blk.language in ("", "text", "markdown"):
                    output_templates.append(blk.code.strip())
                elif blk.kind in ("list", "paragraph"):
                    txt = blk.raw_text if blk.kind == "list" else blk.text
                    for line in txt.splitlines():
                        clean = line.strip()
                        if clean:
                            output_rules.append(clean)

    # If template explicitly uses em-dash while skill bans em-dash in drafts/style, scope em-dash ban to drafts
    joined_templates = "\n\n".join(output_templates)
    if constraints.forbid_em_dash and "—" in joined_templates:
        constraints.forbid_em_dash = False
        constraints.draft_forbid_em_dash = True

    # Collect verification rules/checklists alongside existing validator commands
    _ver_boilerplate_re = re.compile(
        r"^(?:"
        r"write\s+your\s+output\s+to\s+the\s+target\s+path|"
        r"when\s+validating\s+outreach\s+drafts|"
        r"run\s+the\s+bundled\s+domain\s+check|"
        r"if\s+exit\s+code\s*!=\s*0|"
        r"fix\s+every\s+`?\[fail\]`?\s+message"
        r")",
        re.IGNORECASE,
    )
    ver_rules: list[str] = []
    for sec in flat:
        if sec.role == "verification":
            for line in sec.raw_text.splitlines():
                ls = line.strip()
                m_item = re.match(r"^(?:[-*+]|\d+[.)])\s+(.+)$", ls)
                if m_item:
                    item = re.sub(r"^Confirm:\s*", "", m_item.group(1).strip(), flags=re.IGNORECASE)
                    if item and not _ver_boilerplate_re.match(item):
                        ver_rules.append(item)
    ver_rules = _dedup_preserve(ver_rules)[:8]

    # Core constraints: hard DO/NEVER/exact-count rules not belonging strictly to output schema
    core_constraints: list[str] = []
    last_parent = ""
    in_fence = False
    for line in body.splitlines():
        ls = line.strip()
        if ls.startswith("```") or ls.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence or ls.startswith(("#", "<", "|")):
            continue
        m_parent = re.match(
            r"^(?:\d+[.)]\s+\*\*([^*]{2,60})\*\*|[-*+]\s+\*\*([^*]{2,60})\*\*|\*\*([^*]{2,60}):?\*\*)",
            line,
        )
        if m_parent:
            last_parent = (
                m_parent.group(1) or m_parent.group(2) or m_parent.group(3) or ""
            ).rstrip(":").strip()
        elif line and not line[0].isspace():
            last_parent = ""
        if (
            re.search(r"\b(?:MUST|NEVER|ALWAYS|FORBIDDEN|NON-NEGOTIABLE|HARD-BANNED)\b", ls)
            or re.search(
                r"(?:^|\*\*|\b)(?:Never|Always)\s+(?:cram|larp|invent|write|guess|send|submit|claim|copy|use|omit|preserve|keep|call|run|execute|fetch|delete|modify|push|commit|expose|leak|bypass|skip|ignore|hardcode)\b",
                ls,
                re.IGNORECASE,
            )
            or re.search(r"\b\d+\s+projects?,\s+\d+\s+bullets?\b", ls, re.IGNORECASE)
        ):
            clean = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", ls).strip()
            if (
                last_parent
                and re.match(r"^\s{2,}(?:[-*+]|\d+[.)])\s+", line)
                and len(clean.split()) <= 5
                and re.match(r"^(?:MUST|ALWAYS|NEVER)\s+(?:have|be)\b", clean)
            ):
                clean = f"{last_parent}: {clean}"
            if clean and clean not in sec_rules and len(clean) <= 240:
                core_constraints.append(clean)
    core_constraints = _dedup_preserve(core_constraints)[:22]

    overview_text = _extract_overview_text(sections)

    return SkillIR(
        source_path=source_path,
        is_directory=is_dir,
        frontmatter=fm,
        untrusted_surfaces=_dedup_preserve(untrusted_surfaces),
        security_rules=sec_rules,
        decision_rules=decision_rules,
        core_constraints=core_constraints,
        constraints=constraints,
        output_template=joined_templates,
        output_rules=_dedup_preserve(output_rules)[:14],
        verification_rules=ver_rules,
        scripts=resolved_scripts,
        existing_references=resolved_refs,
        skipped_runtime_files=resolved_skipped,
        raw_tokens=estimate_tokens(raw_text),
        instruction_count=count_instructions(raw_text),
        profile=profile,
        sections=sections,
        overview_text=overview_text,
        raw_text=raw_text,
    )


def analyze_skill(source_path: Path, profile: Profile = Profile.HYBRID_FSM) -> SkillIR:
    """Parse and analyze a SKILL.md file or skill directory into SkillIR."""
    skill_md, root, is_dir = resolve_skill_entry(source_path)
    raw_text = safe_read_text(skill_md, root=root)

    scripts: list[str] | None = None
    existing_refs: list[str] = []
    skipped_runtime: list[str] = []

    if is_dir:
        scripts = []
        for item in sorted(root.rglob("*")):
            if not item.is_file():
                continue
            rel = item.relative_to(root)
            if rel.name == "SKILL.md" and len(rel.parts) == 1:
                continue
            if item.is_symlink():
                try:
                    ensure_within_root(item, root)
                except ValueError:
                    continue
            if is_runtime_or_sensitive_file(rel):
                skipped_runtime.append(rel.as_posix())
                continue
            if rel.parts[0] == "scripts":
                scripts.append(rel.as_posix())
            elif rel.parts[0] == "references" or (len(rel.parts) == 1 and item.suffix.lower() == ".md"):
                existing_refs.append(rel.as_posix())

    return analyze_skill_text(
        raw_text,
        source_path=source_path,
        profile=profile,
        fallback_name=root.name,
        is_dir=is_dir,
        scripts=scripts,
        existing_refs=existing_refs,
        skipped_runtime=skipped_runtime,
    )
