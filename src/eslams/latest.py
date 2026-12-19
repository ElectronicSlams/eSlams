"""Publish the two latest aliases through one relative directory pointer."""

from __future__ import annotations

import errno
import os
import stat
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import uuid4

from eslams.output_lock import output_lock
from eslams.path_install import entry, install, move_new, require_entry

_STATE = ".eslams-latest"


@contextmanager
def _serialized(root: Path) -> Iterator[None]:
    """Serialize only the short pointer update, never the match itself."""
    deadline = time.monotonic() + 5.0
    with ExitStack() as ownership:
        while True:
            try:
                ownership.enter_context(output_lock(root / ".latest.eslams-output.lock"))
                break
            except FileExistsError as exc:
                if "in use" not in str(exc):
                    raise
                if time.monotonic() >= deadline:
                    raise OSError(errno.EBUSY, "latest publication is busy") from exc
                time.sleep(0.01)
        yield


def _directory(path: Path) -> None:
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("latest state requires real directories")


def _link_info(path: Path) -> os.stat_result | None:
    info = entry(path)
    if info is not None and not stat.S_ISLNK(info.st_mode):
        raise FileExistsError(f"refusing to replace non-symlink latest path: {path}")
    return info


def _set_link(path: Path, target: Path, *, directory: bool) -> None:
    previous = _link_info(path)
    if previous is not None and path.readlink() == target:
        return
    temporary = path.with_name(f".latest-{uuid4().hex}.link")
    temporary.symlink_to(target, target_is_directory=directory)
    incoming = temporary.lstat()
    try:
        install(temporary, path, previous, incoming)
    finally:
        current = entry(temporary)
        if current is not None and (
            os.path.samestat(current, incoming)
            or (previous is not None and os.path.samestat(current, previous))
        ):
            temporary.unlink()


def _retire_link(path: Path) -> None:
    previous = _link_info(path)
    if previous is None:
        return
    saved = path.with_name(f".latest-{uuid4().hex}.link")
    move_new(path, saved)
    try:
        require_entry(saved, previous)
    except BaseException:
        move_new(saved, path)
        raise
    saved.unlink()


def _generation(state: Path, expanded: Path, *, archive: bool) -> Path:
    run_id = expanded.name.removesuffix(".eslams.d")
    directory = state / (run_id + ("-pair" if archive else "-expanded"))
    _directory(directory)
    # Keep older generations available to readers already traversing them.
    targets = {"expanded": expanded.name}
    if archive:
        targets["archive"] = expanded.with_suffix("").name
    for name, filename in targets.items():
        alias = directory / name
        target = Path("..") / ".." / filename
        if entry(alias) is None:
            alias.symlink_to(target, target_is_directory=name == "expanded")
        if _link_info(alias) is None or alias.readlink() != target:
            raise ValueError("unexpected link in latest generation")
    if not archive and entry(directory / "archive") is not None:
        raise ValueError("unexpected archive in expanded latest generation")
    return directory


def _prior_target(link: Path) -> Path | None:
    if _link_info(link) is None:
        return None
    target = link.readlink()
    if target.parent not in {Path("."), link.parent}:
        return None
    return link.parent / target.name


def publish_latest(
    *, output_dir: Path, artifact_path: Path, expanded_path: Path, archive: bool,
) -> None:
    root = output_dir.resolve()
    if expanded_path.parent != root or (archive and artifact_path != expanded_path.with_suffix("")):
        raise ValueError("latest targets must belong to one run directory")
    package = root / "latest.eslams"
    expanded = root / "latest.eslams.d"
    with _serialized(root):
        _link_info(package)
        _link_info(expanded)
        state = root / _STATE
        _directory(state)
        current = state / "current"
        generation = _generation(state, expanded_path, archive=archive)
        if _link_info(current) is None:
            # During migration both conventional aliases continue naming the
            # previous pair until the single pointer commits the new generation.
            previous = _prior_target(expanded)
            if previous is not None and previous.name.endswith(".eslams.d"):
                prior_pair = _prior_target(package) == previous.with_suffix("")
                prior = _generation(state, previous, archive=prior_pair)
                _set_link(current, Path(prior.name), directory=True)
        indirect = Path(_STATE) / "current"
        if archive:
            _set_link(package, indirect / "archive", directory=False)
        else:
            _retire_link(package)
        _set_link(expanded, indirect / "expanded", directory=True)
        _set_link(current, Path(generation.name), directory=True)
