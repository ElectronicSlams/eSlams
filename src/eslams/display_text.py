"""Readable display encodings for public exports. Preserve decoded data."""

from __future__ import annotations

import json
import unicodedata

from eslams.hashing import sha256_text


def _hidden(char: str) -> bool:
    return char == "\x85" or unicodedata.category(char) in {"Cf", "Zl", "Zp"}


def escaped_controls(encoded: str) -> str:
    """Escape formatting and line separators in encoded JSON without changing values."""
    if encoded.isascii():
        return encoded
    escapes = {
        ord(char): json.dumps(char, ensure_ascii=True)[1:-1]
        for char in set(encoded)
        if _hidden(char)
    }
    return encoded.translate(escapes) if escapes else encoded


def replay_filename(stem: str) -> str:
    """Use a visible spelling for format controls in an inferred filename."""
    clean = "".join(
        f"-u{ord(char):04x}-" if _hidden(char) or not char.isprintable() else char
        for char in stem
    )
    if len(clean.encode("utf-8")) > 240:
        prefix = clean.encode("utf-8")[:210].decode("utf-8", errors="ignore")
        clean = f"{prefix}-{sha256_text(stem)[7:23]}"
    return f"{clean}.replay.html"
