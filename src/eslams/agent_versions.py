"""Keep legacy fingerprints for unambiguous agent identities."""

from __future__ import annotations

import json

from eslams.hashing import canonical_json

PREFIX = "eslams.agent-versions.v2/"


def encode_agent_versions(rows: list[list[str]]) -> str:
    if any(
        player.startswith(PREFIX) or ":" in player or ":" in agent
        or any(";" in field for field in (player, agent, version))
        for player, agent, version in rows
    ):
        return PREFIX + canonical_json(rows)
    return ";".join(":".join(row) for row in rows)


def model_identity_by_player(value: str) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    if value.startswith(PREFIX):
        try:
            rows = json.loads(value[len(PREFIX):])
        except RecursionError as exc:
            raise ValueError("invalid structured agent versions") from exc
        if not isinstance(rows, list):
            raise ValueError("expected agent version rows")
        for row in rows:
            if not isinstance(row, list) or len(row) != 3 or not all(
                isinstance(field, str) for field in row
            ):
                raise ValueError("expected three strings per agent version row")
            player, agent, version = row
            if player in result:
                raise ValueError("duplicate player in agent versions")
            result[player] = {"agent_id": agent, "agent_version": version}
    else:
        for item in value.split(";"):
            parts = item.split(":", 2)
            if len(parts) == 3:
                result[parts[0]] = {"agent_id": parts[1], "agent_version": parts[2]}
    return result
