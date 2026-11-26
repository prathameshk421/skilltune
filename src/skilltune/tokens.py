"""Zero-dependency BPE-style token and instruction-load estimators."""

from __future__ import annotations

import math
import re

# Chunking pattern approximating modern BPE pre-tokenizers (cl100k/o200k):
# splits alphabetic runs, numeric digits, contractions, symbols, and whitespace.
_TOKEN_CHUNK_RE = re.compile(
    r"""'s|'t|'re|'ve|'m|'ll|'d| ?[A-Za-z]+| ?[0-9]+| ?[^\sA-Za-z0-9]+|\s+"""
)

_BULLET_LINE_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\S")
_DIRECTIVE_WORD_RE = re.compile(
    r"\b(?:MUST|NEVER|ALWAYS|DO NOT|DON'T|REQUIRED|MANDATORY|FORBIDDEN|DROP|EXCLUDE|ONLY)\b"
)
_TABLE_ROW_RE = re.compile(r"^\s*\|.+\|\s*$")
_TABLE_SEP_RE = re.compile(r"^\s*\|[\s:|-]+\|\s*$")


def estimate_tokens(text: str) -> int:
    """Estimate BPE token count without external tokenizer dependencies.

    Splits text using BPE-like pre-token chunks and models subword inflation on
    long words, digits, and dense punctuation (JSON/XML/Mermaid).
    """
    if not text:
        return 0

    total = 0.0
    for chunk in _TOKEN_CHUNK_RE.findall(text):
        stripped = chunk.strip()
        if not stripped:
            # Newlines and runs of indentation spaces add fractional tokens
            newlines = chunk.count("\n")
            spaces = len(chunk) - newlines
            total += newlines * 0.6 + (math.ceil(spaces / 4) if spaces > 1 else 0.0)
            continue

        if stripped.isalpha():
            n = len(stripped)
            if n <= 6:
                total += 1.0
            elif n <= 12:
                total += 1.45
            else:
                total += 1.0 + math.ceil((n - 6) / 4.5)
        elif stripped.isdigit():
            total += math.ceil(len(stripped) / 3)
        else:
            # Punctuation/symbol runs (XML tags, Markdown syntax, operators)
            n = len(stripped)
            if n <= 2:
                total += 1.0
            else:
                total += math.ceil(n / 2.2)

    return max(1, int(round(total)))


def count_instructions(text: str) -> int:
    """Count distinct actionable instructions in a skill document.

    Tracks bullets, numbered steps, table rule rows, and imperative modal
    sentences outside fenced code blocks to estimate IFScale instruction load.
    """
    if not text:
        return 0

    count = 0
    in_fence = False
    fence_marker = ""

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if line.startswith("```") or line.startswith("~~~"):
            marker = line[:3]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif marker == fence_marker:
                in_fence = False
                fence_marker = ""
            continue

        if in_fence:
            continue

        if _BULLET_LINE_RE.match(raw_line):
            count += 1
            continue

        if _TABLE_ROW_RE.match(line) and not _TABLE_SEP_RE.match(line):
            count += 1
            continue

        if line.startswith("#") or line.startswith("<") or line.startswith("---"):
            continue

        # Count standalone imperative/constraint sentences in prose paragraphs
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", line) if s.strip()]
        for sent in sentences:
            if _DIRECTIVE_WORD_RE.search(sent):
                count += 1

    return count
