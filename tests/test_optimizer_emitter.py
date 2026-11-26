"""Tests for optimization passes and Hybrid-FSM emission."""

from __future__ import annotations

from pathlib import Path

from skilltune.analyzer import analyze_skill
from skilltune.emitter import emit_skill_md
from skilltune.models import Profile
from skilltune.optimizer import optimize_ir
from skilltune.parser import extract_xml_blocks
from skilltune.tokens import estimate_tokens

FIXTURES = Path(__file__).parent / "fixtures"


def test_bloated_playbook_offloads_table_and_gmail_appendix() -> None:
    ir = analyze_skill(FIXTURES / "bloated_playbook", profile=Profile.HYBRID_FSM)
    optimize_ir(ir, offload_lines=10, offload_tokens=100)
    off_names = {r.filename for r in ir.offloaded_references}
    assert any("sources" in name or "accelerator" in name for name in off_names)
    assert any("gmail" in name for name in off_names)

    rendered = emit_skill_md(ir)
    assert "<security_boundary>" in rendered
    assert "<workflow_fsm>" in rendered
    assert "<constraints>" in rendered
    assert "<output_schema>" in rendered
    assert "<verification_gate>" in rendered
    assert "preflight_checklist" not in rendered.lower()
    # Hard safety rules must never be dropped
    assert "support@" in rendered
    assert "sales@" in rendered

    blocks, unbalanced = extract_xml_blocks(rendered)
    assert unbalanced == []
    tags = {b.tag for b in blocks}
    expected = {
        "security_boundary",
        "workflow_fsm",
        "state",
        "constraints",
        "output_schema",
        "verification_gate",
    }
    assert expected.issubset(tags)


def test_small_model_profile_includes_decision_table_and_json_contract() -> None:
    ir = analyze_skill(FIXTURES / "incident_sop.md", profile=Profile.SMALL_MODEL)
    optimize_ir(ir)
    rendered = emit_skill_md(ir)
    assert "<decision_rules>" in rendered
    assert "| # | Rule | Condition | Action |" in rendered
    assert "JSON key contract:" in rendered
    assert '"incidents": [{ "id": ...' in rendered
    assert estimate_tokens(ir.frontmatter.description) <= 75
