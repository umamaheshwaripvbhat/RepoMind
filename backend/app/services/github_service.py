"""Hardened GitHub HTTPS validation, SSRF protection, metadata check, and safe shallow clone.

Security invariants:
- Strictly allows only `https://github.com/<owner>/<repo>` URLs (no arbitrary external Git URLs).
- Validates DNS resolution against private, loopback, link-local, and metadata IPs (SSRF defense).
- Never passes GitHub tokens in URLs, CLI arguments, logs, or API responses; injects private
  PATs via an ephemeral `GIT_ASKPASS` script deleted immediately after clone.
- Disables Git hooks (`core.hooksPath=/dev/null`), symlinks (`core.symlinks=false`), and
  `file://` transport (`protocol.file.allow=never`).
"""

from __future__ import annotations

import ipaddress
import os
import re
import shutil
import socket
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import status

from app.core.config import Settings, get_settings
from app.core.exceptions import APIError

_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/\-]{1,100}$")


@dataclass(slots=True)
class ValidatedGitHubRepo:
    owner: str
    repo: str
    canonical_url: str
    branch: str
    default_branch: str
    size_kb: int
    is_private: bool


def validate_branch_name(branch: str) -> str:
    cleaned = branch.strip()
    if (
        not cleaned
        or not _BRANCH_RE.match(cleaned)
        or ".." in cleaned
        or cleaned.startswith("-")
        or cleaned.startswith("/")
        or cleaned.endswith("/")
    ):
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_BRANCH_NAME",
            message="Branch name contains invalid characters.",
        )
    return cleaned


def validate_github_url(raw_url: str) -> tuple[str, str, str]:
    """Validate and normalize a GitHub HTTPS repository URL.

    Returns (owner, repo, canonical_https_url).
    """
    cleaned = raw_url.strip()
    parsed = urlparse(cleaned)

    if parsed.scheme != "https":
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_GITHUB_URL",
            message="Only HTTPS GitHub repository URLs are permitted.",
        )
    if parsed.username or parsed.password:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_GITHUB_URL",
            message="Embedded credentials in repository URLs are not allowed.",
        )
    if (parsed.hostname or "").lower() != "github.com" or parsed.port is not None:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_GITHUB_HOST",
            message="Only repositories hosted on https://github.com are supported.",
        )
    if parsed.query or parsed.fragment:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_GITHUB_URL",
            message="Repository URL must not include query strings or fragments.",
        )

    parts = [segment for segment in parsed.path.split("/") if segment]
    if len(parts) != 2:
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_GITHUB_URL",
            message="Use the format https://github.com/<owner>/<repository>.",
        )

    owner, repo = parts[0], parts[1]
    if repo.endswith(".git"):
        repo = repo[:-4]

    if not _OWNER_RE.match(owner) or not _REPO_RE.match(repo) or repo in (".", ".."):
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_GITHUB_URL",
            message="GitHub owner or repository name is invalid.",
        )

    canonical_url = f"https://github.com/{owner}/{repo}"
    return owner, repo, canonical_url


def verify_public_dns(hostname: str) -> None:
    """Ensure DNS resolution for a hostname returns only public, globally routable IPs."""
    try:
        addr_infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise APIError(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="GITHUB_DNS_RESOLUTION_FAILED",
            message=f"Could not resolve {hostname}.",
        ) from exc

    if not addr_infos:
        raise APIError(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="GITHUB_DNS_RESOLUTION_FAILED",
            message=f"No network addresses resolved for {hostname}.",
        )

    for info in addr_infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        if not ip_obj.is_global or ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local:
            raise APIError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="SSRF_BLOCKED",
                message="Target host resolved to a non-public IP address.",
            )


def validate_github_repository_access(
    *,
    owner: str,
    repo: str,
    requested_branch: str | None = None,
    github_pat: str | None = None,
    settings: Settings | None = None,
) -> tuple[ValidatedGitHubRepo, bool]:
    """Check GitHub repository existence, branch availability, and size cap via GitHub API.

    Returns (ValidatedGitHubRepo, pat_expired_flag).
    """
    cfg = settings or get_settings()
    verify_public_dns("api.github.com")
    verify_public_dns("github.com")

    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "RepoMind-Ingestion/1.0",
    }
    metadata_token = github_pat or os.getenv("GITHUB_TOKEN") or None
    if metadata_token:
        headers["Authorization"] = f"Bearer {metadata_token}"

    try:
        with httpx.Client(timeout=15.0, follow_redirects=False) as client:
            repo_res = client.get(
                f"https://api.github.com/repos/{owner}/{repo}",
                headers=headers,
            )

            if repo_res.status_code == 401 and github_pat:
                return (
                    ValidatedGitHubRepo(
                        owner=owner,
                        repo=repo,
                        canonical_url=f"https://github.com/{owner}/{repo}",
                        branch=requested_branch or "main",
                        default_branch="main",
                        size_kb=0,
                        is_private=True,
                    ),
                    True,
                )

            if repo_res.status_code == 404:
                raise APIError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="GITHUB_REPO_NOT_FOUND",
                    message=(
                        "GitHub repository not found or inaccessible. If this is a private "
                        "repository, connect a valid GitHub token in Account Settings."
                    ),
                )
            if repo_res.status_code == 403:
                raise APIError(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    code="GITHUB_API_FORBIDDEN",
                    message="GitHub rejected the metadata request (rate limit or permissions).",
                )
            if repo_res.status_code != 200:
                raise APIError(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    code="GITHUB_API_ERROR",
                    message=(
                        f"GitHub returned HTTP {repo_res.status_code} when inspecting repository."
                    ),
                )

            repo_data = repo_res.json()
            size_kb = int(repo_data.get("size", 0))
            if size_kb > cfg.max_github_repo_size_kb:
                raise APIError(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    code="GITHUB_REPO_TOO_LARGE",
                    message=(
                        f"Repository exceeds the configured size limit "
                        f"({cfg.max_github_repo_size_kb // 1000} MB)."
                    ),
                    details={"size_kb": size_kb, "max_size_kb": cfg.max_github_repo_size_kb},
                )

            default_branch = str(repo_data.get("default_branch") or "main")
            branch = validate_branch_name(requested_branch) if requested_branch else default_branch

            if requested_branch:
                branch_res = client.get(
                    f"https://api.github.com/repos/{owner}/{repo}/branches/{branch}",
                    headers=headers,
                )
                if branch_res.status_code == 404:
                    raise APIError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="GITHUB_BRANCH_NOT_FOUND",
                        message=f"Branch '{branch}' does not exist in {owner}/{repo}.",
                    )
                if branch_res.status_code != 200:
                    raise APIError(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        code="GITHUB_BRANCH_CHECK_FAILED",
                        message="Unable to verify the requested GitHub branch.",
                    )

            return (
                ValidatedGitHubRepo(
                    owner=owner,
                    repo=repo,
                    canonical_url=f"https://github.com/{owner}/{repo}",
                    branch=branch,
                    default_branch=default_branch,
                    size_kb=size_kb,
                    is_private=bool(repo_data.get("private", False)),
                ),
                False,
            )
    except APIError:
        raise
    except httpx.TimeoutException as exc:
        raise APIError(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            code="GITHUB_API_TIMEOUT",
            message="Timed out while verifying repository on GitHub.",
        ) from exc
    except httpx.HTTPError as exc:
        raise APIError(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="GITHUB_API_UNREACHABLE",
            message="Unable to connect to GitHub API.",
        ) from exc


def _scrub_token(text: str, token: str | None) -> str:
    if not token:
        return text
    return text.replace(token, "[REDACTED_TOKEN]")


def clone_github_repository(
    *,
    canonical_url: str,
    branch: str,
    target_dir: Path,
    github_pat: str | None = None,
    timeout_seconds: int = 180,
) -> str:
    """Safely shallow-clone a validated GitHub HTTPS repository and return HEAD commit SHA."""
    validate_github_url(canonical_url)
    validate_branch_name(branch)
    verify_public_dns("github.com")

    askpass_dir: Path | None = None
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": tempfile.gettempdir(),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_LFS_SKIP_SMUDGE": "1",
    }

    try:
        if github_pat:
            askpass_dir = Path(tempfile.mkdtemp(prefix="repomind-askpass-"))
            askpass_script = askpass_dir / "askpass.sh"
            askpass_script.write_text(
                "#!/bin/sh\n"
                "case \"$1\" in\n"
                "  *Username*) echo \"x-access-token\" ;;\n"
                "  *) printf '%s\\n' \"$REPOMIND_GIT_CREDENTIAL\" ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            os.chmod(askpass_script, stat.S_IRUSR | stat.S_IXUSR)
            env["GIT_ASKPASS"] = str(askpass_script)
            env["REPOMIND_GIT_CREDENTIAL"] = github_pat

        cmd = [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.symlinks=false",
            "-c",
            "protocol.file.allow=never",
            "-c",
            "submodule.recurse=false",
            "clone",
            "--depth",
            "1",
            "--single-branch",
            "--branch",
            branch,
            "--",
            f"{canonical_url}.git",
            str(target_dir),
        ]

        result = subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            env=env,
            check=False,
        )
        if result.returncode != 0:
            err = _scrub_token(result.stderr or result.stdout or "Git clone failed.", github_pat)
            raise RuntimeError(f"Git clone failed: {err.strip()[:240]}")

        rev = subprocess.run(
            ["git", "-C", str(target_dir), "rev-parse", "HEAD"],
            shell=False,
            capture_output=True,
            text=True,
            timeout=15,
            env=env,
            check=False,
        )
        commit_sha = rev.stdout.strip()[:64] if rev.returncode == 0 else ""

        # Strip .git metadata immediately so credentials/config never remain on disk
        shutil.rmtree(target_dir / ".git", ignore_errors=True)
        return commit_sha
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(
            f"Git clone timed out after {timeout_seconds} seconds."
        ) from exc
    finally:
        if askpass_dir and askpass_dir.exists():
            shutil.rmtree(askpass_dir, ignore_errors=True)
