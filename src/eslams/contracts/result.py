"""Game result contracts and validators for Core 0.5."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from eslams.contracts.versions import COOPERATIVE_RESULT_SCHEMA_VERSION, GAME_RESULT_SCHEMA_VERSION


@dataclass(frozen=True)
class GameResultContract:
    mode: str
    result_types: tuple[str, ...]
    score_type: str
    winner_required: bool
    draw_allowed: bool
    placements_allowed: bool
    evaluated_player: str | None = None
    schema_version: str = GAME_RESULT_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schemaVersion": self.schema_version,
            "mode": self.mode,
            "resultTypes": list(self.result_types),
            "scoreType": self.score_type,
            "winnerRequired": self.winner_required,
            "drawAllowed": self.draw_allowed,
            "placementsAllowed": self.placements_allowed,
        }
        if self.evaluated_player is not None:
            payload["evaluatedPlayer"] = self.evaluated_player
        return payload


def result_contract_for_topology(topology: dict[str, Any]) -> GameResultContract:
    mode = str(topology["mode"])
    if mode == "cooperative":
        return GameResultContract(
            mode=mode,
            result_types=("score",),
            score_type="cooperative_score",
            winner_required=False,
            draw_allowed=False,
            placements_allowed=False,
            schema_version=COOPERATIVE_RESULT_SCHEMA_VERSION,
        )
    if mode == "solo_score":
        return GameResultContract(
            mode=mode,
            result_types=("score",),
            score_type=str(topology.get("scoreType", "reward")),
            winner_required=False,
            draw_allowed=False,
            placements_allowed=False,
            evaluated_player="player_1",
        )
    multi_seat = mode == "multi_seat"
    draw_allowed = topology.get("drawAllowed") is True
    placements_allowed = multi_seat and topology.get("placementsAllowed") is True
    result_types = ["winner"]
    if draw_allowed:
        result_types.append("draw")
    if placements_allowed:
        result_types.append("placement")
    result_types.append("points")
    if multi_seat:
        result_types.append("chips")
    return GameResultContract(
        mode=mode,
        result_types=tuple(result_types),
        score_type=str(topology.get("scoreType", "placement" if multi_seat else "win_loss_draw")),
        winner_required=topology.get("winnerRequired") is not False,
        draw_allowed=draw_allowed,
        placements_allowed=placements_allowed,
    )


def _finite_score(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def validate_result(payload: dict[str, Any], topology: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    mode = topology.get("mode")
    controlled = topology.get("controlledPlayers")
    if (
        not isinstance(controlled, list)
        or not controlled
        or not all(isinstance(player, str) and player for player in controlled)
        or len(set(controlled)) != len(controlled)
    ):
        return ["topology.controlledPlayers must be distinct nonempty seat names"]
    expected_version = (
        COOPERATIVE_RESULT_SCHEMA_VERSION if mode == "cooperative" else GAME_RESULT_SCHEMA_VERSION
    )
    if payload.get("schemaVersion") != expected_version:
        errors.append("result.schemaVersion is unsupported")
    if payload.get("mode") != mode:
        errors.append("result.mode must match topology.mode")
    if payload.get("terminal") is not True:
        errors.append("result.terminal must be true")

    scores = payload.get("scores")
    if not isinstance(scores, dict):
        errors.append("result.scores must be an object")
        return errors
    if set(scores) != set(controlled):
        errors.append("result.scores must include exactly the controlled players")
    for player in controlled:
        if not _finite_score(scores.get(player)):
            errors.append(f"result.scores.{player} must be finite")
    if errors:
        return errors

    placements = payload.get("placements")
    if placements is not None and (
        mode != "multi_seat" or topology.get("placementsAllowed") is not True
    ):
        errors.append("placements are not allowed by topology")
    if mode == "cooperative":
        if payload.get("winner") is not None or payload.get("draw") is not False:
            errors.append("cooperative result cannot name an individual winner or draw")
        if payload.get("resultType") != "score":
            errors.append("cooperative resultType must be score")
        if any(scores[player] != scores[controlled[0]] for player in controlled):
            errors.append("cooperative seats must share the same team score")
    elif mode == "solo_score":
        evaluated = topology.get("evaluatedPlayer")
        if evaluated not in controlled or payload.get("evaluatedPlayer") != evaluated:
            errors.append("solo result evaluatedPlayer must match topology")
        if payload.get("winner") is not None:
            errors.append("solo result winner must be null")
        if payload.get("draw") is not False:
            errors.append("solo result draw must be false")
        primary_score = payload.get("primaryScore")
        if not _finite_score(primary_score):
            errors.append("solo result primaryScore must be finite")
        elif isinstance(evaluated, str) and primary_score != scores.get(evaluated):
            errors.append("solo result primaryScore must equal the evaluated player's score")
        if payload.get("resultType") != "score":
            errors.append("solo resultType must be score")
    elif mode in ("head_to_head", "multi_seat"):
        contract = result_contract_for_topology(topology)
        winner = payload.get("winner")
        draw = payload.get("draw")
        kind = payload.get("resultType")
        best = max(scores.values())
        if kind not in contract.result_types:
            errors.append(f"{mode} resultType is unsupported")
        if type(draw) is not bool or draw != (kind == "draw"):
            errors.append("draw must be a boolean matching resultType")
        if draw is True:
            if winner is not None or not contract.draw_allowed:
                errors.append("a draw must be allowed by topology and have no winner")
            if sum(score == best for score in scores.values()) < 2:
                errors.append("a draw requires at least two top-scoring seats")
        elif winner is None:
            if contract.winner_required or kind == "winner":
                errors.append("a winner is required outside an allowed draw")
        elif not isinstance(winner, str) or winner not in controlled or scores[winner] != best:
            errors.append("winner must be a top-scoring controlled player")

        if kind == "placement" and placements is None:
            errors.append("placement results require placements")
        if placements is not None and contract.placements_allowed:
            if (
                not isinstance(placements, list)
                or not all(isinstance(player, str) for player in placements)
                or len(placements) != len(controlled)
                or set(placements) != set(controlled)
            ):
                errors.append("placements must include each controlled player once")
            elif winner is not None and placements[0] != winner:
                errors.append("the named winner must place first")
            elif any(scores[a] < scores[b] for a, b in zip(placements, placements[1:])):
                errors.append("placements must follow descending scores")
    else:
        errors.append("result topology mode is unsupported")
    return errors


def no_secret_example() -> dict[str, Any]:
    return {
        "schemaVersion": GAME_RESULT_SCHEMA_VERSION,
        "mode": "head_to_head",
        "terminal": True,
        "winner": "player_1",
        "draw": False,
        "scores": {"player_1": 1, "player_2": 0},
        "resultType": "winner",
        "reason": "four_in_a_row",
    }
