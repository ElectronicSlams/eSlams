"""Install a complete, flat schema bundle in a dedicated directory."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Callable

from eslams.output_lock import output_lock
from eslams.private_stage import private_stage


def _require_empty(path: Path) -> None:
    if path.is_symlink():
        raise ValueError("schema output directory must not be a symlink")
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise FileExistsError("choose a new or empty directory for the schema bundle")


def _install_in_cwd(files: list[Path], destination: Path) -> None:
    # The Python API historically accepts Path("."). Replacing the process's
    # working directory cannot update its existing handle. Link complete files
    # exclusively, install the manifest last and roll back ordinary errors.
    installed: list[tuple[Path, Path]] = []
    try:
        for file in files:
            target = destination / file.name
            os.link(file, target)
            installed.append((file, target))
    except BaseException:
        for file, target in reversed(installed):
            if target.exists() and os.path.samestat(file.stat(), target.lstat()):
                target.unlink()
        raise


def install_schema_bundle(
    output: Path,
    render: Callable[[Path], list[Path]],
    *,
    require_atomic: bool,
) -> list[Path]:
    _require_empty(output)
    destination = output.resolve()
    try:
        working = destination == Path.cwd().resolve()
    except FileNotFoundError:
        # An unlinked working directory cannot equal an existing output path.
        working = False
    if require_atomic and working:
        raise ValueError("choose a separate schema directory for atomic installation")
    parent = destination.parent
    missing = []
    while not parent.exists() and parent != parent.parent:
        missing.append(parent)
        parent = parent.parent
    for ancestor in reversed(missing):
        ancestor.mkdir(mode=0o700, exist_ok=True)
    guard = destination.with_name(f".{destination.name}.eslams-output.lock")
    # Keep the ownership record beside the payload so an interrupted
    # render can be recovered without including the lease in the bundle.
    with output_lock(guard), private_stage(destination.parent) as staged:
        _require_empty(destination)
        files = render(staged)
        # Confirm the final paths fit even when the stage name is shorter.
        for file in files:
            try:
                (destination / file.name).lstat()
            except FileNotFoundError:
                continue
            raise FileExistsError("schema output changed while writing")
        _require_empty(destination)
        if working:
            _install_in_cwd(files, destination)
        elif sys.platform == "win32" and destination.is_dir():
            # Windows cannot rename a directory over an existing empty one.
            destination.rmdir()
            try:
                staged.rename(destination)
            except BaseException:
                destination.mkdir(exist_ok=True)
                raise
        else:
            staged.rename(destination)
    return [output / file.name for file in files]
