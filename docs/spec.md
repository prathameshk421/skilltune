# SkillTune (`skilltune`) Compiler & Package Specification

`skilltune` (SkillTune) is a zero-runtime-dependency Python 3.10+ compiler, structural linter, and static security auditor that compiles prose-heavy `SKILL.md` skills into **FSM-Verified Hybrid Skill Packages**.

---

## 1. Compilation Pipeline

Every invocation of `compile_skill(source, dest, profile=...)` executes a deterministic 9-stage pipeline without mutating the source skill directory:

1. **Containment & Entry Resolution (`security.resolve_skill_entry`, `security.validate_output_dir`):** Validates the entry file/directory, blocks in-place or overlapping source/destination roots, rejects escaping symlinks, and refuses non-empty output directories unless `--force` is supplied.
2. **Safe Frontmatter Parsing (`frontmatter.parse_frontmatter`):** Strips UTF-8 BOM, normalizes line endings, rejects dangerous YAML constructor tags (`!!python/`, `!!binary`, `!!js/`, `!!ruby/`, `!!perl/`, `!!php/`, `!!map`, `!!omap`, `!!pairs`, `!!set`) via plain-text scanning, and extracts `Frontmatter`.
3. **Markdown & Structural Parsing (`parser.parse_markdown`):** Separates headings, lists, blockquotes, fenced code blocks, pipe tables, and non-HTML structural XML contracts (`<security_boundary>`, `<workflow_fsm>`, `<state>`, `<decision_rules>`, `<constraints>`, `<output_schema>`, `<verification_gate>`). Standard inline/void HTML tags (`<details>`, `<summary>`, `<div>`, `<strong>`, etc.) remain safe paragraph text.
4. **Domain & Constraint Analysis (`analyzer.analyze_skill`, `analyzer.extract_constraints`):** Builds the typed `SkillIR`: classifies untrusted input surfaces, extracts explicit security rules, parses numbered precedence/decision rules, detects output schemas/JSON contracts/table columns, collects forbidden terms/phrases and ASD-STE100 replacements, captures safe external verification scripts (`scripts/*.py`, rejecting `-c`/`-m` and shell metacharacters), and excludes runtime state/PII files (`profile.md`, `history.md`, `.env*`, `.venv/`, `state/`, `.git/`, `*.pdf`, `*.key`, `*.sqlite`).
5. **Pre-Compilation Security Audit (`security.audit_skill`):** Audits `.md`, `.txt`, `.py`, `.sh`, `.yaml`, and `.yml` files for escaping symlinks, invisible/bidi Trojan Unicode characters, dangerous shell commands, hardcoded credentials, instruction-override injections, unsafe YAML tags, unsafe Python AST primitives (including aliased/from-imported `eval`, `exec`, `os.system`, `subprocess(..., shell=True)`, `pickle`/`marshal`/`shelve`, non-`SafeLoader` `yaml.load`, dynamic `importlib.import_module`), and host Python syntax compatibility.
6. **Optimization & FSM Synthesis (`optimizer.optimize_ir`, `fsm.synthesize_fsm`):** Compresses frontmatter descriptions within token budgets while keeping trigger phrases intact, offloads oversized tables and secondary prose sections into collision-free `references/*.md` files, synthesizes a reachable Mermaid flowchart FSM matching the skill's archetype, and retains non-offloaded core rules inline up to 18 grouped state bullets.
7. **Emission & Validator Generation (`emitter.emit_skill_markdown`, `validator_gen.generate_validator_script`):** Emits clean XML + Mermaid hybrid Markdown (`SKILL.md`) and writes a standalone, stdlib-only closed-loop validator (`scripts/validate.py`, or `scripts/skilltune_validate.py` if `scripts/validate.py` already exists in source).
8. **Post-Compilation Verification (`linter.lint_skill`, `security.audit_skill`, `compiler.diff_skills`):** Verifies the emitted package end-to-end: Mermaid FSM reachability/escaping, XML tag closure, security boundary coverage, broken relative links, constraint preservation ratio, token/instruction deltas, and static security cleanliness.

---

## 2. Typed Intermediate Representation (`SkillIR`)

Defined in [`src/skilltune/models.py`](../src/skilltune/models.py):

- **`Frontmatter`**: `name`, `description`, `extra`, `raw_text`, `had_frontmatter`.
- **`Section`**: `level`, `title`, `slug`, `start_line`, `end_line`, `blocks` (`ParagraphBlock`, `ListBlock`, `CodeBlock`, `TableBlock`, `BlockquoteBlock`, `XmlBlock`), `children`, `role` (`workflow`, `vetting`, `security`, `intake`, `modes`, `decision_rules`, `output_format`, `verification`, `appendix`), `raw_text`.
- **`FSMGraph` / `FSMNode` / `FSMEdge`**: directed graph (`direction="TD"`) with typed nodes (`start`, `decision`, `action`, `terminal`), `state_bullets`, `source_section`, and `ref_pointers`.
- **`DecisionRule`**: ordered precedence rows (`order`, `name`, `condition`, `action`, `priority`, `tie_breaker`).
- **`ConstraintSpec`**:
  - Structural: `forbid_h1`, `exact_h2_headers`, `required_sections`, `required_table_columns`
  - Lexical & style: `forbidden_words`, `word_replacements`, `forbidden_substrings`, `forbid_em_dash`, `draft_forbid_em_dash`, `max_em_dashes`, `forbid_cli_flags`, `check_forbidden_in_code`
  - JSON contract: `require_single_json_block`, `json_required_keys`, `json_nested_keys`, `json_sorted_list_fields`
  - Length budgets: `max_words`, `draft_max_words`, `draft_max_chars`, `draft_max_sentence_words`
  - Verification hook: `existing_validators`
- **`OffloadedReference`**: `filename`, `title`, `summary`, `content`, `source_section`, `tokens_saved`.

---

## 3. Compilation Profiles & FSM Archetypes

### Profiles (`models.Profile`)

| Profile | Description Budget | Offload Threshold | Intended Target |
| :--- | :---: | :---: | :--- |
| `hybrid-fsm` | `<= 85` tokens | `20` lines / `260` tokens | Balanced default across frontier & mid-tier models |
| `small-model` | `<= 80` tokens | `20` lines / `260` tokens | Adds explicit `<decision_rules>` Markdown table, `<json_contract>` block, and inline examples |
| `compact` | `<= 75` tokens | `12` lines / `160` tokens | Aggressive offloading (`<= 4` bullets per state) for tight context budgets |

### FSM Archetypes (`fsm.synthesize_fsm`)

1. **Precedence Decision Tree (`D1 -> D2 -> ... -> AGG -> EMIT -> VERIFY -> DONE`):** Used when `>= 3` numbered classification/routing rules exist without a multi-phase procedural wrapper.
2. **Multi-Mode Router (`START -> ROUTE -> M1..Mk -> APPLY_RULES -> VERIFY -> DONE`):** Used when the skill defines `Mode A` / `Mode B` / workflow modes alongside global non-mode rule sections (`APPLY_RULES`).
3. **Multi-Phase Playbook (`START -> [ROUTE -> STANDALONE] -> S1..Sn -> EMIT -> VERIFY -> DONE`):** Used for ordered pipeline skills with optional standalone fast-path checks.

Every emitted Mermaid block undergoes `fsm.validate_mermaid_fsm()`: validates non-empty flowchart header, edge syntax (`-->` / `-->|label|`), quoted/escaped node labels (`"`), reachability from `START`, and absence of orphaned nodes.

---

## 4. Closed-Loop Validator (`scripts/validate.py`)

Generated by `validator_gen.generate_validator_script()` using Python stdlib modules only (`argparse`, `difflib`, `json`, `re`, `sys`, `pathlib`):

- **Injection-Safe Configuration:** Serializes `ConstraintSpec` via `repr(json.dumps(spec_dict, ensure_ascii=True, sort_keys=True))` loaded via `json.loads(__SPEC_JSON__)`—no string interpolation into executable Python expressions or AST nodes.
- **Modes (`--mode full|draft`):**
  - `full`: validates H1 prohibition, exact ordered H2 headers or required sections, Markdown table headers, single fenced ````json` schema/nested-keys/ascending-sort checks, word limits (`--max-words`), banned words (with STE replacement hints), banned substrings, em-dash limits, and raw CLI flags (`--flag`).
  - `draft`: checks draft block word counts (`--max-words`), connection-note character budgets (`--max-chars`), sentence lengths, draft em-dash bans, banned words, and banned substrings.
- **Fence & LaTeX Handling:** Document fences (`latex`, `tex`, `markdown`, `md`, `text`, `txt`) are scanned rather than skipped as code snippets. When `\begin{document}` is present, `%` comments, preamble macros, and post-`\end{document}` notes (such as `## Gap Notes`) are excluded from body style checks while structural heading checks remain active.

---

## 5. Security Model & Guardrails

- **No Dynamic Code Evaluation:** Neither `skilltune` nor generated `scripts/validate.py` uses `eval()`, `exec()`, `pickle`, `yaml.load()`, or `subprocess(..., shell=True)`. Validators run via `python3 -I <validator> <output> --json` with explicit timeouts.
- **Strict Path Containment (`ensure_within_root`):** Every resolved path is checked against its skill root via `Path.resolve().relative_to(root.resolve())`. Relative links escaping root raise `SEC_PATH_TRAVERSAL`; symlinks escaping root raise `SEC_SYMLINK_ESCAPE`. Ignored runtime directories (`.venv/`, `node_modules/`, `state/`, `.git/`, `__pycache__/`) are excluded before copying assets.
- **Reference Collision Prevention:** Existing files under `references/` reserve their normalized slugs in `_collect_offloads()` and for overflow output templates so compiled packages never overwrite author-provided reference guides.
- **Python 3.12+ / PEP 701 Fallback:** If host `ast.parse()` raises `SyntaxError` on a newer system `python3` script (e.g., PEP 701 nested quotes), `security._scan_python_ast()` checks syntax with system `python3 -I -m py_compile` in a temporary bytecode path and runs `_scan_python_fallback()`.

---

## 6. Diagnostic Code Reference

### Linter Codes (`src/skilltune/linter.py`, `src/skilltune/fsm.py`)

| Code | Severity | Meaning |
| :--- | :---: | :--- |
| `LINT_INVALID_FRONTMATTER` | Critical | Unsafe YAML constructor tags in frontmatter |
| `LINT_MISSING_FRONTMATTER` | High | Missing `SKILL.md` YAML frontmatter block |
| `LINT_FRONTMATTER_BLOAT` | High / Medium | Frontmatter exceeds strict or target token limit |
| `LINT_TOKEN_BLOAT` | High / Medium | Uncompressed `SKILL.md` exceeds size budget without offloading |
| `LINT_IFSCALE_DENSITY` | High / Medium | Excess instruction count in a single prompt document |
| `LINT_UNCLOSED_XML` | High | Unmatched opening structural XML tag |
| `LINT_MISSING_SECURITY_BOUNDARY` | High | Untrusted input surface mentioned without `<security_boundary>` |
| `LINT_STATE_MISMATCH` | High | FSM node references missing `<state id="...">` or orphan `<state>` |
| `LINT_SCHEMA_INCOMPLETE` | High | Output contract or JSON keys omitted inside `<output_schema>` |
| `LINT_PARTIAL_CHECKLIST` | High | Static preflight checklist artifact without executable verification gate |
| `LINT_PROSE_LOGIC_UNVERIFIED` | Medium | Rule/math/vetting logic exists without `scripts/` verification gate |
| `LINT_BLOAT_TABLE` | Medium | Oversized table (`>= 6` rows) inlined in `SKILL.md` |
| `LINT_BROKEN_LINK` | High | Local Markdown link or `scripts/` invocation target does not exist |
| `LINT_MERMAID_SYNTAX` | High | Malformed Mermaid block, unquoted label, or broken edge syntax |
| `LINT_FSM_ORPHAN_NODE` | High | FSM node unreachable from `START` |

### Security Codes (`src/skilltune/security.py`)

| Code | Severity | Meaning |
| :--- | :---: | :--- |
| `SEC_SYMLINK_ESCAPE` | Critical | Symlink resolves outside package root |
| `SEC_TROJAN_UNICODE` | Critical | Invisible zero-width, bidi control, or Unicode tag characters |
| `SEC_HARDCODED_SECRET` | Critical | AWS/GitHub/API key or PEM private key literal in skill files |
| `SEC_UNSAFE_YAML` | Critical | Dangerous YAML constructor tag (`!!python/`, `!!binary`, etc.) |
| `SEC_PY_EVAL_EXEC` | Critical | Dynamic `eval`, `exec`, `compile`, or `__import__` call |
| `SEC_PY_UNSAFE_DESER` | Critical | Unsafe `pickle`/`cPickle`/`marshal`/`shelve`/`yaml.load` usage |
| `SEC_PY_SHELL_TRUE` | High | `os.system`/`os.popen` or `subprocess.*(..., shell=True)` |
| `SEC_PY_SYNTAX_ERROR` | High | Python script fails AST compilation and host syntax check |
| `SEC_DANGEROUS_SHELL` | Critical / High | Destructive shell command, pipe-to-shell, or world-writable `chmod 777` |
| `SEC_PROMPT_INJECTION` | High | Embedded instruction-override string outside `<security_boundary>` |
| `SEC_NO_BOUNDARY` | High | External untrusted data referenced without `<security_boundary>` |
| `SEC_PATH_TRAVERSAL` | High | Relative Markdown link escapes package root |
| `SEC_READ_ERROR` | High | File exceeds 5 MiB limit, cannot be read safely, or escapes root |
| `SEC_PY_DYNAMIC_IMPORT` | Medium | Non-constant `importlib.import_module()` argument |
| `SEC_PII_EXPOSURE` | Medium | Phone number, personal home path, or non-generic personal email |
| `SEC_PY_NO_TIMEOUT` | Low | `subprocess.run()` omits explicit `timeout=` |
| `SEC_PY_VERSION_COMPAT` | Info | Script requires Python 3.12+ syntax on older host parser |

---

## 7. CLI & Developer Experience Surface

`skilltune` supports both full subcommands and zero-flag shorthand (`src/skilltune/cli.py`, `src/skilltune/discovery.py`, `src/skilltune/scaffold.py`, `src/skilltune/wizard.py`):

- **Interactive Wizard (`skilltune` / `skilltune menu`):** When invoked bare on a TTY, scans the workspace for `SKILL.md` packages and presents numbered actions to compile, check, initialize, install agent instructions, or validate outputs. In non-TTY contexts, prints a concise quick-start summary and exits `0`.
- **Zero-Flag Shorthand (`skilltune <path> [-p small|fsm|compact]`):** Treats any leading non-flag argument outside the known subcommand set as the `compile` source. When `-o` is omitted, compiles to sibling `<name>.compiled`, refreshing automatically only if `is_prior_skilltune_output()` confirms the target holds prior `skilltune` packages.
- **Multi-Skill Batch Discovery (`discover_skills`):** When `compile`, `check`, `lint`, or `audit` receives a parent folder containing child skill directories (skipping runtime dirs, escaping symlinks, and `*.compiled` outputs), processes all child packages together.
- **Starter Scaffolding (`skilltune init [path]`):** Emits an ASD-STE100 hybrid `SKILL.md` paired with an executable `scripts/validate.py` passing `lint_skill()` (`0` errors, `0` warnings) and `audit_skill()` (`0` findings).
- **Agent Integration (`skilltune install-skill`):** Installs `skilltune` itself as a verified skill package under `.claude/skills/skilltune`, `.codex/skills/skilltune`, `.agents/skills/skilltune`, `~/.claude/skills/skilltune` (`--global`), or a custom `-o` path.
