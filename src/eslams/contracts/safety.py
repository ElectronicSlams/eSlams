"""No-secret safety scanning for public replay and publication outputs."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from eslams.json_input import check_json_shape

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

    check_json_shape(payload)
    issues: list[SafetyIssue] = []
    _scan(payload, root=root, issues=issues)
    return issues


def assert_public_payload_safe(payload: Any, *, root: str = "$") -> None:
    issues = scan_public_payload(payload, root=root)
    if issues:
        issue = issues[0]
        raise ValueError(f"unsafe public payload key at {issue.path}: {issue.key}")


def _scan(payload: Any, *, root: str, issues: list[SafetyIssue]) -> None:
    if isinstance(payload, dict):
        for key, value in payload.items():
            key_text = str(key)
            path = f"{root}.{key_text}"
            if DENIED_KEY_RE.search(key_text) and not _allowed_public_key(path, key_text):
                issues.append(
                    SafetyIssue(
                        path=path,
                        key=key_text,
                        reason="public payload keys must not expose private/provider/debug data",
                    )
                )
            _scan(value, root=path, issues=issues)
    elif isinstance(payload, list):
        for index, value in enumerate(payload):
            _scan(value, root=f"{root}[{index}]", issues=issues)


def _allowed_public_key(path: str, key: str) -> bool:
    """Allow action descriptor tokens without allowing auth/provider tokens."""

    if key not in {"token", "prompt_label"}:
        return False
    return _looks_like_action_descriptor_path(path)


def _looks_like_action_descriptor_path(path: str) -> bool:
    return (
        ".legal_action_descriptors[" in path
        or ".rows[" in path
        or path.startswith("$.action_descriptor.")
    )
