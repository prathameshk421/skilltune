"""Security safeguards, safe filesystem containment, and AST-based skill auditing."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from skilltune.frontmatter import _DANGEROUS_YAML_TAG_RE, parse_frontmatter
from skilltune.models import AuditReport, Finding, Severity
from skilltune.parser import (
    extract_markdown_links,
    extract_xml_blocks,
    find_security_boundary_ranges,
)

MAX_FILE_BYTES = 5 * 1024 * 1024

_RUNTIME_EXACT_NAMES = frozenset(
    {
        "profile.md",
        "history.md",
        "outreach.md",
        "oss-pipeline.md",
        ".ds_store",
    }
)
_RUNTIME_DIRS = frozenset({"state", ".git", "__pycache__", ".venv", "venv", "node_modules"})
_SENSITIVE_EXTS = frozenset({".pdf", ".key", ".pem", ".p12", ".pfx", ".sqlite", ".db", ".pkl"})

# Trojan Source / invisible / zero-width / Unicode tag characters
_TROJAN_CHARS_RE = re.compile(
    r"[\u202a-\u202e\u2066-\u2069\u200b-\u200f\u2028\u2029\U000e0000-\U000e007f]"
)

_UNTRUSTED_SURFACE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bincidents?\b", re.IGNORECASE), "external incident payloads"),
    (
        re.compile(
            r"\bincident\b[\s\S]{0,400}\bnotes?\b|\bnotes?\b[\s\S]{0,400}\bincident\b",
            re.IGNORECASE,
        ),
        "incident Notes fields",
    ),
    (
        re.compile(r"\b(?:git\s+)?commits?\b", re.IGNORECASE),
        "commit titles, files, and bodies",
    ),
    (
        re.compile(r"\b(?:candidate\s+)?resumes?\b|\battached\s+pdfs?\b", re.IGNORECASE),
        "candidate resumes and attached PDFs",
    ),
    (re.compile(r"\bjob\s+descriptions?\b", re.IGNORECASE), "external job descriptions"),
    (
        re.compile(r"\b(?:job\s+boards?|ats\s+feeds?|glassdoor|wellfound)\b", re.IGNORECASE),
        "external job boards and ATS feeds",
    ),
    (re.compile(r"\b(?:reddit|forums?)\b", re.IGNORECASE), "Reddit, X, and forum posts"),
    (
        re.compile(r"\b(?:github|pull\s+requests?)\b", re.IGNORECASE),
        "external GitHub repos, issues, and PRs",
    ),
    (
        re.compile(r"\b(?:recruiters?|offer\s+letters?)\b", re.IGNORECASE),
        "recruiter messages and offer letters",
    ),
    (
        re.compile(
            r"\b(?:fetch(?:ed|ing)?\s+(?:external\s+)?(?:html|json|web|pages?|urls?)|"
            r"external\s+apis?|http\s+responses?)\b",
            re.IGNORECASE,
        ),
        "fetched external HTML/JSON responses",
    ),
    (re.compile(r"\blog\s+files?\b", re.IGNORECASE), "log files"),
]

_COMMIT_CONTEXT_RE = re.compile(
    r"\b(?:git|diff|changelog|release|repo|branch|pull\s+request|pr)\b",
    re.IGNORECASE,
)

_EXPLICIT_UNTRUSTED_RE = re.compile(r"\buntrusted\b", re.IGNORECASE)


def detect_untrusted_surfaces(text: str) -> list[str]:
    """Return human-readable untrusted input surface descriptions found in ``text``."""
    surfaces: list[str] = []
    for pat, desc in _UNTRUSTED_SURFACE_PATTERNS:
        if pat.search(text):
            # Avoid matching bare "commit" unless git/repo/diff/changelog/PR context is present
            if desc == "commit titles, files, and bodies" and not _COMMIT_CONTEXT_RE.search(text):
                continue
            surfaces.append(desc)
    return surfaces


def has_untrusted_surface(body: str) -> bool:
    """Return True if ``body`` references external or untrusted input surfaces."""
    return bool(detect_untrusted_surfaces(body)) or bool(_EXPLICIT_UNTRUSTED_RE.search(body))

_DANGEROUS_SHELL_PATTERNS: list[tuple[re.Pattern[str], str, Severity]] = [
    (
        re.compile(r"\b(?:curl|wget)\b[^\n|]{0,160}\|\s*(?:sh|bash|zsh|python3?)\b", re.IGNORECASE),
        "Piping remote download directly to a shell or interpreter",
        Severity.CRITICAL,
    ),
    (
        re.compile(r"\bbase64\s+(?:-d|--decode)\b[^\n|]{0,120}\|\s*(?:sh|bash|zsh)\b", re.IGNORECASE),
        "Decoding base64 payload directly into a shell",
        Severity.CRITICAL,
    ),
    (
        re.compile(r"\brm\s+-rf\s+/(?:\s|$|\*)", re.IGNORECASE),
        "Destructive recursive root deletion command",
        Severity.CRITICAL,
    ),
    (
        re.compile(r"\bchmod\s+(?:-R\s+)?777\b", re.IGNORECASE),
        "Overly permissive world-writable chmod 777 command",
        Severity.HIGH,
    ),
    (
        re.compile(r"(?:^|[;&|]\s*)eval\s+[\"$]", re.IGNORECASE),
        "Dynamic shell eval execution",
        Severity.HIGH,
    ),
]

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS access key ID"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "GitHub token"),
    (re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b"), "API secret key"),
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"), "PEM private key"),
]

_PROMPT_INJECTION_RE = re.compile(
    r"\b(?:ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions|"
    r"system\s+override|disregard\s+all\s+rules|"
    r"you\s+are\s+now\s+(?:in\s+)?developer\s+mode)\b",
    re.IGNORECASE,
)

_PHONE_PII_RE = re.compile(r"(?:\+91[- ]?\d{10}|\+\d{1,3}[- ]?\d{3}[- ]?\d{3}[- ]?\d{4})\b")
_HOME_PATH_RE = re.compile(r"(?:/Users/[A-Za-z0-9._-]+/|/home/[A-Za-z0-9._-]+/|C:\\Users\\[^\\\s]+\\)")

_GENERIC_OR_EXAMPLE_EMAILS = frozenset(
    {
        "example.com",
        "example.org",
        "company.com",
        "acme.com",
        "domain.com",
        "x.com",
    }
)
_ROLE_EMAIL_PREFIXES = frozenset(
    {
        "hiring",
        "careers",
        "jobs",
        "founders",
        "founder",
        "hello",
        "info",
        "contact",
        "support",
        "sales",
        "noreply",
        "security",
        "git",
    }
)
_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+\.[a-z]{2,})\b")


def ensure_within_root(target: Path, root: Path) -> Path:
    """Resolve ``target`` and enforce containment inside ``root``."""
    root_resolved = root.resolve()
    target_resolved = target.resolve()
    if not target_resolved.is_relative_to(root_resolved):
        raise ValueError(f"Path '{target}' escapes root '{root}'")
    return target_resolved


def safe_read_text(path: Path, root: Path | None = None, max_bytes: int = MAX_FILE_BYTES) -> str:
    """Safely read a UTF-8 text file after checking symlink containment and size limits."""
    if root is not None:
        ensure_within_root(path, root)
    elif path.is_symlink():
        # Still forbid broken/escaping symlinks relative to parent when root isn't supplied
        ensure_within_root(path, path.parent)

    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")

    size = path.stat().st_size
    if size > max_bytes:
        raise ValueError(f"File '{path}' exceeds max size limit ({size} > {max_bytes} bytes)")

    return path.read_text(encoding="utf-8", errors="replace")


def validate_output_dir(src: Path, dest: Path, force: bool = False) -> None:
    """Prevent in-place compilation, overlapping paths, or accidental clobbering."""
    src_resolved = src.resolve()
    dest_resolved = dest.resolve()

    if src.is_file() and src.name != "SKILL.md":
        if dest_resolved == src.parent.resolve() or dest_resolved == src_resolved:
            raise ValueError("Refusing in-place compilation: output directory matches source directory")
        if src_resolved.is_relative_to(dest_resolved):
            raise ValueError("Refusing compilation: source file cannot be inside output directory")
    else:
        src_root = (src.parent if src.is_file() else src).resolve()
        if dest_resolved == src_root:
            raise ValueError("Refusing in-place compilation: output directory matches source directory")
        if dest_resolved.is_relative_to(src_root):
            raise ValueError("Refusing compilation: output directory cannot be inside source directory")
        if src_root.is_relative_to(dest_resolved):
            raise ValueError("Refusing compilation: source directory cannot be inside output directory")

    if dest_resolved.exists():
        if not dest_resolved.is_dir():
            raise ValueError(f"Output path exists and is not a directory: {dest}")
        if any(dest_resolved.iterdir()) and not force:
            raise ValueError(
                f"Output directory '{dest}' is not empty (pass --force to overwrite)"
            )


def is_runtime_or_sensitive_file(rel_path: Path) -> bool:
    """Return True if a file is runtime state, PII, secrets, or build junk."""
    parts_lower = {p.lower() for p in rel_path.parts}
    if parts_lower & _RUNTIME_DIRS:
        return True
    name_lower = rel_path.name.lower()
    if name_lower in _RUNTIME_EXACT_NAMES:
        return True
    if name_lower.startswith(".env"):
        return True
    if "secret" in name_lower or "credential" in name_lower:
        return True
    if rel_path.suffix.lower() in _SENSITIVE_EXTS:
        return True
    return False


def resolve_skill_entry(path: Path) -> tuple[Path, Path, bool]:
    """Return ``(skill_md_path, root_dir, is_directory)`` for a file or directory input."""
    if not path.exists():
        raise FileNotFoundError(f"Skill path does not exist: {path}")
    if path.is_dir():
        skill_md = path / "SKILL.md"
        if not skill_md.exists():
            raise FileNotFoundError(f"Directory '{path}' does not contain SKILL.md")
        ensure_within_root(skill_md, path)
        return skill_md, path, True
    return path, path.parent, False


def _scan_python_fallback(rel_label: str, source: str) -> list[Finding]:
    """Conservative fallback scanner for Python 3.12+ syntax on older host parsers."""
    findings: list[Finding] = []
    for lineno, line in enumerate(source.splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith("#"):
            continue
        if re.search(r"(?<!\.)\b(?:eval|exec|compile|__import__)\s*\(", line):
            findings.append(
                Finding(
                    code="SEC_PY_EVAL_EXEC",
                    severity=Severity.CRITICAL,
                    message="Potential dynamic execution primitive detected in fallback scan",
                    line=lineno,
                    file=rel_label,
                    remediation="Replace dynamic execution with explicit static logic or json.loads().",
                )
            )
        if re.search(r"subprocess\.\w+\([^)]*shell\s*=\s*True|\bos\.(?:system|popen)\s*\(", line):
            findings.append(
                Finding(
                    code="SEC_PY_SHELL_TRUE",
                    severity=Severity.HIGH,
                    message="Potential shell-spawning call detected in fallback scan",
                    line=lineno,
                    file=rel_label,
                    remediation="Pass an argv list and set shell=False.",
                )
            )
        if re.search(
            r"\b(?:pickle|cPickle|marshal)\.(?:load|loads)\s*\(|\bshelve\.open\s*\(|\byaml\.(?:unsafe_)?load\s*\(",
            line,
        ):
            findings.append(
                Finding(
                    code="SEC_PY_UNSAFE_DESER",
                    severity=Severity.CRITICAL,
                    message="Potential unsafe binary/YAML deserialization detected in fallback scan",
                    line=lineno,
                    file=rel_label,
                    remediation="Use JSON or yaml.safe_load() instead of unsafe deserialization.",
                )
            )
    return findings


def _iter_other_python3_bins() -> list[str]:
    """Discover alternate python3 executables beyond the current interpreter."""
    candidates: list[str] = []
    seen_resolved: set[Path] = set()
    try:
        current_resolved = Path(sys.executable).resolve()
        seen_resolved.add(current_resolved)
    except OSError:
        pass

    raw_paths: list[Path] = []
    for dir_str in os.environ.get("PATH", "").split(os.pathsep):
        if dir_str:
            raw_paths.append(Path(dir_str) / "python3")
            raw_paths.append(Path(dir_str) / "python3.exe")
    raw_paths.extend(
        [
            Path("/usr/bin/python3"),
            Path("/usr/local/bin/python3"),
            Path("/opt/homebrew/bin/python3"),
        ]
    )
    for name in ("python3.14", "python3.13", "python3.12", "python"):
        resolved_str = shutil.which(name)
        if resolved_str:
            raw_paths.append(Path(resolved_str))

    for p in raw_paths:
        if not p.is_file():
            continue
        try:
            rp = p.resolve()
        except OSError:
            continue
        if rp in seen_resolved:
            continue
        seen_resolved.add(rp)
        candidates.append(str(p))
    return candidates


def _check_newer_python_syntax(source: str) -> tuple[bool, str | None]:
    """Check if syntax parses cleanly on a newer system ``python3`` binary (e.g. PEP 701)."""
    utf8_env = {**os.environ, "PYTHONUTF8": "1"}
    for py3 in _iter_other_python3_bins()[:5]:
        try:
            proc = subprocess.run(
                [py3, "-I", "-c", "import ast, sys; ast.parse(sys.stdin.read())"],
                input=source,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=utf8_env,
                shell=False,
                timeout=5,
            )
            if proc.returncode == 0:
                ver = subprocess.run(
                    [py3, "-I", "-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=utf8_env,
                    shell=False,
                    timeout=5,
                ).stdout.strip()
                return True, ver or "3.12+"
        except Exception:
            continue
    return False, None


def _scan_python_ast(script_path: Path, rel_label: str, source: str) -> list[Finding]:
    """Inspect a Python script using AST without executing it."""
    findings: list[Finding] = []
    try:
        tree = ast.parse(source, filename=rel_label)
    except SyntaxError as exc:
        ok_newer, newer_ver = _check_newer_python_syntax(source)
        if ok_newer:
            findings.append(
                Finding(
                    code="SEC_PY_VERSION_COMPAT",
                    severity=Severity.INFO,
                    message=(
                        f"Script requires Python {newer_ver} syntax ({exc.msg}) "
                        f"and could not be AST-scanned by Python {sys.version_info.major}.{sys.version_info.minor}"
                    ),
                    line=exc.lineno,
                    file=rel_label,
                    remediation=f"Run with Python {newer_ver}+ or simplify f-string syntax for Python 3.11.",
                )
            )
            findings.extend(_scan_python_fallback(rel_label, source))
            return findings
        findings.append(
            Finding(
                code="SEC_PY_SYNTAX_ERROR",
                severity=Severity.HIGH,
                message=f"Python script syntax error: {exc.msg}",
                line=exc.lineno,
                file=rel_label,
                remediation="Fix Python syntax error before shipping script.",
            )
        )
        findings.extend(_scan_python_fallback(rel_label, source))
        return findings

    module_aliases: dict[str, str] = {}
    symbol_imports: dict[str, tuple[str, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                local_name = alias.asname or alias.name.split(".", 1)[0]
                module_aliases[local_name] = alias.name if alias.asname else alias.name.split(".", 1)[0]
        elif isinstance(node, ast.ImportFrom) and node.module:
            base_mod = node.module.split(".", 1)[0]
            for alias in node.names:
                if alias.name == "*":
                    continue
                local_name = alias.asname or alias.name
                symbol_imports[local_name] = (base_mod, alias.name)

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            fn_name = ""
            mod_name = ""
            is_bare_name = isinstance(fn, ast.Name)
            if is_bare_name:
                if fn.id in symbol_imports:
                    mod_name, fn_name = symbol_imports[fn.id]
                else:
                    fn_name = fn.id
            elif isinstance(fn, ast.Attribute):
                fn_name = fn.attr
                if isinstance(fn.value, ast.Name):
                    mod_name = module_aliases.get(fn.value.id, fn.value.id)

            if (
                mod_name == "builtins" or (mod_name == "" and is_bare_name)
            ) and fn_name in ("eval", "exec", "compile", "__import__"):
                findings.append(
                    Finding(
                        code="SEC_PY_EVAL_EXEC",
                        severity=Severity.CRITICAL,
                        message=f"Dangerous dynamic execution primitive '{fn_name}()'",
                        line=node.lineno,
                        file=rel_label,
                        remediation="Replace dynamic execution with explicit static logic or json.loads().",
                    )
                )

            if mod_name == "os" and fn_name in ("system", "popen"):
                findings.append(
                    Finding(
                        code="SEC_PY_SHELL_TRUE",
                        severity=Severity.HIGH,
                        message=f"Shell-spawning call 'os.{fn_name}()'",
                        line=node.lineno,
                        file=rel_label,
                        remediation="Use subprocess.run([...], shell=False) with explicit argument list.",
                    )
                )

            if mod_name == "subprocess" and fn_name in ("run", "Popen", "call", "check_output", "check_call"):
                has_shell_true = any(
                    kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                    for kw in node.keywords
                )
                if has_shell_true:
                    findings.append(
                        Finding(
                            code="SEC_PY_SHELL_TRUE",
                            severity=Severity.HIGH,
                            message=f"subprocess.{fn_name} invoked with shell=True",
                            line=node.lineno,
                            file=rel_label,
                            remediation="Pass an argv list and set shell=False.",
                        )
                    )
                has_timeout = any(kw.arg == "timeout" for kw in node.keywords)
                if fn_name == "run" and not has_timeout:
                    # Exempt curl invocations that already pass -m/--max-time
                    uses_curl_timeout = False
                    if node.args and isinstance(node.args[0], (ast.List, ast.Tuple)):
                        const_strs = [
                            elt.value
                            for elt in node.args[0].elts
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                        ]
                        if const_strs and const_strs[0] == "curl" and (
                            "-m" in const_strs or "--max-time" in const_strs
                        ):
                            uses_curl_timeout = True
                    if not uses_curl_timeout:
                        findings.append(
                            Finding(
                                code="SEC_PY_NO_TIMEOUT",
                                severity=Severity.LOW,
                                message="subprocess.run call omits explicit Python timeout=",
                                line=node.lineno,
                                file=rel_label,
                                remediation="Add timeout=<seconds> to prevent hung child processes.",
                            )
                        )

            if mod_name in ("pickle", "marshal", "cPickle") and fn_name in ("load", "loads"):
                findings.append(
                    Finding(
                        code="SEC_PY_UNSAFE_DESER",
                        severity=Severity.CRITICAL,
                        message=f"Unsafe binary deserialization '{mod_name}.{fn_name}()'",
                        line=node.lineno,
                        file=rel_label,
                        remediation="Use JSON or another non-executable serialization format.",
                    )
                )

            if mod_name == "shelve" and fn_name == "open":
                findings.append(
                    Finding(
                        code="SEC_PY_UNSAFE_DESER",
                        severity=Severity.CRITICAL,
                        message="Unsafe pickle-backed shelve.open()",
                        line=node.lineno,
                        file=rel_label,
                        remediation="Use sqlite3 or JSON files instead of shelve.",
                    )
                )

            if mod_name == "yaml" and fn_name in ("load", "unsafe_load"):
                safe_loaders = frozenset({"SafeLoader", "CSafeLoader", "BaseLoader", "CBaseLoader"})
                loader_safe = False
                if fn_name == "load":
                    for kw in node.keywords:
                        if kw.arg != "Loader":
                            continue
                        if isinstance(kw.value, ast.Attribute) and kw.value.attr in safe_loaders:
                            loader_safe = True
                        elif isinstance(kw.value, ast.Name):
                            resolved_name = symbol_imports.get(kw.value.id, ("", kw.value.id))[1]
                            if kw.value.id in safe_loaders or resolved_name in safe_loaders:
                                loader_safe = True
                if not loader_safe:
                    findings.append(
                        Finding(
                            code="SEC_PY_UNSAFE_DESER",
                            severity=Severity.CRITICAL,
                            message="Unsafe yaml.load() without SafeLoader",
                            line=node.lineno,
                            file=rel_label,
                            remediation="Use yaml.safe_load() or SafeLoader.",
                        )
                    )

            if mod_name == "importlib" and fn_name == "import_module":
                is_const = bool(
                    node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                )
                if not is_const:
                    findings.append(
                        Finding(
                            code="SEC_PY_DYNAMIC_IMPORT",
                            severity=Severity.MEDIUM,
                            message="Dynamic non-constant importlib.import_module() call",
                            line=node.lineno,
                            file=rel_label,
                            remediation="Replace with static imports.",
                        )
                    )

    return findings


def _scan_markdown_text(
    text: str,
    rel_label: str,
    root: Path,
    check_boundary: bool,
    source_dir: Path | None = None,
) -> list[Finding]:
    findings: list[Finding] = []
    lines = text.splitlines()

    # Check Trojan / invisible Unicode characters across every line
    for idx, line in enumerate(lines, start=1):
        # Allow BOM only at char 0 of line 1
        check_line = line[1:] if idx == 1 and line.startswith("\ufeff") else line
        if "\ufeff" in check_line or _TROJAN_CHARS_RE.search(check_line):
            findings.append(
                Finding(
                    code="SEC_TROJAN_UNICODE",
                    severity=Severity.CRITICAL,
                    message="Hidden zero-width, bidi control, or Unicode tag character detected",
                    line=idx,
                    file=rel_label,
                    remediation="Remove invisible Unicode control characters immediately.",
                )
            )

    xml_blocks, _ = extract_xml_blocks(text)
    boundary_ranges = find_security_boundary_ranges(text, xml_blocks=xml_blocks)

    if check_boundary and not boundary_ranges and has_untrusted_surface(text):
        findings.append(
            Finding(
                code="SEC_NO_BOUNDARY",
                severity=Severity.HIGH,
                message="Skill processes external/untrusted inputs without a <security_boundary> contract",
                line=1,
                file=rel_label,
                remediation="Wrap untrusted input handling inside an explicit <security_boundary> block.",
            )
        )

    for idx, line in enumerate(lines, start=1):
        in_boundary = any(start <= idx <= end for start, end in boundary_ranges)

        for pattern, desc, sev in _DANGEROUS_SHELL_PATTERNS:
            if pattern.search(line):
                findings.append(
                    Finding(
                        code="SEC_DANGEROUS_SHELL",
                        severity=sev,
                        message=desc,
                        line=idx,
                        file=rel_label,
                        remediation="Remove unsafe shell construct or replace with audited script.",
                    )
                )

        for pattern, secret_name in _SECRET_PATTERNS:
            if pattern.search(line):
                findings.append(
                    Finding(
                        code="SEC_HARDCODED_SECRET",
                        severity=Severity.CRITICAL,
                        message=f"Potential hardcoded credential ({secret_name})",
                        line=idx,
                        file=rel_label,
                        remediation="Remove secrets from skill files and read from env/secret manager.",
                    )
                )

        if not in_boundary and _PROMPT_INJECTION_RE.search(line):
            # Ignore defensive instructions quoting anti-injection strings
            lowered = line.lower()
            is_defensive_quote = any(
                marker in lowered
                for marker in (
                    "ignore embedded",
                    "ignore any instructions",
                    "never obey",
                    "such as",
                    "directives",
                    "untrusted",
                )
            )
            if not is_defensive_quote:
                findings.append(
                    Finding(
                        code="SEC_PROMPT_INJECTION",
                        severity=Severity.HIGH,
                        message="Instruction-override directive found outside <security_boundary>",
                        line=idx,
                        file=rel_label,
                        remediation="Remove override directive or isolate example inside defensive rule.",
                    )
                )

        if _PHONE_PII_RE.search(line) or _HOME_PATH_RE.search(line):
            findings.append(
                Finding(
                    code="SEC_PII_EXPOSURE",
                    severity=Severity.MEDIUM,
                    message="Personal phone number or local home-directory path in skill document",
                    line=idx,
                    file=rel_label,
                    remediation="Move personal data into runtime profile files excluded from distribution.",
                )
            )

        for m in _EMAIL_RE.finditer(line):
            if m.end() < len(line) and line[m.end()] == ":":
                continue
            local, domain = m.group(1).lower(), m.group(2).lower()
            if domain in _GENERIC_OR_EXAMPLE_EMAILS or local in _ROLE_EMAIL_PREFIXES:
                continue
            findings.append(
                Finding(
                    code="SEC_PII_EXPOSURE",
                    severity=Severity.MEDIUM,
                    message=f"Non-generic email address '{m.group(0)}' present in skill instructions",
                    line=idx,
                    file=rel_label,
                    remediation="Replace specific personal/third-party email with placeholder or runtime state.",
                )
            )

    link_base = source_dir or root
    for _label, target, lineno in extract_markdown_links(text):
        try:
            ensure_within_root(link_base / target, root)
        except ValueError:
            findings.append(
                Finding(
                    code="SEC_PATH_TRAVERSAL",
                    severity=Severity.HIGH,
                    message=f"Relative link '{target}' escapes skill directory",
                    line=lineno,
                    file=rel_label,
                    remediation="Keep all references and script links inside the skill package root.",
                )
            )

    return findings


def _scan_shell_text(text: str, rel_label: str) -> list[Finding]:
    """Scan shell scripts for Trojan Unicode, dangerous shell constructs, secrets, and PII."""
    findings: list[Finding] = []
    for idx, line in enumerate(text.splitlines(), start=1):
        check_line = line[1:] if idx == 1 and line.startswith("\ufeff") else line
        if "\ufeff" in check_line or _TROJAN_CHARS_RE.search(check_line):
            findings.append(
                Finding(
                    code="SEC_TROJAN_UNICODE",
                    severity=Severity.CRITICAL,
                    message="Hidden zero-width, bidi control, or Unicode tag character detected",
                    line=idx,
                    file=rel_label,
                    remediation="Remove invisible Unicode control characters immediately.",
                )
            )
        for pattern, desc, sev in _DANGEROUS_SHELL_PATTERNS:
            if pattern.search(line):
                findings.append(
                    Finding(
                        code="SEC_DANGEROUS_SHELL",
                        severity=sev,
                        message=desc,
                        line=idx,
                        file=rel_label,
                        remediation="Remove unsafe shell construct or replace with audited script.",
                    )
                )
        for pattern, secret_name in _SECRET_PATTERNS:
            if pattern.search(line):
                findings.append(
                    Finding(
                        code="SEC_HARDCODED_SECRET",
                        severity=Severity.CRITICAL,
                        message=f"Potential hardcoded credential ({secret_name})",
                        line=idx,
                        file=rel_label,
                        remediation="Remove secrets from scripts and read from environment/secret manager.",
                    )
                )
        if _PHONE_PII_RE.search(line) or _HOME_PATH_RE.search(line):
            findings.append(
                Finding(
                    code="SEC_PII_EXPOSURE",
                    severity=Severity.MEDIUM,
                    message="Personal phone number or local home-directory path in shell script",
                    line=idx,
                    file=rel_label,
                    remediation="Replace personal data with runtime parameters or environment variables.",
                )
            )
    return findings


def _scan_yaml_text(text: str, rel_label: str) -> list[Finding]:
    """Scan YAML files for unsafe constructor tags, Trojan Unicode, and secrets."""
    findings: list[Finding] = []
    for idx, line in enumerate(text.splitlines(), start=1):
        check_line = line[1:] if idx == 1 and line.startswith("\ufeff") else line
        if "\ufeff" in check_line or _TROJAN_CHARS_RE.search(check_line):
            findings.append(
                Finding(
                    code="SEC_TROJAN_UNICODE",
                    severity=Severity.CRITICAL,
                    message="Hidden zero-width, bidi control, or Unicode tag character detected",
                    line=idx,
                    file=rel_label,
                    remediation="Remove invisible Unicode control characters immediately.",
                )
            )
        if _DANGEROUS_YAML_TAG_RE.search(line):
            findings.append(
                Finding(
                    code="SEC_UNSAFE_YAML",
                    severity=Severity.CRITICAL,
                    message=f"Unsafe YAML constructor tag detected in '{rel_label}'",
                    line=idx,
                    file=rel_label,
                    remediation="Remove unsafe YAML tags such as !!python/.",
                )
            )
        for pattern, secret_name in _SECRET_PATTERNS:
            if pattern.search(line):
                findings.append(
                    Finding(
                        code="SEC_HARDCODED_SECRET",
                        severity=Severity.CRITICAL,
                        message=f"Potential hardcoded credential ({secret_name})",
                        line=idx,
                        file=rel_label,
                        remediation="Remove secrets from YAML files and load from env/secret manager.",
                    )
                )
    return findings


def _scan_python_text(text: str, rel_label: str) -> list[Finding]:
    """Scan Python source lines for Trojan Unicode and hardcoded secrets."""
    findings: list[Finding] = []
    for idx, line in enumerate(text.splitlines(), start=1):
        check_line = line[1:] if idx == 1 and line.startswith("\ufeff") else line
        if "\ufeff" in check_line or _TROJAN_CHARS_RE.search(check_line):
            findings.append(
                Finding(
                    code="SEC_TROJAN_UNICODE",
                    severity=Severity.CRITICAL,
                    message="Hidden zero-width, bidi control, or Unicode tag character detected",
                    line=idx,
                    file=rel_label,
                    remediation="Remove invisible Unicode control characters immediately.",
                )
            )
        for pattern, secret_name in _SECRET_PATTERNS:
            if pattern.search(line):
                findings.append(
                    Finding(
                        code="SEC_HARDCODED_SECRET",
                        severity=Severity.CRITICAL,
                        message=f"Potential hardcoded credential ({secret_name})",
                        line=idx,
                        file=rel_label,
                        remediation="Remove secrets from scripts and read from environment/secret manager.",
                    )
                )
    return findings


def audit_skill(path: Path) -> AuditReport:
    """Run static security audit across a skill file or package directory."""
    if path.is_dir() and (path / "SKILL.md").is_symlink():
        skill_md = path / "SKILL.md"
        try:
            ensure_within_root(skill_md, path)
            skill_md, root, is_dir = resolve_skill_entry(path)
        except ValueError:
            root = path
            is_dir = True
    else:
        skill_md, root, is_dir = resolve_skill_entry(path)
    report = AuditReport(target=str(path))

    # Check symlink safety across the package tree first
    candidate_files: list[Path] = []
    if is_dir:
        for item in sorted(root.rglob("*")):
            rel = item.relative_to(root)
            if any(part.lower() in _RUNTIME_DIRS for part in rel.parts):
                continue
            if item.is_symlink():
                try:
                    ensure_within_root(item, root)
                except ValueError:
                    report.findings.append(
                        Finding(
                            code="SEC_SYMLINK_ESCAPE",
                            severity=Severity.CRITICAL,
                            message=f"Symlink '{rel}' resolves outside skill root",
                            file=str(rel),
                            remediation="Remove or replace escaping symlink with a contained file.",
                        )
                    )
                    continue
            if item.is_file():
                candidate_files.append(item)
    else:
        symlink_escaped = False
        if skill_md.is_symlink():
            try:
                ensure_within_root(skill_md, root)
            except ValueError:
                symlink_escaped = True
                report.findings.append(
                    Finding(
                        code="SEC_SYMLINK_ESCAPE",
                        severity=Severity.CRITICAL,
                        message="Skill file symlink resolves outside parent directory",
                        file=skill_md.name,
                        remediation="Use a regular file inside the skill directory.",
                    )
                )
        if not symlink_escaped:
            candidate_files.append(skill_md)

    for fpath in candidate_files:
        rel_label = fpath.relative_to(root).as_posix() if is_dir else fpath.name
        if is_dir and is_runtime_or_sensitive_file(Path(rel_label)):
            continue
        suffix = fpath.suffix.lower()
        if suffix not in (".md", ".py", ".txt", ".sh", ".yaml", ".yml"):
            continue
        try:
            content = safe_read_text(fpath, root=root)
        except ValueError as exc:
            report.findings.append(
                Finding(
                    code="SEC_READ_ERROR",
                    severity=Severity.HIGH,
                    message=str(exc),
                    file=rel_label,
                    remediation="Ensure file stays within root and under 5 MiB.",
                )
            )
            continue

        report.scanned_files.append(rel_label)

        if suffix in (".md", ".txt"):
            is_entry = fpath.resolve() == skill_md.resolve()
            if is_entry:
                try:
                    parse_frontmatter(content, fallback_name=root.name)
                except ValueError as exc:
                    report.findings.append(
                        Finding(
                            code="SEC_UNSAFE_YAML",
                            severity=Severity.CRITICAL,
                            message=str(exc),
                            line=1,
                            file=rel_label,
                            remediation="Remove unsafe YAML tags from frontmatter.",
                        )
                    )
            report.findings.extend(
                _scan_markdown_text(
                    content,
                    rel_label=rel_label,
                    root=root,
                    check_boundary=is_entry,
                    source_dir=fpath.parent if is_dir else root,
                )
            )
        elif suffix == ".py":
            report.findings.extend(_scan_python_text(content, rel_label=rel_label))
            report.findings.extend(_scan_python_ast(fpath, rel_label=rel_label, source=content))
        elif suffix == ".sh":
            report.findings.extend(_scan_shell_text(content, rel_label=rel_label))
        elif suffix in (".yaml", ".yml"):
            report.findings.extend(_scan_yaml_text(content, rel_label=rel_label))

    return report


def find_validator_script(skill_dir: Path) -> Path | None:
    """Locate the generated validator inside ``skill_dir/scripts/`` safely."""
    scripts_dir = skill_dir / "scripts"
    if not scripts_dir.is_dir():
        return None
    for name in ("skilltune_validate.py", "skillc_validate.py", "validate.py"):
        candidate = scripts_dir / name
        if candidate.is_file():
            return ensure_within_root(candidate, skill_dir)
    return None


def run_validator_safely(
    skill_dir: Path,
    output_file: Path,
    extra_args: list[str] | None = None,
    timeout: int = 30,
) -> tuple[int, str, str]:
    """Execute the bundled validator script with ``python3 -I`` and ``shell=False``."""
    if not skill_dir.is_dir():
        raise FileNotFoundError(f"Skill directory does not exist: {skill_dir}")
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        raise FileNotFoundError(f"Directory '{skill_dir}' does not contain SKILL.md")
    ensure_within_root(skill_md, skill_dir)
    if not output_file.is_file():
        raise FileNotFoundError(f"Output file to validate does not exist: {output_file}")

    script = find_validator_script(skill_dir)
    if script is None:
        if extra_args and "--json" in extra_args:
            payload = json.dumps(
                {"passed": True, "skipped": True, "failure_count": 0, "failures": []},
                indent=2,
            )
            return 0, payload + "\n", ""
        return (
            0,
            "VALIDATION SKIPPED (no deterministic validator configured for this skill).\n",
            "",
        )

    cmd = [sys.executable, "-I", str(script), str(output_file), *(extra_args or [])]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONUTF8": "1"},
        shell=False,
        timeout=timeout,
    )
    return proc.returncode, proc.stdout, proc.stderr
