"""Local decision agent for two public-information Core arenas."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from eslams.arena import _same_json_action
from eslams.arenas.chess import ChessArena, _draw_claim_actions, board_from_fen_and_history
from eslams.arenas.tic_tac_toe import TicTacToeArena, _winner
from eslams.deadlines import action_deadline, current_deadline, remaining_seconds
from eslams.decisions import Choice, ChoiceAdapter, DecisionError, Question, select
from eslams.hashing import canonical_json, sha256_json
from eslams.protocol import ActRequest, ActResponse
from eslams.providers.decisions import NativeChoices


def _grid(request: ActRequest) -> tuple[dict[str, Any], list[int]]:
    obs = request.observation
    board = obs.get("board")
    if (
        not isinstance(board, list)
        or len(board) != 9
        or any(cell not in ("X", "O", None) for cell in board)
        or _winner(board)
        or board.count(None) != 9 - request.turn_id
        or board.count("X") != (request.turn_id + 1) // 2
    ):
        raise DecisionError("invalid_board")
    mark = "X" if request.turn_id % 2 == 0 else "O"
    if obs.get("mark") != mark or request.active_player != (
        "player_1" if mark == "X" else "player_2"
    ):
        raise DecisionError("wrong_actor")
    legal = [i for i, cell in enumerate(board) if cell is None]
    if not _same_json_action(obs.get("legal_squares"), legal):
        raise DecisionError("stale_legal_set")
    return {"board": board, "mark": mark}, legal


def _chess(request: ActRequest) -> tuple[dict[str, Any], list[str]]:
    obs = request.observation
    fen = obs.get("fen")
    history = obs.get("san_history")
    if (
        not isinstance(fen, str)
        or len(fen) > 160
        or not isinstance(history, list)
        or len(history) != request.turn_id
        or len(history) >= ChessArena.max_turns
        or any(not isinstance(move, str) or len(move) > 16 for move in history)
    ):
        raise DecisionError("invalid_board")
    try:
        board = board_from_fen_and_history(fen, history)
    except (ValueError, OverflowError):
        raise DecisionError("invalid_board") from None
    # Core can recover a FEN when history is inconsistent. This local agent
    # deliberately supports standard-start positions only, including draw claims.
    if (
        not board.is_valid()
        or board.is_game_over()
        or board.fen() != fen
        or len(board.move_stack) != request.turn_id
        or board.ply() != request.turn_id
    ):
        raise DecisionError("invalid_board")
    color = "white" if board.turn else "black"
    actor = "player_1" if board.turn else "player_2"
    if (
        request.active_player != actor
        or obs.get("color") != color
        or obs.get("side_to_move_player") != actor
        or obs.get("side_to_move") != color
    ):
        raise DecisionError("wrong_actor")
    legal = sorted(move.uci() for move in board.legal_moves) + _draw_claim_actions(board)
    if not _same_json_action(obs.get("legal_actions"), legal):
        raise DecisionError("stale_legal_set")
    return {"fen": board.fen(), "color": color}, legal


def _position(request: ActRequest) -> tuple[Question, dict[str, int | str]]:
    if not request.legal_actions:
        raise DecisionError("empty_legal_set")
    if request.observation.get("you_are") != request.active_player:
        raise DecisionError("wrong_actor")
    game = request.arena
    if (game.id, game.version) == (TicTacToeArena.id, TicTacToeArena.version):
        view, squares = _grid(request)
        actions: dict[str, int | str] = {f"v1_s{i}": i for i in squares}
        rule = "Choose a winning square. Indices 0–8 run row-major from top left."
    elif (game.id, game.version) == (ChessArena.id, ChessArena.version):
        view, moves = _chess(request)
        actions = {"v1_" + move.replace(":", "_"): move for move in moves}
        rule = "Choose the strongest legal UCI move or listed draw claim."
    else:
        raise DecisionError("unsupported_arena")
    if not _same_json_action(request.legal_actions, list(actions.values())):
        raise DecisionError("stale_legal_set")
    scope = sha256_json(
        [
            request.run_id,
            request.episode_id,
            request.turn_id,
            game.to_dict(),
            request.agent.to_dict(),
            request.active_player,
        ]
    )
    choices = tuple(Choice(key, f"Play {value}") for key, value in actions.items())
    return Question(canonical_json({"game": game.id, **view}), rule, choices, scope), actions


@dataclass(frozen=True)
class DecisionAgent:
    """Local contract evaluation only. There is no provider registry or credential lookup."""

    adapter: ChoiceAdapter = field(repr=False)
    timeout_ms: int = 5000
    min_probability: float | None = None
    id: str = field(default="local-decision", init=False)
    version: str = field(default="1.0.0", init=False)

    def act(self, request: ActRequest) -> ActResponse:
        if type(self.timeout_ms) is not int or not 0 < self.timeout_ms <= 300_000:
            raise DecisionError("invalid_timeout")
        # Validate the versioned protocol even for callers constructing dataclasses directly.
        # Ask about an isolated snapshot. Check the original position after
        # the callback so a caller moving on still invalidates the answer.
        caller_request = request
        request = ActRequest.from_mapping(request.to_dict())
        if (request.agent.id, request.agent.version) != (self.id, self.version):
            raise DecisionError("wrong_agent")
        policy = request.metadata.get("model_execution_policy")
        if policy and policy["output"]["mode"] != "provider_default":
            raise DecisionError("unsupported_output_control")
        with action_deadline(min(self.timeout_ms, request.time_budget_ms or self.timeout_ms)):
            question, actions = _position(request)
            remaining_seconds(current_deadline())
            if len(actions) == 1:
                # Native APIs require at least two choices. No fabricated second action.
                return ActResponse(
                    action=next(iter(actions.values())), metadata={"decision": "forced_no_call"}
                )
            selection = select(
                self.adapter,
                question,
                timeout_ms=self.timeout_ms,
                min_probability=self.min_probability,
            )
            if selection.selected is None:
                raise DecisionError("abstained")
            if _position(caller_request) != (question, actions):
                raise DecisionError("stale_position")
            remaining_seconds(current_deadline())
            metadata: dict[str, Any] = {
                "decision": "local_choice_v1",
                "probability": selection.probability,
            }
            if isinstance(self.adapter, NativeChoices):
                metadata["requested_contract"] = self.adapter.api.name
                metadata["requested_model"] = self.adapter.api.capabilities.model
            return ActResponse(
                action=actions[selection.selected],
                confidence=selection.answer.confidence,
                metadata=metadata,
            )
