"""Redact diagnostic URLs without contacting endpoints or changing requests."""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import unquote_plus, urlsplit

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
