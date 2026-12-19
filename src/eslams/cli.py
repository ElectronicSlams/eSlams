"""eSlams command line interface."""

from __future__ import annotations

import argparse
import errno
import json
import os
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

import eslams.arenas  # noqa: F401
from eslams.agents import HttpAgent, ModelProviderAgent
from eslams.arena import registry
from eslams.arena_transport import (
    deserialize_state,
    legal_actions_page,
    smoke_all_arenas,
    start_session,
    step_session,
)
from eslams.artifacts import ArtifactValidator, public_result_summary_for_score
from eslams.bench import arena_step_benchmark
from eslams.catalogue import availability_rows, game_catalogue_rows, model_catalogue_rows
from eslams.chess_uci import UciChessAgent
from eslams.contracts.json_schema import export_schemas
from eslams.contracts.pricing import PriceCardReference
from eslams.contracts.provider import ProviderRuntimeConfig
from eslams.contracts.versions import (
    CORE_PACKAGE_VERSION,
    CORE_PROMPT_VERSION,
    LEGACY_CORE_PROMPT_VERSION,
    RUNNER_VERSION,
)
from eslams.core_contract import core_step, engine_capabilities, prompt_package
from eslams.eval_runtime import (
    ResumeInvariant,
    append_progress_event,
    load_resume_checkpoint,
    progress_event,
    should_skip_case,
)
from eslams.fixtures import ARTIFACT_FIXTURE_KINDS, create_artifact_fixture
from eslams.golden import golden_fixture_bundle
from eslams.native_runner import add_native_cli, native_cli
from eslams.observation_budgets import all_observation_budget_reports
from eslams.official import merge_official_results
from eslams.output import write_text_file
from eslams.planning import battlefield_plan, official_plan, public_match_plan
from eslams.protocol import ActRequest
from eslams.provider_preflight import provider_models_result, provider_preflight
from eslams.providers import azure, fireworks, load_provider_registry, moonshot, writer
from eslams.providers.byteplus import API_KEY_ENV as BYTEPLUS_API_KEY_ENV
from eslams.providers.byteplus import canonical_provider as byteplus_provider
from eslams.providers.deepseek import canonical_provider as canonical_deepseek_provider
from eslams.providers.deepseek import validate_model as validate_deepseek_model
from eslams.providers.poolside import API_KEY_ENV as POOLSIDE_API_KEY_ENV
from eslams.providers.poolside import normalize_provider
from eslams.providers.sensenova import API_KEY_ENV as SENSENOVA_API_KEY_ENV
from eslams.providers.sensenova import PROVIDER_ALIASES as SENSENOVA_ALIASES
from eslams.providers.stepfun import API_KEY_ENV as STEPFUN_API_KEY_ENV
from eslams.providers.xai import canonical_provider
from eslams.providers.xai import validate_model as validate_xai_model
from eslams.providers.xiaomi import canonical_provider as canonical_xiaomi_provider
from eslams.providers.zai import canonical_provider as canonical_zai_provider
from eslams.public_replay import (
    create_uploaded_smoke_fixture,
    export_public_replay,
    validate_public_replay,
)
from eslams.publication_export import export_publication_bundle, validate_publication_bundle
from eslams.rendering import renderer_vocabulary_rows
from eslams.replay import render_replay_html
from eslams.runner import FAILURE_POLICIES, RunConfig, Runner
from eslams.runner_health import current_runner_health
from eslams.runner_result import runner_job_result_from_artifact


class _CliParser(argparse.ArgumentParser):
    json_errors = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs["allow_abbrev"] = False
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> NoReturn:
        if self.json_errors:
            payload = {"error": message, "usage": self.format_usage().strip()}
            self.exit(2, json.dumps(payload) + "\n")
        super().error(message)


def _parse_cli(parser: argparse.ArgumentParser, argv: list[str] | None) -> argparse.Namespace:
    """Name a mistyped option even if a required argument is also absent."""
    tokens = sys.argv[1:] if argv is None else argv
    active = parser
    # Subcommands precede all command-specific arguments. Stop at the leaf
    # so an option value that happens to name a command stays a value.
    start = 0
    for token in tokens:
        sub = next((a for a in active._actions if isinstance(a, argparse._SubParsersAction)), None)
        if sub is None:
            break
        if token not in sub.choices:
            if not token.startswith("-"):
                # Let argparse diagnose an unknown command before its options.
                return parser.parse_args(tokens)
            break
        active = sub.choices[token]
        start += 1
    args = tokens[start:]
    if "--" in args:
        args = args[:args.index("--")]
    options = active._option_string_actions
    assert isinstance(active, _CliParser)
    active.json_errors = any(
        name in args and name in options and options[name].nargs == 0
        for name in ("--json", "--summary-json", "--runner-result-json")
    )
    for arg in args:
        if arg in ("--help", "-h", "-V", "--version") and arg in options:
            break
        name = arg.partition("=")[0]
        if name.startswith("--") and name not in options:
            active.error(f"unrecognized argument: {name!r}")
    parsed = parser.parse_args(tokens)
    for key, value in vars(parsed).items():
        if isinstance(value, (str, Path)) and "\x00" in str(value):
            label = key.replace("_", "-")
            raise ValueError(f"{label} contains a null character")
    return parsed


def _agent_port(value: str) -> int:
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("--port must be between 1 and 65535")
    return port


def main(argv: list[str] | None = None) -> int:
    """Installed console and module entry point, with actionable user errors."""
    try:
        status = _main(argv)
        sys.stdout.flush()
        return status
    except BrokenPipeError:
        # Avoid a second buffered-write exception during interpreter shutdown.
        try:
            descriptor = sys.stdout.fileno()
        except (AttributeError, OSError, ValueError):
            return 0
        with open(os.devnull, "w", encoding="utf-8", newline="\n") as sink:
            os.dup2(sink.fileno(), descriptor)
        return 0
    except (KeyError, ValueError, OSError) as exc:
        if os.getenv("ESLAMS_DEBUG", "").strip().lower() in {"1", "true", "yes", "on"}:
            raise
        message = str(exc)
        if isinstance(exc, KeyError) and len(exc.args) == 1:
            message = str(exc.args[0])
        elif isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
            message = "not enough disk space to finish writing output. Free space and retry."
        elif isinstance(exc, FileNotFoundError):
            message = f"path not found: {exc.filename or message}"
        elif isinstance(exc, FileExistsError):
            message = message.replace("overwrite=True or --overwrite", "--overwrite")
            message = message.replace("overwrite=True", "--overwrite")
        print(f"error: {message}", file=sys.stderr)
        return 1


def _main(argv: list[str] | None = None) -> int:
    parser: argparse.ArgumentParser = _CliParser(
        prog="eslams",
        description="Run, validate, and replay eSlams artifacts.",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"eslams-core {CORE_PACKAGE_VERSION}",
        help="Print the installed Core package version.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Create a local eSlams workspace.")

    sub.add_parser("arenas", help="List built-in arenas.")
    add_native_cli(sub)

    arena = sub.add_parser("arena", help="Arena transport helper commands.")
    arena_sub = arena.add_subparsers(dest="arena_command", required=True)
    arena_smoke = arena_sub.add_parser("smoke", help="Smoke-test stateless arena transport.")
    arena_smoke.add_argument(
        "--all", action="store_true", required=True, help="Smoke every registered arena."
    )
    arena_smoke.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    arena_start = arena_sub.add_parser("start", help="Start an interactive Arena session.")
    arena_start.add_argument(
        "--game",
        required=True,
        choices=registry.list(),
        help="Registered game ID for this command.",
    )
    arena_start.add_argument(
        "--variant", help="Defaults to the game's catalogue variant. Only some use standard."
    )
    arena_start.add_argument(
        "--seed", type=int, default=1, help="Signed integer deterministic seed (default: 1)."
    )
    arena_start.add_argument(
        "--players-json",
        required=True,
        help="JSON object mapping each required seat to a human or model player declaration.",
    )
    arena_start.add_argument(
        "--options-json", default="{}", help="JSON object of Arena session options (default: {})."
    )
    arena_step = arena_sub.add_parser("step", help="Apply one action token to a session.")
    arena_step.add_argument(
        "--state",
        type=Path,
        required=True,
        help="Path to state JSON; Arena commands also accept saved start/step responses.",
    )
    arena_step.add_argument(
        "--player-id",
        required=True,
        help="Seat making the action or requesting its legal-action page.",
    )
    arena_step.add_argument(
        "--action-token",
        required=True,
        help="Exact legal action token from the session action descriptors.",
    )
    arena_page = arena_sub.add_parser(
        "legal-actions-page",
        help="Page/search legal action descriptors for a session.",
    )
    arena_page.add_argument(
        "--state",
        type=Path,
        required=True,
        help="Path to state JSON; Arena commands also accept saved start/step responses.",
    )
    arena_page.add_argument(
        "--player-id",
        required=True,
        help="Seat making the action or requesting its legal-action page.",
    )
    arena_page.add_argument("--query", help="Case-insensitive legal-action search text.")
    arena_page.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum legal-action rows per page (default: 50; values clamp to 1-200).",
    )
    arena_page.add_argument(
        "--cursor", help="Opaque cursor returned by a previous legal-action page."
    )

    arena_page.add_argument(
        "--allow-legacy-cursor", action="store_true",
        help="Explicit migration mode for old unbound numeric offsets; new cursors stay bound.",
    )

    core = sub.add_parser("core", help="Core v2 contract helper commands.")
    core_sub = core.add_subparsers(dest="core_command", required=True)
    core_step_cmd = core_sub.add_parser("step", help="Apply one CoreStepRequest v2.")
    core_step_cmd.add_argument(
        "--request",
        type=Path,
        required=True,
        help="Path to the request JSON object described by this command's contract.",
    )
    core_prompt = core_sub.add_parser("prompt", help="Generate a prompt package for a state.")
    core_prompt.add_argument(
        "--game",
        required=True,
        choices=registry.list(),
        help="Registered game ID for this command.",
    )
    core_prompt.add_argument(
        "--state",
        type=Path,
        required=True,
        help="Path to state JSON; Arena commands also accept saved start/step responses.",
    )
    core_prompt.add_argument(
        "--actor-id", help="Seat whose observation and legal actions should populate the prompt."
    )
    core_prompt.add_argument(
        "--prompt-version", choices=[CORE_PROMPT_VERSION, LEGACY_CORE_PROMPT_VERSION],
        default=CORE_PROMPT_VERSION,
        help="Prompt content version; legacyv2 retains its historical24-record window.",
    )
    core_prompt.add_argument(
        "--history", type=Path,
        help='Actor-authorized public history JSON object: {"history": [...]}.',
    )
    core_capabilities = core_sub.add_parser(
        "capabilities",
        help="Emit engine and speculative-precompute capabilities.",
    )
    core_capabilities.add_argument(
        "--game", choices=registry.list(), help="Registered game ID for this command."
    )
    core_budgets = core_sub.add_parser("budgets", help="Report compact observation budgets.")
    core_budgets.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    core_golden = core_sub.add_parser("golden", help="Emit Core golden fixtures.")
    core_golden.add_argument(
        "--games",
        default="tic-tac-toe,connect-four",
        help="Comma-separated game IDs to include in this fixture or benchmark.",
    )
    core_golden.add_argument(
        "--out", type=Path, help="Destination path for this command's generated file or directory."
    )
    core_golden.add_argument("--overwrite", action="store_true", help="Replace an existing file.")

    bench = sub.add_parser("bench", help="Core benchmark helper commands.")
    bench_sub = bench.add_subparsers(dest="bench_command", required=True)
    bench_arena_step = bench_sub.add_parser("arena-step", help="Benchmark Core arena steps.")
    bench_arena_step.add_argument(
        "--games",
        default="tic-tac-toe,connect-four",
        help="Comma-separated game IDs to include in this fixture or benchmark.",
    )
    bench_arena_step.add_argument(
        "--iterations",
        type=int,
        default=100,
        help="Positive number of benchmark iterations per game (default: 100).",
    )
    bench_arena_step.add_argument("--json", type=Path, help="Emit structured JSON output.")

    schemas = sub.add_parser("schemas", help="Export versioned contract schemas.")
    schemas_sub = schemas.add_subparsers(dest="schemas_command", required=True)
    schemas_export = schemas_sub.add_parser("export", help="Write JSON schema files.")
    schemas_export.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Destination path for this command's generated file or directory.",
    )

    artifact = sub.add_parser("artifact", help="Artifact helper commands.")
    artifact_sub = artifact.add_subparsers(dest="artifact_command", required=True)
    artifact_public = artifact_sub.add_parser(
        "public-export",
        help="Export a no-secret public replay package.",
    )
    artifact_public.add_argument(
        "artifact",
        type=Path,
        help="Existing artifact directory or .eslams ZIP to validate or export.",
    )
    artifact_public.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Destination path for this command's generated file or directory.",
    )

    fixtures = sub.add_parser("fixtures", help="Generate deterministic fixtures.")
    fixtures_sub = fixtures.add_subparsers(dest="fixtures_command", required=True)
    fixtures_replay = fixtures_sub.add_parser("replay", help="Generate replay fixtures.")
    fixtures_replay.add_argument(
        "--kind",
        choices=["uploaded-smoke"],
        required=True,
        help="Choose the fixture or publication kind shown in the allowed values.",
    )
    fixtures_replay.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Destination path for this command's generated file or directory.",
    )
    fixtures_artifact = fixtures_sub.add_parser("artifact", help="Generate artifact fixtures.")
    fixtures_artifact.add_argument(
        "--kind",
        choices=list(ARTIFACT_FIXTURE_KINDS),
        required=True,
        help="Choose the fixture or publication kind shown in the allowed values.",
    )
    fixtures_artifact.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Destination path for this command's generated file or directory.",
    )
    fixtures_artifact.add_argument(
        "--overwrite",
        action="store_true",
        help="Explicitly replace existing output at this destination.",
    )

    catalogue = sub.add_parser("catalogue", help="Export public catalogue rows.")
    catalogue_sub = catalogue.add_subparsers(dest="catalogue_command", required=True)
    for name in ("games", "models", "availability", "renderers"):
        command = catalogue_sub.add_parser(name, help=f"Export {name} catalogue rows.")
        command.add_argument(
            "--json", action="store_true", help="Emit complete catalogue rows as JSON."
        )

    plan = sub.add_parser("plan", help="Create deterministic no-secret eval plans.")
    plan_sub = plan.add_subparsers(dest="plan_command", required=True)
    plan_official = plan_sub.add_parser("official", help="Plan an official eval suite.")
    plan_official.add_argument(
        "--suite",
        required=True,
        help="Official planning suite; supported: public-smoke. Empty eligibility fails clearly.",
    )
    plan_official.add_argument(
        "--providers",
        default="",
        help="Comma-separated provider namespaces; registry updates produce a filtered snapshot.",
    )
    plan_official.add_argument(
        "--arenas",
        default="",
        help="Comma-separated registered arena IDs; unknown or empty selections fail.",
    )
    plan_official.add_argument(
        "--shard-count",
        type=int,
        default=1,
        help="Positive shard count (default: 1); plan shards cannot exceed case count or 1024.",
    )
    plan_official.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    plan_battlefield = plan_sub.add_parser("battlefield", help="Plan Battlefield cases.")
    plan_battlefield.add_argument(
        "--pairs",
        default="",
        help=(
            "Comma-separated provider:model showcase references; planning makes no inference calls."
        ),
    )
    plan_battlefield.add_argument(
        "--arenas",
        default="",
        help="Comma-separated registered arena IDs; unknown or empty selections fail.",
    )
    plan_battlefield.add_argument(
        "--shard-count",
        type=int,
        default=1,
        help="Positive shard count (default: 1); plan shards cannot exceed case count or 1024.",
    )
    plan_battlefield.add_argument(
        "--json", action="store_true", help="Emit structured JSON output."
    )
    plan_public = plan_sub.add_parser("public-match", help="Plan a public match request.")
    plan_public.add_argument(
        "--request",
        type=Path,
        required=True,
        help="Path to the request JSON object described by this command's contract.",
    )
    plan_public.add_argument(
        "--shard-count",
        type=int,
        default=1,
        help="Positive shard count (default: 1); plan shards cannot exceed case count or 1024.",
    )
    plan_public.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    plan_progress = plan_sub.add_parser("progress", help="Append a progress JSONL event.")
    plan_progress.add_argument(
        "--plan",
        type=Path,
        required=True,
        help=(
            "Path to an existing evaluation plan JSON envelope; contents and plan_hash are checked."
        ),
    )
    plan_progress.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Destination path for this command's generated file or directory.",
    )
    plan_progress.add_argument(
        "--current-case", help="Case ID currently executing, for progress diagnostics."
    )
    plan_progress.add_argument(
        "--completed-cases",
        type=int,
        default=0,
        help="Non-negative count of completed cases (default: 0).",
    )
    plan_progress.add_argument(
        "--failed-cases",
        type=int,
        default=0,
        help="Non-negative count of failed cases (default: 0).",
    )
    plan_progress.add_argument(
        "--skipped-cases",
        type=int,
        default=0,
        help="Non-negative count of skipped cases (default: 0).",
    )
    plan_progress.add_argument(
        "--elapsed-seconds",
        type=float,
        default=0.0,
        help="Finite non-negative elapsed time used to estimate case rate and remaining time.",
    )
    plan_progress.add_argument(
        "--provider-latencies-ms",
        default="",
        help="Comma-separated non-negative latency samples in milliseconds.",
    )
    plan_resume = plan_sub.add_parser("resume-check", help="Check if a case can be skipped.")
    plan_resume.add_argument(
        "--checkpoint",
        type=Path,
        required=True,
        help="Path to an existing resume checkpoint JSON file.",
    )
    plan_resume.add_argument(
        "--case-id",
        required=True,
        help="Stable non-empty case identity; required for Official case publication eligibility.",
    )
    plan_resume.add_argument(
        "--artifact-digest",
        required=True,
        help="Exact artifact digest used to match a completed resume record.",
    )
    plan_resume.add_argument(
        "--model-id",
        required=True,
        help="Exact provider:model identity required for resume matching.",
    )
    plan_resume.add_argument(
        "--suite-fingerprint",
        required=True,
        help="Exact suite fingerprint recorded in case context or resume identity.",
    )
    plan_resume.add_argument(
        "--runner-version",
        required=True,
        help="Recorded Runner implementation version used in artifact or resume context.",
    )
    plan_resume.add_argument(
        "--plan-hash",
        required=True,
        help="Exact deterministic plan hash recorded in case context or resume identity.",
    )

    publish = sub.add_parser("publish", help="Publication bundle helpers.")
    publish_sub = publish.add_subparsers(dest="publish_command", required=True)
    publish_export = publish_sub.add_parser(
        "export",
        help="Export deterministic publication bundle files.",
    )
    publish_export.add_argument(
        "--kind",
        choices=["official-proof", "battlefield-sample", "uploaded-replay"],
        required=True,
        help="Choose the fixture or publication kind shown in the allowed values.",
    )
    publish_export.add_argument(
        "--plan",
        type=Path,
        help=(
            "Path to an existing evaluation plan JSON envelope; contents and plan_hash are checked."
        ),
    )
    publish_export.add_argument(
        "--artifacts",
        type=Path,
        help="Directory of source artifacts; latest pointers and duplicate identities are skipped.",
    )
    publish_export.add_argument(
        "--artifact", type=Path, help="Path to one existing artifact directory or .eslams archive."
    )
    publish_export.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Destination path for this command's generated file or directory.",
    )
    publish_validate = publish_sub.add_parser(
        "validate",
        help="Validate a deterministic publication bundle.",
    )
    publish_validate.add_argument(
        "bundle", type=Path, help="Existing publication bundle directory to validate."
    )
    publish_validate.add_argument(
        "--json", action="store_true", help="Emit structured JSON output."
    )

    official = sub.add_parser("official", help="Official result helpers.")
    official_sub = official.add_subparsers(dest="official_command", required=True)
    official_merge = official_sub.add_parser("merge", help="Merge official result artifacts.")
    official_merge.add_argument(
        "run_dir",
        type=Path,
        help="Existing directory of valid artifacts to merge; empty input fails.",
    )
    official_merge.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Destination path for this command's generated file or directory.",
    )

    providers = sub.add_parser("providers", help="Provider runtime helper commands.")
    providers_sub = providers.add_subparsers(dest="providers_command", required=True)
    providers_preflight = providers_sub.add_parser("preflight", help="Preflight a provider model.")
    providers_preflight.add_argument(
        "--provider", required=True, help="Provider namespace to inspect or call."
    )
    providers_preflight.add_argument(
        "--model", required=True, help="Provider-native requested model ID for preflight."
    )
    providers_preflight.add_argument(
        "--arena",
        default="tic-tac-toe",
        choices=registry.list(),
        help="Registered arena ID (default: connect-four for run; tic-tac-toe for preflight/test).",
    )
    providers_preflight.add_argument(
        "--live",
        action="store_true",
        help=(
            "Query account-visible model APIs; preflight also makes one "
            "inference request using your key."
        ),
    )
    providers_preflight.add_argument(
        "--time-budget-ms", type=int,
        help="Optional explicit preflight inference deadline; omitted means no Core deadline.",
    )
    providers_preflight.add_argument(
        "--max-output-tokens", type=int,
        help="Optional explicit preflight output maximum; provider defaults otherwise apply.",
    )
    providers_preflight.add_argument(
        "--strict-catalogue", action="store_true",
        help="Require catalogue eligibility and Models-list visibility; default is advisory.",
    )
    providers_models = providers_sub.add_parser(
        "models",
        help="List registry or account-visible provider models.",
    )
    providers_models.add_argument(
        "--provider", required=True, help="Provider namespace to inspect or call."
    )
    providers_models.add_argument(
        "--live",
        action="store_true",
        help="List models through the configured account model API; no inference call.",
    )

    runner_cmd = sub.add_parser("runner", help="Runner/container helper commands.")
    runner_sub = runner_cmd.add_subparsers(dest="runner_command", required=True)
    runner_health = runner_sub.add_parser("health", help="Print runner health metadata.")
    runner_health.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    runner_result = runner_sub.add_parser(
        "result",
        help="Emit a canonical RunnerJobResult from an artifact.",
    )
    runner_result.add_argument(
        "--artifact",
        type=Path,
        required=True,
        help="Path to one existing artifact directory or .eslams archive.",
    )
    runner_result.add_argument(
        "--artifact-uri",
        required=True,
        help="Caller-owned storage URI to include in Runner result metadata; Core does not upload.",
    )
    runner_result.add_argument(
        "--job-id",
        required=True,
        help="Caller-provided job identity for the Runner result envelope.",
    )

    models = sub.add_parser("models", help="Inspect or refresh provider model capabilities.")
    models_sub = models.add_subparsers(dest="models_command", required=True)
    models_list = models_sub.add_parser("list", help="List registry models.")
    models_list.add_argument("--provider", help="Provider namespace to inspect or call.")
    models_list.add_argument(
        "--game-agent-supported",
        action="store_true",
        help="List only models whose capabilities support a text game agent.",
    )
    models_list.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    models_update = models_sub.add_parser(
        "update",
        help="Refresh generated provider registry data.",
    )
    models_update.add_argument(
        "--providers",
        default="",
        help="Comma-separated provider namespaces; registry updates produce a filtered snapshot.",
    )
    models_update.add_argument(
        "--skip-public",
        action="store_true",
        help=(
            "Skip public metadata fetches; configured model-list APIs and "
            "local overrides still apply."
        ),
    )
    models_update.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Write a new snapshot to this path; never update the packaged registry implicitly.",
    )

    run = sub.add_parser("run", help="Run a local match and create a .eslams artifact.")
    run.add_argument(
        "--arena",
        default="connect-four",
        choices=registry.list(),
        help="Registered arena ID (default: connect-four for run; tic-tac-toe for preflight/test).",
    )
    run.add_argument(
        "--agent",
        default="random",
        help=("Agent for player_1: random (default), first-legal, URL, provider:model, "
              "or uci:ABSOLUTE_PATH. "
              "Mistral requires an exact response model ID; use a dated ID such as "
              "mistral:mistral-small-2603. An alias resolving to a different ID is rejected."),
    )
    run.add_argument(
        "--opponent",
        default="first-legal",
        help=("Agent for player_2: first-legal (default), random, URL, provider:model, "
              "or uci:ABSOLUTE_PATH."),
    )
    run.add_argument(
        "--seat-agent",
        action="append",
        default=[],
        metavar="PLAYER=AGENT",
        help=(
            "Assign an agent to a named seat; repeat for table arenas. "
            "Overrides --agent/--opponent."
        ),
    )
    run.add_argument(
        "--uci-depth", type=int, default=8,
        help="Fixed search depth for local UCI chess engines (default: 8).",
    )
    run.add_argument(
        "--run-id", help="Explicit path-safe run ID; existing output requires --overwrite."
    )
    run.add_argument(
        "--require-scoring-valid",
        action="store_true",
        help="Exit 1 after writing diagnostics if the match is invalid for scoring.",
    )
    run.add_argument(
        "--seed", type=int, default=1, help="Signed integer deterministic seed (default: 1)."
    )
    run.add_argument(
        "--max-turns",
        type=int,
        help=(
            "Positive episode action limit; defaults to the arena limit. "
            "Early truncation is not scoreable."
        ),
    )
    run.add_argument(
        "--time-budget-ms",
        type=int,
        default=None,
        help="Optional caller action deadline in milliseconds; omitted means unbounded thinking.",
    )
    run.add_argument(
        "--output-dir", "--out",
        type=Path,
        default=Path("runs"),
        help="Artifact output directory (default: runs).",
    )
    run.add_argument(
        "--capture-provider-exchanges",
        action="store_true",
        help="Store sensitive provider requests and responses for private research only.",
    )
    run.add_argument(
        "--archive",
        dest="archive",
        action="store_true",
        default=True,
        help="Write a packaged .eslams archive (default).",
    )
    run.add_argument(
        "--expanded",
        dest="archive",
        action="store_false",
        help="Write an expanded .eslams.d artifact directory.",
    )
    run.add_argument(
        "--on-agent-error",
        choices=sorted(FAILURE_POLICIES),
        default="invalid-match",
        help=(
            "Failure policy (default: invalid-match); fallback applies a "
            "legal action but keeps the run invalid. Provider and transport "
            "interruptions always stop the match as invalid."
        ),
    )
    run.add_argument(
        "--on-illegal-action",
        choices=sorted(FAILURE_POLICIES),
        default="invalid-match",
        help=(
            "Illegal-action policy (default: invalid-match); forfeit ends the "
            "match; fallback stays invalid."
        ),
    )
    run.add_argument(
        "--execution-profile",
        choices=["interactive", "smoke", "official_eval"],
        default="interactive",
        help=(
            "Execution intent: interactive (default), smoke, or "
            "official_eval; no automatic Official seal."
        ),
    )
    run.add_argument(
        "--reasoning",
        choices=["disabled", "enabled", "auto"],
        default="auto",
        help=(
            "Provider reasoning mode (default: auto); disabled/enabled follow "
            "supported model controls."
        ),
    )
    run.add_argument(
        "--openrouter-provider-order",
        default="",
        help=("Comma-separated OpenRouter provider order; provider fallback remains disabled."),
    )
    run.add_argument(
        "--bedrock-region",
        default="us-east-1",
        help="AWS Bedrock endpoint region (default: us-east-1).",
    )
    run.add_argument(
        "--rate-card-id",
        help="Diagnostic label only; official cost completeness requires --rate-card-reference.",
    )
    run.add_argument(
        "--rate-card-reference",
        type=Path,
        help="Path to a complete eslams.price-card-reference.v1 JSON object.",
    )
    run.add_argument(
        "--overwrite", action="store_true", help="Replace existing output for an explicit --run-id."
    )
    run.add_argument(
        "--verification-level",
        default="Local Artifact",
        help="Requested diagnostic verification label; this does not grant a trusted signature.",
    )
    run.add_argument(
        "--eval-suite-version",
        default="public-smoke:1.0.0",
        help="Recorded evaluation-suite version (default: public-smoke:1.0.0).",
    )
    run.add_argument(
        "--runner-version",
        default=RUNNER_VERSION,
        help="Recorded Runner implementation version used in artifact or resume context.",
    )
    run.add_argument("--suite-id", help="Recorded suite identity for this run.")
    run.add_argument(
        "--case-id",
        help="Stable non-empty case identity; required for Official case publication eligibility.",
    )
    run.add_argument(
        "--case-attempt-index",
        type=int,
        default=1,
        help="Positive logical case attempt index (default: 1).",
    )
    run.add_argument(
        "--suite-fingerprint",
        help="Exact suite fingerprint recorded in case context or resume identity.",
    )
    run.add_argument(
        "--plan-hash",
        help="Exact deterministic plan hash recorded in case context or resume identity.",
    )
    run.add_argument(
        "--shard-index",
        type=int,
        help="Zero-based shard index, strictly below shard-count (default: 0).",
    )
    run.add_argument(
        "--shard-count",
        type=int,
        help="Positive shard count (default: 1); plan shards cannot exceed case count or 1024.",
    )
    run.add_argument(
        "--runner-result-json",
        action="store_true",
        help="Also emit the canonical RunnerJobResult JSON after the run.",
    )
    run.add_argument(
        "--artifact-uri",
        help="Caller-owned storage URI to include in Runner result metadata; Core does not upload.",
    )

    validate = sub.add_parser("validate", help="Validate an artifact directory or .eslams zip.")
    validate.add_argument(
        "artifact",
        type=Path,
        help="Existing artifact directory or .eslams ZIP to validate or export.",
    )
    validate.add_argument(
        "--profile",
        choices=[
            "runner-bundle",
            "official-bundle",
            "battlefield-bundle",
            "public-replay-package",
            "official-case",
            "auto",
        ],
        default="runner-bundle",
        help="Validation profile (default: runner-bundle); use auto for public replay packages.",
    )
    validate.add_argument(
        "--summary-json",
        action="store_true",
        help="Emit the structured validation report; invalid reports exit 1.",
    )

    replay = sub.add_parser("replay", help="Render a local HTML replay from an artifact.")
    replay.add_argument(
        "artifact",
        help="Existing artifact directory or .eslams ZIP, or validate-public for a public package.",
    )
    replay.add_argument(
        "extra", nargs="?", help="Public package path when using replay validate-public."
    )
    replay.add_argument(
        "--output", type=Path, help="Destination HTML path; defaults beside the source artifact."
    )
    replay.add_argument(
        "--diagnostic",
        action="store_true",
        help="Inspect an invalid artifact with a visible untrusted warning.",
    )
    replay.add_argument("--overwrite", action="store_true", help="Replace an existing HTML file.")

    agent = sub.add_parser("agent", help="Agent helper commands.")
    agent_sub = agent.add_subparsers(dest="agent_command", required=True)
    agent_test = agent_sub.add_parser("test", help="Protocol-test a remote /act endpoint.")
    agent_test.add_argument(
        "--url", required=True, help="Full action endpoint URL, e.g. http://127.0.0.1:8000/act."
    )
    agent_test.add_argument(
        "--arena",
        default="tic-tac-toe",
        choices=registry.list(),
        help="Registered arena ID (default: connect-four for run; tic-tac-toe for preflight/test).",
    )
    agent_test.add_argument(
        "--seed", type=int, default=1, help="Signed integer deterministic seed (default: 1)."
    )
    agent_publish = agent_sub.add_parser("publish", help="Print a platform registration payload.")
    agent_publish.add_argument(
        "--name", required=True, help="Display name in the printed agent registration payload."
    )
    agent_publish.add_argument(
        "--url", required=True, help="Full action endpoint URL, e.g. http://127.0.0.1:8000/act."
    )
    agent_serve = agent_sub.add_parser("serve", help="Serve a sample first-legal /act endpoint.")
    agent_serve.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind address (default: local loopback; use 0.0.0.0 for containers/remote access).",
    )
    agent_serve.add_argument(
        "--port",
        type=_agent_port,
        default=8000,
        help="Agent server TCP port between 1 and 65535 (default: 8000).",
    )

    args = _parse_cli(parser, argv)
    if args.command == "init":
        Path("runs").mkdir(exist_ok=True)
        Path("agents").mkdir(exist_ok=True)
        print("Created runs/ and agents/. Try: eslams run --arena connect-four --agent random")
        return 0
    if args.command == "arenas":
        for arena_id in registry.list():
            print(arena_id)
        return 0
    if args.command == "native":
        return native_cli(args)
    if args.command == "arena":
        return _arena_command(args)
    if args.command == "core":
        return _core_command(args)
    if args.command == "bench":
        return _bench_command(args)
    if args.command == "schemas":
        return _schemas_command(args)
    if args.command == "artifact":
        return _artifact_command(args)
    if args.command == "fixtures":
        return _fixtures_command(args)
    if args.command == "catalogue":
        return _catalogue_command(args)
    if args.command == "plan":
        return _plan_command(args)
    if args.command == "publish":
        return _publish_command(args)
    if args.command == "official":
        return _official_command(args)
    if args.command == "providers":
        return _providers_command(args)
    if args.command == "runner":
        return _runner_command(args)
    if args.command == "models":
        return _models_command(args)
    if args.command == "run":
        provider_runtime = ProviderRuntimeConfig(
            reasoning=args.reasoning,
            openrouter_provider_order=tuple(_comma_list(args.openrouter_provider_order)),
            openrouter_allow_fallbacks=False,
            bedrock_region=args.bedrock_region,
            rate_card_id=args.rate_card_id,
            rate_card_reference=_read_price_card_reference(args.rate_card_reference),
        )
        seats = registry.create(args.arena).players
        assignments: dict[str, str] = {}
        for assignment in args.seat_agent:
            player, separator, agent = assignment.partition("=")
            if not separator or player not in seats or not agent:
                raise ValueError(
                    "--seat-agent must be PLAYER=AGENT for a seat in the selected arena"
                )
            if player in assignments:
                raise ValueError(f"duplicate --seat-agent assignment for {player}")
            assignments[player] = agent
        assignments.setdefault("player_1", args.agent)
        assignments.setdefault("player_2", args.opponent)
        seat_agents = {
            seat: _local_run_agent(assignments[seat], args.uci_depth, provider_runtime)
            for seat in seats if seat in assignments
        }
        _print_run_preflight(args, seat_agents)
        result = Runner().run(
            RunConfig(
                arena_id=args.arena,
                agent_1=seat_agents.get("player_1", "random"),
                agent_2=seat_agents.get("player_2", "first-legal"),
                agents=seat_agents,
                run_id=args.run_id,
                seed=args.seed,
                max_turns=args.max_turns,
                time_budget_ms=args.time_budget_ms,
                output_dir=args.output_dir,
                archive=args.archive,
                capture_provider_exchanges=args.capture_provider_exchanges,
                on_agent_error=args.on_agent_error,
                on_illegal_action=args.on_illegal_action,
                execution_profile=args.execution_profile,
                overwrite=args.overwrite,
                verification_level=args.verification_level,
                eval_suite_version=args.eval_suite_version,
                runner_version=args.runner_version,
                suite_id=args.suite_id,
                case_id=args.case_id,
                case_attempt_index=args.case_attempt_index,
                suite_fingerprint=args.suite_fingerprint,
                plan_hash=args.plan_hash,
                shard_index=args.shard_index,
                shard_count=args.shard_count,
            )
        )
        if args.runner_result_json:
            job_result = runner_job_result_from_artifact(
                artifact_path=result.artifact_path,
                artifact_uri=args.artifact_uri or str(result.artifact_path),
                job_id=result.run_id,
            )
            print(json.dumps(job_result.to_dict(), indent=2))
            return (
                0
                if job_result.validation_status == "valid"
                and (not args.require_scoring_valid or result.score.match_valid_for_scoring)
                else 1
            )
        payload = {
            "run_id": result.run_id,
            "artifact": str(result.artifact_path),
            "expanded_artifact": str(result.expanded_path),
            "summary": _run_summary(result),
            "score": result.score.to_dict(),
        }
        provider_error = _provider_error_summary(result, seat_agents)
        if provider_error is not None:
            payload["provider_error"] = provider_error
            seat = provider_error["player_id"]
            failed = seat_agents.get(seat, "unknown")
            kind = "provider" if isinstance(failed, ModelProviderAgent) else "agent"
            status = provider_error.get("status_code")
            status_text = "" if status is None else f" status={status}"
            print(
                f"{kind} failure: {_agent_label(failed)} seat={seat}{status_text} "
                f"type={provider_error.get('error_type')} "
                f"message={provider_error.get('message')} "
                f"details={provider_error.get('details_path')}",
                file=sys.stderr,
            )
        print(json.dumps(payload, indent=2))
        return 0 if not args.require_scoring_valid or result.score.match_valid_for_scoring else 1
    if args.command == "validate":
        report = ArtifactValidator().validate_report(args.artifact, profile=args.profile)
        payload = report.to_dict()
        if args.summary_json:
            print(json.dumps(payload, sort_keys=True))
            return 0 if report.valid else 1
        if report.errors:
            print(json.dumps(payload, indent=2))
            return 1
        print(json.dumps(payload, indent=2))
        return 0
    if args.command == "replay":
        if args.artifact == "validate-public":
            if args.extra is None:
                replay.error("validate-public requires an artifact or directory")
            payload = validate_public_replay(Path(args.extra))
            print(json.dumps(payload, indent=2))
            return 0 if bool(payload.get("valid")) else 1
        if args.extra is not None:
            parser.error("replay accepts only one artifact argument")
        output = render_replay_html(
            Path(args.artifact), args.output, overwrite=args.overwrite, diagnostic=args.diagnostic
        )
        print(json.dumps({"replay": str(output)}, indent=2))
        return 0
    if args.command == "agent":
        return _agent_command(args)
    raise AssertionError(args.command)


def _schemas_command(args: argparse.Namespace) -> int:
    if args.schemas_command == "export":
        written = export_schemas(args.out)
        print(json.dumps({"schemas": [str(path) for path in written]}, indent=2))
        return 0
    raise AssertionError(args.schemas_command)


def _core_command(args: argparse.Namespace) -> int:
    if args.core_command == "step":
        step_payload = core_step(_read_json_file(args.request))
        print(json.dumps(step_payload, indent=2))
        return 0 if step_payload.get("ok") is True else 1
    if args.core_command == "prompt":
        arena = registry.create(args.game)
        try:
            state = deserialize_state(_read_json_file(args.state))
        except KeyError as exc:
            raise ValueError(f"--state is missing required field {exc.args[0]!r}") from exc
        history = None
        if args.history is not None:
            envelope = _read_json_file(args.history)
            history = envelope.get("history")
            if (set(envelope) != {"history"} or not isinstance(history, list)
                    or any(not isinstance(row, dict) for row in history)):
                raise ValueError("history file must contain only a history list of public records")
        prompt_payload = prompt_package(
            arena=arena,
            state=state,
            actor_id=args.actor_id or state.active_player,
            history=history,
            prompt_version=args.prompt_version,
        )
        print(json.dumps(prompt_payload, indent=2))
        return 0
    if args.core_command == "capabilities":
        if args.game:
            capabilities_payload: Any = engine_capabilities(args.game)
        else:
            capabilities_payload = [engine_capabilities(game_id) for game_id in registry.list()]
        print(json.dumps(capabilities_payload, indent=2))
        return 0
    if args.core_command == "budgets":
        budget_rows = all_observation_budget_reports()
        if args.json:
            print(json.dumps(budget_rows, indent=2))
        else:
            for row in budget_rows:
                status = "ok" if row["ok"] else "over-budget"
                print(
                    f"{row['gameId']} {status} "
                    f"observation_bytes={row['observationBytes']} "
                    f"prompt_tokens={row['promptTokensApprox']}"
                )
        return 0 if all(row["ok"] for row in budget_rows) else 1
    if args.core_command == "golden":
        games = _comma_list(args.games)
        golden_payload = golden_fixture_bundle(game_ids=games)
        if args.out is not None:
            write_text_file(
                args.out,
                json.dumps(golden_payload, sort_keys=True, indent=2) + "\n",
                overwrite=args.overwrite,
            )
            print(json.dumps({"fixture": str(args.out)}, indent=2))
        else:
            print(json.dumps(golden_payload, indent=2))
        return 0
    raise AssertionError(args.core_command)


def _bench_command(args: argparse.Namespace) -> int:
    if args.bench_command == "arena-step":
        games = ["all"] if args.games == "all" else _comma_list(args.games)
        rows = arena_step_benchmark(games=games, iterations=max(1, args.iterations))
        payload = {
            "schemaVersion": "eslams.core.benchmark.v1",
            "iterations": max(1, args.iterations),
            "results": rows,
        }
        if args.json is not None:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(
                json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8", newline="\n"
            )
            print(json.dumps({"benchmark": str(args.json)}, indent=2))
        else:
            print(json.dumps(payload, indent=2))
        return 0
    raise AssertionError(args.bench_command)


def _arena_command(args: argparse.Namespace) -> int:
    if args.arena_command == "smoke":
        payload = smoke_all_arenas()
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"ok={str(payload['ok']).lower()} game_count={payload['game_count']}")
        return 0 if payload["ok"] is True else 1
    if args.arena_command == "start":
        payload = start_session(
            game_slug=args.game,
            variant=args.variant,
            seed=args.seed,
            players=_json_arg(args.players_json, "players-json"),
            options=_json_arg(args.options_json, "options-json"),
        )
        print(json.dumps(payload, indent=2))
        return 0
    if args.arena_command == "step":
        payload = step_session(
            session_state=_read_session_file(args.state),
            player_id=args.player_id,
            action_token=args.action_token,
        )
        print(json.dumps(payload, indent=2))
        return 0 if payload.get("accepted") is True else 1
    if args.arena_command == "legal-actions-page":
        payload = legal_actions_page(
            session_state=_read_session_file(args.state),
            player_id=args.player_id,
            query=args.query,
            limit=args.limit,
            cursor=args.cursor,
            allow_legacy_cursor=args.allow_legacy_cursor,
        )
        print(json.dumps(payload, indent=2))
        return 0
    raise AssertionError(args.arena_command)


def _artifact_command(args: argparse.Namespace) -> int:
    if args.artifact_command == "public-export":
        output = export_public_replay(args.artifact, args.out)
        print(json.dumps({"public_replay_package": str(output)}, indent=2))
        return 0
    raise AssertionError(args.artifact_command)


def _fixtures_command(args: argparse.Namespace) -> int:
    if args.fixtures_command == "replay" and args.kind == "uploaded-smoke":
        output = create_uploaded_smoke_fixture(args.out)
        print(json.dumps({"fixture": str(output)}, indent=2))
        return 0
    if args.fixtures_command == "artifact":
        output = create_artifact_fixture(args.kind, args.out, overwrite=args.overwrite)
        print(json.dumps({"fixture": str(output)}, indent=2))
        return 0
    raise AssertionError(args.fixtures_command)


def _catalogue_command(args: argparse.Namespace) -> int:
    rows_by_command: dict[str, Callable[[], list[dict[str, Any]]]] = {
        "games": game_catalogue_rows,
        "models": model_catalogue_rows,
        "availability": availability_rows,
        "renderers": renderer_vocabulary_rows,
    }
    rows = rows_by_command[args.catalogue_command]()
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    if args.catalogue_command == "availability":
        counts = Counter(
            (str(row["game_id"]), str(row["status"]), str(row.get("reason") or "none"))
            for row in rows
        )
        print(
            f"Availability summary: {len(rows)} model/game rows. Use --json for individual models."
        )
        for (game, status, reason), count in sorted(counts.items()):
            print(f"{game} status={status} reason={reason} models={count}")
        return 0
    for row in rows:
        if args.catalogue_command == "renderers":
            print(
                f"{row['game_id']} replay_availability={row['replay_availability']} "
                f"timeline_completeness={row['timeline_completeness']}"
            )
            continue
        label = row.get("game_id") or f"{row.get('provider')}:{row.get('model')}"
        status = row.get("launch_status") or row.get("official_eval_availability") or "unknown"
        print(f"{label} status={status}")
    return 0


def _plan_command(args: argparse.Namespace) -> int:
    if args.plan_command == "official":
        payload = official_plan(
            suite=args.suite,
            providers=_comma_list(args.providers),
            arenas=_comma_list(args.arenas),
            shard_count=args.shard_count,
        )
        if payload["case_count_expected"] == 0:
            raise ValueError(
                "no official-eval-enabled models selected; the public registry grants no Official "
                "evaluation eligibility. Use plan battlefield for a BYO-key showcase plan"
            )
    elif args.plan_command == "battlefield":
        payload = battlefield_plan(
            pairs=_comma_list(args.pairs),
            arenas=_comma_list(args.arenas),
            shard_count=args.shard_count,
        )
    elif args.plan_command == "public-match":
        payload = public_match_plan(request_path=args.request, shard_count=args.shard_count)
    elif args.plan_command == "progress":
        plan_payload = _read_json_file(args.plan)
        from eslams.planning import validate_plan

        validate_plan(plan_payload)
        payload = progress_event(
            plan=plan_payload,
            current_case=args.current_case,
            completed_cases=args.completed_cases,
            failed_cases=args.failed_cases,
            skipped_cases=args.skipped_cases,
            elapsed_seconds=args.elapsed_seconds,
            provider_latencies_ms=_int_list(args.provider_latencies_ms),
        )
        append_progress_event(args.out, payload)
    elif args.plan_command == "resume-check":
        invariant = ResumeInvariant(
            case_id=args.case_id,
            artifact_digest=args.artifact_digest,
            model_id=args.model_id,
            suite_fingerprint=args.suite_fingerprint,
            runner_version=args.runner_version,
            plan_hash=args.plan_hash,
        )
        payload = {
            "case_id": args.case_id,
            "skip": should_skip_case(load_resume_checkpoint(args.checkpoint), invariant),
            "resume_key": invariant.resume_key,
        }
    else:
        raise AssertionError(args.plan_command)
    print(json.dumps(payload, indent=2))
    return 0


def _publish_command(args: argparse.Namespace) -> int:
    if args.publish_command == "export":
        output = export_publication_bundle(
            kind=args.kind,
            output_dir=args.out,
            artifacts_dir=args.artifacts,
            artifact=args.artifact,
            plan_path=args.plan,
        )
        print(json.dumps({"publication_bundle": str(output)}, indent=2))
        return 0
    if args.publish_command == "validate":
        payload = validate_publication_bundle(args.bundle)
        if args.json:
            print(json.dumps(payload, indent=2))
        elif payload["valid"]:
            print("publication bundle valid")
        else:
            print("publication bundle invalid")
            for error in payload["errors"]:
                print(f"- {error}")
        return 0 if payload["valid"] is True else 1
    raise AssertionError(args.publish_command)


def _official_command(args: argparse.Namespace) -> int:
    if args.official_command == "merge":
        output = merge_official_results(args.run_dir, args.out)
        print(json.dumps({"official_result": str(output)}, indent=2))
        return 0
    raise AssertionError(args.official_command)


def _providers_command(args: argparse.Namespace) -> int:
    from eslams.providers import cohere

    args.provider = cohere.canonical_provider(args.provider) or args.provider
    if args.providers_command == "preflight":
        payload = provider_preflight(
            args.provider, args.model, args.arena, live=args.live,
            time_budget_ms=args.time_budget_ms, max_output_tokens=args.max_output_tokens,
            strict_catalogue=args.strict_catalogue,
        )
        print(json.dumps(payload, indent=2))
        return 0 if payload["ok"] is True else 1
    if args.providers_command == "models":
        if args.live:
            payload = provider_models_result(args.provider)
        else:
            records = load_provider_registry().list_models(provider=args.provider)
            payload = {
                "provider": canonical_provider(args.provider),
                "mode": "registry_only",
                "ok": True,
                "models": [record.to_dict() for record in records],
            }
        print(json.dumps(payload, indent=2))
        return 0 if payload["ok"] is True else 1
    raise AssertionError(args.providers_command)


def _runner_command(args: argparse.Namespace) -> int:
    if args.runner_command == "health":
        payload = current_runner_health()
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"core_version={payload['core_version']} game_count={payload['game_count']}")
        return 0
    if args.runner_command == "result":
        result = runner_job_result_from_artifact(
            artifact_path=args.artifact,
            artifact_uri=args.artifact_uri,
            job_id=args.job_id,
        )
        print(json.dumps(result.to_dict(), indent=2))
        return 0 if result.validation_status == "valid" else 1
    raise AssertionError(args.runner_command)


def _local_run_agent(
    value: str, uci_depth: int, runtime_config: ProviderRuntimeConfig,
) -> str | HttpAgent | ModelProviderAgent | UciChessAgent:
    if value.startswith("uci:"):
        return UciChessAgent(Path(value[4:]), depth=uci_depth)
    return _agent_arg(value, runtime_config=runtime_config)


def _agent_arg(
    value: str,
    *,
    runtime_config: ProviderRuntimeConfig | None = None,
) -> str | HttpAgent | ModelProviderAgent:
    if value.startswith("http://") or value.startswith("https://"):
        return HttpAgent(url=value)
    provider = _provider_agent(value, runtime_config=runtime_config)
    if provider is not None:
        return provider
    return value


def _models_command(args: argparse.Namespace) -> int:
    registry = load_provider_registry()
    if args.models_command == "list":
        supported_filter = True if args.game_agent_supported else None
        records = registry.list_models(
            provider=args.provider,
            game_agent_supported=supported_filter,
        )
        if args.json:
            print(json.dumps([record.to_dict() for record in records], indent=2))
            return 0
        for record in records:
            api = (
                "unknown"
                if record.available_from_api is None
                else str(record.available_from_api).lower()
            )
            print(
                f"{record.provider}:{record.model} "
                f"game_agent_supported={str(record.allows_text_game_agent()).lower()} "
                f"available_from_api={api} "
                f"temperature={str(record.supports_temperature).lower()} "
                f"reasoning={str(record.supports_reasoning).lower()}"
            )
        return 0
    if args.models_command == "update":
        return _run_registry_update(args)
    raise AssertionError(args.models_command)


def _run_registry_update(args: argparse.Namespace) -> int:
    script = Path(__file__).resolve().parents[2] / "scripts" / "update_provider_registry.py"
    if not script.exists():
        print(
            "Provider registry updater script is unavailable in this installation.",
            file=sys.stderr,
        )
        return 1
    command = [sys.executable, str(script), "--output", str(args.output)]
    if args.providers:
        command.extend(["--providers", args.providers])
    if args.skip_public:
        command.append("--skip-public")
    return subprocess.call(command)


def _provider_agent(
    value: str,
    *,
    runtime_config: ProviderRuntimeConfig | None = None,
) -> ModelProviderAgent | None:
    from eslams.providers.snowflake import canonical_provider as canonical_snowflake_provider

    if value.split(":", 1)[0].lower() == "perplexity":
        from eslams.providers.perplexity import API_KEY_ENV as PERPLEXITY_API_KEY_ENV

        model = value.split(":", 1)[1] if ":" in value else ""
        return ModelProviderAgent(
            provider="perplexity", model=model, api_key_env=PERPLEXITY_API_KEY_ENV,
            version=model, runtime_config=runtime_config,
        )
    from eslams.providers import longcat

    if value.lower().split(":", 1)[0] == "sakana":
        from eslams.providers.sakana import API_KEY_ENV

        model = value.partition(":")[2]
        return ModelProviderAgent(
            provider="sakana", model=model, api_key_env=API_KEY_ENV,
            version=model, runtime_config=runtime_config,
        )
    provider, separator, model = value.partition(":")
    if provider.lower() in {"ant-group", "bailing"}:
        from eslams.providers.ant_ling import API_KEY_ENV, PROVIDER_ID

        return ModelProviderAgent(
            provider=PROVIDER_ID, model=model if separator else "", api_key_env=API_KEY_ENV,
            version=model, runtime_config=runtime_config,
        )
    from eslams.providers import cohere
    from eslams.providers.inception import API_KEY_ENV as INCEPTION_API_KEY_ENV
    from eslams.providers.inception import normalize_provider as normalize_inception_provider
    from eslams.providers.qwen import canonicalize_provider, validate_model

    defaults = {
        "deepseek": ("deepseek-flash", "DEEPSEEK_API_KEY"),
        "ai21-labs": ("", "AI21_API_KEY"),
        "ai21": ("", "AI21_API_KEY"),
        "qwen": ("", "DASHSCOPE_API_KEY"),
        moonshot.PROVIDER_ID: (moonshot.DEFAULT_MODEL, moonshot.API_KEY_ENV),
        "reka": ("", "REKA_API_KEY"),
        "reka-ai": ("", "REKA_API_KEY"),
        "reka_ai": ("", "REKA_API_KEY"),
        "mistral-ai": ("", "MISTRAL_API_KEY"),
        "xai": ("", "XAI_API_KEY"),
        "zai": ("glm-5.3", "ZAI_API_KEY"),
        "zhipu": ("glm-5.3", "ZHIPU_API_KEY"),
        "poolside": ("", POOLSIDE_API_KEY_ENV),
        "baichuan": ("", "BAICHUAN_API_KEY"),
        "baichuan-ai": ("", "BAICHUAN_API_KEY"),
        "baichuan_ai": ("", "BAICHUAN_API_KEY"),
        "openai": ("gpt-5-mini", "OPENAI_API_KEY"),
        "anthropic": ("claude-sonnet-4-6", "ANTHROPIC_API_KEY"),
        "gemini": ("gemini-flash-lite-latest", "GEMINI_API_KEY"),
        "google": ("gemini-flash-lite-latest", "GEMINI_API_KEY"),
        "openrouter": ("openai/gpt-5-mini", "OPENROUTER_API_KEY"),
        "inception": ("", INCEPTION_API_KEY_ENV),
        "bedrock": ("amazon.nova-micro-v1:0", "AWS_BEARER_TOKEN_BEDROCK"),
        "kuaishou": ("", "STREAMLAKE_API_KEY"),
        "kwaipilot": ("", "STREAMLAKE_API_KEY"),
        "relace": ("", "RELACE_API_KEY"),
        "naver": ("", "CLOVASTUDIO_API_KEY"),
        "morph": ("", "MORPH_API_KEY"),
        "upstage": ("", "UPSTAGE_API_KEY"),
        "stepfun": ("", STEPFUN_API_KEY_ENV),
        "tencent-hunyuan": ("", "TENCENTCLOUD_SECRET_ID"),
        "sensetime": ("", SENSENOVA_API_KEY_ENV),
        "nvidia": ("", "NVIDIA_API_KEY"),
        "nvidia-nim": ("", "NVIDIA_API_KEY"),
        "nvidia-hosted": ("", "NVIDIA_API_KEY"),
        "apodex": ("", "APODEX_API_KEY"),
        "shanghai-ai-lab": ("", "ATRIA_API_KEY"),
        "sarvam-ai": ("sarvam-105b", "SARVAM_API_KEY"),
        "minimax": ("", "MINIMAX_API_KEY"),
        "snowflake": ("", "SNOWFLAKE_TOKEN"),
        "iflytek": ("spark-x", "IFLYTEK_API_PASSWORD"),
        "xiaomi": ("mimo-v2.6-flash", "MIMO_API_KEY"),
    }
    if ":" in value:
        provider, model = value.split(":", 1)
    else:
        provider, model = value, ""
    provider = canonical_snowflake_provider(provider)
    if provider == "snowflake" and not model.strip():
        raise ValueError("Snowflake requires an explicit native model ID: snowflake:<model>")
    provider = canonical_zai_provider(provider.lower())
    if provider in fireworks.PROVIDER_ALIASES:
        if not model:
            raise ValueError("Fireworks requires an explicit model resource: fireworks:<model>")
        return ModelProviderAgent(
            provider=fireworks.PROVIDER_ID, model=model, api_key_env=fireworks.API_KEY_ENV,
            version=model, runtime_config=runtime_config,
        )
    from eslams.providers import databricks

    if databricks.is_databricks(provider):
        provider = databricks.PROVIDER_ID
        if not model:
            raise ValueError("Databricks requires an explicit serving endpoint name")
        defaults[provider] = (model, databricks.API_KEY_ENV)
    from eslams.providers.iflytek import canonical_provider as canonical_iflytek_provider
    provider = canonical_iflytek_provider(provider)
    provider = normalize_provider(provider.lower())
    provider = canonical_xiaomi_provider(provider)
    original_provider = provider
    provider = moonshot.canonical_provider(provider)
    provider = canonicalize_provider(provider)
    if provider.replace("_", "-") in {"arcee", "arcee-ai"}:
        if not model.strip():
            raise ValueError("Arcee requires an explicit exact model ID: arcee-ai:<model>")
        from eslams.providers.arcee import API_KEY_ENV

        return ModelProviderAgent(
            provider="arcee-ai", model=model, api_key_env=API_KEY_ENV,
            version=model, runtime_config=runtime_config,
        )
    provider = normalize_inception_provider(provider)
    provider = azure.normalize_provider(provider)
    if provider == "azure":
        if not model or not model.strip():
            raise ValueError("Azure requires an explicit deployment name: azure:<deployment>")
        return ModelProviderAgent(
            provider=provider, model=model, api_key_env=azure.credential_environment(),
            version=model, runtime_config=runtime_config,
        )
    provider = canonical_deepseek_provider(provider)
    if provider == "deepseek":
        validate_deepseek_model(model)
    provider = canonical_provider(provider.lower())
    if provider == "xai":
        validate_xai_model(model)
    provider = cohere.canonical_provider(provider) or provider
    if provider == "cohere":
        cohere.validate_model(model)
        defaults[provider] = (model, cohere.API_KEY_ENV)
    if provider in {"sarvam", "sarvam_ai"}:
        provider = "sarvam-ai"
    if provider in writer.ALIASES:
        provider = "writer"
        writer.validate_model(model)
        defaults[provider] = (model, writer.API_KEY_ENV)
    if provider == "minimax":
        from eslams.providers.minimax import require_model
        require_model(model)
    if provider.strip().replace("_", "-") in {"liquid", "liquid-ai"}:
        return ModelProviderAgent(
            provider="liquid-ai", model=model, api_key_env="LIQUID_API_KEY",
            version=model, runtime_config=runtime_config,
        )
    from eslams.providers.watsonx import normalize_alias
    from eslams.providers.watsonx import validate_model as validate_watsonx_model
    provider = normalize_alias(provider.lower())
    if provider == "watsonx":
        validate_watsonx_model(model)
        defaults[provider] = (model, "WATSONX_API_KEY")
    provider = longcat.normalize_provider(provider)
    if provider == longcat.PROVIDER_ID:
        if not model.strip():
            raise ValueError("LongCat requires an explicit provider-native model ID")
        return ModelProviderAgent(
            provider=provider, model=model, api_key_env=longcat.API_KEY_ENV,
            version=model, runtime_config=runtime_config,
        )
    if provider in {"baidu", "qianfan", "baidu-qianfan"}:
        if not model:
            raise ValueError("Baidu Qianfan requires an explicit model API name")
        return ModelProviderAgent(
            provider="baidu", model=model, api_key_env="QIANFAN_API_KEY",
            version=model, runtime_config=runtime_config,
        )
    if provider.strip().replace("_", "-") in {"hunyuan", "tencent-hunyuan"}:
        from eslams.providers.tencent_hunyuan import require_model as require_hunyuan_model

        require_hunyuan_model(model)
        provider = "tencent-hunyuan"
    if byteplus_provider(provider):
        if not model:
            raise ValueError("BytePlus requires an explicit model or ep-* endpoint ID")
        return ModelProviderAgent(
            provider="byteplus", model=model, api_key_env=BYTEPLUS_API_KEY_ENV,
            version=model, runtime_config=runtime_config,
        )
    if provider in SENSENOVA_ALIASES:
        provider = "sensetime"
    if provider in {"nvidia", "nvidia-nim", "nvidia-hosted"} and not model.strip():
        raise ValueError("NVIDIA requires an explicit nonblank model ID")
    from eslams.providers import ibm_rhai
    provider = ibm_rhai.normalize_alias(provider)
    if provider == "ibm-rhai":
        ibm_rhai.validate_model(model)
        defaults[provider] = (model, ibm_rhai.API_KEY_ENV)
    if provider == "krutrim":
        from eslams.providers.krutrim import API_KEY_ENV as KRUTRIM_API_KEY_ENV
        return ModelProviderAgent(
            provider=provider, model=model, api_key_env=KRUTRIM_API_KEY_ENV,
            version=model, runtime_config=runtime_config,
        )
    if provider == "perceptron":
        from eslams.providers.perceptron import API_KEY_ENV
        return ModelProviderAgent(
            provider=provider, model=model, api_key_env=API_KEY_ENV,
            version=model, runtime_config=runtime_config,
        )
    if provider == "contextual-ai":
        from eslams.providers.contextual import API_KEY_ENV
        return ModelProviderAgent(
            provider=provider, model=model, api_key_env=API_KEY_ENV,
            version=model, runtime_config=runtime_config,
        )
    if provider == "huawei":
        from eslams.providers.huawei import API_KEY_ENV as HUAWEI_API_KEY_ENV

        return ModelProviderAgent(
            provider=provider, model=model, api_key_env=HUAWEI_API_KEY_ENV,
            version=model, runtime_config=runtime_config,
        )
    if provider.strip().replace("_", "-") in {"mistral", "mistral-ai"}:
        provider = "mistral-ai"
        if not model.strip():
            raise ValueError("Mistral requires a non-empty explicit model ID")
    if provider not in defaults:
        return None
    if provider == "qwen":
        validate_model(model)
    if provider == "sarvam-ai":
        from eslams.providers.sarvam import validate_model as validate_sarvam_model

        validate_sarvam_model(model)
    if provider == "poolside" and not model.strip():
        raise ValueError("Poolside requires an explicit model: poolside:<model-id>")
    default_model, env_name = defaults[provider]
    if provider == "sensetime" and not model.strip():
        raise ValueError("SenseNova requires an explicit nonblank model ID")
    if provider in {"baichuan", "baichuan-ai", "baichuan_ai"} and not model.strip():
        raise ValueError("Baichuan requires an exact provider-native model ID")
    return ModelProviderAgent(
        provider=(original_provider if provider == moonshot.PROVIDER_ID else provider),
        model=model or default_model,
        api_key_env=env_name,
        version=model or default_model,
        runtime_config=runtime_config,
    )


def _comma_list(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _int_list(value: str) -> list[int]:
    return [int(item.strip()) for item in value.split(",") if item.strip()]


def _read_json_file(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def _read_session_file(path: Path) -> dict[str, Any]:
    payload = _read_json_file(path)
    if "session_state" in payload:
        state = payload["session_state"]
        if not isinstance(state, dict):
            raise ValueError("session_state must be an object")
        return state
    return payload


def _read_price_card_reference(path: Path | None) -> PriceCardReference | None:
    if path is None:
        return None
    value = _read_json_file(path)
    return PriceCardReference(
        rate_card_id=str(value.get("rateCardId") or ""),
        rate_card_hash=str(value.get("rateCardHash") or ""),
        provider=str(value.get("provider") or ""),
        model=str(value.get("model") or ""),
        currency=str(value.get("currency") or ""),
        source_uri=str(value.get("sourceUri") or ""),
        effective_at=(str(value["effectiveAt"]) if value.get("effectiveAt") is not None else None),
        retrieved_at=(str(value["retrievedAt"]) if value.get("retrievedAt") is not None else None),
        complete=value.get("complete") is True,
    )


def _json_arg(value: str, name: str) -> dict[str, Any]:
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise ValueError(f"--{name} must be a JSON object")
    return parsed


def _action_arg(value: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def _print_run_preflight(args: argparse.Namespace, seat_agents: dict[str, Any]) -> None:
    max_turns = args.max_turns if args.max_turns is not None else "arena-default"
    mode = "archive" if args.archive else "expanded"
    labels = " ".join(f"{seat}={_agent_label(agent)}" for seat, agent in seat_agents.items())
    print(
        f"Running eSlams arena={args.arena} max_turns={max_turns} {labels} artifact={mode}",
        file=sys.stderr,
    )
    warnings: dict[str, list[str]] = {}
    for seat, agent in seat_agents.items():
        if isinstance(agent, ModelProviderAgent):
            for message in _provider_warnings(agent):
                warnings.setdefault(message, []).append(seat)
    for message, seats in warnings.items():
        print(f"warning: {', '.join(seats)}: {message}", file=sys.stderr)


def _provider_warnings(agent: ModelProviderAgent) -> list[str]:
    registry = load_provider_registry()
    messages = list(registry.warnings_for(agent.provider, agent.model))
    if not os.getenv(agent.api_key_env, "").strip():
        messages.append(
            f"missing credentials for {agent.provider}:{agent.model}. "
            "Check the provider setup guide."
        )
    return messages


def _agent_label(agent: str | HttpAgent | ModelProviderAgent | UciChessAgent) -> str:
    if isinstance(agent, ModelProviderAgent):
        return f"{agent.provider}:{agent.model}"
    if isinstance(agent, HttpAgent):
        return agent.id
    if isinstance(agent, UciChessAgent):
        return agent.id
    return str(agent)


def _run_summary(result: Any) -> dict[str, Any]:
    """CLI summary row.

    The winner shown is the published one (public_result_summary.json), so an
    invalid run that the public summary excludes is never printed as a win.
    """
    score = result.score
    public = public_result_summary_for_score(score, score.arena_id)
    summary_score = public.get("score")
    public_score: dict[str, Any] = summary_score if isinstance(summary_score, dict) else {}
    summary: dict[str, Any] = {
        "winner": public.get("winner"),
        "terminal_reason": _terminal_reason(result),
        "match_valid_for_scoring": score.match_valid_for_scoring,
        "invalid_reason": score.invalid_reason,
        "scoring_status": public_score.get("scoring_status"),
    }
    if public_score.get("scoring_status") == "excluded_invalid_run":
        # Board result kept for audit, explicitly labelled as not a scored win.
        summary["board_winner"] = score.winner
    return summary


def _terminal_reason(result: Any) -> str | None:
    if result.score.outcome:
        reason = result.score.outcome.get("reason")
        if isinstance(reason, str):
            return reason
    if result.replay_events:
        terminal_reason = result.replay_events[-1].public_state.get("terminal_reason")
        if isinstance(terminal_reason, str):
            return terminal_reason
    return None


def _provider_error_summary(result: Any, seat_agents: dict[str, Any]) -> dict[str, Any] | None:
    errors_path = result.expanded_path / "logs/errors.jsonl"
    if not errors_path.exists():
        return None
    rows = [line for line in errors_path.read_text(encoding="utf-8").splitlines() if line]
    for line in reversed(rows):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        metadata = row.get("response_metadata")
        if not isinstance(metadata, dict) or not isinstance(metadata.get("error_kind"), str):
            continue
        seat = str(row.get("player_id") or "unknown")
        agent = seat_agents.get(seat)
        return {
            "player_id": seat,
            "provider": agent.provider if isinstance(agent, ModelProviderAgent) else None,
            "model": agent.model if isinstance(agent, ModelProviderAgent) else None,
            "status_code": metadata.get("status_code"),
            "error_type": metadata.get("error_kind"),
            "message": str(metadata.get("error") or "provider call failed")[:500],
            "details_path": str(errors_path.resolve()),
        }
    return None


def _agent_command(args: argparse.Namespace) -> int:
    if args.agent_command == "test":
        result = Runner().run(
            RunConfig(
                arena_id=args.arena,
                agent_1=HttpAgent(url=args.url, id="protocol-test-agent", version="test"),
                agent_2="first-legal",
                seed=args.seed,
                max_turns=2,
                output_dir=Path("runs/protocol-tests"),
            )
        )
        actor = "player_1"
        checks = {
            "tested_actions": result.score.logical_action_count_by_player.get(actor, 0),
            "agent_errors": result.score.agent_error_count_by_player.get(actor, 0),
            "illegal_actions": result.score.illegal_action_count_by_player.get(actor, 0),
            "fallback_actions": result.score.fallback_action_count_by_player.get(actor, 0),
        }
        ok = checks["tested_actions"] > 0 and all(
            checks[name] == 0 for name in ("agent_errors", "illegal_actions", "fallback_actions")
        )
        print(
            json.dumps(
                {
                    "ok": ok,
                    "run_id": result.run_id,
                    "artifact": str(result.artifact_path),
                    "checks": checks,
                    "failure_reason": None
                    if ok
                    else result.score.invalid_reason or "agent_not_exercised",
                },
                indent=2,
            )
        )
        return 0 if ok else 1
    if args.agent_command == "publish":
        print(
            json.dumps(
                {
                    "name": args.name,
                    "connection": {
                        "type": "http",
                        "endpoint": args.url,
                        "protocol": "eslams-act-v1",
                    },
                    "verification_level": "Community Validated",
                },
                indent=2,
            )
        )
        return 0
    if args.agent_command == "serve":
        from eslams.agent import AgentServer

        server = AgentServer(agent_id="sample-first-legal", version="1.0.0")

        @server.act
        def act(request: ActRequest) -> dict[str, Any]:
            return {"action": request.legal_actions[0], "confidence": 1.0}

        server.run(host=args.host, port=args.port)
        return 0
    raise AssertionError(args.agent_command)


if __name__ == "__main__":
    raise SystemExit(main())
