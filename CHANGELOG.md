# Changelog

All notable changes to SkillTune (`skilltune`, formerly `skillc`) are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.0] - 2026-11-26

### Added
- Selectable output formats via `-F` / `--format` across CLI, API (`OutputFormat`), and interactive wizard: `hybrid-fsm` (default), `markdown`, `xml`, and `yaml-fsm`.
- Format-aware security boundary detection in parser, linter, and security auditor so all four output formats pass `skilltune check` with zero false positives.
- SVG brand kit (`docs/assets/logo.svg`, `docs/assets/banner-dark.svg`, `docs/assets/banner-light.svg`) with automatic light/dark `<picture>` header in `README.md`.
- Real-life runnable 3-project benchmark suite (`evals/real_projects.py`, `tests/test_real_projects.py`) grading live `pytest`, `bun build` + `bun run` concurrency/auth/render probes, and Python FastMCP/XML checks across `raw_md`, `compiled_md`, and `compiled_hybrid`.

### Fixed
- Preserved single-hop local companion `.md` links (`./reference/*.md`, `rules/*.md`, etc.) inline in `SKILL.md` instead of double-offloading index sections behind a second hop, and rebased relative links when large sections are offloaded.
- Prevented short, high-density implementation subsections (such as tool schema/annotation lists) from being stripped by line-count offloading alone.

## [0.2.0] - 2026-11-26

### Changed
- Renamed project, Python package (`src/skilltune/`), CLI entrypoint (`skilltune`), zipapp archive (`skilltune.pyz`), agent skill target (`.claude/skills/skilltune`), and CI/Release workflows from `skillc` to **SkillTune** (`skilltune`), keeping backwards-compatible detection for legacy `scripts/skillc_validate.py` outputs.

### Added
- Offline 3-task wild-skill A/B evaluation harness (`evals/wild_rubrics.py`, `evals/wild_runner.py`) plus unit and regression coverage across real-world skills.

### Fixed
- Empty-core frontmatter trigger compression, nested `references/` relative path-traversal checks, operator/prose filtering in replacement rules, and parent context for elliptical sub-bullets.
- Multi-H1 workflow phase unwrapping, fenced `scripts/` invocation preservation inside short sections, dense `references/` overflow capping, and copying companion asset directories (`reference/`, `rules/`, `lib/`, `docs/`, `guides/`, `examples/`, `templates/`, `assets/`, `schemas/`).

## [0.1.0] - 2026-11-26

### Added
- Zero-dependency Python 3.10+ compiler turning prose `SKILL.md` skills into FSM-Verified Hybrid packages (`SKILL.md`, `references/*.md`, and generated `scripts/validate.py`).
- Multi-archetype Mermaid FSM synthesis (`hybrid-fsm`, `small-model`, and `compact` profiles) with reachability validation and non-offloaded rule retention.
- Static security auditor scanning symlinks, path traversal, Trojan Unicode characters, prompt-injection boundaries, Python AST (with import aliases and PEP 701 fallback), shell scripts, YAML constructor tags, credentials, and PII.
- Automatic exclusion of runtime state and personal files (`profile.md`, `history.md`, `.env*`, `state/`, `.venv/`) during compilation.
- Zero-flag CLI shorthand (`skillc <path>`), multi-skill folder batch execution, unified `skillc check`, starter scaffolding (`skillc init`), coding-agent integration (`skillc install-skill`), interactive wizard (`skillc menu`), and `--version`.
- Standalone executable zipapp builder (`scripts/build_zipapp.py`) and offline A/B benchmark evaluation suite (`evals/`).
