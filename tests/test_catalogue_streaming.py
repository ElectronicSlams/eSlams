import io
import json

import pytest

from eslams import bench
from eslams.cli import main


def test_availability_json_writes_first_row_before_requesting_the_next(monkeypatch):
    output = io.StringIO()
    first = {"model": "one", "provider": "example", "game_id": "chess"}
    second = {**first, "model": "two"}

    def rows():
        yield first
        assert '"one"' in output.getvalue()
        yield second

    monkeypatch.setattr("eslams.cli.iter_availability_rows", rows)
    monkeypatch.setattr("sys.stdout", output)
    assert main(["catalogue", "availability", "--json"]) == 0
    assert json.loads(output.getvalue()) == [first, second]
    output.seek(0)
    output.truncate()
    monkeypatch.setattr("eslams.cli.iter_availability_rows", lambda: iter([]))
    assert main(["catalogue", "availability", "--json"]) == 0
    assert json.loads(output.getvalue()) == []


@pytest.mark.parametrize("count", [0, -1, bench.MAX_ITERATIONS + 1])
def test_both_benchmark_entry_points_refuse_out_of_range_before_output(count, tmp_path):
    output = tmp_path / "report.json"
    args = [
        "arena-step",
        "--games",
        "tic-tac-toe",
        "--iterations",
        str(count),
        "--json",
        str(output),
    ]
    assert main(["bench", *args]) == 1
    with pytest.raises(SystemExit) as failure:
        bench.main(args)
    assert failure.value.code == 2 and not output.exists()


def test_benchmark_ceiling_is_inclusive(monkeypatch):
    monkeypatch.setattr(bench, "_benchmark_game", lambda **kwargs: kwargs)
    for n in (1, bench.MAX_ITERATIONS):
        rows = bench.arena_step_benchmark(games=["chess"], iterations=n)
        assert rows[0]["iterations"] == n
    for invalid in [True, 1.5, "1"]:
        with pytest.raises(ValueError, match="iterations"):
            bench.arena_step_benchmark(games=["chess"], iterations=invalid)
