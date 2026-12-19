"""Small standard-library-only process environments for Core and source tools."""

from __future__ import annotations

import os
from pathlib import Path

# No caller-supplied command options, provider keys, proxy URLs or import paths.
_RUNTIME = frozenset({
    "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TMPDIR", "TEMP", "TMP",
    "LANG", "LC_ALL", "LC_CTYPE",
})


def child_environment() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key.upper() in _RUNTIME}
    env.update(PYTHONNOUSERSITE="1", PIP_CONFIG_FILE=os.devnull)
    return env


def registry_environment(providers: str | None) -> dict[str, str]:
    env = child_environment()
    selected = {item.strip().lower() for item in (providers or "").split(",") if item.strip()}
    for provider, name in (("openai", "OPENAI_API_KEY"), ("google", "GEMINI_API_KEY")):
        if (not selected or provider in selected) and name in os.environ:
            env[name] = os.environ[name]
    return env


def git_command(*args: str) -> list[str]:
    """Use a system Git installation for local, read-only source inspection."""
    if os.name == "nt":
        locations = [Path(r"C:\Program Files\Git\cmd\git.exe"),
                     Path(r"C:\Program Files (x86)\Git\cmd\git.exe")]
    else:
        locations = [Path(directory) / "git" for directory in os.defpath.split(os.pathsep)]
        locations.extend([Path("/usr/local/bin/git"), Path("/opt/homebrew/bin/git")])
    for path in locations:
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return [str(path), "--no-optional-locks", "-c", "core.fsmonitor=false",
                    "-c", f"core.hooksPath={os.devnull}", *args]
    raise FileNotFoundError("system Git is unavailable for source verification")


def git_environment() -> dict[str, str]:
    env = child_environment()
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    return env
