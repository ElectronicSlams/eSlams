"""Stage exports without deleting inputs or pre-existing output directories."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from eslams.output_lock import output_lock


@contextmanager
def staged_directory(
    output: Path, *, sources: Sequence[Path] = (), public: bool = False
) -> Iterator[Path]:
    """Commit a completed export to a new directory on the same filesystem.

    Existing outputs are deliberately refused. The sibling lock prevents two
    Core exporters from racing to install the same destination. Cleanup owns
    only the lock and temporary directory created by this invocation.
    """
    if output.is_symlink():
        raise ValueError("output directory must not be a symlink")
    destination = output.resolve()
    cwd = Path.cwd().resolve()
    if cwd == destination or cwd.is_relative_to(destination):
        raise ValueError("output directory must not be the working directory or its ancestor")
    if (destination / ".git").exists():
        raise ValueError("output directory must not be a Git checkout")
    for source in sources:
        resolved = source.resolve()
        if destination.is_relative_to(resolved) or resolved.is_relative_to(destination):
            raise ValueError("output directory must be separate from every input path")
    _require_new_destination(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    lock = destination.with_name(f".{destination.name}.eslams-output.lock")
    with output_lock(lock), tempfile.TemporaryDirectory(
        prefix=f".{destination.name}.eslams-output-", dir=destination.parent
    ) as temporary:
        staged = Path(temporary)
        if public:
            # Apply the caller's umask inside the private staging directory. Never
            # change the process-wide umask or expose work in progress to readers.
            staged = staged / "bundle"
            staged.mkdir(mode=0o755)
        yield staged
        _require_new_destination(destination)
        staged.rename(destination)


def _require_new_destination(path: Path, *, kind: str = "directory") -> None:
    if path.exists() or path.is_symlink():
        if kind == "file":
            raise FileExistsError(
                f"output file already exists: {path}; pass overwrite=True to replace it "
                "or choose a new output file"
            )
        raise FileExistsError(f"output already exists: {path}; choose a new output directory")


@contextmanager
def staged_file(
    output: Path, *, overwrite: bool = False, sources: Sequence[Path] = (),
    public: bool = False,
) -> Iterator[Path]:
    """Yield an owned temporary file and install it only after successful writing."""
    if output.is_symlink():
        raise ValueError("output file must not be a symlink")
    destination = output.resolve()
    for source in sources:
        resolved = source.resolve()
        if destination == resolved or (resolved.is_dir() and destination.is_relative_to(resolved)):
            raise ValueError("output file must be separate from every input path")
        if destination.exists() and resolved.exists() and destination.samefile(resolved):
            raise ValueError("output file must not alias an input file")
    if destination.is_dir():
        raise IsADirectoryError(f"output is a directory: {destination}")
    if not overwrite:
        _require_new_destination(destination, kind="file")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".eslams-output-", dir=destination.parent
    ) as directory:
        temporary = Path(directory) / "output"
        temporary.touch(mode=0o644 if public else 0o600, exist_ok=False)
        yield temporary
        if output.is_symlink():
            raise ValueError("output file must not be a symlink")
        if overwrite:
            os.replace(temporary, destination)
        else:
            # Linking the completed file cannot replace a concurrent writer.
            os.link(temporary, destination)


def write_text_file(
    output: Path, text: str, *, overwrite: bool = False, sources: Sequence[Path] = (),
    public: bool = False,
) -> Path:
    """Install complete UTF-8/LF text, refusing input aliases and implicit overwrite."""
    with staged_file(output, overwrite=overwrite, sources=sources, public=public) as temporary, \
            temporary.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    return output.resolve()
