"""Preserve the distinction between omitted and explicitly empty CLI values."""

from __future__ import annotations

import argparse
from pathlib import Path


def path_value(text: str) -> Path:
    if not text.strip():
        raise ValueError("path must not be empty")
    if text.startswith(("$HOME/", "${HOME}/")):
        raise ValueError("unexpanded HOME in path. Use ~/ or an absolute path")
    try:
        return Path(text).expanduser()
    except RuntimeError as exc:
        raise ValueError("cannot resolve the named home directory") from exc


def cli_path(text: str) -> Path:
    try:
        return path_value(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def game_names(text: str) -> list[str]:
    names = [name.strip() for name in text.split(",")]
    if not all(names):
        raise ValueError("--games must contain nonempty game IDs")
    return names
