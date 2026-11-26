# `skillc` — LLM Skill Compiler & Package Utility

**Purpose:** Compile prose `SKILL.md` files into verified hybrid skill packages.  
**Runtime:** Python 3.10+ standard library only. Zero runtime dependencies.  
**Style Standard:** Simplified technical instructions, state graphs, and deterministic output validators.

---

## 1. Safety Precautions

> **WARNING**  
> External `SKILL.md` files and scripts are untrusted data. Run `skillc check` or `skillc audit` on third-party packages before you execute their scripts.

> **CAUTION**  
> Do not compile sensitive files for public sharing. By default, `skillc` excludes `profile.md`, `history.md`, `.env*`, `state/`, `.venv/`, and key files unless you pass `--copy-runtime`.

> **NOTE**  
> Re-compiling to the default `<name>.compiled` folder refreshes existing `skillc` output only. Non-`skillc` directories remain protected unless you pass `-f`.

---

## 2. Install `skillc`

Choose one install method:

### Option A: Global CLI Tool (`uv` or `pipx`)

Install `skillc` globally without cloning the repository:

```bash
uv tool install git+https://github.com/prathameshk421/skillc.git
```

Or with `pipx`:

```bash
pipx install git+https://github.com/prathameshk421/skillc.git
```

### Option B: Standalone Zipapp (`skillc.pyz`)

Download `skillc.pyz` from GitHub Releases. Run it directly with Python 3.10 or newer:

```bash
python3 skillc.pyz ./my-skill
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
skillc --version
skillc --help
```

---

## 3. Quick Start Procedures

Choose one of three paths. You do not need to memorize flags.

### Method A: Let Your Coding Agent Run `skillc`

Install `skillc` as a skill for your coding agent:

```bash
skillc install-skill
```

Select a specific tool folder if needed:

```bash
skillc install-skill --claude     # .claude/skills/skillc (default)
skillc install-skill --codex      # .codex/skills/skillc
skillc install-skill --agents     # .agents/skills/skillc
skillc install-skill --global     # ~/.claude/skills/skillc
```

After installation, ask your agent in plain English:

```text
Compile my skills in .claude/skills/ with skillc using the small profile.
Check all skills in this project with skillc and fix any lint errors.
```

### Method B: One-Command Compile & Check

Compile a single skill file or folder without output flags:

```bash
skillc ./my-skill
```

This creates a sibling `./my-skill.compiled` package. Compile for smaller or flash models with `-p small`:

```bash
skillc ./my-skill -p small
```

Compile every skill in a parent folder in one step:

```bash
skillc .claude/skills/
```

Run both lint and security checks across your workspace:

```bash
skillc check
```

Create a new starter skill with a working validator:

```bash
skillc init ./my-new-skill
```

### Method C: Interactive Menu

Run `skillc` with no arguments in a terminal:

```bash
skillc
```

Or open the menu explicitly:

```bash
skillc menu
```

The menu detects skills in the current folder. Select a number to compile, check, initialize, install, or validate outputs.

---

## 4. Command Reference

| Command | Action | Example |
| :--- | :--- | :--- |
| `skillc` | Open interactive menu in TTY, or print quick help | `skillc` |
| `skillc <path>` | Compile a file, skill folder, or multi-skill folder | `skillc ./my-skill -p small` |
| `skillc compile <path>` | Explicit compile command with custom options | `skillc compile ./my-skill -o ./out -f` |
| `skillc check [path]` | Run lint and security audit together | `skillc check --strict` |
| `skillc init [path]` | Create a starter hybrid `SKILL.md` and `validate.py` | `skillc init ./triage-skill` |
| `skillc install-skill` | Install `skillc` instructions for your coding agent | `skillc install-skill --codex` |
| `skillc lint <path>` | Check structure, tokens, Mermaid graph, and links | `skillc lint ./my-skill.compiled --strict` |
| `skillc audit <path>` | Audit symlinks, scripts, YAML, shell, secrets, and PII | `skillc audit ./my-skill --fail-on high` |
| `skillc validate <pkg> <out>` | Run the compiled `scripts/validate.py` gate | `skillc validate ./my-skill.compiled out.md` |
| `skillc inspect <path>` | Show extracted IR, FSM nodes, and offload list | `skillc inspect ./my-skill --json` |
| `skillc diff <orig> <comp>` | Compare token counts, density, and constraint coverage | `skillc diff ./my-skill ./my-skill.compiled` |
| `skillc menu` | Open interactive terminal menu explicitly | `skillc menu` |

### Profiles (`-p` / `--profile`)

| Profile | Alias | Target Budget | Behavior |
| :--- | :---: | :---: | :--- |
| `hybrid-fsm` | `fsm` | `<= 85` frontmatter tokens | Default FSM + XML package. Offloads tables `>= 20` lines. |
| `small-model` | `small` | `<= 80` frontmatter tokens | Adds decision tables and JSON schema blocks. Keeps inline rules. |
| `compact` | `compact` | `<= 75` frontmatter tokens | Aggressive offload at `12` lines (`<= 4` bullets per state). |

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

---

## 8. Reference Manuals

- Compiler & validator specification: [`docs/spec.md`](docs/spec.md)
- Format & benchmark research report: [`docs/research_report.md`](docs/research_report.md)
