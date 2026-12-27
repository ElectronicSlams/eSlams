"""Select validated, distinct artifacts for aggregate exports."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from eslams.artifact_snapshot import ArtifactSnapshot
from eslams.artifacts import ArtifactValidationReport, ArtifactValidator, artifact_snapshot


@dataclass(frozen=True)
class ArtifactSelection:
    """Retain identity between discovery and a bounded single-artifact projection."""

    path: Path
    report: ArtifactValidationReport

    @contextmanager
    def open(self) -> Iterator[tuple[ArtifactSnapshot, ArtifactValidationReport]]:
        with artifact_snapshot(self.path) as view:
            report = ArtifactValidator().validate_report(view, profile="auto")
            if not report.valid or report != self.report:
                raise ValueError(f"artifact changed since selection: {self.path.name!r}")
            yield view, report


def artifact_inputs(*, directory: Path | None = None, artifact: Path | None = None) -> list[Path]:
    return [item.path for item in select_artifacts(directory=directory, artifact=artifact)]


def select_artifacts(
    *, directory: Path | None = None, artifact: Path | None = None,
) -> list[ArtifactSelection]:
    if (directory is None) == (artifact is None):
        raise ValueError("provide exactly one artifact or artifact directory")
    if artifact is not None:
        candidates = [artifact]
    else:
        assert directory is not None
        if not directory.is_dir():
            raise ValueError("artifact directory does not exist or is not a directory")
        candidates = [
            path
            for path in sorted(directory.iterdir())
            if path.name.endswith((".eslams", ".eslams.d"))
            and not path.name.startswith("latest.eslams")
            and not (path.name.endswith(".eslams.d") and path.with_suffix("").is_file())
        ]
    selected: dict[str, ArtifactSelection] = {}
    for path in candidates:
        report = ArtifactValidator().validate_report(path, profile="auto")
        if not report.valid or not report.artifact_id:
            details = "; ".join(report.errors) or "missing artifact identity"
            raise ValueError(f"invalid artifact {path.name}: {details}")
        assert report.artifact is not None
        selected.setdefault(report.artifact_id, ArtifactSelection(Path(report.artifact), report))
    if not selected:
        raise ValueError(
            "no artifacts found; aggregate output requires at least one valid artifact"
        )
    return [selected[key] for key in sorted(selected)]
