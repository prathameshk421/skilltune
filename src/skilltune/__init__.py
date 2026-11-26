"""SkillTune: FSM-Verified Hybrid Skill Compiler."""

from __future__ import annotations

from skilltune.compiler import compile_skill, diff_skills, validate_output
from skilltune.discovery import auto_discover_workspace_skills, discover_skills
from skilltune.linter import lint_skill
from skilltune.models import OutputFormat, Profile
from skilltune.scaffold import init_skill, install_agent_skill
from skilltune.security import audit_skill

__version__ = "0.3.0"

__all__ = [
    "OutputFormat",
    "Profile",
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
