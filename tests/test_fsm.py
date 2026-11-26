"""Tests for Mermaid FSM synthesis and validation."""

from __future__ import annotations

from pathlib import Path

from skilltune.analyzer import analyze_skill
from skilltune.fsm import render_mermaid, sanitize_mermaid_label, synthesize_fsm, validate_mermaid_fsm

FIXTURES = Path(__file__).parent / "fixtures"


def test_decision_tree_fsm_valid_and_reachable() -> None:
    ir = analyze_skill(FIXTURES / "incident_sop.md")
    fsm = synthesize_fsm(ir.sections, ir.decision_rules)
    mermaid = render_mermaid(fsm)
    findings, node_ids = validate_mermaid_fsm(mermaid)
    assert findings == []
    assert {"START", "D1", "R1", "AGG", "EMIT", "VERIFY", "DONE"}.issubset(node_ids)


def test_multi_mode_fsm_synthesizes_route_and_modes() -> None:
    ir = analyze_skill(FIXTURES / "multi_mode_skill")
    fsm = synthesize_fsm(ir.sections, ir.decision_rules)
    mermaid = render_mermaid(fsm)
    findings, node_ids = validate_mermaid_fsm(mermaid)
    assert findings == []
    assert {"START", "ROUTE", "M1", "M2", "M3", "APPLY_RULES", "VERIFY", "DONE"}.issubset(node_ids)


def test_playbook_fsm_synthesizes_phases() -> None:
    ir = analyze_skill(FIXTURES / "bloated_playbook")
    fsm = synthesize_fsm(ir.sections, ir.decision_rules)
    mermaid = render_mermaid(fsm)
    findings, node_ids = validate_mermaid_fsm(mermaid)
    assert findings == []
    assert "START" in node_ids
    assert "EMIT" in node_ids
    assert "VERIFY" in node_ids


def test_orphan_node_and_bad_label_escaping() -> None:
    escaped = sanitize_mermaid_label('Check "foo" [bar] | <baz>')
    assert '"' not in escaped
    assert "[" not in escaped
    assert "|" not in escaped
    assert "<" not in escaped

    bad_mermaid = 'flowchart TD\nA["Start"] --> B["Next"]\nC["Orphan"]\n'
    findings, _ = validate_mermaid_fsm(bad_mermaid)
    codes = {f.code for f in findings}
    assert "LINT_FSM_ORPHAN_NODE" in codes
