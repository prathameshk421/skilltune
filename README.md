# `skillc` — Skill Compiler for LLMs

`skillc` is a zero-runtime-dependency Python 3.10+ compiler, structural linter, and static security auditor that converts prose-heavy `SKILL.md` files into **FSM-Verified Hybrid Skill Packages**:

- **YAML frontmatter** compressed within strict token budgets for progressive disclosure
- **`<security_boundary>`** contracts isolating external/untrusted data from prompt overrides
- **Mermaid `<workflow_fsm>` + `<state>` contracts** replacing ambiguous prose with explicit execution graphs
- **Explicit `<decision_rules>`, `<constraints>`, `<output_schema>`, and `<verification_gate>`** blocks
- **Generated `scripts/validate.py`** closed-loop output validator (stdlib-only, `json.loads` spec) eliminating LLM arithmetic, word-budget, formatting, and forbidden-term drift
- **`references/` offloading** for oversized lookup tables and secondary appendices, with automatic runtime/PII exclusion

See [`docs/spec.md`](docs/spec.md) for the formal IR, FSM archetype, validator, and security specification, and [`docs/research_report.md`](docs/research_report.md) for the multi-model benchmark foundation.

---

## Installation

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
# With dev tools (pytest, ruff):
pip install -e ".[dev]"
```

Verify installation:

```bash
skillc --help
```

---

## CLI Usage

```bash
# Compile a skill file or package directory
skillc compile path/to/skill -o out/compiled-skill --profile small-model --force

# Preview optimization, token reduction, and offloading without writing files
skillc compile path/to/skill -o out/compiled-skill --dry-run

# Inspect extracted IR, FSM nodes, rules, and constraints
skillc inspect path/to/skill --profile small-model --json

# Lint structure, token density, Mermaid FSM syntax, and relative links
skillc lint out/compiled-skill --strict

# Static security audit (.md, .txt, .py, .sh, .yaml/.yml, symlinks, PII, AST)
skillc audit path/to/skill --fail-on high

# Compare original vs. compiled token counts, density, and constraint coverage
skillc diff path/to/skill out/compiled-skill

# Run a compiled package's generated closed-loop validator directly
skillc validate out/compiled-skill path/to/output.md --mode draft --max-words 130
```

### Compilation Profiles

- `hybrid-fsm` *(default)*: Balanced FSM + XML structure (`<= 85` frontmatter tokens, offload threshold `20` lines / `260` tokens).
- `small-model`: Adds explicit `<decision_rules>` tables, `<json_contract>` schemas, and retains inline rules for smaller open/flash models.
- `compact`: Aggressive reference offloading (`12` lines / `160` tokens) and tight state bullet caps (`<= 4` per state) for tight context limits.

### Compiled Package Layout

```text
compiled-skill/
├── SKILL.md                  # Frontmatter + <security_boundary> + <workflow_fsm> + <state> + <verification_gate>
├── references/               # Offloaded tables & secondary docs (collision-safe against existing references/)
│   └── ...
└── scripts/
    └── validate.py           # Zero-dependency stdlib validator (`python3 -I scripts/validate.py <output>`)
```

---

## Security Model

- **Zero Runtime Third-Party Dependencies:** Both `src/skillc/` and generated `scripts/validate.py` use Python 3.10+ standard library modules only.
- **No Dynamic Evaluation:** Never calls `eval()`, `exec()`, `pickle`, `yaml.load()`, or `subprocess(..., shell=True)`. Validators run isolated with `python3 -I` and timeouts.
- **Strict Path Containment:** Rejects escaping symlinks (`SEC_SYMLINK_ESCAPE`), parent-escaping Markdown links (`SEC_PATH_TRAVERSAL`), and in-place or overlapping compilation targets.
- **PII & Runtime State Isolation:** Automatically excludes `profile.md`, `history.md`, `.env*`, `.venv/`, `state/`, `.git/`, credentials, and binary artifacts from compiled outputs unless `--copy-runtime` is passed explicitly.
- **Static AST & Polyglot Scanning:** Detects dangerous Python primitives (including aliased and `from ... import` bindings), PEP 701 compatibility fallbacks, dangerous `.sh` constructs, unsafe YAML tags, Trojan Unicode characters, prompt-injection overrides outside `<security_boundary>`, and hardcoded API secrets.

---

## Real-World Compression & Small-Model A/B Results

### Token & Instruction Compression (`--profile small-model`)

| Skill Package | Original -> Compiled Tokens | Delta | Frontmatter Tokens | Instruction Count | Runtime/PII Skipped |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `ai-internship-hunt` | `7,290 -> 3,372` | **-53.7%** | `166 -> 54` | `134 -> 65` | `profile.md`, `history.md` |
| `oss-startup-hunt` | `3,545 -> 2,119` | **-40.2%** | `176 -> 61` | `62 -> 43` | `history.md`, `state/seen.json` |
| `resume-craft` | `1,791 -> 2,544` | `+42.0%` | `117 -> 74` | `43 -> 52` | — |

> Multi-phase procedural playbooks (`ai-internship-hunt`, `oss-startup-hunt`) see 40–54% token reduction via table/appendix offloading, while compact rule-dense LaTeX skills (`resume-craft`) trade modest wrapper tokens for explicit FSM contracts and closed-loop validation.

### Offline Paired A/B Benchmark (`evals/runner.py`)

Paired deterministic evaluation comparing unmodified Markdown (`armA_plain`) vs. `skillc --profile small-model` packages with closed-loop `validate.py` gating (`armB_compiled`) across 9 model-task cells (`111` checks per arm):

| Benchmark Task | Plain Markdown (`armA_plain`) | Compiled Hybrid (`armB_compiled`) | Delta | Primary Gain / Remaining Gap |
| :--- | :---: | :---: | :---: | :--- |
| **Task 1 — Triage & STE Outreach** (`ai-internship-hunt`: `ds41flash`, `gem38low`, `glm53flash`) | `42 / 45` (`93.3%`) | **`45 / 45` (`100.0%`)** | **+6.7 pts** | Eliminates `>130w` email drift and section omissions via `--mode draft` / `--mode full` validator loop |
| **Task 2 — LaTeX Resume Audit** (`resume-craft`: `ds41flash`, `flint40b`, `gem38low`, `glm53flash`, `hy4flash`, `mimo26`) | `65 / 66` (`98.5%`) | `63 / 66` (`95.5%`) | `-3.0 pts` | Compiled eliminates `gem38low` banned slop (`90.9% -> 100%`); 3 compiled runs failed only `three_projects_three_bullets` (structural LaTeX count check not yet generated in `validate.py`) |
| **Overall (`9` paired cells)** | `107 / 111` (`96.8%`) | **`108 / 111` (`97.0%`)** | **+0.2 pts** | Compiled hits `100%` across every Task 1 model at `-53.7%` skill tokens |

Re-grade or extend the offline suite:

```bash
python3 -m evals.runner
```
