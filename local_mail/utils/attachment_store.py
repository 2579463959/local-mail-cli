from __future__ import annotations

import hashlib
import re
from pathlib import Path

from local_mail.core.errors import CliError


def sanitize_filename(filename: str | None) -> str:
    name = (filename or "attachment").replace("\\", "/").split("/")[-1].strip()
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = name.lstrip(".") or "attachment"
    return name


def enforce_size_limit(size_bytes: int, max_mb: int, purpose: str) -> None:
    if size_bytes > max_mb * 1024 * 1024:
        raise CliError(
            "attachment_too_large",
            f"Attachment is too large for {purpose}: {size_bytes} bytes exceeds {max_mb} MB.",
            "Use a smaller attachment or raise the configured limit.",
        )


def default_download_dir() -> Path:
    return Path.cwd() / "mail-attachments"


def unique_path(directory: Path, filename: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    base = sanitize_filename(filename)
    path = directory / base
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    counter = 1
    while True:
        candidate = directory / f"{stem}-{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def write_attachment(directory: Path, filename: str, data: bytes) -> dict:
    path = unique_path(directory, filename)
    path.write_bytes(data)
    return {
        "filename": path.name,
        "path": str(path),
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
