"""Stateless arena transport helpers for runner/container integrations."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import math
import os
from dataclasses import replace
from datetime import datetime, timezone
from time import perf_counter_ns
from typing import Any

import eslams.arenas  # noqa: F401
from eslams.action_descriptors import action_descriptors, action_token
from eslams.arena import Arena, registry
from eslams.contracts.safety import assert_public_payload_safe
from eslams.contracts.security import (
    MIN_HMAC_SECRET_LENGTH,
    is_non_dev_environment,
    parse_utc_timestamp,
    sign_runner_request,
    signing_payload,
    verify_runner_request_signature,
)
from eslams.contracts.versions import (
    ARENA_EVENT_SCHEMA_VERSION,
    ARENA_LEGAL_ACTIONS_PAGE_SCHEMA_VERSION,
    ARENA_START_RESULT_SCHEMA_VERSION,
    ARENA_STEP_RESULT_SCHEMA_VERSION,
)
from eslams.hashing import canonical_json, sha256_json
from eslams.public_catalogue import PUBLIC_GAME_CATALOGUE_BY_ID
from eslams.replay_projection import display_frame_for_state
from eslams.state import ArenaState

SESSION_METADATA_KEY = "arena_session"
SESSION_STATE_SCHEMA_VERSION = "eslams.arena.session_state.v1"
SESSION_SECRET_ENV = "ESLAMS_ARENA_SESSION_SECRET"
SESSION_KEY_ID_ENV = "ESLAMS_ARENA_SESSION_KEY_ID"
SESSION_ALLOW_DEVELOPMENT_ENV = "ESLAMS_ARENA_SESSION_ALLOW_DEVELOPMENT_SECRET"
SESSION_MAX_AGE_ENV = "ESLAMS_ARENA_SESSION_MAX_AGE_SECONDS"
SESSION_SIGNATURE_PATH = "/arena/session-state"
DEVELOPMENT_SESSION_SECRET = "development-only-eslams-arena-session-secret"
DEFAULT_SESSION_MAX_AGE_SECONDS = 24 * 60 * 60
_MAX_CLOCK_SKEW_SECONDS = 60
DEFAULT_SESSION_ACTION_LIMIT = 200
DEFAULT_PAGE_LIMIT = 50
MAX_ACTION_LIMIT = 200
_ACTION_CURSOR_PREFIX = "ep2"
_ACTION_CURSOR_DOMAIN = b"eslams.arena.legal-actions-cursor.v2\n"
log = logging.getLogger(__name__)


class StatePayloadError(ValueError):
    """A state field cannot be represented by the Core wire contract."""


class MissingStateField(StatePayloadError):
    """Report a missing wire field without printing data from the payload."""

    def __init__(self, field: str) -> None:
        self.field = field
        super().__init__(f"state is missing required field {field!r}")


class StateHashMismatch(ValueError):
    """Raised when serialized state carries a stale canonical hash."""

    def __init__(self, *, provided: str, canonical: str) -> None:
        self.provided = provided
        self.canonical = canonical
        super().__init__("state_hash does not match canonical state")

    def to_dict(self) -> dict[str, str]:
        return {
            "status": "state_hash_mismatch",
            "provided_state_hash": self.provided,
            "canonical_state_hash": self.canonical,
        }


class SessionSecretError(ValueError):
    """Raised when the arena session HMAC secret is missing or misconfigured."""


class SessionStateEnvelopeError(ValueError):
    """Raised when an Arena session_state envelope cannot be trusted."""

    def __init__(self, *, reason: str, message: str, diagnostics: dict[str, Any]) -> None:
        self.reason = reason
        self.diagnostics = diagnostics
        super().__init__(message)

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.reason, **self.diagnostics}


def serialize_state(state: ArenaState) -> dict[str, Any]:
    return state.to_dict()


def serialize_session_state(
    state: ArenaState, *, context: dict[str, str] | None = None
) -> dict[str, Any]:
    payload = _encode_payload(serialize_state(state))
    body: dict[str, Any] = {"payload": payload}
    if context is not None:
        body["context"] = context
    signature = sign_runner_request(
        secret=_session_secret(),
        method="POST",
        path=SESSION_SIGNATURE_PATH,
        body=body,
        timestamp=_utc_now(),
        nonce=str(state.state_hash),
        request_id=_session_run_id(state),
        key_id=_session_key_id(),
    )
    return {
        "schema_version": SESSION_STATE_SCHEMA_VERSION,
        "encoding": "base64url-json",
        "payload": payload,
        **({"context": context} if context is not None else {}),
        "signature": signature,
    }


def deserialize_session_state(payload: dict[str, Any], strict_hash: bool = True) -> ArenaState:
    if not _is_session_envelope(payload):
        raise SessionStateEnvelopeError(
            reason="session_state_signature_missing",
            message="session_state must be a signed envelope", diagnostics={},
        )
    decoded = _decode_session_envelope(payload)
    game = _dict(payload.get("context")).get("game_id")
    arena = registry.create(game) if isinstance(game, str) else None
    return deserialize_state(decoded, strict_hash=strict_hash, arena=arena)


def _state_score(value: Any) -> float:
    if type(value) is int and abs(value) > 2**53 - 1:
        raise StatePayloadError("integer score outside the safe integer range")
    if type(value) not in (int, float) or not math.isfinite(value):
        raise StatePayloadError("scores must be finite JSON numbers")
    # Keep the original sign when validating an existing float snapshot.
    return float(value)


def _read_state(payload: dict[str, Any], arena: Arena | None) -> ArenaState:
    if not isinstance(payload, dict):
        raise StatePayloadError("state must be an object")
    for field in (
        "state_id", "turn", "active_player", "public_state", "private_state_by_player",
        "legal_actions_by_player", "scores", "terminal", "rng_commitment", "render_hints",
    ):
        if field not in payload:
            raise MissingStateField(field)
    turn, terminal = payload["turn"], payload["terminal"]
    metadata = payload.get("metadata", {})
    scores = payload["scores"]
    if type(turn) is not int or turn < 0:
        raise StatePayloadError("turn must be a nonnegative integer")
    if type(terminal) is not bool:
        raise StatePayloadError("terminal must be a boolean")
    if not isinstance(metadata, dict):
        raise StatePayloadError("metadata must be an object")
    if "seed" in metadata and type(metadata["seed"]) is not int:
        raise StatePayloadError("metadata.seed must be an integer")
    if not isinstance(scores, dict) or any(not isinstance(key, str) for key in scores):
        raise StatePayloadError("scores must be an object with string keys")
    session = _dict(metadata.get(SESSION_METADATA_KEY))
    if session:
        game = session.get("game_slug")
        if not isinstance(game, str) or (arena is not None and arena.id != game):
            raise StatePayloadError("session game does not match the requested arena")
        if arena is None:
            arena = registry.create(game)
    players = set(arena.players) if arena is not None else set(scores)
    active = payload["active_player"]
    if not isinstance(active, str) or active not in players:
        raise StatePayloadError("unknown active_player")
    private = payload["private_state_by_player"]
    legal = payload["legal_actions_by_player"]
    for name, mapping in (
        ("scores", scores),
        ("private_state_by_player", private),
        ("legal_actions_by_player", legal),
    ):
        if not isinstance(mapping, dict) or set(mapping) != players:
            raise StatePayloadError(f"{name} must contain exactly the arena seats")
    if any(not isinstance(value, dict) for value in private.values()):
        raise StatePayloadError("private player state must be an object")
    if any(not isinstance(value, list) for value in legal.values()):
        raise StatePayloadError("player actions must be a list")
    state = ArenaState(
        state_id=str(payload["state_id"]),
        turn=turn,
        active_player=active,
        public_state=_dict(payload["public_state"]),
        private_state_by_player=dict(private),
        legal_actions_by_player=dict(legal),
        scores={key: _state_score(value) for key, value in scores.items()},
        terminal=terminal,
        outcome=_optional_dict(payload.get("outcome")),
        rng_commitment=str(payload["rng_commitment"]),
        render_hints=_dict(payload["render_hints"]),
        metadata=metadata,
        state_hash=None,
    )
    for player_id, actions in state.legal_actions_by_player.items():
        for action in actions:
            if arena is not None:
                if not arena.action_in_space(state, player_id, action):
                    raise StatePayloadError("action outside the arena action space")
            elif type(action) is int and action < 0:
                raise StatePayloadError("action index must be nonnegative")
    return state


def deserialize_state(
    payload: dict[str, Any], strict_hash: bool = True, *, arena: Arena | None = None,
) -> ArenaState:
    """Bind unlabelled state to its requested arena at every gameplay boundary."""
    try:
        state = _read_state(payload, arena)
    except StatePayloadError:
        raise
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        raise StatePayloadError("invalid or unencodable arena state") from None
    provided_hash = str(payload["state_hash"]) if payload.get("state_hash") else None
    canonical_hash = str(state.state_hash)
    if provided_hash is None or provided_hash == canonical_hash:
        return state
    diagnostics = {
        "status": "state_hash_repaired",
        "provided_state_hash": provided_hash,
        "canonical_state_hash": canonical_hash,
    }
    if strict_hash:
        raise StateHashMismatch(provided=provided_hash, canonical=canonical_hash)
    object.__setattr__(state, "rehydration_diagnostics", diagnostics)
    return state


def _is_session_envelope(payload: dict[str, Any]) -> bool:
    return payload.get("schema_version") == SESSION_STATE_SCHEMA_VERSION


def _decode_session_envelope(envelope: dict[str, Any]) -> dict[str, Any]:
    token = envelope.get("payload")
    if not isinstance(token, str) or not token:
        raise SessionStateEnvelopeError(
            reason="session_state_payload_missing",
            message="session_state envelope is missing payload",
            diagnostics={},
        )
    signature = _dict(envelope.get("signature"))
    if not signature:
        raise SessionStateEnvelopeError(
            reason="session_state_signature_missing",
            message="session_state envelope is missing signature",
            diagnostics={},
        )
    body: dict[str, Any] = {"payload": token}
    if "context" in envelope:
        body["context"] = envelope["context"]
    expected = signing_payload(
        method="POST",
        path=SESSION_SIGNATURE_PATH,
        body=body,
        timestamp=str(signature.get("timestamp", "")),
        nonce=str(signature.get("nonce", "")),
        request_id=str(signature.get("requestId", "")),
    )
    if any(signature.get(key) != value for key, value in expected.items()):
        raise SessionStateEnvelopeError(
            reason="session_state_signature_invalid",
            message="session_state envelope body does not match signature payload",
            diagnostics={"signature_status": "body_hash_mismatch"},
        )
    try:
        secret = _session_secret()
    except SessionSecretError as exc:
        raise SessionStateEnvelopeError(
            reason="session_secret_unavailable",
            message="arena session secret is not configured",
            diagnostics={"signature_status": "secret_unavailable"},
        ) from exc
    signature_payload = {str(key): str(value) for key, value in signature.items()}
    if not verify_runner_request_signature(secret=secret, signature_payload=signature_payload):
        raise SessionStateEnvelopeError(
            reason="session_state_signature_invalid",
            message="session_state envelope signature is invalid",
            diagnostics={"signature_status": "hmac_mismatch"},
        )
    _reject_untrusted_session_signature(signature_payload)
    try:
        decoded = json.loads(_decode_payload(token))
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise SessionStateEnvelopeError(
            reason="session_state_payload_invalid",
            message="session_state envelope payload is invalid",
            diagnostics={"error": type(exc).__name__},
        ) from exc
    if not isinstance(decoded, dict):
        raise SessionStateEnvelopeError(
            reason="session_state_payload_invalid",
            message="session_state envelope payload must decode to an object",
            diagnostics={},
        )
    return decoded


def _encode_payload(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_payload(token: str) -> str:
    padded = token + ("=" * (-len(token) % 4))
    return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")


def require_session_secret() -> str:
    """Return the arena session HMAC secret or raise ``SessionSecretError``.

    A missing, empty, short, or development-constant value fails closed.
    ``ESLAMS_ARENA_SESSION_ALLOW_DEVELOPMENT_SECRET=1`` selects the built-in
    development secret only outside production and staging. Do not log the secret.
    """

    return _session_secret()


def _session_secret() -> str:
    _session_max_age_seconds()
    configured = os.getenv(SESSION_SECRET_ENV)
    if isinstance(configured, str) and configured != "":
        stripped = configured.strip()
        if (
            stripped != configured
            or len(stripped) < MIN_HMAC_SECRET_LENGTH
            or stripped == DEVELOPMENT_SESSION_SECRET
        ):
            raise SessionSecretError(f"{SESSION_SECRET_ENV} is misconfigured")
        return stripped
    if _development_session_secret_allowed():
        return DEVELOPMENT_SESSION_SECRET
    raise SessionSecretError(f"{SESSION_SECRET_ENV} is required")


def _development_session_secret_allowed() -> bool:
    if os.getenv(SESSION_ALLOW_DEVELOPMENT_ENV) != "1":
        return False
    return not is_non_dev_environment()


def _session_key_id() -> str:
    configured = os.getenv(SESSION_KEY_ID_ENV)
    if configured is not None:
        if (not configured or configured.strip() != configured or len(configured) > 128
                or any(char.isspace() for char in configured)):
            raise SessionSecretError(f"{SESSION_KEY_ID_ENV} is misconfigured")
        return configured
    if _using_development_secret():
        return "development-unconfigured"
    return "configured"


def _using_development_secret() -> bool:
    configured = os.getenv(SESSION_SECRET_ENV)
    if configured not in (None, ""):
        return False
    return _development_session_secret_allowed()


def _session_max_age_seconds() -> int:
    raw = os.getenv(SESSION_MAX_AGE_ENV)
    if raw is None or raw.strip() == "":
        return DEFAULT_SESSION_MAX_AGE_SECONDS
    try:
        parsed = int(raw)
    except ValueError as exc:
        raise SessionSecretError(f"{SESSION_MAX_AGE_ENV} is misconfigured") from exc
    if parsed <= 0:
        raise SessionSecretError(f"{SESSION_MAX_AGE_ENV} is misconfigured")
    return parsed


def _reject_untrusted_session_signature(signature: dict[str, str]) -> None:
    key_id = signature.get("keyId", "")
    if key_id == "development-unconfigured" and not _development_session_secret_allowed():
        raise SessionStateEnvelopeError(
            reason="session_state_signature_invalid",
            message="session_state envelope signature is invalid",
            diagnostics={"signature_status": "untrusted_key"},
        )
    timestamp = signature.get("timestamp", "")
    try:
        signed_at = parse_utc_timestamp(timestamp)
    except ValueError as exc:
        raise SessionStateEnvelopeError(
            reason="session_state_signature_invalid",
            message="session_state envelope signature is invalid",
            diagnostics={"signature_status": "timestamp_invalid"},
        ) from exc
    try:
        max_age = _session_max_age_seconds()
    except SessionSecretError as exc:
        raise SessionStateEnvelopeError(
            reason="session_secret_unavailable",
            message="arena session secret is not configured",
            diagnostics={"signature_status": "secret_unavailable"},
        ) from exc
    age = (datetime.now(timezone.utc) - signed_at).total_seconds()
    if age > max_age or age < -_MAX_CLOCK_SKEW_SECONDS:
        raise SessionStateEnvelopeError(
            reason="session_state_signature_invalid",
            message="session_state envelope signature is expired",
            diagnostics={"signature_status": "timestamp_expired"},
        )


def start_session(
    game_slug: str,
    variant: str | None,
    seed: int,
    players: dict[str, Any],
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Start a lightweight trusted Arena session for Platform orchestration."""

    total_start = perf_counter_ns()
    arena = registry.create(game_slug)
    normalized_variant = _normalize_variant(game_slug, variant)
    player_map = _normalize_players(arena.players, players)
    options_map = _normalize_options(options)

    create_start = perf_counter_ns()
    state = arena.initial_state(seed)
    state = _attach_session_metadata(
        state,
        game_slug=game_slug,
        variant=normalized_variant,
        players=player_map,
        options=options_map,
    )
    create_ms = _elapsed_ms(create_start)

    display_start = perf_counter_ns()
    frame = _display_frame(
        state,
        event_id=_event_id(state, "session.started", 0),
        actor_player=None,
        action=None,
        action_label=None,
    )
    display_ms = _elapsed_ms(display_start)

    legal_start = perf_counter_ns()
    page = _legal_action_page(
        game_slug=game_slug,
        state=state,
        player_id=state.active_player,
        query=None,
        limit=_response_action_limit(options_map),
        cursor=None,
    )
    legal_actions_ms = _elapsed_ms(legal_start)

    events = _start_events(state, players=player_map, display_frame=frame)
    timing = {
        "create_ms": create_ms,
        "display_ms": display_ms,
        "legal_actions_ms": legal_actions_ms,
        "total_core_ms": _elapsed_ms(total_start),
    }
    return _result_payload(
        schema_version=ARENA_START_RESULT_SCHEMA_VERSION,
        state=state,
        state_hash_status="verified",
        display_frame=frame,
        page=page,
        events=events,
        timing=timing,
    )


def step_session(
    session_state: dict[str, Any],
    player_id: str,
    action_token: str,
) -> dict[str, Any]:
    """Apply one trusted Arena action token and return the full UI payload."""

    total_start = perf_counter_ns()
    timing: dict[str, int] = {}

    deserialize_start = perf_counter_ns()
    try:
        state = deserialize_session_state(session_state, strict_hash=True)
    except StateHashMismatch as exc:
        timing["deserialize_ms"] = _elapsed_ms(deserialize_start)
        timing.update(
            {
                "legality_ms": 0,
                "apply_ms": 0,
                "display_ms": 0,
                "legal_actions_ms": 0,
                "total_core_ms": _elapsed_ms(total_start),
            }
        )
        return _mismatch_payload(session_state, exc, timing)
    except SessionStateEnvelopeError as exc:
        timing["deserialize_ms"] = _elapsed_ms(deserialize_start)
        timing.update(
            {
                "legality_ms": 0,
                "apply_ms": 0,
                "display_ms": 0,
                "legal_actions_ms": 0,
                "total_core_ms": _elapsed_ms(total_start),
            }
        )
        return _bad_session_payload(session_state, exc, timing)
    timing["deserialize_ms"] = _elapsed_ms(deserialize_start)

    session = _session_metadata(state)
    game_slug = str(session["game_slug"])
    players = _dict(session["players"])
    options = _dict(session.get("options", {}))
    arena = registry.create(game_slug)

    display_start = perf_counter_ns()
    current_frame = _display_frame(
        state,
        event_id=_event_id(state, "turn.failed", 0),
        actor_player=player_id,
        action=action_token,
        action_label=None,
    )
    timing["display_ms"] = _elapsed_ms(display_start)

    if state.terminal:
        timing.update({"legality_ms": 0, "apply_ms": 0})
        return _failure_result(
            state=state,
            players=players,
            options=options,
            display_frame=current_frame,
            reason="terminal_state",
            message="session is already terminal",
            timing=timing,
            total_start=total_start,
        )
    if player_id != state.active_player:
        timing.update({"legality_ms": 0, "apply_ms": 0})
        return _failure_result(
            state=state,
            players=players,
            options=options,
            display_frame=current_frame,
            reason="wrong_actor",
            message=f"{player_id} is not the active player",
            timing=timing,
            total_start=total_start,
        )

    legality_start = perf_counter_ns()
    legal = arena.legal_actions_for(state, player_id)
    token_to_action = dict(_token_pairs(legal))
    raw_action = token_to_action.get(action_token)
    if raw_action is None:
        timing["legality_ms"] = _elapsed_ms(legality_start)
        timing["apply_ms"] = 0
        return _failure_result(
            state=state,
            players=players,
            options=options,
            display_frame=current_frame,
            reason="illegal_action",
            message="action token is not legal for the active player",
            timing=timing,
            total_start=total_start,
        )
    accepted_descriptor = action_descriptors(
        game_id=game_slug,
        state=state,
        actions=[raw_action],
    )[0]
    timing["legality_ms"] = _elapsed_ms(legality_start)

    apply_start = perf_counter_ns()
    try:
        next_state = arena.apply_action(state, player_id, raw_action)
    except Exception as exc:
        timing["apply_ms"] = _elapsed_ms(apply_start)
        log.warning("transition_error in %s: %s", game_slug, exc, exc_info=True)
        return _failure_result(
            state=state,
            players=players,
            options=options,
            display_frame=current_frame,
            reason="transition_error",
            message="arena rejected the action",
            timing=timing,
            total_start=total_start,
        )
    next_state = _reattach_session_metadata(next_state, session)
    timing["apply_ms"] = _elapsed_ms(apply_start)

    visible = arena.public_action(next_state, raw_action) is not None
    public_token = action_token if visible else None
    public_label = str(accepted_descriptor["label"]) if visible else None
    display_start = perf_counter_ns()
    frame = _display_frame(
        next_state,
        event_id=_event_id(next_state, "state.applied", 1),
        actor_player=player_id,
        action=public_token,
        action_label=public_label,
    )
    timing["display_ms"] = _elapsed_ms(display_start)

    legal_start = perf_counter_ns()
    page = _legal_action_page(
        game_slug=game_slug,
        state=next_state,
        player_id=next_state.active_player,
        query=None,
        limit=_response_action_limit(options),
        cursor=None,
    )
    timing["legal_actions_ms"] = _elapsed_ms(legal_start)
    events = _step_events(
        previous_state=state,
        state=next_state,
        players=players,
        actor=player_id,
        action=public_token,
        action_label=public_label,
        display_frame=frame,
    )
    timing["total_core_ms"] = _elapsed_ms(total_start)
    return _result_payload(
        schema_version=ARENA_STEP_RESULT_SCHEMA_VERSION,
        state=next_state,
        state_hash_status="verified",
        display_frame=frame,
        page=page,
        events=events,
        timing=timing,
        accepted=True,
    )


def legal_actions_page(
    session_state: dict[str, Any],
    player_id: str,
    query: str | None = None,
    limit: int = DEFAULT_PAGE_LIMIT,
    cursor: str | None = None,
    *,
    allow_legacy_cursor: bool = False,
) -> dict[str, Any]:
    state = deserialize_session_state(session_state, strict_hash=True)
    session = _session_metadata(state)
    game_slug = str(session["game_slug"])
    return _legal_action_page(
        game_slug=game_slug,
        state=state,
        player_id=player_id,
        query=query,
        limit=limit,
        cursor=cursor,
        allow_legacy_cursor=allow_legacy_cursor,
    )


def initial_state(arena_id: str, *, seed: int = 1) -> dict[str, Any]:
    arena = registry.create(arena_id)
    return serialize_state(arena.initial_state(seed))


def legal_actions(arena_id: str, state_payload: dict[str, Any], player_id: str) -> list[Any]:
    arena = registry.create(arena_id)
    state = deserialize_state(state_payload, arena=arena)
    return arena.legal_actions_for(state, player_id)


def public_state(state_payload: dict[str, Any]) -> dict[str, Any]:
    state = (deserialize_session_state(state_payload) if _is_session_envelope(state_payload)
             else deserialize_state(state_payload))
    return state.public_view()


def state_hash(state_payload: dict[str, Any]) -> str:
    state = (deserialize_session_state(state_payload) if _is_session_envelope(state_payload)
             else deserialize_state(state_payload))
    return str(state.state_hash)


def step(
    arena_id: str,
    state_payload: dict[str, Any],
    player_id: str,
    action: Any,
) -> dict[str, Any]:
    arena = registry.create(arena_id)
    state = deserialize_state(state_payload, arena=arena)
    next_state = arena.apply_action(state, player_id, action)
    return serialize_state(next_state)


def smoke_all_arenas(*, seed: int = 1) -> dict[str, Any]:
    rows = []
    for arena_id in registry.list():
        arena = registry.create(arena_id)
        state = arena.initial_state(seed)
        serialized = serialize_state(state)
        restored = deserialize_state(serialized, arena=arena)
        actions = arena.legal_actions_for(restored, restored.active_player)
        stepped = None
        if actions:
            stepped = arena.apply_action(restored, restored.active_player, actions[0])
        rows.append(
            {
                "arena_id": arena_id,
                "ok": restored.state_hash == state.state_hash,
                "state_hash": restored.state_hash,
                "legal_action_count": len(actions),
                "can_step": stepped is not None,
                "replay_readiness": "playable" if state.public_state else "setup_only",
            }
        )
    return {
        "ok": all(row["ok"] for row in rows),
        "game_count": len(rows),
        "rows": rows,
    }


def _normalize_variant(game_slug: str, variant: str | None) -> str:
    public = PUBLIC_GAME_CATALOGUE_BY_ID.get(game_slug)
    if public is None:
        raise KeyError(f"unknown public game {game_slug!r}")
    if variant is not None and variant not in {"", public.variant}:
        raise ValueError(
            f"unsupported variant {variant!r} for {game_slug!r}; expected {public.variant!r}"
        )
    return public.variant


def _normalize_players(arena_players: tuple[str, ...], players: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(players, dict):
        raise ValueError("players must be a map keyed by arena player id")
    normalized: dict[str, Any] = {}
    for player_id in arena_players:
        if player_id not in players:
            raise ValueError(f"missing player entry for {player_id}")
        value = _dict(players[player_id])
        kind = str(value.get("kind", "")).lower()
        if kind not in {"human", "model"}:
            raise ValueError(f"{player_id}.kind must be 'human' or 'model'")
        normalized[player_id] = {
            "kind": kind,
            "label": str(value.get("label") or player_id),
        }
    extra = sorted(set(players) - set(arena_players))
    if extra:
        raise ValueError(f"unknown player ids: {', '.join(extra)}")
    return normalized


def _normalize_options(options: dict[str, Any] | None) -> dict[str, Any]:
    if options is not None and not isinstance(options, dict):
        raise ValueError("options must be a JSON object")
    value = {} if options is None else _dict(options)
    assert_public_payload_safe(value, root="arena.options")
    return value


def _attach_session_metadata(
    state: ArenaState,
    *,
    game_slug: str,
    variant: str,
    players: dict[str, Any],
    options: dict[str, Any],
) -> ArenaState:
    metadata = {
        **state.metadata,
        SESSION_METADATA_KEY: {
            "game_slug": game_slug,
            "variant": variant,
            "players": players,
            "options": options,
        },
    }
    return replace(state, metadata=metadata, state_hash=None)


def _reattach_session_metadata(state: ArenaState, session: dict[str, Any]) -> ArenaState:
    metadata = {**state.metadata, SESSION_METADATA_KEY: session}
    return replace(state, metadata=metadata, state_hash=None)


def _session_metadata(state: ArenaState) -> dict[str, Any]:
    session = _dict(state.metadata.get(SESSION_METADATA_KEY))
    if not session:
        raise ValueError("session_state is missing Arena session metadata")
    return session


def _response_action_limit(options: dict[str, Any]) -> int:
    limit = options.get("legal_actions_limit", DEFAULT_SESSION_ACTION_LIMIT)
    return _bounded_limit(limit, default=DEFAULT_SESSION_ACTION_LIMIT)


def _bounded_limit(value: Any, *, default: int = DEFAULT_PAGE_LIMIT) -> int:
    if isinstance(value, bool):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(parsed, MAX_ACTION_LIMIT))


def _legal_action_page(
    *,
    game_slug: str,
    state: ArenaState,
    player_id: str,
    query: str | None,
    limit: int,
    cursor: str | None,
    allow_legacy_cursor: bool = False,
) -> dict[str, Any]:
    bounded_limit = _bounded_limit(limit)
    # This response is for the active human recipient. Model-seat actions
    # remain inside the trusted runner; legal actions can encode private hands.
    players = _dict(_session_metadata(state).get("players"))
    legal = (
        registry.create(game_slug).legal_actions_for(state, player_id)
        if player_id == state.active_player and _player_kind(player_id, players) == "human"
        else []
    )
    descriptors = action_descriptors(game_id=game_slug, state=state, actions=legal)
    matching = _filter_descriptors(descriptors, query)
    scope = sha256_json({"state_hash": state.state_hash, "player_id": player_id,
                         "query": query, "ordered_action_descriptors": descriptors})
    offset = _cursor_offset(cursor, scope=scope, allow_legacy=allow_legacy_cursor)
    if offset > len(matching):
        raise ValueError("legal-action cursor offset exceeds this result set")
    page_rows = matching[offset : offset + bounded_limit]
    next_offset = offset + len(page_rows)
    has_more = next_offset < len(matching)
    return {
        "schema_version": ARENA_LEGAL_ACTIONS_PAGE_SCHEMA_VERSION,
        "player_id": player_id,
        "query": query,
        "limit": bounded_limit,
        "cursor": cursor,
        "next_cursor": _action_cursor(scope, next_offset) if has_more else None,
        "total_legal_actions": len(descriptors),
        "total_matching_actions": len(matching),
        "has_more": has_more,
        "rows": page_rows,
    }


def _filter_descriptors(rows: list[dict[str, Any]], query: str | None) -> list[dict[str, Any]]:
    if not query:
        return rows
    needle = query.casefold()
    fields = ("token", "label", "short_label", "prompt_label", "group", "category")
    return [
        row
        for row in rows
        if any(needle in str(row.get(field, "")).casefold() for field in fields)
    ]


def _action_cursor(scope: str, offset: int) -> str:
    payload = base64.urlsafe_b64encode(canonical_json(
        {"version": 2, "scope": scope, "offset": offset},
    ).encode()).decode().rstrip("=")
    signature = hmac.new(_session_secret().encode(), _ACTION_CURSOR_DOMAIN + payload.encode(),
                         hashlib.sha256).hexdigest()
    return f"{_ACTION_CURSOR_PREFIX}.{payload}.{signature}"


def _cursor_offset(cursor: str | None, *, scope: str, allow_legacy: bool = False) -> int:
    if cursor is None or cursor == "":
        return 0
    if not isinstance(cursor, str) or len(cursor) > 1024:
        raise ValueError("invalid legal-action cursor")
    if allow_legacy and cursor.isascii() and cursor.isdecimal():
        return int(cursor)
    try:
        prefix, payload, signature = cursor.split(".")
        if prefix != _ACTION_CURSOR_PREFIX or len(signature) != 64 or not signature.isascii():
            raise ValueError("unsupported cursor")
        expected = hmac.new(_session_secret().encode(), _ACTION_CURSOR_DOMAIN + payload.encode(),
                            hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError("signature mismatch")
        raw = base64.b64decode(payload + "=" * (-len(payload) % 4), altchars=b"-_", validate=True)
        value = json.loads(raw)
        if not isinstance(value, dict) or set(value) != {"version", "scope", "offset"}:
            raise ValueError("invalid fields")
        offset = value["offset"]
        if (type(value["version"]) is not int or value["version"] != 2 or value["scope"] != scope
                or isinstance(offset, bool) or not isinstance(offset, int) or offset < 0):
            raise ValueError("cursor binding mismatch")
        return int(offset)
    except (ValueError, UnicodeError, KeyError) as exc:
        raise ValueError(
            "invalid or stale legal-action cursor; restart pagination for this state/actor/query"
        ) from exc


def _token_pairs(actions: list[Any]) -> list[tuple[str, Any]]:
    return [(action_token(action), action) for action in actions]


def _display_frame(
    state: ArenaState,
    *,
    event_id: str,
    actor_player: str | None,
    action: Any | None,
    action_label: str | None,
) -> dict[str, Any]:
    return display_frame_for_state(
        state,
        run_id=_session_run_id(state),
        event_id=event_id,
        actor_player=actor_player,
        action=action,
        action_label=action_label,
    )


def _session_run_id(state: ArenaState) -> str:
    game_slug = _dict(state.metadata.get(SESSION_METADATA_KEY)).get("game_slug", "arena")
    digest = str(state.state_hash).removeprefix("sha256:")[:12]
    return f"{game_slug}:arena:{digest}"


def _result_payload(
    *,
    schema_version: str,
    state: ArenaState,
    state_hash_status: str,
    display_frame: dict[str, Any],
    page: dict[str, Any],
    events: list[dict[str, Any]],
    timing: dict[str, int],
    accepted: bool | None = None,
    error: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": schema_version,
        "session_state": serialize_session_state(state),
        "state_hash": state.state_hash,
        "state_hash_status": state_hash_status,
        "public_state": state.public_state,
        "display_frame": display_frame,
        "active_player": state.active_player,
        "next_actor_kind": _next_actor_kind(state, _dict(_session_metadata(state).get("players"))),
        "terminal": state.terminal,
        "outcome": state.outcome,
        "scores": state.scores if state.terminal else None,
        "legal_actions": [str(row["token"]) for row in page["rows"]],
        "legal_action_descriptors": page["rows"],
        "total_legal_actions": page["total_legal_actions"],
        "total_matching_legal_actions": page["total_matching_actions"],
        "has_more_legal_actions": page["has_more"],
        "legal_actions_cursor": page["next_cursor"],
        "events": events,
        "timing": timing,
    }
    if accepted is not None:
        payload["accepted"] = accepted
        payload["turn_id"] = state.turn
        payload["error"] = error
    return payload


def _mismatch_payload(
    session_state: dict[str, Any],
    exc: StateHashMismatch,
    timing: dict[str, int],
) -> dict[str, Any]:
    turn_id = _safe_int(session_state.get("turn"), 0)
    provided = session_state.get("state_hash")
    event = _arena_event(
        event_type="turn.failed",
        event_id=f"arena:mismatch:{turn_id}:000",
        turn_id=turn_id,
        actor=_optional_str(session_state.get("active_player")),
        action=None,
        action_label=None,
        display_frame={},
        state_hash=str(provided) if provided is not None else None,
    )
    return {
        "schema_version": ARENA_STEP_RESULT_SCHEMA_VERSION,
        "accepted": False,
        "turn_id": turn_id,
        "session_state": session_state,
        "state_hash": str(provided) if provided is not None else None,
        "state_hash_status": "mismatch",
        "public_state": {},
        "display_frame": {},
        "active_player": _optional_str(session_state.get("active_player")),
        "next_actor_kind": None,
        "terminal": False,
        "outcome": None,
        "scores": None,
        "legal_actions": [],
        "legal_action_descriptors": [],
        "total_legal_actions": 0,
        "total_matching_legal_actions": 0,
        "has_more_legal_actions": False,
        "legal_actions_cursor": None,
        "events": [event],
        "timing": timing,
        "error": {"reason": "state_hash_mismatch", "diagnostics": exc.to_dict()},
    }


def _bad_session_payload(
    session_state: dict[str, Any],
    exc: SessionStateEnvelopeError,
    timing: dict[str, int],
) -> dict[str, Any]:
    event = _arena_event(
        event_type="turn.failed",
        event_id="arena:session_state:invalid:000",
        turn_id=_safe_int(session_state.get("turn"), 0),
        actor=None,
        action=None,
        action_label=str(exc),
        display_frame={},
        state_hash=None,
    )
    return {
        "schema_version": ARENA_STEP_RESULT_SCHEMA_VERSION,
        "accepted": False,
        "turn_id": 0,
        "session_state": session_state,
        "state_hash": None,
        "state_hash_status": "signature_mismatch"
        if exc.reason == "session_state_signature_invalid"
        else "invalid_session_state",
        "public_state": {},
        "display_frame": {},
        "active_player": None,
        "next_actor_kind": None,
        "terminal": False,
        "outcome": None,
        "scores": None,
        "legal_actions": [],
        "legal_action_descriptors": [],
        "total_legal_actions": 0,
        "total_matching_legal_actions": 0,
        "has_more_legal_actions": False,
        "legal_actions_cursor": None,
        "events": [event],
        "timing": timing,
        "error": {"reason": exc.reason, "diagnostics": exc.to_dict()},
    }


def _failure_result(
    *,
    state: ArenaState,
    players: dict[str, Any],
    options: dict[str, Any],
    display_frame: dict[str, Any],
    reason: str,
    message: str,
    timing: dict[str, int],
    total_start: int,
) -> dict[str, Any]:
    legal_start = perf_counter_ns()
    page = _legal_action_page(
        game_slug=str(_session_metadata(state)["game_slug"]),
        state=state,
        player_id=state.active_player,
        query=None,
        limit=_response_action_limit(options),
        cursor=None,
    )
    timing["legal_actions_ms"] = _elapsed_ms(legal_start)
    timing["total_core_ms"] = _elapsed_ms(total_start)
    event = _arena_event(
        event_type="turn.failed",
        event_id=_event_id(state, "turn.failed", 0),
        turn_id=state.turn,
        actor=state.active_player,
        action=None,
        action_label=message,
        display_frame=display_frame,
        state_hash=str(state.state_hash),
    )
    payload = _result_payload(
        schema_version=ARENA_STEP_RESULT_SCHEMA_VERSION,
        state=state,
        state_hash_status="verified",
        display_frame=display_frame,
        page=page,
        events=[event],
        timing=timing,
        accepted=False,
        error={"reason": reason, "message": message},
    )
    payload["next_actor_kind"] = _next_actor_kind(state, players)
    return payload


def _start_events(
    state: ArenaState,
    *,
    players: dict[str, Any],
    display_frame: dict[str, Any],
) -> list[dict[str, Any]]:
    events = [
        _arena_event(
            event_type="session.started",
            event_id=_event_id(state, "session.started", 0),
            turn_id=state.turn,
            actor=None,
            action=None,
            action_label=None,
            display_frame=display_frame,
            state_hash=str(state.state_hash),
        )
    ]
    events.append(_readiness_event(state, players=players, index=1, display_frame=display_frame))
    return events


def _step_events(
    *,
    previous_state: ArenaState,
    state: ArenaState,
    players: dict[str, Any],
    actor: str,
    action: str | None,
    action_label: str | None,
    display_frame: dict[str, Any],
) -> list[dict[str, Any]]:
    actor_kind = _player_kind(actor, players)
    accepted_type = "model.action.accepted" if actor_kind == "model" else "human.action.accepted"
    return [
        _arena_event(
            event_type=accepted_type,
            event_id=_event_id(previous_state, accepted_type, 0),
            turn_id=previous_state.turn,
            actor=actor,
            action=action,
            action_label=action_label,
            display_frame=display_frame,
            state_hash=str(state.state_hash),
        ),
        _arena_event(
            event_type="state.applied",
            event_id=_event_id(state, "state.applied", 1),
            turn_id=state.turn,
            actor=actor,
            action=action,
            action_label=action_label,
            display_frame=display_frame,
            state_hash=str(state.state_hash),
        ),
        _readiness_event(state, players=players, index=2, display_frame=display_frame),
    ]


def _readiness_event(
    state: ArenaState,
    *,
    players: dict[str, Any],
    index: int,
    display_frame: dict[str, Any],
) -> dict[str, Any]:
    if state.terminal:
        event_type = "match.completed"
    else:
        event_type = (
            "model.action.requested"
            if _next_actor_kind(state, players) == "model"
            else "turn.ready_for_human"
        )
    return _arena_event(
        event_type=event_type,
        event_id=_event_id(state, event_type, index),
        turn_id=state.turn,
        actor=state.active_player if not state.terminal else None,
        action=None,
        action_label=None,
        display_frame=display_frame,
        state_hash=str(state.state_hash),
    )


def _arena_event(
    *,
    event_type: str,
    event_id: str,
    turn_id: int,
    actor: str | None,
    action: str | None,
    action_label: str | None,
    display_frame: dict[str, Any],
    state_hash: str | None,
) -> dict[str, Any]:
    return {
        "schema_version": ARENA_EVENT_SCHEMA_VERSION,
        "event_id": event_id,
        "type": event_type,
        "turn_id": turn_id,
        "actor": actor,
        "action": action,
        "action_label": action_label,
        "display_frame": display_frame,
        "state_hash": state_hash,
        "created_at": _utc_now(),
    }


def _event_id(state: ArenaState, event_type: str, index: int) -> str:
    digest = str(state.state_hash).removeprefix("sha256:")[:12]
    normalized_type = event_type.replace(".", "_")
    return f"arena:{digest}:turn:{state.turn:06d}:{index:03d}:{normalized_type}"


def _next_actor_kind(state: ArenaState, players: dict[str, Any]) -> str | None:
    if state.terminal:
        return None
    return _player_kind(state.active_player, players)


def _player_kind(player_id: str, players: dict[str, Any]) -> str:
    value = _dict(players.get(player_id))
    kind = str(value.get("kind", "human")).lower()
    return kind if kind in {"human", "model"} else "human"


def _elapsed_ms(start_ns: int) -> int:
    return max(0, round((perf_counter_ns() - start_ns) / 1_000_000))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_int(value: Any, fallback: int) -> int:
    if isinstance(value, bool):
        return fallback
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def _optional_str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _optional_dict(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None
