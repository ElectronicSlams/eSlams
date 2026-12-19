import pytest

from eslams.arenas.east_asian_board import ShogiArena


def _position(*, reverse=False, changes=()):
    board = [[None] * 9 for _ in range(9)]
    board[0][3:6] = ["l", "k", "l"]
    board[1][3] = board[1][5] = "s"
    board[2][4] = "G"
    board[8][8] = "K"
    for row, col, piece in changes:
        board[row][col] = piece
    if reverse:
        board = [[cell.swapcase() if cell else None for cell in row] for row in reversed(board)]
    active = "player_2" if reverse else "player_1"
    hands = {player: {"P": 1, "G": 1} for player in ShogiArena.players}
    return ShogiArena()._state(board=board, hands=hands, turn=10, active=active, seed=1,
                               outcome=None)


@pytest.mark.parametrize(("reverse", "square"), [(False, "5b"), (True, "5h")])
def test_pawn_drop_mate_rejected_for_either_seat_but_gold_drop_mate_is_legal(reverse, square):
    arena = ShogiArena()
    state = _position(reverse=reverse)
    active = state.active_player
    assert f"P*{square}" not in arena.legal_actions_for(state, active)
    assert f"P*{square}" not in arena.observation_for(state, active)["legal_moves"]
    with pytest.raises(ValueError, match="illegal shogi action"):
        arena.apply_action(state, active, f"P*{square}")
    result = arena.apply_action(state, active, f"G*{square}")
    assert result.outcome == {"winner": active, "reason": "no_legal_moves"}


@pytest.mark.parametrize(("change", "reply"), [
    ((0, 3, None), "5a6a"),  # escape
    ((2, 4, None), "5a5b"),  # king takes the pawn
    ((1, 3, "r"), "6b5b"),  # another piece takes the pawn
])
def test_checking_pawn_drop_with_a_reply_is_legal(change, reply):
    arena = ShogiArena()
    state = _position(changes=[change])
    checked = arena.apply_action(state, "player_1", "P*5b")
    assert not checked.terminal
    assert reply in arena.legal_actions_for(checked, "player_2")
    assert arena.apply_action(checked, "player_2", reply).turn == 12


def test_existing_pawn_can_move_to_give_mate():
    arena = ShogiArena()
    state = _position(changes=[(2, 3, "G"), (2, 4, "P")])
    final = arena.apply_action(state, "player_1", "5c5b")
    assert final.outcome == {"winner": "player_1", "reason": "no_legal_moves"}
