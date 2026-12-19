"""Render user-controlled fields in a single terminal line."""

from __future__ import annotations

from unicodedata import bidirectional


def line_text(value: object, *, token: bool = False) -> str:
    """Keep controls and right-to-left runs from changing adjacent fields."""
    text = str(value)
    if text.isascii() and text.isprintable() and (
        not token or not any(c in text for c in " =\\")
    ):
        return text
    rendered = []
    for char in text:
        if token and char == "\\":
            rendered.append("\\\\")
        elif (
            not char.isprintable() or bidirectional(char) in {"R", "AL", "AN"}
            or (token and char in " =")
        ):
            rendered.append(
                f"\\u{ord(char):04x}" if ord(char) < 65536 else f"\\U{ord(char):08x}"
            )
        else:
            rendered.append(char)
    return "".join(rendered)
