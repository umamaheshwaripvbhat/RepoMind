"""Repository secret scanning, Gitleaks integration, and pre-indexing redaction.

Security invariants:
- Scans repository files BEFORE any future parsing, embedding, or LLM step.
- Uses Gitleaks when available on PATH (installed in RepoMind's Docker image) plus
  complementary deterministic regex detectors & redactors.
- NEVER stores plaintext secret values in DB records, findings, or logs.
- Produces only safe metadata, redacted previews, cryptographic SHA-256 fingerprints,
  and actionable owner remediation guidance.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.core.config import get_settings
from app.models.repository import SecretAction, SecretSeverity

logger = logging.getLogger(__name__)

REDACTED_PLACEHOLDER = "[REDACTED_SECRET]"

IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        "dist",
        "build",
        ".next",
        ".nuxt",
        "target",
        "vendor",
        ".idea",
        ".vscode",
        ".pytest_cache",
        ".ruff_cache",
        "coverage",
    }
)

IGNORED_LOCKFILES: frozenset[str] = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "cargo.lock",
        "composer.lock",
        "gemfile.lock",
    }
)

BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".svg",
        ".bmp",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".7z",
        ".rar",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".wasm",
        ".pyc",
        ".pyo",
        ".class",
        ".jar",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".mp3",
        ".mp4",
        ".mov",
        ".avi",
        ".sqlite",
        ".db",
    }
)

SENSITIVE_EXACT_FILENAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".env.local",
        ".env.production",
        ".env.development",
        ".env.staging",
        ".env.test",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "credentials.json",
        "service-account.json",
        ".npmrc",
        ".pypirc",
        ".netrc",
    }
)

SENSITIVE_EXTENSIONS: frozenset[str] = frozenset(
    {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"}
)

ALLOWED_ENV_TEMPLATES: frozenset[str] = frozenset(
    {".env.example", ".env.sample", ".env.template", ".env.dist"}
)

EXTENSION_LANGUAGE_MAP: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".md": "markdown",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".sql": "sql",
    ".html": "html",
    ".css": "css",
    ".scss": "css",
    ".sh": "shell",
    ".bash": "shell",
    ".go": "go",
    ".java": "java",
    ".rs": "rust",
    ".rb": "ruby",
    ".php": "php",
    ".c": "c",
    ".cpp": "cpp",
    ".h": "c",
    ".txt": "text",
}


@dataclass(slots=True)
class SecretRule:
    rule_id: str
    category: str
    severity: str
    pattern: re.Pattern[str]
    remediation: str
    secret_group: int = 0


BUILTIN_SECRET_RULES: tuple[SecretRule, ...] = (
    SecretRule(
        rule_id="private-key-block",
        category="private_key",
        severity="critical",
        pattern=re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"),
        remediation=(
            "Remove private keys from source control immediately, revoke and regenerate "
            "the key pair, and load keys from a secrets manager or runtime volume."
        ),
    ),
    SecretRule(
        rule_id="aws-access-key-id",
        category="cloud_credential",
        severity="critical",
        pattern=re.compile(r"\b((?:AKIA|ASIA)[0-9A-Z]{16})\b"),
        remediation=(
            "Deactivate and rotate this AWS access key in IAM immediately, and migrate "
            "to IAM roles or environment-injected credentials."
        ),
        secret_group=1,
    ),
    SecretRule(
        rule_id="google-api-key",
        category="api_key",
        severity="high",
        pattern=re.compile(r"\b(AIza[0-9A-Za-z_\-]{35})\b"),
        remediation=(
            "Restrict or regenerate this Google/Gemini API key in Google Cloud Console "
            "and store it only in server-side environment variables."
        ),
        secret_group=1,
    ),
    SecretRule(
        rule_id="openai-api-key",
        category="api_key",
        severity="high",
        pattern=re.compile(r"\b(sk-(?:proj-)?[A-Za-z0-9_\-]{20,})\b"),
        remediation=(
            "Revoke this OpenAI API key in your dashboard, generate a replacement, and "
            "inject it via environment variables."
        ),
        secret_group=1,
    ),
    SecretRule(
        rule_id="github-access-token",
        category="access_token",
        severity="critical",
        pattern=re.compile(r"\b(gh[pousr]_[A-Za-z0-9_]{30,}|github_pat_[A-Za-z0-9_]{22,})\b"),
        remediation=(
            "Revoke this GitHub token immediately in GitHub Developer Settings and use "
            "short-lived tokens or encrypted per-user credentials."
        ),
        secret_group=1,
    ),
    SecretRule(
        rule_id="slack-access-token",
        category="access_token",
        severity="high",
        pattern=re.compile(r"\b(xox[baprs]-[0-9A-Za-z\-]{10,})\b"),
        remediation=(
            "Rotate this Slack token in your Slack App configuration and move it out of "
            "source control."
        ),
        secret_group=1,
    ),
    SecretRule(
        rule_id="stripe-secret-key",
        category="api_key",
        severity="critical",
        pattern=re.compile(r"\b((?:sk|rk)_live_[0-9A-Za-z]{16,})\b"),
        remediation=(
            "Roll this Stripe live key immediately in the Stripe Dashboard and store it "
            "in a secure secrets manager."
        ),
        secret_group=1,
    ),
    SecretRule(
        rule_id="database-url-credential",
        category="database_credential",
        severity="critical",
        pattern=re.compile(
            r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://[^:\s/@]+:([^@\s/]{6,})@"
        ),
        remediation=(
            "Rotate the database password, remove hardcoded connection strings from code, "
            "and supply DATABASE_URL through environment variables."
        ),
        secret_group=1,
    ),
    SecretRule(
        rule_id="hardcoded-password-assignment",
        category="password",
        severity="high",
        pattern=re.compile(
            r"(?i)\b(?:db_password|admin_password|root_password|user_password|password|passwd)\b"
            r"\s*[:=]\s*['\"]([^'\"\s]{8,})['\"]"
        ),
        remediation=(
            "Remove hardcoded passwords from source files, rotate the exposed credential, "
            "and read secrets from environment variables."
        ),
        secret_group=1,
    ),
    SecretRule(
        rule_id="generic-secret-or-token-assignment",
        category="env_secret",
        severity="medium",
        pattern=re.compile(
            r"(?i)\b(?:api_key|apikey|secret_key|client_secret|access_token|auth_token|"
            r"jwt_secret|private_token)\b\s*[:=]\s*['\"]([A-Za-z0-9_\-./+=]{16,})['\"]"
        ),
        remediation=(
            "Replace this hardcoded secret with an environment variable reference and "
            "rotate the credential if it was ever valid."
        ),
        secret_group=1,
    ),
)

_PLACEHOLDER_MARKERS = (
    "example",
    "placeholder",
    "changeme",
    "your_",
    "replace-with",
    "dummy",
    "fake",
    "redacted",
    "xxxx",
    "00000000",
)


@dataclass(slots=True)
class DetectedSecretFinding:
    file_path: str
    line_number: int
    rule_id: str
    category: str
    severity: str
    scanner: str
    secret_fingerprint: str
    redacted_preview: str
    action_taken: str
    remediation: str


@dataclass(slots=True)
class ScannedFileInventory:
    file_path: str
    language: str
    content_hash: str
    line_count: int
    byte_size: int
    is_excluded: bool
    exclusion_reason: str | None
    secrets_redacted_count: int


@dataclass(slots=True)
class RepositoryScanResult:
    files: list[ScannedFileInventory]
    findings: list[DetectedSecretFinding]
    language_stats: dict[str, int]
    total_size_bytes: int
    secrets_redacted_count: int
    gitleaks_used: bool


def detect_language(rel_path: str) -> str:
    path = Path(rel_path)
    lower_name = path.name.lower()
    if lower_name == "dockerfile" or lower_name.startswith("dockerfile."):
        return "dockerfile"
    if lower_name == "makefile":
        return "makefile"
    return EXTENSION_LANGUAGE_MAP.get(path.suffix.lower(), "other")


def is_sensitive_filename(rel_path: str) -> bool:
    name = Path(rel_path).name.lower()
    if name in ALLOWED_ENV_TEMPLATES:
        return False
    if name in SENSITIVE_EXACT_FILENAMES or name.startswith(".env."):
        return True
    if Path(rel_path).suffix.lower() in SENSITIVE_EXTENSIONS:
        return True
    return False


def _fingerprint_secret(file_path: str, rule_id: str, raw_secret: str) -> str:
    """Compute a keyed, non-reversible HMAC-SHA256 fingerprint for deduplication.

    Using a server-side HMAC key prevents offline dictionary/rainbow-table reversal
    even for short or structured secrets.
    """
    settings = get_settings()
    base_key = (
        settings.encryption_key.get_secret_value()
        if settings.encryption_key and settings.encryption_key.get_secret_value()
        else settings.jwt_secret_key.get_secret_value()
    )
    hmac_key = hashlib.sha256(f"repomind:secret-fingerprint:v1:{base_key}".encode()).digest()
    message = f"{file_path}:{rule_id}:{raw_secret}".encode()
    return hmac.new(hmac_key, message, hashlib.sha256).hexdigest()


def redact_secrets_in_text(text: str) -> str:
    """Scrub any known secret patterns or embedded URL credentials from arbitrary text/errors."""
    cleaned = text
    # Strip embedded credentials from any URL (e.g. https://user:token@host -> https://host)
    cleaned = re.sub(r"(https?://)[^@\s/]+@", r"\1[REDACTED_CREDENTIALS]@", cleaned)
    for rule in BUILTIN_SECRET_RULES:
        for match in list(rule.pattern.finditer(cleaned)):
            secret_val = match.group(rule.secret_group)
            if secret_val and REDACTED_PLACEHOLDER not in secret_val:
                cleaned = cleaned.replace(secret_val, REDACTED_PLACEHOLDER)
    return cleaned


def _safe_preview(rule_id: str, line_number: int, action: SecretAction) -> str:
    """Produce a non-plaintext-derived safe preview that can never leak secret fragments."""
    if action == SecretAction.EXCLUDED:
        return f"Line {line_number}: sensitive file excluded ({rule_id})"
    return f"Line {line_number}: {REDACTED_PLACEHOLDER} ({rule_id})"


def _is_likely_placeholder(value: str) -> bool:
    lowered = value.lower()
    return any(marker in lowered for marker in _PLACEHOLDER_MARKERS)


def _map_gitleaks_category(rule_id: str) -> tuple[str, str]:
    lower = rule_id.lower()
    if "private-key" in lower or "rsa" in lower or "ssh" in lower:
        return "private_key", "critical"
    if "aws" in lower or "gcp" in lower or "azure" in lower:
        return "cloud_credential", "critical"
    if "postgres" in lower or "mysql" in lower or "mongo" in lower or "database" in lower:
        return "database_credential", "critical"
    if "password" in lower or "passwd" in lower:
        return "password", "high"
    if "token" in lower or "pat" in lower or "jwt" in lower or "github" in lower:
        return "access_token", "high"
    if "api-key" in lower or "apikey" in lower:
        return "api_key", "high"
    return "env_secret", "high"


def _run_gitleaks(source_dir: Path) -> tuple[bool, dict[str, list[dict]]]:
    """Invoke Gitleaks if installed; returns (gitleaks_used, findings_by_rel_path)."""
    settings = get_settings()
    binary = shutil.which(settings.gitleaks_binary)
    if not binary:
        return False, {}

    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
        report_path = Path(tmp.name)

    try:
        subprocess.run(
            [
                binary,
                "detect",
                "--source",
                str(source_dir),
                "--no-git",
                "--report-format",
                "json",
                "--report-path",
                str(report_path),
                "--redact",
                "--exit-code",
                "0",
            ],
            shell=False,
            check=False,
            capture_output=True,
            text=True,
            timeout=settings.gitleaks_timeout_seconds,
        )
        if not report_path.exists() or report_path.stat().st_size == 0:
            return True, {}
        raw_items = json.loads(report_path.read_text(encoding="utf-8"))
        if not isinstance(raw_items, list):
            return True, {}

        by_file: dict[str, list[dict]] = {}
        for item in raw_items:
            file_rel = str(item.get("File", "")).replace("\\", "/").lstrip("./")
            if file_rel:
                by_file.setdefault(file_rel, []).append(item)
        return True, by_file
    except Exception as exc:
        logger.warning(
            "Gitleaks execution failed, falling back cleanly: %s",
            exc.__class__.__name__,
        )
        return False, {}
    finally:
        report_path.unlink(missing_ok=True)


def _is_binary_bytes(sample: bytes) -> bool:
    return b"\x00" in sample


def scan_and_sanitize_repository(
    *,
    source_dir: Path,
    sanitized_dir: Path,
    max_single_file_bytes: int,
    max_files: int,
    progress_callback=None,
    cancel_check=None,
) -> RepositoryScanResult:
    """Walk extracted/cloned repo, scan for secrets, redact sanitized copy, and build inventory."""
    sanitized_dir.mkdir(parents=True, exist_ok=True)
    gitleaks_used, gitleaks_by_file = _run_gitleaks(source_dir)

    discovered_paths: list[Path] = []
    for path in sorted(source_dir.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel_parts = path.relative_to(source_dir).parts
        if any(part in IGNORED_DIRS for part in rel_parts):
            continue
        if path.name.lower() in IGNORED_LOCKFILES:
            continue
        discovered_paths.append(path)
        if len(discovered_paths) > max_files:
            break

    total_discovered = len(discovered_paths)
    inventory: list[ScannedFileInventory] = []
    findings: list[DetectedSecretFinding] = []
    seen_fingerprints: set[str] = set()
    language_stats: dict[str, int] = {}
    total_size_bytes = 0
    total_redacted = 0

    for idx, full_path in enumerate(discovered_paths, start=1):
        if cancel_check and idx % 20 == 0:
            cancel_check()

        rel_path = full_path.relative_to(source_dir).as_posix()
        file_size = full_path.stat().st_size
        language = detect_language(rel_path)

        # 1. Exclude inherently sensitive files (.env, *.pem, *.key, id_rsa, etc.)
        if is_sensitive_filename(rel_path):
            fp = _fingerprint_secret(rel_path, "sensitive-file-excluded", rel_path)
            if fp not in seen_fingerprints:
                seen_fingerprints.add(fp)
                findings.append(
                    DetectedSecretFinding(
                        file_path=rel_path,
                        line_number=1,
                        rule_id="sensitive-file-excluded",
                        category="env_secret",
                        severity=SecretSeverity.HIGH.value,
                        scanner="gitleaks" if gitleaks_used else "builtin_scanner",
                        secret_fingerprint=fp,
                        redacted_preview=_safe_preview(
                            "sensitive-file-excluded", 1, SecretAction.EXCLUDED
                        ),
                        action_taken=SecretAction.EXCLUDED.value,
                        remediation=(
                            "Remove environment or key files from the repository, add them to "
                            ".gitignore, and rotate any credentials they contained."
                        ),
                    )
                )
            inventory.append(
                ScannedFileInventory(
                    file_path=rel_path,
                    language=language,
                    content_hash=hashlib.sha256(b"excluded_sensitive_file").hexdigest(),
                    line_count=0,
                    byte_size=file_size,
                    is_excluded=True,
                    exclusion_reason="sensitive_file",
                    secrets_redacted_count=1,
                )
            )
            total_redacted += 1
            continue

        # 2. Skip binaries and oversized files
        if full_path.suffix.lower() in BINARY_EXTENSIONS or file_size > max_single_file_bytes:
            inventory.append(
                ScannedFileInventory(
                    file_path=rel_path,
                    language=language,
                    content_hash=hashlib.sha256(rel_path.encode()).hexdigest(),
                    line_count=0,
                    byte_size=file_size,
                    is_excluded=True,
                    exclusion_reason="binary_or_too_large",
                    secrets_redacted_count=0,
                )
            )
            continue

        raw_bytes = full_path.read_bytes()
        if _is_binary_bytes(raw_bytes[:4096]):
            inventory.append(
                ScannedFileInventory(
                    file_path=rel_path,
                    language=language,
                    content_hash=hashlib.sha256(rel_path.encode()).hexdigest(),
                    line_count=0,
                    byte_size=file_size,
                    is_excluded=True,
                    exclusion_reason="binary_content",
                    secrets_redacted_count=0,
                )
            )
            continue

        text = raw_bytes.decode("utf-8", errors="replace")
        lines = text.splitlines()
        file_redactions = 0
        sanitized_lines: list[str] = []

        # Map gitleaks findings for this file by line number
        gitleaks_lines: dict[int, list[dict]] = {}
        for gl_item in gitleaks_by_file.get(rel_path, []):
            line_no = int(gl_item.get("StartLine") or 1)
            gitleaks_lines.setdefault(line_no, []).append(gl_item)

        for line_no, line in enumerate(lines, start=1):
            sanitized_line = line

            # Apply Gitleaks detections on this line (redacting matched span safely)
            for gl_item in gitleaks_lines.get(line_no, []):
                rule_id = str(gl_item.get("RuleID") or "gitleaks-secret")
                gl_fp_raw = str(gl_item.get("Fingerprint") or f"{rel_path}:{line_no}:{rule_id}")
                fp = _fingerprint_secret(rel_path, rule_id, gl_fp_raw)
                category, severity = _map_gitleaks_category(rule_id)
                start_col = int(gl_item.get("StartColumn") or 0)
                end_col = int(gl_item.get("EndColumn") or 0)
                if 0 < start_col <= end_col <= len(sanitized_line):
                    sanitized_line = (
                        f"{sanitized_line[: start_col - 1]}"
                        f"{REDACTED_PLACEHOLDER}"
                        f"{sanitized_line[end_col:]}"
                    )
                else:
                    sanitized_line = REDACTED_PLACEHOLDER
                file_redactions += 1
                if fp not in seen_fingerprints:
                    seen_fingerprints.add(fp)
                    findings.append(
                        DetectedSecretFinding(
                            file_path=rel_path,
                            line_number=line_no,
                            rule_id=rule_id[:80],
                            category=category,
                            severity=severity,
                            scanner="gitleaks",
                            secret_fingerprint=fp,
                            redacted_preview=_safe_preview(
                                rule_id[:80], line_no, SecretAction.REDACTED
                            ),
                            action_taken=SecretAction.REDACTED.value,
                            remediation=(
                                "Rotate the detected secret immediately, remove it from repository "
                                "history, and supply it via environment variables."
                            ),
                        )
                    )

            # Apply built-in rules to guarantee redaction even without Gitleaks binary
            for rule in BUILTIN_SECRET_RULES:
                for match in list(rule.pattern.finditer(sanitized_line)):
                    secret_val = match.group(rule.secret_group)
                    if not secret_val or REDACTED_PLACEHOLDER in secret_val:
                        continue
                    if rule.category in ("password", "env_secret") and _is_likely_placeholder(
                        secret_val
                    ):
                        continue

                    fp = _fingerprint_secret(rel_path, rule.rule_id, secret_val)
                    sanitized_line = sanitized_line.replace(secret_val, REDACTED_PLACEHOLDER)
                    file_redactions += 1
                    if fp not in seen_fingerprints:
                        seen_fingerprints.add(fp)
                        findings.append(
                            DetectedSecretFinding(
                                file_path=rel_path,
                                line_number=line_no,
                                rule_id=rule.rule_id,
                                category=rule.category,
                                severity=rule.severity,
                                scanner="builtin_scanner",
                                secret_fingerprint=fp,
                                redacted_preview=_safe_preview(
                                    rule.rule_id, line_no, SecretAction.REDACTED
                                ),
                                action_taken=SecretAction.REDACTED.value,
                                remediation=rule.remediation,
                            )
                        )

            sanitized_lines.append(sanitized_line)

        sanitized_text = "\n".join(sanitized_lines) + ("\n" if text.endswith("\n") else "")
        sanitized_bytes = sanitized_text.encode("utf-8")

        dest_file = sanitized_dir / rel_path
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        dest_file.write_bytes(sanitized_bytes)

        total_size_bytes += len(sanitized_bytes)
        total_redacted += file_redactions
        language_stats[language] = language_stats.get(language, 0) + 1

        inventory.append(
            ScannedFileInventory(
                file_path=rel_path,
                language=language,
                content_hash=hashlib.sha256(sanitized_bytes).hexdigest(),
                line_count=len(sanitized_lines),
                byte_size=len(sanitized_bytes),
                is_excluded=False,
                exclusion_reason=None,
                secrets_redacted_count=file_redactions,
            )
        )

        if progress_callback and (idx % 25 == 0 or idx == total_discovered):
            progress_callback(idx, total_discovered)

    return RepositoryScanResult(
        files=inventory,
        findings=findings,
        language_stats=language_stats,
        total_size_bytes=total_size_bytes,
        secrets_redacted_count=total_redacted,
        gitleaks_used=gitleaks_used,
    )
