# eSlams Artifacts

## Safe export destinations and archive limits

Public replay/publication exports and uploaded replay fixture generation require
a new output directory. They refuse existing destinations, the working directory
and its ancestors, Git checkouts, symlinks and input/output containment. They
stage the export and install it after success. Choose a separate destination
outside the input tree; an input or validation failure preserves existing data.

Replay and golden file exports refuse existing files unless `--overwrite` is
explicit. Replay never replaces the source artifact or its members, including
hardlink aliases. Expanded-artifact viewing writes a sibling `.replay.html`
instead of modifying the hashed `replay/index.html` inside the artifact.

ZIP readers share limits of 64 MiB compressed, 4,096 members, 64 MiB per member
and 256 MiB total decompressed. They check metadata before extracting and bound
actual streamed bytes. Links, special/encrypted members, traversal, duplicate
or filesystem-aliased names and extraction overwrites are refused. Temporary
materialization is cleaned on corrupt data, I/O failure or interruption. Trusted
API integrations needing a different bound can explicitly supply `ArchiveLimits`
to `eslams.zip_extract.extract_archive`; ordinary CLI reads use the safe defaults.

ZIP and expanded members must use NFC names. Implicit parent directories
count toward the member limit in both forms. Reader and writer inventories reject conflicting component spellings under Unicode
case folding and Windows uppercase mapping. Device names and short-name
spellings with a numeric tilde suffix in an 8.3 component are reserved.
Normalize filenames before building a bundle. Core never silently rewrites
an existing member name or changes its file-table identity.

Artifact writing stages the directory and ZIP before installing either. On a
write or installation error, the writer removes its temporary outputs and
restores replaced artifacts. Directory and ZIP installation are separate
filesystem operations; this is not a transaction across both paths. Existing
archives remain readable until replacement. A forced process kill or power loss
can leave hidden staging/backup files, which are never named as completed runs.
Archive members use the fixed ZIP timestamp 1980-01-01; actual run time remains
in the manifest. Filesystem enumeration errors never produce a successful empty
archive. Expanded artifacts reject symlink and special-file members.

Artifact fixture generation writes its Runner outputs in a private temporary
directory and installs only the requested file. Use `fixtures artifact
--overwrite` to explicitly regenerate an existing fixture; output filenames
may contain spaces, Unicode and ordinary punctuation.

A runner turn cap must be a positive integer. If it ends a game before the
arena reaches a terminal state, the artifact remains a valid diagnostic proof
but `match_valid_for_scoring` and publication eligibility are false, with
`run_truncated` as the reason. A horizon defined by arena rules that produces a
terminal outcome remains a completed game. Validation checks the terminal
replay before accepting scoring claims. Older truncated artifacts that claim
scoring eligibility now fail this check; regenerate complete fixtures or
retain them explicitly as invalid examples.

## Package layout

Every serious run produces a `.eslams` proof package. `.eslams` is the
portable zip-compatible archive. The expanded inspection directory uses the
`.eslams.d` suffix.

Current Runner output (signatures are optional; timing is a volatile sidecar):

```text
run.eslams.d/
  manifest.json
  traces/public_trace.jsonl
  traces/agent_visible_trace.jsonl
  traces/private_judge_trace.jsonl
  traces/auditor_trace.jsonl
  replay/replay_events.jsonl
  replay/display_frames.jsonl
  replay/replay_manifest.json
  replay/index.html
  scores/score.json
  scores/metrics.json
  timings/timings.json
  logs/runner.log
  logs/agent_io.jsonl
  logs/errors.jsonl
  receipts/provider_receipts.jsonl
  private/provider_exchanges.jsonl  (optional, sensitive)
  environment/lockfile.json
  environment/container_digest.txt
  environment/package_versions.json
  public/public_manifest.json
  public/public_result_summary.json
  public_reasoning/reasoning.jsonl
  validation/validation_summary.json
  scores/official_result.json
  broadcast/broadcast_manifest.json
  broadcast/vod_metadata.json
```

`timings/timings.json` is excluded from the manifest hash table; the manifest
is the authority for hashed members. A configured signing key adds
`signatures/runner_signature.json`.

`manifest.json` contains file hashes and an artifact id derived from the
manifest file table. It also records the deterministic replay contract for new
Core artifacts and the scoring-validity posture:

```json
{
  "deterministic_replay": {
    "version": "eslams-deterministic-replay-v1",
    "status": "recorded",
    "source": "traces/auditor_trace.jsonl"
  },
  "match_valid_for_scoring": true,
  "invalid_reason": null,
  "agent_error_count_by_player": { "player_1": 0, "player_2": 0 },
  "illegal_action_count_by_player": { "player_1": 0, "player_2": 0 },
  "fallback_action_count_by_player": { "player_1": 0, "player_2": 0 },
  "per_case_run_valid": true,
  "per_case_scoring_eligible": false,
  "proof_row_publication_eligible": false,
  "aggregate_leaderboard_eligible": false,
  "aggregate_ineligibility_reason": "single_case_not_full_suite",
  "provider_status_by_player": { "player_1": "local_agent", "player_2": "local_agent" }
}
```

This example is a completed game with local agents. `scoring_eligible` and
`per_case_run_valid` describe gameplay validity. `per_case_scoring_eligible` and
`proof_row_publication_eligible` require a named provider-evaluation case with
complete model identity, usage, cost and physical-attempt evidence. A local game
with no provider calls therefore remains a valid Local Artifact while those
publication flags are false. Its provider-evidence `integrity_status` is
`incomplete`; the usage summary explains `no_provider_calls`, rather than
misdiagnosing an incomplete physical-attempt ledger. This does not invalidate
local gameplay or upgrade it to Official evidence.

Core 0.6 also records `integrity_status`, stable `invalid_reason_codes`,
provider/logical action counts, `usage_complete`, `cost_complete`,
`attempt_ledger_complete`, `model_identity_verified`, aggregate usage/cost, and
the deterministic `match_fingerprint`. The execution `run_id` is unique; it is
not the configuration fingerprint. Use CLI `--run-id NAME` or library `RunConfig(run_id=...)` to choose a fixed
identity; existing artifact paths are refused unless `--overwrite` /
`overwrite=True` is explicit. The usual generated ID creates a new artifact.

`runs/latest.eslams` points at the latest archive when a run produced one.
`runs/latest.eslams.d` points at the latest expanded copy.

Public artifacts never include hidden official eval seeds or private judge-only
data in public traces.

## Profiles and Public Exports

Core validates artifacts with explicit profiles:

- `runner-bundle`: the full local runner artifact.
- `official-bundle`: a runner bundle with official result and runner signature
  requirements.
- `official-case`: a signed official bundle plus fail-closed per-case execution
  integrity checks.
- `battlefield-bundle`: a runner bundle with public match projection
  requirements.
- `public-replay-package`: a no-secret replay package containing only
  `manifest.json`, public replay files, display frames, replay manifest, and
  optional public reasoning.

Use `--summary-json` to produce the stable
`eslams.artifact.validation.v1` validation contract:

```bash
eslams validate runs/latest.eslams --profile runner-bundle --summary-json
eslams validate runs/latest.eslams --profile official-case --summary-json
```

For `official-case` validation, pass a nonempty `--case-id` to `eslams run`
(or `RunConfig(case_id=...)`). `--execution-profile official_eval` sets execution
rules and can also produce diagnostic runs; it does not supply a case identity.
A diagnostic run without a case ID is excluded from case/publication eligibility
and fails official-case validation with `case_id_missing`. The case identity must
match the manifest, score and physical receipts; a mismatch produces
`case_id_mismatch`.

`official-case` rejects fallback or agent-error counts, non-`provider_ok`
status for the evaluated seat, mismatched provider/logical action counts,
missing or duplicate physical attempts, incomplete usage or cost, unverified
model identity, and any non-valid Core integrity state. It reconciles every
provider action across public trace, replay, and receipt rows. A successful
provider action must reference exactly one completed, applied, scoring-valid
receipt with the same logical action ID and seat, and no applied-success receipt
may be orphaned.

Public replay packages can be exported and validated without private traces,
provider prompts, raw model responses, request headers, API keys, or debug
payloads:

```bash
eslams artifact public-export runs/latest.eslams --out public_replay_package
eslams replay validate-public public_replay_package
```

The public replay package manifest records optional files. In particular,
`public_reasoning/reasoning.jsonl` is listed as present or absent with SHA-256,
size, and absent reason fields. `replay/display_frames.jsonl` is a public-safe
projection of replay events for UI rendering; rows include renderer family,
visibility, actor, action label, display cells/summary, and source replay event
id only.

Broadcast video remains metadata-only in Core. `broadcast/vod_metadata.json`
can describe external media status, destination ids, hashes, and failure
reasons, but Core does not generate MP4 files or upload video.

## Deterministic Replay Audit

The auditor trace stores the full canonical arena state before and after each
action. `eslams validate` reconstructs those states, resolves the recorded JSON
action against the registered arena's legal actions, applies the action through
the arena, and verifies:

- the before/after state hash chain;
- the registered arena transition result;
- the public replay snapshot for each state.

This catches semantic tampering even when the manifest file table is refreshed
after editing trace or replay files. Older artifacts without state snapshots are
reported as `deterministic_replay.status = "not_recorded"` rather than being
mistaken for fully audited replay packages.

## Private provider exchanges

For a private research run, append `--capture-provider-exchanges` to
`eslams run` or set `RunConfig(capture_provider_exchanges=True)`. The default
is off. This setting makes no change to model controls, retry policy, action
parsing or billing. Use only with authorized research data. Treat **both**
the archive and the expanded directory as confidential. Keep them in restricted
storage with a retention policy. Core does not encrypt them. Redaction cannot
identify arbitrary private prose or every possible encoding of a secret.

When Core observes a model POST, it writes one UTF-8 line per physical attempt
to `private/provider_exchanges.jsonl`. Its `manifest.files` entry has the usual
`path`, `bytes` and `sha256`. Latency and provider-generated values participate
in this member's hash, so an opted-in artifact ID can vary across runs.
The public exporter copies only its explicit allowlist. The private member is
absent from public replay, HTML, traces, event feeds, summaries and publication
bundles. Public replay validation rejects the private member.

### Reading v1

See the [synthetic exchange](../tests/fixtures/provider/provider_exchange_v1.jsonl).
Check the manifest and `schema_version` (`eslams.provider.exchange.v1`), then join
`event_id` to `receipts/provider_receipts.jsonl`. Keep separate rows for retries
and action repairs. `run_id`, `logical_action_id`, `turn_id`, `seat_id`, one-based
`attempt_index` and `attempt_kind` follow the receipt. A deadline may interrupt
receipt publication. In that case `receipt_missing` marks the deterministic
attempt ID and unknown evidence stays null.

* `provider`, `requested_model`, `provider_endpoint` (endpoint kind) and
  `gateway_mode` describe the configured hop. `resolved_model` follows the
  receipt's identity evidence, including pinned endpoints. `returned_provider`
  and `returned_endpoint` require safe identifiers in the response.
* `request_body` preserves the final JSON object sent after parameter filtering.
  `requested_reasoning` projects recognized controls with their original nesting.
  `response_body` retains ordered content blocks, tool calls, output text, visible
  thinking, reasoning summaries, finish details and JSON errors. This is parsed
  JSON. Key order, whitespace, HTTP headers and URL parameters are excluded.
  `status_code`, `outcome`, `finish_reason` (first candidate) and `latency_ms`
  describe this attempt. An HTTP success can still fail action parsing.
* `raw_usage` copies the first recognized, redacted usage object. Inspect all
  envelopes in `response_body` for ambiguous or provider-specific cases.
  `usage` projects normalized receipt counts. Keep unknown values null. Check
  `cached_input_is_subset` before using `cached_input_tokens` and its read/write
  breakdown. Anthropic normalized input includes cache reads and writes.
  `reasoning_included_in_output` is true for OpenAI and Anthropic, false for
  Gemini. Never add an inclusive reasoning count to output. Use `total_tokens`
  and `total_tokens_source` to distinguish reported and derived totals. The
  existing receipt ledger remains the sole input to aggregate usage and cost.
* `flags` records loss or uncertainty. Examples include `redacted`, `partial`,
  `response_invalid`, `response_unavailable`, `usage_unavailable`, `usage_invalid`,
  `usage_unverified` (error envelope) and `upstream_unobserved`. The collector
  drops sensitive fields, signatures, encrypted and redacted thought blocks
  without decoding them. It rejects duplicate keys, nonfinite values, deep
  nesting, invalid UTF-8 and bodies over 1 MiB. A transport rejection can
  leave only status and `response_unavailable`. Core accepts non-streaming
  JSON only. `stream_events` is null and recognized SSE is marked
  `stream_unsupported`. Each action permits up to 8,192 pending attempts
  and 16 MiB of bodies. The entire log is capped at 16 MiB.
  `capture_limit` indicates omitted bodies. Once metadata no
  longer fits, later attempts may have only their ordinary receipts.

Core observes calls through its native model transport. A configured gateway
can transform requests upstream. External HTTP agents expose only the
`/act` boundary to Core. No exchange is reconstructed from those callbacks,
receipt-only token counts, mocks, preflight, missing credentials, continuation
history or old archives. No private model state is requested or inferred.

## Provider Receipts and Action Provenance

Core 0.6 writes `eslams.provider.receipt.v2` rows. A runner-enriched row has a
deterministic `event_id`, unique run/case/logical-action identity,
`case_attempt_index`, positive gap-free `attempt_index`, `attempt_kind`, seat,
terminal status, provider/model identity source, endpoint/parser versions,
request IDs, normalized usage/cost, and `action_applied` /
`case_valid_for_scoring` flags.

`case_valid_for_scoring` is the gameplay verdict for that action and does not
claim complete billing evidence. The manifest, validation summary, public
result, and official result set `per_case_scoring_eligible` and
`proof_row_publication_eligible` only when gameplay, usage, cost, attempt-ledger,
and model-identity integrity are all complete. Thus a clean action with missing
cost can remain game-score-valid while every publication claim stays false.

Action repair is a separate physical attempt (`action_repair`), not a rewrite
of the primary receipt. Whole-case retries use `case_retry` in orchestration and
a new positive `case_attempt_index`. Official execution prohibits hidden
adapter retries so the attempt ledger is complete.

Each applied trace/replay action records one provenance value:
`provider_action`, `local_action`, or `fallback_action`. Provider actions carry
the successful attempt event ID. Fallback actions are permanently unscoreable,
including when the artifact has a valid signature.

### Invalid runs in result summaries

When a run is not valid for scoring (`valid_for_scoring: false`), it is
recorded but excluded from scoring. `public/public_result_summary.json` and
`scores/official_result.json` then carry:

- `score.scoring_status: "excluded_invalid_run"` (valid runs: `"scored"`);
- `score.primary_score: null` and `score.scores_by_player: null`;
- the board result under explicitly labelled keys, `outcome.board_winner` and
  `score.board_scores_by_player`, plus `score.invalid_reason_codes` and the
  per-player fallback, agent-error and illegal-action counts.

For a fallback run (the engine substituted the failed seat's moves), an
`invalid-match` stop and a truncated run, `winner` and `outcome.winner` are
`null`: a seat that never made a legal move is never published as the winner.

`scores/score.json` `metrics` for an invalid run report `best_score: null`,
`confidence_interval: null`, `sample_size: 0` and `scoring_status`;
`raw_best_score` keeps the board value for audit. `best_score` and
`raw_best_score` are the evaluated player's score (`metrics.evaluated_player`),
not the best score at the table. The top-level `winner`, `primary_score` and
`scores_by_player` in `score.json` are the private audit view of the board
result and are unchanged; their contract for invalid runs is under review.

The CLI `summary.winner` and the replay viewer's Winner row show the winner
published in the public result summary, never the board result. For an
excluded run the CLI adds `summary.scoring_status` and `summary.board_winner`,
and the viewer labels the Winner and Scores rows "excluded from scoring" with
the board result alongside. Bundle `leaderboard_rows.jsonl` and merged official
rows copy the public summary's `winner`.

Provider raw request/response bodies and credentials are not public receipt
fields. Failed HTTP 200 wire parsing preserves sanitized request ID, status,
usage, and cost evidence when those fields were safely available.

## Usage and Cost Completeness

Canonical totals remain `null` unless every physical attempt has coherent,
non-negative provider usage. Reasoning inclusion is explicit so reasoning is
never double-counted: inclusive reasoning is already inside output tokens;
separate reasoning is added to the canonical total and priced once. Provider
totals are preserved and checked against the canonical derivation.

Cost is complete only when every attempt has a finite non-negative cost and a
complete, provider/model-matching `eslams.price-card-reference.v1`. Missing or
malformed data remains unavailable; Core never converts unknown cost to zero.

## Runner Signatures

When `RUNNER_ARTIFACT_SIGNING_PRIVATE_KEY` is set, Core writes
`signatures/runner_signature.json`. The v2 signature uses Ed25519 over a
canonical JSON payload containing the artifact id, artifact version, run id, and
SHA-256 hash of `manifest.json`.

The private key is never written to the artifact. Set
`RUNNER_ARTIFACT_SIGNING_KEY_ID` to include a non-secret key identifier;
otherwise Core records `runner-artifact-env-key`.

`eslams validate` verifies the signature when
`RUNNER_ARTIFACT_VERIFY_PUBLIC_KEY` is available. If only the private signing
key is available locally, validation derives the public key for developer
convenience. Unsigned local artifacts remain portable and report `unsigned`.
Legacy v1 HMAC artifacts are still readable as `legacy_hmac`, but official
bundle validation rejects them as untrusted.

## Publication Bundles

Publication bundles are deterministic storage/database inputs for Platform:

```bash
eslams publish export --kind uploaded-replay --artifact runs/latest.eslams --out bundle
eslams publish validate bundle --json
```

Bundles include public manifests, public replay files, proof index rows,
leaderboard rows, provider/model rows, aggregate usage, an object manifest,
checkpoint manifest, and signature/readback manifest. Core validates object
hashes, projection hashes, public replay packages, aggregate usage shape, and
proof-row policy without requiring secrets or storage credentials. Proof rows
are evidence-only by default and do not imply aggregate leaderboard eligibility.

## Replay trust and local verification keys

`eslams replay ARTIFACT` validates content, deterministic replay and signature
requirements before creating external HTML. Failed validation exits 1 and
creates no output. To inspect damaged evidence explicitly, use
`eslams replay ARTIFACT --diagnostic --output diagnostic.html`; the HTML has a
visible untrusted warning. Embedded `replay/index.html` is generated before the
manifest exists and tells viewers to validate the complete artifact first.
Unsigned local content can validate structurally; that does not authenticate a
runner or establish an Official result.

A signed artifact requires the corresponding trusted
`RUNNER_ARTIFACT_VERIFY_PUBLIC_KEY` to validate. Without it, the status is
`unverified_missing_key`, validation fails with `runner_signature_unverified`,
and all scoring/publication eligibility is false. In a signing process Core
can derive the verify key from `RUNNER_ARTIFACT_SIGNING_PRIVATE_KEY`; auditors
should use the public key explicitly and never obtain the private key. A
signature proves custody relative to that key, not Official authority. Obtain
Official verification keys from the authorized runner operator. The published
fixture key is test-only, is reproducible by anyone, and establishes no
Official authority.

Private/public Ed25519 values contain exactly 32 raw bytes each, encoded with
a `base64:` or `hex:` prefix. Invalid signing material fails before a match.

For a throwaway local key, generate the private and public values together:

```bash
python - <<'PYKEY'
import base64
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, PublicFormat, NoEncryption
key = Ed25519PrivateKey.generate()
print("private=base64:" + base64.b64encode(key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())).decode())
print("public=base64:" + base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode())
PYKEY
```

Set the private value only on the local signer, a nonempty
`RUNNER_ARTIFACT_SIGNING_KEY_ID`, and the public value on the verifier. Keep keys
out of committed files and shared logs. Missing key IDs use
`runner-artifact-env-key`; explicitly empty/whitespace IDs fail before agents
run. This recipe is local signing, not an Official evaluation.

## Aggregate selection and receipt projections

Publication export and Official merge require at least one valid artifact.
Directory selection ignores latest pointers, prefers an archive over its expanded
sibling, and deduplicates identical artifact identities, including renamed copies.
An explicit plan must be a valid `eslams.eval.plan.v1` envelope with a matching
plan hash and at least one case. Invalid inputs leave the destination untouched.

Publication proof rows identify the artifact by its content identity; replay
directories also derive from that identity. Local file locations and names do not
change exported bundle bytes. `provider_model_rows.jsonl` groups receipt attempts
by provider, requested model and resolved model, retaining token totals and
receipt counts. This evidence includes retry attempts. Receipt costs are summed
only when each estimate has a valid finite non-negative USD value and source.
Incomplete aggregates expose `known_cost_usd`, incomplete status and no complete
`cost_usd`; they never imply an unpriced call was free. Receipt aggregation grants
no aggregate leaderboard eligibility.

## Historical validation boundary

Core 0.5.1 tightened terminal outcome and deterministic transition validation.
Some artifacts produced by Core 0.2.0–0.5.0 omit the terminal replay outcome or
record earlier rules, and fail these modern checks. The current validator does
not reconstruct missing historical outcomes or accept them for scoring. Preserve
the original bytes and producing Core version. To examine archived results, use
an isolated environment pinned to that producing version and treat its verdict
as historical, without current Official authority. For current comparisons, rerun
the recorded seed and policies under current rules into a new artifact; retain
both artifacts and versions. Changing old manifests or hashes is not migration.

Native CI compares real artifact file-table bytes and schema/publication export
hashes across Linux Python 3.10–3.12, Windows and macOS Python 3.12. The comparison
fixes the fixture wall clock and run ID. Measured timing sidecars are deliberately
outside deterministic identity, so complete production ZIPs need not be byte
identical when their actual timing diagnostics differ.

## Local replay presentation

Replay controls precede move lists in keyboard order. Left/Right step frames;
Home/End select the first/last frame. Selecting a move preserves its button focus.
Each player's list has one Tab stop and frame status is announced politely.
Move buttons keep a 40-pixel minimum height without flex shrinking.

Chess and generic public boards have labeled table/row/cell structure. Other
public state shapes use readable labeled values and lists rather than a JSON
dump; nested histories show their most recent 40 entries with an explicit count.
These are public-state summaries, not bespoke interactive simulators. Only
provided chess FEN/validation data appears in the Details panel; winner comes
from recorded outcomes rather than inferred nonterminal scores, and for a run
excluded from scoring it shows the public summary's winner with an "excluded
from scoring" label (see Invalid runs in result summaries). The browser
regression job checks all 50 arenas at 390, 768 and 1440 pixels, initial/final
frames, control order, arrows, focus retention, targets, labels and numeric zero.

## Worker action deadlines

Runner bounds elapsed agent calls in worker threads and on hosts without
SIGALRM. Timed-out actions are rejected and the run follows its configured
failure policy. The callback receives a separate request copy, and receipt
evidence is frozen at the deadline. A late response cannot become a game action
or alter the already written artifact.

Python cannot safely terminate an arbitrary in-process callback. Such callbacks
may continue until they return; Core quarantines the agent object during that
time, rejects reuse in any calling context and permits at most 32 outstanding
worker callbacks per process. Provider/HTTP adapters cooperate by cancelling
network requests at the deadline. Run untrusted callbacks requiring hard
termination or external-side-effect isolation in a separately managed process.
Do not share one mutable agent instance across concurrent runs. POSIX main-thread
calls retain signal interruption; the timeout contract also applies without it.

## Publication inventory

Bundle validation enumerates real directories and singly linked regular files
before opening any declared object. The bundle, object, checkpoint and signature
readback manifests are control files. The object table lists each other file
exactly once with its size and content digest. Every directory must lead to a
listed file. Proof IDs use full lowercase SHA-256 values and link the same
source artifact and run as their public replay.

Current limits are 131,072 entries, 1 GiB total, 64 MiB per object and 8 MiB
per JSON member. ZIP, expanded artifact and bundle names must agree in spelling
for every case-folded NFC path component. Device names, invisible formatting
characters and mixed Latin and Cyrillic or Greek in a single filename token
are unsupported. Non-Latin names with ordinary filename extensions remain valid.
