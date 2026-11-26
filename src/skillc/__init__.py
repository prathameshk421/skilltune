"""FSM-Verified Hybrid Skill Compiler."""

from __future__ import annotations

from skillc.compiler import compile_skill, diff_skills, validate_output
from skillc.discovery import auto_discover_workspace_skills, discover_skills
from skillc.linter import lint_skill
from skillc.scaffold import init_skill, install_agent_skill
from skillc.security import audit_skill

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "audit_skill",
    "auto_discover_workspace_skills",
    "compile_skill",
    "diff_skills",
    "discover_skills",
    "init_skill",
    "install_agent_skill",
    "lint_skill",
    "validate_output",
]
