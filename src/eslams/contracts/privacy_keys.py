"""Shared recognition of credential field names in receipts and public data."""

from __future__ import annotations

import re
import unicodedata

_CREDENTIALS = frozenset({
    "access_key", "access_key_id", "api_key", "apikey", "authorization", "auth_header",
    "client_secret", "cookie", "credential", "credentials", "password", "passwd", "pwd",
    "private_key", "proxy_authorization", "refresh_token", "secret", "secret_access_key",
    "secret_key", "set_cookie", "signature", "token", "x_api_key",
})
_SUFFIXES = tuple("_" + name for name in _CREDENTIALS)
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_SEPARATOR = re.compile(r"[^a-z0-9]+")
_LATIN = re.compile("[a-zA-Z]")
_OTHER_SCRIPT = re.compile("[\u0370-\u052f]")


def normalized_key(name: str) -> str:
    if not name.isascii():
        name = "".join(
            char for char in unicodedata.normalize("NFKD", name)
            if unicodedata.category(char) not in {"Cf", "Mn", "Mc", "Me"}
        )
        # Refuse ambiguous mixed-script identifiers. Independent translated
        # words and ordinary non-ASCII labels remain valid field names.
        for part in re.findall(r"[^\W\d_]+", name):
            if _LATIN.search(part) and _OTHER_SCRIPT.search(part):
                return "credential"
    name = _CAMEL.sub("_", name).casefold()
    return _SEPARATOR.sub("_", name).strip("_")


def sensitive_key(name: str) -> bool:
    normalized = normalized_key(name)
    if normalized.endswith("_per_token"):
        return False
    return normalized == "key" or normalized in _CREDENTIALS or normalized.endswith(_SUFFIXES)
