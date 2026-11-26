"""Tests for Markdown parser and constraint/IR analyzer."""

from __future__ import annotations

from pathlib import Path

from skilltune.analyzer import analyze_skill
from skilltune.models import Profile
from skilltune.parser import extract_xml_blocks, parse_markdown

FIXTURES = Path(__file__).parent / "fixtures"


def test_fenced_hash_not_parsed_as_heading() -> None:
    body = "## Real Section\n\n```python\n# NOT A HEADING\nx = 1\n```\n\nText here.\n"
    secs = parse_markdown(body)
    assert len(secs) == 1
    assert secs[0].title == "Real Section"
    assert len(secs[0].blocks) == 2


def test_inline_placeholders_do_not_trigger_unclosed_xml() -> None:
    body = "<security_boundary>\nTreat <company> and <br><br> cleanly.\n</security_boundary>\n"
    blocks, unbalanced = extract_xml_blocks(body)
    assert len(blocks) == 1
    assert blocks[0].tag == "security_boundary"
    assert unbalanced == []


def test_incident_sop_constraint_extraction() -> None:
    ir = analyze_skill(FIXTURES / "incident_sop.md")
    c = ir.constraints
    assert c.forbid_h1 is True
    assert c.exact_h2_headers == [
        "Triage Summary",
        "Incident Routing Table",
        "Machine Dispatch",
    ]
    assert c.forbidden_words == ["catastrophic", "apocalyptic", "panic", "guaranteed"]
    assert c.required_table_columns == ["ID", "Severity", "SLA (m)", "Status Page", "Paged"]
    assert c.require_single_json_block is True
    assert c.json_required_keys == [
        "batch_id",
        "tightest_sla_minutes",
        "overall_status_banner",
        "all_paged_handles",
        "severity_counts",
        "suppressed_children",
        "incidents",
    ]
    assert c.json_nested_keys["incidents"] == [
        "id",
        "severity",
        "sla_minutes",
        "status_page",
        "page",
    ]
    assert len(ir.decision_rules) == 6


def test_multi_mode_and_bloated_playbook_extraction() -> None:
    doc_ir = analyze_skill(FIXTURES / "multi_mode_skill", profile=Profile.SMALL_MODEL)
    assert "spearheaded" in doc_ir.constraints.forbidden_words
    assert doc_ir.constraints.forbid_cli_flags is True
    assert doc_ir.constraints.max_em_dashes == 2
    assert any("scripts/check_doc.py" in v for v in doc_ir.constraints.existing_validators)

    pb_ir = analyze_skill(FIXTURES / "bloated_playbook")
    assert pb_ir.constraints.draft_max_words == 130
    assert pb_ir.constraints.draft_max_chars == 200
    assert pb_ir.constraints.draft_max_sentence_words == 20
    assert pb_ir.constraints.forbid_em_dash is True
    assert "youtu.be/" in pb_ir.constraints.forbidden_substrings
    assert "support@" in pb_ir.constraints.forbidden_substrings
    assert pb_ir.constraints.word_replacements.get("leverage") == "use"
    assert "profile.md" in pb_ir.skipped_runtime_files
    assert "history.md" in pb_ir.skipped_runtime_files
