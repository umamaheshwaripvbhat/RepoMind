"""Hardened ZIP upload validation and Zip-Slip / ZIP-bomb / symlink safe extraction."""

from __future__ import annotations

import hashlib
import shutil
import stat
import zipfile
from pathlib import Path

from fastapi import UploadFile, status

from app.core.config import Settings, get_settings
from app.core.exceptions import APIError

ZIP_MAGIC_PREFIXES = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


def save_and_validate_zip_upload(
    *,
    upload_file: UploadFile,
    dest_zip_path: Path,
    settings: Settings | None = None,
) -> tuple[int, str]:
    """Stream uploaded ZIP to disk enforcing extension, magic bytes, and size limit.

    Returns (byte_size, sha256_hex). Cleans up partial file automatically on error.
    """
    cfg = settings or get_settings()
    filename = (upload_file.filename or "").strip()
    if not filename.lower().endswith(".zip"):
        raise APIError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_ARCHIVE_TYPE",
            message="Only .zip archives are accepted.",
        )

    dest_zip_path.parent.mkdir(parents=True, exist_ok=True)
    hasher = hashlib.sha256()
    total_bytes = 0
    first_chunk_checked = False

    try:
        with dest_zip_path.open("wb") as out:
            while True:
                chunk = upload_file.file.read(65536)
                if not chunk:
                    break
                if not first_chunk_checked:
                    first_chunk_checked = True
                    if not chunk.startswith(ZIP_MAGIC_PREFIXES):
                        raise APIError(
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            code="INVALID_ZIP_ARCHIVE",
                            message="Uploaded file is not a valid ZIP archive.",
                        )
                total_bytes += len(chunk)
                if total_bytes > cfg.max_zip_upload_bytes:
                    raise APIError(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        code="ZIP_FILE_TOO_LARGE",
                        message=(
                            f"ZIP upload exceeds the {cfg.max_zip_upload_bytes // (1024 * 1024)} MB"
                            " maximum compressed size."
                        ),
                        details={"max_bytes": cfg.max_zip_upload_bytes},
                    )
                hasher.update(chunk)
                out.write(chunk)

        if total_bytes == 0 or not zipfile.is_zipfile(dest_zip_path):
            raise APIError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="INVALID_ZIP_ARCHIVE",
                message="Uploaded file is empty or corrupted.",
            )

        return total_bytes, hasher.hexdigest()
    except Exception:
        dest_zip_path.unlink(missing_ok=True)
        raise


def _validate_zip_member_path(raw_name: str, extract_root: Path) -> Path:
    if "\x00" in raw_name:
        raise ValueError("ZIP entry contains null byte in filename.")

    normalized = raw_name.replace("\\", "/")
    if normalized.startswith("/") or normalized.startswith("~"):
        raise ValueError(f"ZIP entry uses forbidden absolute path: {raw_name}")
    if len(normalized) >= 2 and normalized[1] == ":" and normalized[0].isalpha():
        raise ValueError(f"ZIP entry uses forbidden drive path: {raw_name}")

    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise ValueError(f"ZIP path traversal detected in entry: {raw_name}")
    if not parts:
        return extract_root

    candidate = (extract_root / Path(*parts)).resolve()
    root_resolved = extract_root.resolve()
    if not candidate.is_relative_to(root_resolved):
        raise ValueError(f"ZIP path escapes target directory: {raw_name}")
    return candidate


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    unix_mode = info.external_attr >> 16
    return stat.S_ISLNK(unix_mode)


def extract_zip_safely(
    *,
    zip_path: Path,
    extract_dir: Path,
    settings: Settings | None = None,
    cancel_check=None,
) -> Path:
    """Safely extract a ZIP archive into extract_dir with Zip-Slip, symlink, and ZIP-bomb guards.

    Never executes extracted content. Strips a single common wrapper root directory
    if present (such as GitHub's `repo-main/` prefix).
    """
    cfg = settings or get_settings()
    extract_dir.mkdir(parents=True, exist_ok=True)
    root_resolved = extract_dir.resolve()

    total_uncompressed = 0
    file_count = 0

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            infos = zf.infolist()

            for idx, info in enumerate(infos, start=1):
                if cancel_check and idx % 25 == 0:
                    cancel_check()

                if _is_zip_symlink(info):
                    raise ValueError(
                        f"Symlink entries are forbidden in ZIP uploads: {info.filename}"
                    )

                target_path = _validate_zip_member_path(info.filename, root_resolved)
                if info.is_dir():
                    target_path.mkdir(parents=True, exist_ok=True)
                    continue

                file_count += 1
                if file_count > cfg.max_files_per_repo:
                    raise ValueError(
                        f"Archive exceeds maximum allowed file count ({cfg.max_files_per_repo})."
                    )

                if info.file_size > cfg.max_extracted_bytes:
                    raise ValueError("Archive entry exceeds maximum extracted repository size.")

                # Early ZIP-bomb ratio check on declared sizes
                if info.file_size > 256 * 1024:
                    compressed = max(1, info.compress_size)
                    ratio = info.file_size / compressed
                    if ratio > cfg.max_zip_compression_ratio:
                        raise ValueError(
                            "Suspicious compression ratio detected (potential ZIP bomb)."
                        )

                target_path.parent.mkdir(parents=True, exist_ok=True)
                entry_bytes = 0
                with zf.open(info, "r") as src, target_path.open("wb") as dst:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        entry_bytes += len(chunk)
                        total_uncompressed += len(chunk)
                        if total_uncompressed > cfg.max_extracted_bytes:
                            raise ValueError(
                                f"Extracted archive exceeds maximum allowed size "
                                f"({cfg.max_extracted_bytes // (1024 * 1024)} MB)."
                            )
                        if entry_bytes > 256 * 1024:
                            compressed = max(1, info.compress_size)
                            if (entry_bytes / compressed) > cfg.max_zip_compression_ratio:
                                raise ValueError(
                                    "Suspicious decompression ratio detected (potential ZIP bomb)."
                                )
                        dst.write(chunk)

        # Strip single top-level wrapper folder (ignoring macOS __MACOSX junk)
        top_entries = [
            entry for entry in extract_dir.iterdir() if entry.name != "__MACOSX"
        ]
        if len(top_entries) == 1 and top_entries[0].is_dir():
            return top_entries[0]
        return extract_dir
    except Exception:
        shutil.rmtree(extract_dir, ignore_errors=True)
        raise
