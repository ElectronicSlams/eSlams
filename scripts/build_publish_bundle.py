"""Seal already verified server artifacts for the isolated trusted publisher."""
from __future__ import annotations

import argparse
import io
import json
import os
import stat
import subprocess
import zipfile
from pathlib import Path

from verify_publish_bundle import (
    BUNDLE_NAME,
    MANIFEST,
    MAX_BUNDLE_BYTES,
    PROJECT,
    SDIST,
    TAG,
    VERSION,
    WHEEL,
    digest,
    read_json,
    require,
    verify_bundle,
)

REQUIRED_CHECKS = {
    "ruff", "mypy", "typescript-contracts", "typescript-lite", "pytest", "arena-versions",
    "portable-bytes", "build", "twine", "distribution-consumers",
}


MAX_RECEIPT_BYTES = 128 * 1024


def _bounded_file(path: Path, limit: int, label: str, declared: int | None = None) -> bytes:
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode), f"{label} must be a regular file")
    require(info.st_size <= limit, f"{label} byte limit")
    if declared is not None:
        require(type(declared) is int and info.st_size == declared, f"{label} size mismatch")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        require(stat.S_ISREG(opened.st_mode) and os.path.samestat(info, opened),
                f"{label} changed before reading")
        data = stream.read(info.st_size + 1)
    require(len(data) == info.st_size, f"{label} changed during reading")
    return data


def seal(dist: Path, receipt_path: Path, commit: str) -> bytes:
    receipt_bytes = _bounded_file(receipt_path, MAX_RECEIPT_BYTES, "verification receipt")
    receipt = read_json(receipt_bytes)
    require(receipt.get("status") == "passed" and receipt.get("source_commit") == commit
            and receipt.get("version") == VERSION, "server verification identity/status")
    steps = receipt.get("steps")
    require(isinstance(steps, list) and len(steps) == len(REQUIRED_CHECKS), "required check count")
    require(all(isinstance(row, dict) and type(row.get("exit_code")) is int
                and row["exit_code"] == 0 for row in steps), "server check failed")
    require({row.get("name") for row in steps} == REQUIRED_CHECKS, "missing server check")
    counts = receipt.get("pytest_counts")
    require(isinstance(counts, dict) and type(counts.get("tests")) is int
            and counts["tests"] > 0 and all(type(counts.get(key)) is int and counts[key] == 0
                                           for key in ("errors", "failures", "skipped")),
            "server pytest acceptance missing")
    require({p.name for p in dist.iterdir()} == {WHEEL, SDIST}, "unexpected distribution files")
    require(all((dist / name).is_file() and not (dist / name).is_symlink()
                for name in (WHEEL, SDIST)), "distribution must be a regular file")
    evidence = receipt.get("artifacts")
    require(isinstance(evidence, list) and len(evidence) == 2, "artifact count")
    sizes = {row.get("filename"): row.get("size") for row in evidence
             if isinstance(row, dict) and isinstance(row.get("filename"), str)}
    require(set(sizes) == {WHEEL, SDIST} and all(type(size) is int and size > 0
                                               for size in sizes.values()), "artifact sizes")
    require(sum(sizes.values()) <= MAX_BUNDLE_BYTES, "distribution byte limit")
    files = {name: _bounded_file(dist / name, MAX_BUNDLE_BYTES, "distribution", sizes[name])
             for name in (WHEEL, SDIST)}
    rows = [{"filename": name, "size": len(data), "sha256": digest(data)}
            for name, data in sorted(files.items())]
    require(receipt.get("artifacts") == rows, "artifacts changed after verification")
    manifest = {"schema_version": "eslams.pypi-handoff.v1", "project": PROJECT,
                "version": VERSION, "tag": TAG, "source_commit": commit,
                "verification": {"status": "passed", "receipt_sha256": digest(receipt_bytes)},
                "artifacts": rows}
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        entries = {MANIFEST: (json.dumps(manifest, sort_keys=True, separators=(",", ":"))
                              + "\n").encode(), **files}
        for name, data in sorted(entries.items()):
            member = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            member.compress_type = zipfile.ZIP_DEFLATED
            member.create_system = 3
            member.external_attr = (stat.S_IFREG | 0o444) << 16
            archive.writestr(member, data)
    data = output.getvalue()
    verify_bundle(data, expected_digest=digest(data), commit=commit)
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    require(not subprocess.check_output(["git", "status", "--porcelain"], cwd=root,
                                        text=True).strip(), "source changed after verification")
    require(args.out.name == BUNDLE_NAME, "unexpected bundle filename")
    data = seal(args.dist, args.receipt, commit)
    with args.out.open("xb") as output:
        output.write(data)
    print(json.dumps({"source_commit": commit, "version": VERSION,
                      "bundle": args.out.name, "sha256": digest(data), "size": len(data)}))


if __name__ == "__main__":
    main()
