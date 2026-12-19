"""Linux-only exec trampoline for a trusted local UCI engine.

Run as a fresh isolated interpreter. Never execute Python in preexec_fn in
the multi-threaded runner. The final engine replaces this process in place.
"""

from __future__ import annotations

import ctypes
import os
import signal
import sys

_PR_SET_PDEATHSIG = 1


def main(parent: int, engine: str) -> int:
    if sys.platform != "linux" or not os.path.isabs(engine) or os.getppid() != parent:
        return 1
    prctl = ctypes.CDLL(None, use_errno=True).prctl
    prctl.argtypes = [ctypes.c_int, *([ctypes.c_ulong] * 4)]
    prctl.restype = ctypes.c_int
    if prctl(_PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0) != 0:
        return 1
    # A parent that exited before registration sent no signal. Check again
    # before starting work so the engine cannot run in that window.
    if os.getppid() != parent:
        return 1
    os.execv(engine, [engine])


if __name__ == "__main__":
    raise SystemExit(main(int(sys.argv[1]), sys.argv[2]))
