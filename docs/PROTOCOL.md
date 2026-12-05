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
It stops the match and records the run as not valid for scoring. Public and
official summaries publish no winner and no scored values.

`fallback` is an explicit smoke/demo opt-in that chooses the arena's
deterministic failure action and records the run as not valid for scoring.
When that policy decides the result, because a fallback action was substituted,
`eslams run` exits 0 and prints a warning on stderr. The warning says the
result came from fallback and is not valid for scoring, and it points at
`--require-scoring-valid`. That flag keeps the diagnostic artifact and exits 1
so automation can reject the run. Stdout and the JSON summary stay the same
with or without the flag. A fallback policy that never substitutes an action
prints no such warning. A transport interruption stays on the invalid-match
path, so it is not a fallback result and prints no fallback warning.

The error-policy `forfeit` ends the diagnostic board state and records the run
as not valid for scoring. In two-seat games the other player is the diagnostic
board winner; multi-seat games retain the existing remaining-seat score/tie
treatment. An invalid forfeit run has no public or official winner. The raw
board result stays under `outcome.board_winner`. This does not change a game's
own valid terminal rules.

For every invalid run, including fallback and forfeit, the top-level `winner`,
`primary_score`, and `scores_by_player` fields in `scores/score.json` keep the
raw board result. Readers must check `match_valid_for_scoring` and
`metrics.scoring_status` before treating those fields as a score. Public and
official summaries leave the published winner and scored values unset
(`scoring_status: excluded_invalid_run`) and keep the board result under
`outcome.board_winner` and `score.board_scores_by_player`.

Founder decision 2026-12-05 (#225, #226): keep that raw `score.json` top level,
publish no winner for an invalid forfeit, and warn on stderr when fallback
decides a run that still exits 0.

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
