# eSlams Act Protocol

The first-class agent integration is `POST /act`.

The request is strict and versioned with `protocol_version: "eslams-act-v1"`. Agents receive only their allowed observation, a legal action list, public history according to the memory policy, and a time budget. The arena owns legality. The runner owns retries, failures, traces, scoring, artifacts, and replay generation.

Required response field:

```json
{ "action": "e2e4" }
```

Optional response fields:

```json
{
  "confidence": 0.82,
  "public_explanation": "Develops a central pawn.",
  "metadata": {}
}
```

Deterministic failures:

- invalid JSON/response: HTTP agents are not retried by Core; the runner records
  `agent_error` / `action_response_unparseable`
- timeout: `timeout`
- illegal action: `illegal_action`
- crash: `agent_crash`
- no action: `no_action`

Core records those markers into the trace and replay-safe event stream. Runner
failure policy is explicit:

```bash
eslams run --on-agent-error invalid-match --on-illegal-action invalid-match
eslams run --on-agent-error forfeit --on-illegal-action forfeit
eslams run --on-agent-error fallback --on-illegal-action fallback
```

`invalid-match` is the CLI default for both agent and illegal-action failures.
`fallback` is an explicit smoke/demo opt-in that chooses the arena's
deterministic failure action and still records the run as invalid for scoring.
The error-policy `forfeit` ends the diagnostic board state and records the run as
not valid for scoring. In two-seat games the other player is the diagnostic board
winner; multi-seat games retain the existing remaining-seat score/tie treatment.
Its raw outcome is
retained in `score.json`; invalid public/official summaries expose no competitive
winner or scored values. This does not change a game's own valid terminal rules.

## Provider-Backed Agents

Provider-backed agents still speak the same `/act` protocol. Core keeps provider
runtime concerns outside the public action contract and records them as
redacted provider receipts:

- timeout, connect timeout, read timeout
- retry count and retry backoff
- synchronous concurrency limit
- rate limit per minute
- generic gateway/base URL routing
- gateway mode and redacted gateway request ids
- normalized usage and explicit unavailable reasons
- pricing provenance and `cost_unavailable` when pricing is not configured

Provider receipts use `eslams.provider.receipt.v2`; physical attempt events use
`eslams.provider-attempt.v2`. Public replay exports never
include raw prompts, raw responses, request headers, tokens, API keys, or debug
provider payloads.

Run a no-spend provider preflight:

```bash
eslams providers preflight --provider openai --model gpt-5-mini --arena tic-tac-toe
```

## HTTP agent admission

Each `AgentServer` worker admits up to 32 concurrent HTTP requests and
reserves eight times the per-request byte limit across them by default.
Hosts can set `max_concurrent_requests` and `max_in_flight_bytes` when
constructing the server. A known length reserves that many bytes. A request
with no length reserves the per-request maximum. Aggregate saturation returns
HTTP 503 before reading the body. An oversized single request returns 413.

A finite action budget includes elapsed admission and dispatch time. An
expired action returns 504. A late synchronous handler may continue to run
and occupies its reservation until completion. Async handlers receive a
cancellation request. A v2 null budget leaves the action deadline open.
Enforce transport read timeouts separately at the host.

## Response limits and validation

Agent and provider HTTP response bodies must use identity encoding and fit within
1 MiB. Core requests `Accept-Encoding: identity` and rejects compressed replies
before reading or decompressing them. HTTP transport/status failures remain
distinct from malformed action responses.

`confidence`, when supplied, must be a finite numeric value in [0, 1], excluding
booleans. It is never clamped to hide a malformed model response. Response fields,
including nested metadata, must be valid JSON with UTF-8-encodable text; NaN,
Infinity and unpaired UTF-16 surrogates are rejected. `public_explanation` is
limited to 16 KiB of UTF-8. In-process agent responses obey the same validation
before they enter traces; a caller's own allocation inside a Python agent is
outside the HTTP transport limit. Rejected responses follow the selected runner
failure policy and produce a diagnostic artifact with scoring disabled.

Model-provider transport retries and action-repair attempts are separately
configured in `ProviderRuntimeConfig` and recorded in the attempt ledger. That
provider behavior does not promise a retry for arbitrary HTTP `/act` agents.
