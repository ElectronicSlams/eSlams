"""Bounded, portable extraction of untrusted artifact archives."""

from __future__ import annotations

import stat
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ArchiveLimits:
    """Limits apply to archive bytes, metadata and actual decompressed bytes."""

    archive_bytes: int = 64 * 1024 * 1024
    members: int = 4096
    member_bytes: int = 64 * 1024 * 1024
    total_bytes: int = 256 * 1024 * 1024


DEFAULT_ARCHIVE_LIMITS = ArchiveLimits()
_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{prefix}{number}" for prefix in ("COM", "LPT") for number in "0123456789¹²³"
}


def extract_archive(
    path: Path, destination: Path, *, limits: ArchiveLimits = DEFAULT_ARCHIVE_LIMITS
) -> None:
    """Read bounded ZIP metadata, then extract only allowed members."""
    if path.stat().st_size > limits.archive_bytes:
        raise ValueError("artifact archive exceeds the compressed-byte limit")
    with zipfile.ZipFile(path) as archive:
        confined_extract(archive, destination, limits=limits)


def confined_extract(
    archive: zipfile.ZipFile,
    destination: Path,
    *,
    limits: ArchiveLimits = DEFAULT_ARCHIVE_LIMITS,
) -> None:
    """Validate all names/declared sizes before writing; enforce sizes while reading.

    Extraction refuses links, special/encrypted members, traversal and names
    that alias on Windows or common case-insensitive filesystems. It never
    overwrites a destination file. Callers own and clean their temporary root
    if reading fails, including CRC, decompression, I/O or interruption errors.
    """
    members = archive.infolist()
    if len(members) > limits.members:
        raise ValueError("artifact archive exceeds the member-count limit")
    declared_total = 0
    names = PortableMemberNames()
    files: set[str] = set()
    rows: list[tuple[zipfile.ZipInfo, str]] = []
    if destination.is_symlink():
        raise ValueError("artifact extraction directory must not be a symlink")
    root = destination.resolve()
    for member in members:
        relative = _member_path(member)
        identity = unicodedata.normalize("NFC", relative).casefold()
        names.add(relative)
        if member.file_size < 0 or member.file_size > limits.member_bytes:
            raise ValueError("artifact archive exceeds the per-member byte limit")
        declared_total += member.file_size
        if declared_total > limits.total_bytes:
            raise ValueError("artifact archive exceeds the total decompressed-byte limit")
        if not member.is_dir():
            files.add(identity)
        elif member.file_size:
            raise ValueError("artifact archive directory member contains data")
        rows.append((member, relative))
    for _, relative in rows:
        parents = Path(relative).parents
        if any(unicodedata.normalize("NFC", p.as_posix()).casefold() in files for p in parents):
            raise ValueError("artifact archive uses a file as a directory")
        target = root / relative
        current = root
        for component in Path(relative).parts:
            current /= component
            if current.is_symlink():
                raise ValueError("artifact archive member follows a symlink")
            if current.exists() and current != target and not current.is_dir():
                raise ValueError("artifact archive destination has a file as a directory")
        if target.exists() or target.is_symlink():
            raise ValueError("artifact archive member would overwrite an existing path")

    actual_total = 0
    for member, relative in rows:
        target = root / relative
        if member.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        actual_member = 0
        with archive.open(member) as source, target.open("xb") as output:
            while chunk := source.read(64 * 1024):
                actual_member += len(chunk)
                actual_total += len(chunk)
                if actual_member > limits.member_bytes or actual_total > limits.total_bytes:
                    raise ValueError("artifact archive exceeds decompressed-byte limits")
                output.write(chunk)
        if actual_member != member.file_size:
            raise ValueError("artifact archive member size does not match its declaration")


def _member_path(member: zipfile.ZipInfo) -> str:
    name = member.filename
    mode = stat.S_IFMT(member.external_attr >> 16)
    if mode not in (0, stat.S_IFREG, stat.S_IFDIR) or member.flag_bits & 1:
        raise ValueError("artifact archive contains a link, special or encrypted member")
    if name != member.orig_filename or "\\" in name or name.startswith("/"):
        raise ValueError("unsafe artifact archive path")
    return portable_member_path(name, directory=member.is_dir())


def portable_member_path(name: str, *, directory: bool = False) -> str:
    """Validate the shared portable path contract for archive/manifest members."""
    if "\\" in name or name.startswith("/") or "\0" in name:
        raise ValueError("unsafe artifact archive path")
    relative = name[:-1] if directory and name.endswith("/") else name
    parts = relative.split("/")
    if len(relative.encode("utf-8")) > 1024 or any(
        part in ("", ".", "..")
        or part != part.rstrip(" .")
        or any(char in '<>:"|?*' or ord(char) < 32 for char in part)
        or part.split(".", 1)[0].rstrip(" ").upper() in _RESERVED_NAMES
        or _ambiguous_component(part)
        or len(part.encode("utf-8")) > 240
        for part in parts
    ):
        raise ValueError("unsafe artifact archive path")
    return relative


def _ambiguous_component(part: str) -> bool:
    if part.isascii():
        return "\x7f" in part
    if any(unicodedata.category(ch) in {"Cf", "Cc", "Zl", "Zp"} for ch in part):
        return True
    # Keep non-Latin filenames usable while refusing a mixed-script identifier.
    for token in part.split("."):
        scripts = {unicodedata.name(ch, "").partition(" ")[0] for ch in token if ch.isalpha()}
        if "LATIN" in scripts and scripts.intersection({"CYRILLIC", "GREEK"}):
            return True
    return False


class PortableMemberNames:
    """Require one spelling for each path prefix and one entry per full name."""

    def __init__(self) -> None:
        self._spellings: dict[tuple[int, str], tuple[int, str]] = {}
        self._entries: set[int] = set()

    def add(self, relative: str) -> None:
        parent = 0
        for part in relative.split("/"):
            key = (parent, unicodedata.normalize("NFC", part).casefold())
            parent, spelling = self._spellings.setdefault(key, (len(self._spellings) + 1, part))
            if spelling != part:
                raise ValueError("artifact contains aliased or duplicate members")
        if parent in self._entries:
            raise ValueError("artifact contains aliased or duplicate members")
        self._entries.add(parent)
