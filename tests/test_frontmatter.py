"""Tests for safe YAML frontmatter parsing, rendering, and compression."""

from __future__ import annotations

import pytest

from skilltune.frontmatter import compress_description, parse_frontmatter, render_frontmatter
from skilltune.tokens import estimate_tokens


def test_parse_bom_crlf_and_folded_scalar() -> None:
    raw = (
        "\ufeff---\r\n"
        "name: my-skill\r\n"
        "description: >-\r\n"
        "  Find engineering roles cleanly\r\n"
        "  and check company legitimacy.\r\n"
        "tags:\r\n"
        "  - jobs\r\n"
        "  - security\r\n"
        "---\r\n"
        "# Body\r\nHello world\r\n"
    )
    fm, body, start_line = parse_frontmatter(raw)
    assert fm.had_frontmatter is True
    assert fm.name == "my-skill"
    assert "Find engineering roles cleanly" in fm.description
    assert "and check company legitimacy." in fm.description
    assert fm.extra["tags"] == ["jobs", "security"]
    assert body.startswith("# Body")
    assert start_line == 10


def test_rejects_unsafe_yaml_tags() -> None:
    raw = "---\nname: evil\ndescription: !!python/object/apply:os.system ['id']\n---\n# Hi\n"
    with pytest.raises(ValueError, match="Unsafe YAML tag"):
        parse_frontmatter(raw)


def test_missing_frontmatter_falls_back_gracefully() -> None:
    raw = "# Cool Workflow\n\nRuns deterministic checks on logs.\n"
    fm, body, start_line = parse_frontmatter(raw, fallback_name="fallback")
    assert fm.had_frontmatter is False
    assert fm.name == "cool-workflow"
    assert "Runs deterministic checks" in fm.description
    assert start_line == 1
    assert body == raw


def test_compress_description_preserves_trigger_within_budget() -> None:
    long_desc = (
        "Find, vet and get the user in front of AI engineering internships and early-career roles "
        "(agents, LLM systems, RAG, AI backend, infra, evals). Asks preferences first, searches job "
        "boards and the hidden market, scam-checks every company, and returns verified contact routes. "
        "Use whenever the user asks to find internships, cold-email startups, or check if an offer is legit."
    )
    short = compress_description(long_desc, max_tokens=75)
    assert estimate_tokens(short) <= 75
    assert "use whenever" in short.lower()
    assert short.endswith(".")


def test_render_frontmatter_round_trip() -> None:
    raw = '---\nname: test-skill\ndescription: "Check: foo #bar"\n---\nBody\n'
    fm, _, _ = parse_frontmatter(raw)
    rendered = render_frontmatter(fm)
    fm2, _, _ = parse_frontmatter(rendered + "\nBody\n")
    assert fm2.name == "test-skill"
    assert fm2.description == "Check: foo #bar"


def test_compress_description_never_truncates_mid_sentence_or_loses_not_for() -> None:
    """Regression test for issue #2: preserve whole sentences, Use when, and Not for clauses."""
    desc = (
        "Automate local job-search tracking and application prep using jev (github.com/example/jev, MIT), "
        "and sends only what the user approves. Handles board scraping, deduplication, and resume checks "
        "across multiple sources. Use when the user asks to track applications, vet a listing, or set jev up. "
        "Not for cold email or founder outreach (use ai-internship-hunt)."
    )
    short = compress_description(desc, max_tokens=55)
    assert short.endswith((".", "!", "?"))
    assert not short.endswith("Not.")
    assert "Use when the user asks to track applications, vet a listing, or set jev up." in short
    assert "Not for cold email or founder outreach (use ai-internship-hunt)." in short
    assert "and sends only what the user approves." in short


def test_compress_description_keeps_role_specific_resumes_intact() -> None:
    desc = (
        "Tailor and audit technical resumes cleanly. "
        "Use when the user asks to review, tighten, or create role-specific resumes."
    )
    short = compress_description(desc, max_tokens=20)
    assert "create role-specific resumes." in short
    assert not short.endswith("role-specific.")
