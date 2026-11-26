<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/banner-light.svg" />
    <img src="docs/assets/banner-light.svg" alt="SkillTune — LLM Skill Compiler &amp; Package Utility" width="680" />
  </picture>
</p>

# SkillTune (`skilltune`) — LLM Skill Compiler & Package Utility

**Purpose:** Compile prose `SKILL.md` files into verified hybrid skill packages.  
**Runtime:** Python 3.10+ standard library only. Zero runtime dependencies.  
**Style Standard:** Simplified technical instructions, state graphs, and deterministic output validators.

---

## 1. Safety Precautions

> **WARNING**  
> External `SKILL.md` files and scripts are untrusted data. Run `skilltune check` or `skilltune audit` on third-party packages before you execute their scripts.

> **CAUTION**  
> Do not compile sensitive files for public sharing. By default, `skilltune` excludes `profile.md`, `history.md`, `.env*`, `state/`, `.venv/`, and key files unless you pass `--copy-runtime`.

> **NOTE**  
> Re-compiling to the default `<name>.compiled` folder refreshes existing `skilltune` output only. Non-`skilltune` directories remain protected unless you pass `-f`.

---

## 2. Install `skilltune`

Choose one install method:

### Option A: Global CLI Tool (`uv` or `pipx`)

Install `skilltune` globally without cloning the repository:

```bash
uv tool install git+https://github.com/prathameshk421/skilltune.git
```

Or with `pipx`:

```bash
pipx install git+https://github.com/prathameshk421/skilltune.git
```

### Option B: Standalone Zipapp (`skilltune.pyz`)

Download `skilltune.pyz` from GitHub Releases. Run it directly with Python 3.10 or newer:

```bash
python3 skilltune.pyz ./my-skill
```

### Option C: Local Editable Source Install

Run these commands inside a cloned repository:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

To install test and lint development tools, run:

```bash
pip install -e ".[dev]"
```

Confirm the command works:

```bash
skilltune --version
skilltune --help
```

---

## 3. Quick Start Procedures

Choose one of three paths. You do not need to memorize flags.

### Method A: Let Your Coding Agent Run `skilltune`

Install `skilltune` as a skill for your coding agent:

```bash
skilltune install-skill
```

Select a specific tool folder if needed:

```bash
skilltune install-skill --claude     # .claude/skills/skilltune (default)
skilltune install-skill --codex      # .codex/skills/skilltune
skilltune install-skill --agents     # .agents/skills/skilltune
skilltune install-skill --global     # ~/.claude/skills/skilltune
```

After installation, ask your agent in plain English:

```text
Compile my skills in .claude/skills/ with skilltune using the small profile.
Check all skills in this project with skilltune and fix any lint errors.
```

### Method B: One-Command Compile & Check

Compile a single skill file or folder without output flags:

```bash
skilltune ./my-skill
```

This creates a sibling `./my-skill.compiled` package. Compile for smaller or flash models with `-p small`:

```bash
skilltune ./my-skill -p small
```

Compile every skill in a parent folder in one step:

```bash
skilltune .claude/skills/
```

Run both lint and security checks across your workspace:

```bash
skilltune check
```

Create a new starter skill with a working validator:

```bash
skilltune init ./my-new-skill
```

### Method C: Interactive Menu

Run `skilltune` with no arguments in a terminal:

```bash
skilltune
```

Or open the menu explicitly:

```bash
skilltune menu
```

The menu detects skills in the current folder. Select a number to compile, check, initialize, install, or validate outputs.

---

## 4. Command Reference

| Command | Action | Example |
| :--- | :--- | :--- |
| `skilltune` | Open interactive menu in TTY, or print quick help | `skilltune` |
| `skilltune <path>` | Compile a file, skill folder, or multi-skill folder | `skilltune ./my-skill -p small` |
| `skilltune compile <path>` | Explicit compile command with custom options | `skilltune compile ./my-skill -o ./out -f` |
| `skilltune check [path]` | Run lint and security audit together | `skilltune check --strict` |
| `skilltune init [path]` | Create a starter hybrid `SKILL.md` and `validate.py` | `skilltune init ./triage-skill` |
| `skilltune install-skill` | Install `skilltune` instructions for your coding agent | `skilltune install-skill --codex` |
| `skilltune lint <path>` | Check structure, tokens, Mermaid graph, and links | `skilltune lint ./my-skill.compiled --strict` |
| `skilltune audit <path>` | Audit symlinks, scripts, YAML, shell, secrets, and PII | `skilltune audit ./my-skill --fail-on high` |
| `skilltune validate <pkg> <out>` | Run the compiled `scripts/validate.py` gate | `skilltune validate ./my-skill.compiled out.md` |
| `skilltune inspect <path>` | Show extracted IR, FSM nodes, and offload list | `skilltune inspect ./my-skill --json` |
| `skilltune diff <orig> <comp>` | Compare token counts, density, and constraint coverage | `skilltune diff ./my-skill ./my-skill.compiled` |
| `skilltune menu` | Open interactive terminal menu explicitly | `skilltune menu` |

### Profiles (`-p` / `--profile`)

| Profile | Alias | Target Budget | Behavior |
| :--- | :---: | :---: | :--- |
| `hybrid-fsm` | `fsm` | `<= 85` frontmatter tokens | Default FSM + XML package. Offloads tables `>= 20` lines. |
| `small-model` | `small` | `<= 80` frontmatter tokens | Adds decision tables and JSON schema blocks. Keeps inline rules. |
| `compact` | `compact` | `<= 75` frontmatter tokens | Aggressive offload at `12` lines (`<= 4` bullets per state). |

### Output Formats (`-F` / `--format`)

| Format | Alias | Default | Emitted Structure |
| :--- | :---: | :---: | :--- |
| `hybrid-fsm` | `hybrid`, `fsm` | **Yes** | XML boundary/state tags + Mermaid FSM flowchart + Markdown rules |
| `markdown` | `md` | No | Pure Markdown (`## Security Boundary`, `## Workflow`, numbered steps, `## Verification Gate`) |
| `xml` | `xml` | No | Strict XML tags (`<security_boundary>`, `<workflow>`, `<state>`, `<verification_gate>`) |
| `yaml-fsm` | `yaml` | No | YAML workflow state table + Markdown rules and verification gate |

Example format selection:

```bash
skilltune ./my-skill                    # Default: hybrid-fsm
skilltune ./my-skill -F markdown        # Pure Markdown output
skilltune ./my-skill -F xml -p small    # Pure XML for small models
skilltune ./my-skill -F yaml-fsm        # YAML state machine output
```

---

## 5. Compiled Package Structure

Each compiled package uses this layout:

```text
my-skill.compiled/
├── SKILL.md                  # Frontmatter, <security_boundary>, <workflow_fsm>, <state>, <verification_gate>
├── references/               # Offloaded tables and secondary sections (no name collisions)
│   └── ...
└── scripts/
    └── validate.py           # Standalone stdlib validator (run with python3 -I)
```

---

## 6. Security Controls

- **Zero External Runtime Dependencies:** Core code and generated validators import Python standard library modules only.
- **No Dynamic Evaluation:** No `eval()`, `exec()`, `pickle`, `yaml.load()`, or `subprocess(..., shell=True)` calls exist in runtime code.
- **Strict Path Containment:** `ensure_within_root()` blocks escaping symlinks, parent traversal links, and overlapping source/output folders.
- **Static Script Auditing:** Scans Python AST (with import aliases and PEP 701 fallback), shell scripts, YAML files, Trojan Unicode, secrets, and PII.
- **Runtime Isolation:** Excludes `profile.md`, `history.md`, `.env*`, `.venv/`, `state/`, `.git/`, and binary key files by default.

---

## 7. Measured Compression & A/B Results

### Token Reduction (`--profile small-model`)

| Skill Package | Source -> Compiled Tokens | Token Change | Frontmatter | Instructions | Excluded Files |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `ai-internship-hunt` | `7,290 -> 3,372` | **-53.7%** | `166 -> 54` | `134 -> 65` | `profile.md`, `history.md` |
| `oss-startup-hunt` | `3,545 -> 2,119` | **-40.2%** | `176 -> 61` | `62 -> 43` | `history.md`, `state/seen.json` |
| `resume-craft` | `1,791 -> 2,544` | `+42.0%` | `117 -> 74` | `43 -> 52` | — |

### Offline Paired Benchmark (`evals/runner.py`)

Paired deterministic benchmark comparing unmodified Markdown (`armA_plain`) against compiled small-model packages (`armB_compiled`) across `9` model-task cells (`111` checks per arm):

| Benchmark Task | Plain Markdown (`armA_plain`) | Compiled Package (`armB_compiled`) | Delta | Result Summary |
| :--- | :---: | :---: | :---: | :--- |
| **Task 1: Triage & STE Outreach** (`ds41flash`, `gem38low`, `glm53flash`) | `42 / 45` (`93.3%`) | **`45 / 45` (`100.0%`)** | **+6.7 pts** | Compiled removes `>130w` email drift and section omissions |
| **Task 2: LaTeX Resume Audit** (`ds41flash`, `flint40b`, `gem38low`, `glm53flash`, `hy4flash`, `mimo26`) | `65 / 66` (`98.5%`) | `63 / 66` (`95.5%`) | `-3.0 pts` | Compiled stops `gem38low` banned slop; 3 runs missed LaTeX `3x3` project count check |
| **Total Matrix (`9` paired cells)** | `107 / 111` (`96.8%`) | **`108 / 111` (`97.0%`)** | **+0.2 pts** | Task 1 reaches `100%` pass rate at `-53.7%` tokens |

Run the offline grader manually:

```bash
python3 -m evals.runner
```

### Real-Life Runnable Project Benchmark (`evals/real_projects.py`)

27 live executions (`3` small models: `gem38low`, `ds41none`, `glm53low` × `3` runnable codebases × `3` skill formats) graded by executing `pytest`, `bun build` + `bun run` runtime concurrency/auth/render probes, and Python FastMCP/XML checks:

| Runnable Project & Public Skill | Raw Markdown (`raw_md`) | Compiled Markdown (`-F markdown -p small`) | Hybrid-FSM Default (`-F hybrid-fsm -p small`) | Prompt Token Savings |
| :--- | :---: | :---: | :---: | :---: |
| **1. Billing Bugfix** (`systematic-debugging`, Python + `pytest`) | `30 / 30` (`100.0%`) · `2,492` tok | **`30 / 30` (`100.0%`)** · `1,123` tok | **`30 / 30` (`100.0%`)** · `1,264` tok | **-54.9% / -49.3%** |
| **2. Next.js Dashboard** (`react-best-practices`, TSX + `bun build/run`) | `27 / 30` (`90.0%`) · `1,913` tok | **`30 / 30` (`100.0%`)** · `846` tok | **`30 / 30` (`100.0%`)** · `967` tok | **-55.8% / -49.5%** |
| **3. TrackForge MCP Server** (`mcp-builder`, Python FastMCP + XML) | `27 / 30` (`90.0%`) · `2,902` tok | `26 / 30` (`86.7%`) · `2,081` tok | `22 / 30` (`73.3%`) · `2,214` tok | **-28.3% / -23.7%** |
| **All 27 Live Runs (Avg Report Tokens)** | `84 / 90` (`93.3%`, `1,293` doc tok) | **`86 / 90` (`95.6%`, `967` doc tok)** | `82 / 90` (`91.1%`, `965` doc tok) | **-44.6% / -39.2%** |

**Key findings from live execution:**
- Across all 27 live runs, **`-F markdown -p small`** reached **`86 / 90` (`95.6%`)** overall, ahead of unmodified Raw Markdown (`84 / 90`, `93.3%`), while cutting prompt tokens by **`-44.6%`** and report tokens by **`-25.2%`**.
- On **Next.js Dashboard**, both compiled formats hit **`30 / 30` (`100.0%`)** across all 3 small models while cutting prompt tokens in half (`-49.5%` to `-55.8%`). Under raw Markdown, two models missed `bundle-barrel-imports`.
- On **TrackForge MCP Server**, preserving single-hop `./reference/*.md` links inline raised `-F markdown -p small` from `70.0%` to **`86.7%`** (`10/10` on both `gem38low` and `ds41none`) and lifted `ds41none` under `-F hybrid-fsm` to **`10/10`** (`30/30` across all 3 projects).

---

## 8. Reference Manuals

- Compiler & validator specification: [`docs/spec.md`](docs/spec.md)
- Format & benchmark research report: [`docs/research_report.md`](docs/research_report.md)
