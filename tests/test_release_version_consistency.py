from __future__ import annotations

import runpy
from pathlib import Path

import pytest

from eslams import __version__
from eslams.contracts.versions import CORE_PACKAGE_VERSION

ROOT = Path(__file__).resolve().parents[1]


def test_package_metadata_and_legacy_sealed_publisher_are_independent():
    check = runpy.run_path(str(ROOT / "scripts/server_release_check.py"))
    version = check["project_version"](ROOT / "pyproject.toml")
    assert version == __version__ == CORE_PACKAGE_VERSION == "1.0.1"
    verifier = runpy.run_path(str(ROOT / "scripts/verify_publish_bundle.py"))
    assert verifier["VERSION"] == "0.9.0"
    assert verifier["TAG"] == "v0.9.0"
    assert verifier["BUNDLE_NAME"] == "eslams-core-0.9.0-publish.zip"
    assert verifier["WHEEL"] == "eslams_core-0.9.0-py3-none-any.whl"
    assert verifier["SDIST"] == "eslams_core-0.9.0.tar.gz"


def test_publisher_is_bound_to_the_verified_101_wheel_only():
    workflow = (ROOT / ".github/workflows/publish.yml").read_text(encoding="utf-8")
    assert "workflow_dispatch:" in workflow
    assert "github.repository == 'ElectronicSlams/eSlams'" in workflow
    assert "github.ref == 'refs/heads/main'" in workflow
    assert "environment: pypi" in workflow
    assert "id-token: write" in workflow
    assert "contents: write" not in workflow
    assert "actions/checkout" not in workflow
    assert "source_commit=44e2d7b70e1fedb40744a7431a486b65029dc6fe" in workflow
    assert "commits/v1.0.1" in workflow and "releases/tags/v1.0.1" in workflow
    assert ".id == 480268466" in workflow and ".id == 873996589" in workflow
    assert "wheel=eslams_core-1.0.1-py3-none-any.whl" in workflow
    assert "digest=421c95972ea9d11db56c91a3f11171feb28cd31f2f469b3c49e4e069bf991bb1" in workflow
    assert '[[ "$EXPECTED_SHA256" == "$digest" ]]' in workflow
    assert "sha256sum --check" in workflow
    assert "https://pypi.org/pypi/eslams-core/1.0.1/json" in workflow
    assert '[[ "$status" == 404 ]]' in workflow
    assert "packages-dir: dist/" in workflow and "skip-existing: false" in workflow
    assert workflow.count("uses:") == 1 and "uses: pypa/gh-action-pypi-publish@" in workflow
    assert "0.9.0" not in workflow and "0.9.1" not in workflow


def test_generated_core_lite_versions_match_python_authority():
    generator = runpy.run_path(str(ROOT / "scripts/generate_core_lite_versions.py"))
    assert generator["TARGET"].read_text(encoding="utf-8") == generator["generated_typescript"]()
    import json
    for package in ("core-lite", "core-contracts"):
        metadata = json.loads((ROOT / "packages" / package / "package.json").read_text())
        assert metadata["version"] == CORE_PACKAGE_VERSION
        if package == "core-lite":
            assert metadata["dependencies"]["@eslams/core-contracts"] == CORE_PACKAGE_VERSION


@pytest.mark.parametrize("source", [
    '[tool.demo]\nversion="9.9.9"\n[project]\nversion="2.0.0rc1" # staged',
    'project.version = "2.0.0rc1"',
    'project = {version="2.0.0rc1"}',
    '["project"]\r\n"version" = \'2.0.0rc1\'\r\n',
    'notes = """\nversion = "9.9.9"\n"""\n[project]\nversion = "2.0.0rc1"',
])
def test_release_source_reads_only_static_project_version(tmp_path, source):
    check = runpy.run_path(str(ROOT / "scripts/server_release_check.py"))
    root = tmp_path / "pyproject.toml"
    root.write_bytes(source.encode("utf-8"))
    assert check["project_version"](root) == "2.0.0rc1"


@pytest.mark.parametrize("source", [
    '[tool.demo]\nversion="9.9.9"',
    '[project]\ndynamic=["version"]',
    'project.version = 2',
    'project.version = ""',
])
def test_release_check_requires_static_version(tmp_path, source):
    check = runpy.run_path(str(ROOT / "scripts/server_release_check.py"))
    root = tmp_path / "pyproject.toml"
    root.write_text(source, encoding="utf-8")
    with pytest.raises(ValueError, match="project.version"):
        check["project_version"](root)


def test_release_lock_and_receipt_versions_agree(tmp_path, monkeypatch):
    import hashlib
    import json
    import subprocess

    check = runpy.run_path(str(ROOT / "scripts/server_release_check.py"))
    tools = ROOT / "scripts/release_tools"
    lock = json.loads((tools / "package-lock.json").read_text(encoding="utf-8"))
    ts = lock["packages"]["node_modules/typescript"]
    assert ts["integrity"].startswith("sha512-")
    requirements = (tools / "requirements.txt").read_text(encoding="utf-8")
    for line in requirements.replace("\\\n", " ").splitlines():
        assert "==" in line and "--hash=sha256:" in line
    assert "hatchling==" in requirements
    tsc = tmp_path / "tsc.js"
    tsc.write_bytes(b"synthetic compiler")
    monkeypatch.setattr(
        subprocess, "check_output",
        lambda args, **kwargs: "v24.0.0\n" if len(args) == 2 else f'Version {ts["version"]}\n',
    )
    evidence = check["toolchain"]("node", tsc, {})
    assert evidence["node"] == "v24.0.0"
    assert evidence["typescript"] == ts["version"]
    assert evidence["tsc_sha256"] == hashlib.sha256(tsc.read_bytes()).hexdigest()
    assert any(package["name"] == "pytest" for package in evidence["python_packages"])
    assert all(set(package) == {"name", "version"} for package in evidence["python_packages"])
