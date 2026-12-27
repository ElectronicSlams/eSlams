"""Redact diagnostic URLs without contacting endpoints or changing requests."""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import unquote_plus, urlsplit

from eslams.hashing import sha256_text

_URL = re.compile(r"""(?i)\b[a-z][a-z0-9+.-]{0,40}://[^\s<>"']+""")
_URL_KEYS = frozenset({"auth", "sig", "session", "session_id", "jwt", "passwd", "pwd"})
_MASK = "[REDACTED]"


def sensitive_url_key(name: str, sensitive: Callable[[str], bool]) -> bool:
    return sensitive(name) or name.casefold() in _URL_KEYS


def inspect_urls(
    text: str, sensitive: Callable[[str], bool], *, depth: int = 0,
) -> tuple[str, tuple[str, ...]]:
    """Return a display copy and the classes of unmasked fields encountered."""
    if "://" not in text:
        return text, ()
    if depth >= 4:
        return _MASK, ("nested URL beyond inspection limit",)
    risks: list[str] = []

    def parameters(raw: str, area: str) -> str:
        parts = re.split(r"([&;?])", raw)
        for index in range(0, len(parts), 2):
            key, sep, value = parts[index].partition("=")
            decoded = unquote_plus(value)
            if sensitive_url_key(unquote_plus(key), sensitive):
                if decoded != _MASK:
                    risks.append(f"sensitive URL {area}")
                    parts[index] = key + "=" + _MASK
            elif sep and "://" in decoded:
                _, nested = inspect_urls(decoded, sensitive, depth=depth + 1)
                if nested:
                    risks.extend(nested)
                    parts[index] = key + "=" + _MASK
        return "".join(parts)

    def replace(match: re.Match[str]) -> str:
        try:
            parsed = urlsplit(match.group())
            if "@" in parsed.netloc and not parsed.hostname:
                raise ValueError
            _ = parsed.port
        except ValueError:
            risks.append("invalid URL")
            return _MASK
        if "@" in parsed.netloc:
            risks.append("URL userinfo credentials")
        clean = parsed._replace(
            netloc=parsed.netloc.rsplit("@", 1)[-1],
            query=parameters(parsed.query, "query"),
            fragment=parameters(parsed.fragment, "fragment"),
        )
        return match.group() if clean == parsed else clean.geturl()

    result = _URL.sub(replace, text)
    return result, tuple(dict.fromkeys(risks))


def _plain_base(char: str) -> bool:
    # Adjacent printable ASCII or unified Han bases always have a grapheme
    # boundary between them. Do not guess at an unfamiliar script, joiner,
    # regional indicator, modifier or combining sequence.
    return " " <= char <= "~" or "\u4e00" <= char <= "\u9fff"


def _safe_cut(text: str, index: int) -> bool:
    return _plain_base(text[index - 1]) and _plain_base(text[index])


def diagnostic_excerpt(redacted: str) -> str:
    """Show the ends of sanitized text without splitting a user-visible character.

    A digest of the sanitized value distinguishes different omitted middles.
    If there is no known safe cut on one side, omit that side completely.
    """
    text = redacted.encode("utf-8", errors="backslashreplace").decode("utf-8")
    if len(text) <= 500:
        return text
    marker = f" …[truncated {sha256_text(text)[:31]}]… "
    available = 500 - len(marker)
    left = available * 2 // 3
    while left and not _safe_cut(text, left):
        left -= 1
    right = len(text) - (available - left)
    while right < len(text) and not _safe_cut(text, right):
        right += 1
    return text[:left] + marker + text[right:]
