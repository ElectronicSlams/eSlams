"""Immutable source provenance shared by source and packaged Core builds."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from eslams._child_environment import git_command, git_environment

PACKAGED_CORE_COMMIT: str | None = None
# git archive substitutes this only when exporting an actual commit.
ARCHIVED_CORE_COMMIT = "$Format:%H$"

_COMMIT_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")


def core_source_commit() -> str:
    """Return the exact source commit, failing closed when it cannot be proven."""

    if PACKAGED_CORE_COMMIT is not None:
        if not _COMMIT_RE.fullmatch(PACKAGED_CORE_COMMIT):
            raise RuntimeError("packaged Core source commit is malformed")
        return PACKAGED_CORE_COMMIT

    if _COMMIT_RE.fullmatch(ARCHIVED_CORE_COMMIT):
        return ARCHIVED_CORE_COMMIT

    root = Path(__file__).resolve().parents[2]
    try:
        top_level = subprocess.run(
            git_command("rev-parse", "--show-toplevel"),
            cwd=root,
            env=git_environment(),
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        ).stdout.strip()
        if Path(top_level).resolve() != root.resolve():
            raise RuntimeError("Core source is not inside its own Git checkout")
        status = subprocess.run(
            git_command("status", "--porcelain=v1", "--untracked-files=normal"),
            cwd=root, env=git_environment(), check=True,
            capture_output=True, timeout=5,
        )
        if status.stdout:
            raise RuntimeError("Core source checkout has uncommitted changes")
        commit = subprocess.run(
            git_command("rev-parse", "--verify", "HEAD"),
            cwd=root,
            env=git_environment(),
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Core source commit is unavailable") from exc
    if not _COMMIT_RE.fullmatch(commit):
        raise RuntimeError("Core source commit is malformed")
    return commit
