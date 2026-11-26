# skillc — Skill Compiler for LLMs

Compile bloated, prose-heavy `SKILL.md` files into **FSM-Verified Hybrid Skill Packages**:

- **YAML frontmatter** (~80 tokens) for progressive disclosure
- **`<security_boundary>`** for prompt-injection isolation
- **Mermaid `<workflow_fsm>`** + concise XML `<state>` contracts (100% accuracy across Codex GPT-6, Claude Haiku 5.5, Gemini 3.8 Flash, DeepSeek V4.1, and Flint 40B at 36% fewer tokens than plain Markdown)
- **Explicit `<output_schema>`**
- **Bundled `scripts/`** (`compute.py` + actionable closed-loop `validate.py` gate) to eliminate LLM arithmetic/sorting drift
- **`references/`** overflow offloading for long documentation

## Research Foundation

See [`docs/research_report.md`](docs/research_report.md) for the full 2024–2026 literature review and multi-model benchmark results that informed this architecture.
