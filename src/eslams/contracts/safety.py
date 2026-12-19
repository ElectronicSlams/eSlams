"""No-secret safety scanning for public replay and publication outputs."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from eslams.contracts.privacy_keys import normalized_key, sensitive_key

DENIED_KEY_RE = re.compile(
    r"(^|[_.-])"
    r"(private|provider|prompt|response|token|request|header|secret|api[-_]?key|debug|raw)"
    r"($|[_.-])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SafetyIssue:
    path: str
    key: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path, "key": self.key, "reason": self.reason}


def scan_public_payload(payload: Any, *, root: str = "$") -> list[SafetyIssue]:
    """Recursively reject keys that can carry private/provider internals."""

    issues: list[SafetyIssue] = []
    _scan(payload, root=root, segments=(), issues=issues)
    return issues


def assert_public_payload_safe(payload: Any, *, root: str = "$") -> None:
    issues = scan_public_payload(payload, root=root)
    if issues:
        issue = issues[0]
        raise ValueError(f"unsafe public payload key at {issue.path}: {issue.key}")


def _scan(
    payload: Any, *, root: str, segments: tuple[str | int, ...], issues: list[SafetyIssue],
) -> None:
    if isinstance(payload, dict):
        for key, value in payload.items():
            key_text = str(key)
            path = f"{root}.{key_text}"
            denied = DENIED_KEY_RE.search(normalized_key(key_text)) or sensitive_key(key_text)
            if denied and not _allowed_public_key(segments, payload, key_text):
                issues.append(
                    SafetyIssue(
                        path=path,
                        key=key_text,
                        reason="public payload keys must not expose private/provider/debug data",
                    )
                )
            _scan(value, root=path, segments=(*segments, key_text), issues=issues)
    elif isinstance(payload, list):
        for index, value in enumerate(payload):
            _scan(value, root=f"{root}[{index}]", segments=(*segments, index), issues=issues)


def _allowed_public_key(
    segments: tuple[str | int, ...], row: dict[Any, Any], key: str,
) -> bool:
    """Recognize immediate descriptor fields, independent of display path spelling."""
    if key == "key":
        # Metadata display cells use "key" as the label for a public scalar.
        return (
            len(segments) >= 2 and segments[-2] == "display_cells"
            and isinstance(segments[-1], int) and set(row) == {"key", "value"}
        )
    if key not in {"token", "prompt_label"}:
        return False
    is_descriptor = segments == ("action_descriptor",) or (
        len(segments) == 2 and isinstance(segments[1], int)
        and segments[0] in {"rows", "legal_action_descriptors"}
    )
    return is_descriptor and all(
        isinstance(row.get(field), str) for field in ("token", "label", "prompt_label", "verb")
    )
