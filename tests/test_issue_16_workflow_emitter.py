"""Regression tests for GitHub issue #16: branching workflows, Mode subsections, and fence/link bugs."""

from __future__ import annotations

from pathlib import Path

import pytest

from skilltune.analyzer import analyze_skill
from skilltune.compiler import compile_skill
from skilltune.emitter import _rewrite_local_links, emit_skill_md
from skilltune.fsm import _extract_raw_bullets, synthesize_fsm
from skilltune.models import Frontmatter, OutputFormat, Profile, Section, SkillIR
from skilltune.optimizer import _rebase_offloaded_links, optimize_ir

FIXTURES = Path(__file__).resolve().parent / "fixtures"


# ---------------------------------------------------------------------------
# 1. Branching workflows in markdown, xml, and yaml-fsm (decision nodes)
# ---------------------------------------------------------------------------


def test_decision_tree_workflow_emits_decision_nodes_in_non_mermaid_formats() -> None:
    ir = analyze_skill(FIXTURES / "incident_sop.md", profile=Profile.SMALL_MODEL)
    optimize_ir(ir)

    # Hybrid-FSM keeps <workflow_fsm> Mermaid diagram and omits empty decision <state> blocks
    md_hybrid = emit_skill_md(ir, output_format=OutputFormat.HYBRID_FSM)
    assert "<workflow_fsm>" in md_hybrid
    assert '<state id="D1">' not in md_hybrid

    # Pure Markdown emits D1..Dn with outgoing conditional transitions
    md_pure = emit_skill_md(ir, output_format=OutputFormat.MARKDOWN)
    assert "(`D1`)" in md_pure
    assert "Yes: `R1`" in md_pure
    assert "No: `D2`" in md_pure
    assert "<verification_gate>" not in md_pure

    # XML emits <step id="D1"> with <next target="R1" on="Yes" />
    md_xml = emit_skill_md(ir, output_format=OutputFormat.XML)
    assert '<step id="D1"' in md_xml
    assert '<next target="R1" on="Yes" />' in md_xml
    assert '<next target="D2" on="No" />' in md_xml

    # YAML-FSM emits D1 state with next branches
    md_yaml = emit_skill_md(ir, output_format=OutputFormat.YAML_FSM)
    assert '- id: "D1"' in md_yaml
    assert '{to: "R1", when: "Yes"}' in md_yaml
    assert '{to: "D2", when: "No"}' in md_yaml
    assert "<verification_gate>" not in md_yaml


def test_multi_mode_router_emits_route_and_strips_verification_gate_tag(tmp_path: Path) -> None:
    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text(
        """---
name: mode-router-demo
description: Routes requests across audit and fix modes.
---

# Mode Router Demo

## Mode A: Audit
- Inspect target files and list issues.

## Mode B: Fix
- Apply targeted patches cleanly.

## Constraints
- Never fabricate file paths.
""",
        encoding="utf-8",
    )

    ir = analyze_skill(skill_md, profile=Profile.SMALL_MODEL)
    optimize_ir(ir)

    # Default APPLY_RULES bullet contains <verification_gate>
    apply_node = next(n for n in ir.fsm.nodes if n.id == "APPLY_RULES")
    assert any("<verification_gate>" in b for b in apply_node.state_bullets)

    md_pure = emit_skill_md(ir, output_format=OutputFormat.MARKDOWN)
    assert "(`ROUTE`)" in md_pure
    assert "Mode A: `M1`" in md_pure
    assert "Mode B: `M2`" in md_pure
    assert "<verification_gate>" not in md_pure
    assert "Verification Gate" in md_pure

    md_xml = emit_skill_md(ir, output_format=OutputFormat.XML)
    assert '<step id="ROUTE"' in md_xml
    assert '<next target="M1" on="Mode A" />' in md_xml
    assert '<next target="M2" on="Mode B" />' in md_xml

    md_yaml = emit_skill_md(ir, output_format=OutputFormat.YAML_FSM)
    assert '- id: "ROUTE"' in md_yaml
    assert '{to: "M1", when: "Mode A"}' in md_yaml
    assert '{to: "M2", when: "Mode B"}' in md_yaml
    assert "<verification_gate>" not in md_yaml
    assert "Verification Gate" in md_yaml


# ---------------------------------------------------------------------------
# 2. Multi-Mode Router subsections, overflow modes 7+, and STANDALONE branch
# ---------------------------------------------------------------------------


def test_mode_sections_with_subsections_are_not_dropped(tmp_path: Path) -> None:
    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text(
        """---
name: mode-subsections
description: Handles audit and repair modes with nested steps.
---

# Mode Subsections

## Mode A: Audit
### Step 1: Collect
- Gather all configuration files.

### Step 2: Check
- Verify every required field exists.

## Mode B: Repair
### Step 1: Patch
- Update missing keys safely.
""",
        encoding="utf-8",
    )

    ir = analyze_skill(skill_md, profile=Profile.HYBRID_FSM)
    optimize_ir(ir)

    node_ids = {n.id for n in ir.fsm.nodes}
    assert {"START", "ROUTE", "M1", "M2", "APPLY_RULES"}.issubset(node_ids)

    m1 = next(n for n in ir.fsm.nodes if n.id == "M1")
    m2 = next(n for n in ir.fsm.nodes if n.id == "M2")
    assert "Mode A" in m1.label
    assert any("Gather all configuration files" in b for b in m1.state_bullets)
    assert any("Verify every required field exists" in b for b in m1.state_bullets)
    assert "Mode B" in m2.label
    assert any("Update missing keys safely" in b for b in m2.state_bullets)


def test_overflow_top_level_modes_7_plus_are_offloaded_not_dropped(tmp_path: Path) -> None:
    mode_blocks = "\n\n".join(
        f"## Mode {i}: Action {i}\n- Execute unique procedure alpha-{i}."
        for i in range(1, 9)
    )
    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text(
        f"""---
name: eight-modes
description: Supports eight distinct operational modes.
---

# Eight Modes

{mode_blocks}
""",
        encoding="utf-8",
    )

    ir = analyze_skill(skill_md, profile=Profile.HYBRID_FSM)
    optimize_ir(ir)

    offloaded_titles = {r.source_section for r in ir.offloaded_references}
    assert "Mode 7: Action 7" in offloaded_titles
    assert "Mode 8: Action 8" in offloaded_titles
    # Modes 1..6 are represented in M1..M6 and should not be overflow-offloaded
    assert "Mode 1: Action 1" not in offloaded_titles
    assert "Mode 6: Action 6" not in offloaded_titles

    # Offloaded overflow modes must be linked from an emitted FSM node
    all_refs = {ref for n in ir.fsm.nodes for ref in n.ref_pointers}
    for ref_obj in ir.offloaded_references:
        assert f"references/{ref_obj.filename}" in all_refs


def test_modes_container_offloads_only_overflow_children(tmp_path: Path) -> None:
    # 2 children under ## Modes -> neither container nor children offloaded
    small_md = tmp_path / "small.md"
    small_md.write_text(
        """---
name: two-modes-container
description: Two modes under a Modes heading.
---

## Modes

### Mode A: Alpha
- Run alpha steps.

### Mode B: Beta
- Run beta steps.
""",
        encoding="utf-8",
    )
    ir_small = analyze_skill(small_md, profile=Profile.HYBRID_FSM)
    optimize_ir(ir_small)
    assert ir_small.offloaded_references == []

    # 8 children under ## Modes -> only Mode 7 and Mode 8 offloaded
    child_blocks = "\n\n".join(
        f"### Mode {i}: Task {i}\n- Run task {i} checklist."
        for i in range(1, 9)
    )
    large_md = tmp_path / "large.md"
    large_md.write_text(
        f"""---
name: eight-modes-container
description: Eight modes under a Modes heading.
---

## Modes

{child_blocks}
""",
        encoding="utf-8",
    )
    ir_large = analyze_skill(large_md, profile=Profile.HYBRID_FSM)
    optimize_ir(ir_large)
    offloaded_titles = {r.source_section for r in ir_large.offloaded_references}
    assert offloaded_titles == {"Mode 7: Task 7", "Mode 8: Task 8"}


def _make_ir(name: str = "demo", **kwargs: object) -> SkillIR:
    return SkillIR(
        source_path=f"{name}.md",
        is_directory=False,
        frontmatter=Frontmatter(name=name, description=f"{name} description."),
        **kwargs,  # type: ignore[arg-type]
    )


def test_standalone_branch_preserves_blocks_when_not_offloaded() -> None:
    standalone_sec = Section(
        title="Quick Standalone Check",
        level=2,
        slug="quick-standalone-check",
        start_line=1,
        end_line=12,
        role="standalone_branch",
        raw_text=(
            "- Step 1: Inspect input.\n"
            "- Step 2: Check schema.\n"
            "- Step 3: Check links.\n"
            "- Step 4: Check tables.\n"
            "- Step 5: Emit verdict.\n\n"
            "```bash\n"
            "python3 scripts/check.py input.md\n"
            "```\n"
        ),
    )
    main_sec = Section(
        title="Phase 1: Full Run",
        level=2,
        slug="phase-1-full-run",
        start_line=13,
        end_line=16,
        role="workflow",
        raw_text="- Run full pipeline.",
    )

    fsm_inline = synthesize_fsm(
        [standalone_sec, main_sec],
        decision_rules=[],
        offloaded_sections=set(),
    )
    node_inline = next(n for n in fsm_inline.nodes if n.id == "STANDALONE")
    assert len(node_inline.state_bullets) == 6
    assert any(b.startswith("```bash") for b in node_inline.state_bullets)

    fsm_offloaded = synthesize_fsm(
        [standalone_sec, main_sec],
        decision_rules=[],
        offloaded_sections={"Quick Standalone Check"},
    )
    node_off = next(n for n in fsm_offloaded.nodes if n.id == "STANDALONE")
    assert len(node_off.state_bullets) <= 4
    assert not any(b.startswith("```bash") for b in node_off.state_bullets)


# ---------------------------------------------------------------------------
# 3. 4+-backtick / tilde fence preservation in _extract_raw_bullets
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fence", ["````", "~~~~"])
def test_extract_raw_bullets_preserves_four_char_fences_with_nested_three_char_fences(
    fence: str,
) -> None:
    inner = "```" if fence[0] == "`" else "~~~"
    raw = (
        "- Example template:\n\n"
        f"{fence}markdown\n"
        "# Heading\n"
        f"{inner}python\n"
        "print('hello')\n"
        f"{inner}\n"
        f"{fence}\n"
    )
    bullets = _extract_raw_bullets(raw, limit=10, preserve_blocks=True)
    assert len(bullets) == 2
    block = bullets[1]
    assert block.startswith(f"{fence}markdown\n")
    assert f"{inner}python\nprint('hello')\n{inner}" in block
    assert block.endswith(f"\n{fence}")


# ---------------------------------------------------------------------------
# 4. Output templates, local link rewrites, offloaded link rebasing, overview split
# ---------------------------------------------------------------------------


def test_output_schema_offloaded_pointer_and_nested_backtick_fences() -> None:
    # Offloaded pointer should be emitted as a plain bullet, not inside ```text
    ir_ptr = _make_ir(
        "ptr-demo",
        output_template="Follow the exact section layout in `references/output-template.md`.",
    )
    rendered_ptr = emit_skill_md(ir_ptr)
    assert "- Follow the exact section layout in `references/output-template.md`." in rendered_ptr
    assert "```text\nFollow the exact section layout" not in rendered_ptr

    # Template containing ``` must use a longer 4-backtick outer fence
    ir_nested = _make_ir(
        "nested-demo",
        output_template='## Report\n\n```json\n{"ok": true}\n```',
    )
    rendered_nested = emit_skill_md(ir_nested)
    assert '````text\n## Report\n\n```json\n{"ok": true}\n```\n````' in rendered_nested


def test_oversized_output_template_with_fences_offloads_cleanly() -> None:
    body_lines = "\n".join(f"- Line {i}" for i in range(1, 40))
    ir = _make_ir(
        "big-tpl",
        output_template=f'## Summary\n\n```json\n{{"a": 1}}\n```\n\n{body_lines}',
    )
    optimize_ir(ir)
    assert ir.output_template.startswith("Follow the exact section layout in `references/")
    tpl_ref = next(r for r in ir.offloaded_references if r.title == "Output Template")
    assert "````text\n## Summary" in tpl_ref.content
    assert tpl_ref.content.endswith("\n````\n")

    rendered = emit_skill_md(ir)
    assert f"- {ir.output_template}" in rendered
    assert "```text\nFollow the exact section layout" not in rendered


def test_rewrite_local_links_handles_dot_slash_without_corrupting_parent_paths() -> None:
    ir = _make_ir("links", existing_references=["guide.md"])
    assert _rewrite_local_links("See [Guide](./guide.md).", ir) == "See [Guide](references/guide.md)."
    assert _rewrite_local_links("See [Guide](guide.md).", ir) == "See [Guide](references/guide.md)."
    assert (
        _rewrite_local_links("See [Parent](../guide.md) and [Ref](references/guide.md).", ir)
        == "See [Parent](../guide.md) and [Ref](references/guide.md)."
    )


def test_rebase_offloaded_links_handles_references_and_sibling_dirs() -> None:
    src = (
        "See [A](./references/foo.md), [B](references/bar.md), "
        "[C](references/docs/baz.md), [D](./docs/guide.md), "
        "[E](docs/guide.md), [F](reference/spec.md), "
        "[G](./rules/r1.md), [H](guides/g1.md), [I](examples/ex1.md), "
        "and [Ext](https://example.com/docs/x.md)."
    )
    expected = (
        "See [A](foo.md), [B](bar.md), "
        "[C](docs/baz.md), [D](../docs/guide.md), "
        "[E](../docs/guide.md), [F](../reference/spec.md), "
        "[G](../rules/r1.md), [H](../guides/g1.md), [I](../examples/ex1.md), "
        "and [Ext](https://example.com/docs/x.md)."
    )
    assert _rebase_offloaded_links(src) == expected


def test_oversized_overview_split_never_breaks_mid_code_fence() -> None:
    filler = " ".join(f"detail{i}" for i in range(400))
    overview = (
        "```python\n"
        "def step_one():\n"
        "    return 1\n\n"
        "def step_two():\n"
        "    return 2\n"
        "```\n\n"
        f"{filler}"
    )
    ir = _make_ir("ov-fence", overview_text=overview)
    optimize_ir(ir, offload_tokens=100)

    assert "Read `references/overview.md` for full overview details." in ir.overview_text
    # The retained code fence must be intact and closed
    assert "def step_one():" in ir.overview_text
    assert "def step_two():" in ir.overview_text
    assert ir.overview_text.count("```") == 2


def test_end_to_end_compile_branching_skill_all_formats_clean_lint(tmp_path: Path) -> None:
    for fmt in (
        OutputFormat.HYBRID_FSM,
        OutputFormat.MARKDOWN,
        OutputFormat.XML,
        OutputFormat.YAML_FSM,
    ):
        out_dir = tmp_path / fmt.value
        res = compile_skill(
            FIXTURES / "incident_sop.md",
            out_dir,
            profile=Profile.SMALL_MODEL,
            output_format=fmt,
        )
        assert res.lint_report is not None and res.lint_report.error_count == 0
        assert res.audit_report is not None and len(res.audit_report.findings) == 0
