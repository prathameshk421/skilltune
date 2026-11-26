# Changelog

All notable changes to SkillTune (`skilltune`, formerly `skillc`) are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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
