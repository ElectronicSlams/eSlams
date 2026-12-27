"""Keep chess draw checks shared between public state and legal actions."""

import chess
import pytest

from eslams.arenas.chess import ChessArena, _draw_claim_actions


def test_initial_state_checks_repetition_once(monkeypatch):
    calls = 0
    original = chess.Board.can_claim_threefold_repetition

    def counted(board):
        nonlocal calls
        calls += 1
        return original(board)

    monkeypatch.setattr(chess.Board, "can_claim_threefold_repetition", counted)
    ChessArena().initial_state(1)
    assert calls == 1


@pytest.mark.parametrize("halfmove_clock", [98, 99, 100])
def test_fifty_move_claim_actions_match_direct_check(halfmove_clock):
    board = chess.Board()
    board.halfmove_clock = halfmove_clock
    arena = ChessArena()
    state = arena._state(board=board, turn=0, seed=1, outcome=None)
    legal = arena.legal_actions_for(state, state.active_player)
    assert [move for move in legal if move.startswith("claim-draw")] == _draw_claim_actions(board)
