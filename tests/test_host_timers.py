"""POSIX timer ownership when Core runs inside another Python host."""

import signal
import threading
import time
from contextlib import contextmanager

import pytest
from test_model_agents import _request

from eslams.agents import FunctionAgent
from eslams.deadlines import action_deadline, current_deadline
from eslams.runner import RunConfig, Runner, _alarm_supported, _call_agent

requires_timer = pytest.mark.skipif(not _alarm_supported(), reason="requires an idle POSIX timer")


@contextmanager
def host_timer():
    previous = signal.getsignal(signal.SIGALRM)

    def handler(signum, frame):
        pytest.fail("unexpectedly reached the host's 60-second deadline")

    signal.signal(signal.SIGALRM, handler)
    signal.setitimer(signal.ITIMER_REAL, 60, 3)
    try:
        yield handler
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def test_absent_timer_api_uses_worker(monkeypatch):
    monkeypatch.setattr("eslams.runner.signal", object())
    assert not _alarm_supported()
    seen = []

    def choose(request):
        seen.append(threading.current_thread())
        return request.legal_actions[0]

    action, markers, _ = _call_agent(FunctionAgent(choose), _request(), time_budget_ms=2000)
    assert action.action == 0 and not markers
    assert len(seen) == 1 and seen[0] is not threading.main_thread()


@requires_timer
def test_budgeted_run_does_not_borrow_an_embedding_hosts_timer(tmp_path):
    def choose(request):
        assert threading.current_thread() is not threading.main_thread()
        time.sleep(0.05)
        return request.legal_actions[0]

    with host_timer() as handler:
        before, interval = signal.getitimer(signal.ITIMER_REAL)
        started = time.monotonic()
        result = Runner().run(RunConfig(
            "tic-tac-toe", agent_1=FunctionAgent(choose), output_dir=tmp_path,
            max_turns=1, time_budget_ms=2000,
        ))
        elapsed = time.monotonic() - started
        after, repeat = signal.getitimer(signal.ITIMER_REAL)
        assert after == pytest.approx(before - elapsed, abs=0.02)
        assert signal.getsignal(signal.SIGALRM) is handler
        assert repeat == interval == 3
        assert len(result.trace_events) == 1


@requires_timer
def test_nested_callback_observes_the_outer_deadline():
    observed = []

    def nested(request):
        observed.append(current_deadline())
        return request.legal_actions[0]

    with host_timer(), action_deadline(1000):
        outer = current_deadline()
        response, markers, _ = _call_agent(FunctionAgent(nested), _request(), time_budget_ms=5000)
        assert observed == [outer]
        assert response.action == 0 and not markers
        assert current_deadline() == outer
