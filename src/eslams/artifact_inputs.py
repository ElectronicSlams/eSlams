"""Select validated, distinct artifacts for aggregate exports."""

from __future__ import annotations

import json
import stat
import warnings
from pathlib import Path

from eslams.artifacts import RUNNER_SIGNATURE_PATH, ArtifactValidator, open_artifact
from eslams.hashing import sha256_file, sha256_json

_LATEST = {"latest.eslams", "latest.eslams.d"}


def _candidates(directory: Path) -> list[Path]:
    """Walk real directories, treating each artifact as an opaque leaf."""
    pending = [directory]
    candidates = []
    while pending:
        for path in pending.pop().iterdir():
            name = path.name.casefold()
            mode = path.lstat().st_mode
            alias = stat.S_ISLNK(mode) or getattr(path, "is_junction", lambda: False)()
            if name in _LATEST:
                if not alias:
                    warnings.warn(f"skipping reserved latest name {path.name!r}", stacklevel=2)
                continue
            if name.endswith((".eslams", ".eslams.d")):
                if alias or not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                    warnings.warn(f"skipping non-regular artifact {path.name!r}", stacklevel=2)
                else:
                    candidates.append(path)
            elif stat.S_ISDIR(mode) and not alias:
                if name.startswith(".eslams-artifact-") or name == ".git":
                    continue
                pending.append(path)
    return sorted(candidates, key=lambda item: item.relative_to(directory).as_posix())


def _inspect(path: Path) -> tuple[str, str]:
    with open_artifact(path) as root:
        report = ArtifactValidator().validate_report(root, profile="auto")
        if not report.valid or not report.artifact_id:
            details = "; ".join(report.errors) or "missing artifact identity"
            raise ValueError(f"invalid artifact {path.name!r}: {details}")
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        # Reruns can have different wall clocks and timing sidecar lengths.
        # All other manifest evidence and the signature must agree for a duplicate.
        manifest.pop("created_at", None)
        manifest.pop("unhashed_files", None)
        manifest["files"] = sorted(manifest["files"], key=lambda entry: entry["path"])
        signature = root / RUNNER_SIGNATURE_PATH
        digest = sha256_json(
            {
                "manifest": manifest,
                "signature": sha256_file(signature) if signature.is_file() else None,
                "status": report.signature.to_dict(),
            }
        )
        return report.artifact_id, digest


def artifact_inputs(*, directory: Path | None = None, artifact: Path | None = None) -> list[Path]:
    if (directory is None) == (artifact is None):
        raise ValueError("provide exactly one artifact or artifact directory")
    if artifact is not None:
        candidates = [artifact]
    else:
        assert directory is not None
        if not directory.is_dir():
            raise ValueError("artifact directory does not exist or is not a directory")
        candidates = _candidates(directory)
    selected: dict[str, Path] = {}
    evidence: dict[str, str] = {}
    siblings: dict[str, str] = {}
    for path in candidates:
        identity, digest = _inspect(path)
        suffix = ".eslams.d" if path.name.casefold().endswith(".eslams.d") else ".eslams"
        stem = path.as_posix()[: -len(suffix)]
        if siblings.setdefault(stem, identity) != identity:
            raise ValueError(f"conflicting archive and expanded artifacts for {path.name!r}")
        if evidence.setdefault(identity, digest) != digest:
            raise ValueError(f"conflicting manifest or signature for artifact {identity}")
        selected.setdefault(identity, path.resolve())
    if not selected:
        raise ValueError(
            "no artifacts found; aggregate output requires at least one valid artifact"
        )
    return [selected[key] for key in sorted(selected)]
