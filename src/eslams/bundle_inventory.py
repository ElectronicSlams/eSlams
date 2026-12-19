"""Bounded, portable filesystem inventory for publication bundle validation."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from eslams.zip_extract import DEFAULT_ARCHIVE_LIMITS, PortableMemberNames

MAX_ENTRIES = 131_072
MAX_TOTAL_BYTES = 1024 * 1024 * 1024
MAX_METADATA_BYTES = 8 * 1024 * 1024
MAX_OBJECT_BYTES = DEFAULT_ARCHIVE_LIMITS.member_bytes
CONTROL_FILES = {
    "bundle_manifest.json",
    "checkpoint_manifest.json",
    "object_manifest.json",
    "signature_readback_manifest.json",
}


def bundle_inventory(root: Path) -> tuple[dict[str, int], set[str]]:
    """Inspect types, counts and byte limits before opening any declared paths."""
    sizes: dict[str, int] = {}
    directories: set[str] = set()
    names = PortableMemberNames(MAX_ENTRIES)
    pending = [root]
    total = 0
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError("publication bundle must be a directory")
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if len(sizes) + len(directories) >= MAX_ENTRIES:
                    raise ValueError("publication bundle exceeds the entry limit")
                path = Path(entry.path)
                info = entry.stat(follow_symlinks=False)
                rel = names.add(path.relative_to(root).as_posix(), directory=stat.S_ISDIR(
                    info.st_mode,
                ))
                if getattr(path, "is_junction", lambda: False)():
                    raise ValueError(f"junction in bundle: {rel}")
                if stat.S_ISDIR(info.st_mode):
                    directories.add(rel)
                    pending.append(path)
                    continue
                if not stat.S_ISREG(info.st_mode) or path.lstat().st_nlink > 1:
                    raise ValueError(f"bundle member must be a regular file without links: {rel}")
                limit = MAX_METADATA_BYTES if rel.endswith(".json") else MAX_OBJECT_BYTES
                if info.st_size > limit:
                    raise ValueError(f"bundle member exceeds the byte limit: {rel}")
                total += info.st_size
                if total > MAX_TOTAL_BYTES:
                    raise ValueError("publication bundle exceeds the total byte limit")
                sizes[rel] = info.st_size
    return sizes, directories
