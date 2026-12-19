"""Resolve both interpreter branches without depending on a package index."""
from __future__ import annotations

from pathlib import Path

import pytest
from packaging.requirements import Requirement

try:
    import tomllib
except ImportError:
    import tomli as tomllib


@pytest.mark.parametrize("version", ["3.10", "3.11", "3.12", "3.13"])
def test_http_dependencies_have_one_explicit_compatibility_path(version):
    source = Path(__file__).resolve().parents[1] / "pyproject.toml"
    requirements = tomllib.loads(source.read_text(encoding="utf-8"))["project"]["dependencies"]
    stacks = {
        "fastapi": ("0.162.5", "0.163.2"),
        "starlette": ("1.7.0", "1.8.0"),
        "uvicorn": ("0.54.0", "0.55.0"),
        "websockets": ("16.1.1", "17.0"),
    }
    active = [
        req for req in map(Requirement, requirements)
        if req.marker is None or req.marker.evaluate({"python_version": version})
    ]
    for name, (legacy, modern) in stacks.items():
        matches = [req for req in active if req.name == name]
        if name == "websockets" and version != "3.10":
            assert not matches  # Resolved transitively by uvicorn[standard].
            continue
        assert len(matches) == 1
        assert (legacy in matches[0].specifier) == (version == "3.10")
        assert (modern in matches[0].specifier) == (version != "3.10")
