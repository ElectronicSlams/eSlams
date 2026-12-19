"""Public eSlams framework.

eSlams Core gives agent builders a small, strict contract:

* implement POST /act or use a local Python agent
* run against an eSlams arena
* produce a deterministic trace, replay, score, and artifact
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

from eslams.artifacts import (
    ArtifactManifest,
    ArtifactValidationReport,
    ArtifactValidator,
    SignatureValidationStatus,
    extract_provider_usage,
    extract_public_manifest,
    extract_validation_summary,
    open_artifact,
    read_member,
    write_artifact,
)
from eslams.contracts import schema_versions
from eslams.contracts.versions import CORE_PACKAGE_VERSION
from eslams.core_contract import core_step, engine_capabilities, prompt_package
from eslams.protocol import ActRequest, ActResponse
from eslams.state import ArenaState

if TYPE_CHECKING:
    from eslams.agents import MockProviderAgent
    from eslams.chess_uci import UciChessAgent
    from eslams.runner import RunConfig, Runner


# HTTP client CLI dependencies can initialize terminal styles using the
# embedding process's random generator. Load adapters only on explicit use.
_ADAPTERS = {
    "MockProviderAgent": "agents",
    "UciChessAgent": "chess_uci",
    "RunConfig": "runner",
    "Runner": "runner",
}


def __getattr__(name: str) -> Any:
    if name in _ADAPTERS.values():
        return import_module(f".{name}", __name__)
    module = _ADAPTERS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{module}", __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | _ADAPTERS.keys() | set(_ADAPTERS.values()))


__all__ = [
    "ActRequest",
    "ActResponse",
    "ArenaState",
    "ArtifactManifest",
    "ArtifactValidationReport",
    "ArtifactValidator",
    "MockProviderAgent",
    "RunConfig",
    "Runner",
    "SignatureValidationStatus",
    "UciChessAgent",
    "core_step",
    "engine_capabilities",
    "extract_provider_usage",
    "extract_public_manifest",
    "extract_validation_summary",
    "open_artifact",
    "prompt_package",
    "read_member",
    "schema_versions",
    "write_artifact",
]

__version__ = CORE_PACKAGE_VERSION
