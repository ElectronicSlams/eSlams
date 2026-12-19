# Changelog

## Unreleased

- Report command errors with the offending option, identify all effective seats
  in run diagnostics, and document interruption behavior. Long CLI options now
  require their full spelling. The agent URL is the complete action endpoint.

## v1.0.1

- Add offline decision adapters for local Tic-Tac-Toe and standard chess,
  three request and response codecs, and a synthetic load harness. The
  [cookbooks](docs/DECISIONS.md) require no provider accounts or keys.

- Add opt-in private provider exchange logging for research runs. The optional
  manifest-hashed JSONL member records redacted attempts and usage alongside
  existing receipts. See [coverage and limitations](docs/ARTIFACTS.md#private-provider-exchanges).

## v1.0.0

- Add trusted local UCI engines for standard chess through Python Core. Use
  fixed-depth search, engine subprocess cleanup on timeout or cancellation,
  and the existing replay and artifact validation commands.
- Include 45 adapter PRs in the existing full Core. Verify provider wire
  behavior with offline fixtures, reject pending completions, and filter
  credential echoes from public action fields and receipts.

- Preserve DeepSeek usage receipts when action JSON exceeds structural inspection
  limits or exhausts parser depth; scan and redact credentials iteratively.
- Reject missing DeepSeek model IDs and unsupported explicit reasoning budgets;
  remove primary/secondary credential echoes across native receipt paths.
- Add a native DeepSeek Chat Completions adapter with conservative identity, usage,
  safe retry and interruption handling; see `docs/providers/DEEPSEEK.md` for scope
  and synthetic fixture provenance. No live service availability is claimed.
- Add a native Liquid AI direct text adapter (`liquid-ai`, alias `liquid`) with
  explicit model selection, full history, native-default reasoning, sanitized
  attempt receipts and deterministic raw-wire tests. See `docs/LIQUID_AI.md`.

- Add a native AI21 Labs Jamba Chat Completions adapter with explicit model
  selection, CLI/preflight support, credential-safe receipts, and deterministic
  wire tests. Reject unsupported reasoning controls and ambiguous automatic
  retries; preserve missing model identity, usage details and cost as unknown.
- Protect AI21 primary and configured secondary credentials in IDs, errors,
  malformed/partial responses and action text, including custom key-variable
  selection and credentials rotated during a request.
- Document the official AI21 direct API contract, model lifecycle evidence and
  remaining account/availability verification limits.

- Add a native Kuaishou / KwaiPilot KAT text adapter through StreamLake's direct
  pay-as-you-go API, with explicit service-region selection, exact model IDs,
  full history, conservative receipts/retries, and deterministic wire tests.
  See `docs/providers/KUAISHOU.md` for verified contracts and limitations.

- Add a native Relace Open Models text-game adapter with an explicit model ID,
  full history, native reasoning defaults, no fallback or default retries, and
  sanitized attempt receipts. Include offline CLI/preflight wiring, explicit
  model discovery, documented API evidence, and deterministic raw-wire tests.
- Guard secondary configured credential echoes in Relace receipts, discovery
  and action text, including custom primary-key names and interrupted bodies.

- Add the NAVER Cloud CLOVA Studio native Chat Completions v3 adapter with explicit
  model IDs, documented HCX-007 reasoning controls, bounded transport and sanitized
  receipts. See [NAVER setup and evidence](docs/providers/NAVER.md).

- Add a native Perceptron text Chat Completions adapter with explicit model IDs,
  provider-specific reasoning validation, CLI/preflight wiring, documented
  lifecycle and accounting, and deterministic raw-wire/privacy regressions.
  Preserve native defaults, full history, safe transport, and zero default retries.
  No paid inference or package version change.
  Follow-up review rejects credential-bearing discovery IDs, protects configured
  secondary credentials, and closes whitespace-provider preflight bypasses.

- Add a native Contextual AI Generate adapter with explicit model selection,
  full supplied history, no retrieval/tools or automatic transport replay, and
  credential-safe receipts. Preserve missing identity/accounting as unknown;
  reject unsupported reasoning controls. See `docs/providers/CONTEXTUAL_AI.md`
  for pinned API evidence and limitations. Package version remains 0.7.0.
- Harden Contextual AI preflight validation across provider spellings and prevent
  echoes of secondary configured credentials without adding authentication fallback.

- Add a direct Sakana Namazu text adapter with explicit model/thinking controls,
  full supplied history, disabled tools, credential-safe receipts and raw-wire tests.
  Fugu routing is excluded; region and live billing remain unverified. See
  `docs/PROVIDER_SAKANA.md`. No package version change.

- Add a direct Ant Ling (`ant-group`, CLI alias `bailing`) text adapter with
  explicit model IDs, documented thinking controls, disabled search, sanitized
  attempt receipts, and offline CLI/preflight/raw-wire regression coverage.
  Keep routed InclusionAI identities separate, record Ling/Ring deprecations,
  and preserve unknown accounting and model evidence without substitution.
- Harden Ant Ling preflight alias validation and scrub additional configured
  credentials from provider identifiers, errors, partial responses, and action
  text without enabling credential fallback.

- Refresh verified Morph model IDs for November 10 and document rolling aliases,
  accepted effort aliases and Core's unsupported integer-effort boundary.

- Add native Morph general text Chat Completions with explicit model selection,
  verified reasoning controls, full history and existing safe transport/receipts.
  Exclude specialized Morph products from text-game eligibility; retain unknown
  identity/accounting and prevent credential echoes in action and receipt fields.
  Protect secondary configured credentials and reject credential echoes in model
  discovery; revalidate explicit budgets before transport on reconfigured agents.
  Add raw-wire, CLI, preflight and interrupted-response regressions. No package
  version change or live inference verification.

- Add a native Qwen / Alibaba Cloud DashScope synchronous text adapter with
  regional/workspace routing, canonical aliases, sanitized attempt receipts,
  conservative identity/accounting, explicit caller controls and offline fixtures.
  See `docs/providers/QWEN.md` for supported routes and limitations.
- Require explicit Qwen model IDs, reject unrepresentable reasoning controls in
  preflight and execution, and redact primary/secondary credential echoes from
  receipt evidence and response metadata, including interrupted responses.

- Add a native Moonshot/Kimi Chat Completions adapter with explicit global/China
  routing, model-specific reasoning controls, sanitized receipts, offline wire
  regressions, and CLI/preflight aliases. Keep the 0.7.0 package version and
  frozen registry unchanged. See `docs/PROVIDER_MOONSHOT.md`.

- Add a native Upstage Chat Completions adapter for 0.7.1, with exact model
  forwarding, explicit reasoning effort, shared safe transport/receipt custody,
  keyless wire tests and [provider documentation](docs/providers/UPSTAGE.md).
- Require explicit Upstage model IDs, validate reasoning controls in preflight,
  and exclude primary/secondary credential echoes before receipt custody.

- Add the native StepFun direct Chat Completions adapter for 0.7.1 review,
  with CLI dispatch, offline/live preflight support, documented model controls,
  conservative usage accounting and deterministic raw-wire/privacy regressions.
  Keep full supplied history, exact model IDs, zero default retries and native
  output/reasoning defaults. Step Plan and regional aliases are not inferred.
  No package version, protocol or arena behavior changes.
- Require explicit nonblank StepFun model IDs, reject unsupported explicit
  reasoning budgets before transport, and remove literal primary/secondary
  credential echoes from receipts without changing safe retry admission.

- Add an Arcee Platform direct Chat Completions adapter, exact-model CLI aliases,
  preflight/discovery wiring, sanitized receipts and deterministic raw-wire tests.
  Native reasoning defaults apply; unsupported explicit controls fail before
  submission. Missing identity/accounting stays unknown. See `docs/providers/ARCEE.md`.
  Reject blank model IDs and unsupported controls in preflight, and discard
  credential echoes from receipt identifiers on success and failure paths.

- Add the native Inception Labs Mercury Chat Completions adapter with keyless
  wire tests, sanitized receipts and explicit-only controls. Separate Inception
  Labs aliases from Core42/G42. See `docs/INCEPTION.md` for API provenance,
  accounting limits and retry policy. Package version remains 0.7.0.
- Require explicit Inception model IDs, reject foreign reasoning budgets during
  preflight, and exclude primary/secondary credential echoes from Mercury
  receipts, discovery results and action text, including partial/error responses.

- Add an Azure Foundry direct v1 Chat Completions adapter with explicit deployment
  identity, API-key/Entra-token authentication, conservative retries and sanitized
  usage receipts. Azure aliases now select Azure inference instead of the
  Microsoft publisher catalogue. See `docs/AZURE_FOUNDRY.md` for setup and scope.

- Add the native IBM Cloud watsonx.ai base-model chat adapter, explicit host aliases,
  IAM API-key exchange, sanitized receipts and deterministic wire tests. Author
  catalogue names remain separate. See `docs/PROVIDER_WATSONX.md` for configuration,
  reasoning/accounting limits and unsupported deployment/gateway surfaces.

- Add a native Meituan LongCat Chat Completions adapter with explicit model IDs,
  aliases, Models discovery, full-history prompts and provider-native reasoning
  controls. Reuse bounded HTTP transport and private receipts with zero default
  retries. Preserve unknown identity/accounting and fail closed on incomplete
  responses. See `docs/providers/LONGCAT.md` for sources and limitations.

- Add a native Baidu Qianfan direct Chat Completions adapter under `baidu`,
  `qianfan`, and `baidu-qianfan`, requiring an explicit model API name and
  `QIANFAN_API_KEY`. Preserve native defaults, full supplied history, exact
  requested/attested identities and incomplete accounting; reject filtered,
  truncated, malformed and tool-call responses before action parsing.
- Add deterministic Qianfan wire, transport, discovery, CLI and artifact-privacy
  regressions, with official source provenance in `docs/BAIDU_QIANFAN.md`.
- Reject blank Qianfan models at construction/preflight, validate explicit
  reasoning budgets before discovery/transport, and remove primary/secondary
  credential echoes from success and failure receipts, discovery and final text.

- Exclude opaque and encoded Tencent transport credential diagnostics and private exception contexts; retain the unresolved native host/lifecycle review limitations.

- Add the signed native Tencent Hunyuan ChatCompletions adapter under
  `tencent-hunyuan` / `hunyuan`, with offline raw-wire tests and lifecycle docs.
  Preserve unknown identity/accounting and reject unsupported controls. Tencent
  announces retirement of this legacy API on 2026-12-21; TokenHub and Coding
  Plan remain separate, unsupported inference routes.
- Require explicit nonblank Hunyuan model IDs for every alias and exclude
  reflected credential values from success and failure receipt identifiers.
- Reject raw or decoded/escaped Hunyuan credential echoes in action content
  before parsing or repair; report local configuration rejection consistently.

- Add a native BytePlus ModelArk direct Chat adapter with explicit model selection,
  BytePlus aliases, configuration preflight, sanitized receipts, inclusive reasoning
  usage, fallback rejection and deterministic offline raw-wire tests. See
  `docs/providers/BYTEPLUS.md` for service boundaries and verification limits.
- Reject missing/blank BytePlus model IDs and unsupported reasoning budgets in
  preflight; remove primary/secondary credential echoes from all receipt paths
  and reject credential-bearing action text before parsing.

- Add an NVIDIA-hosted Chat Completions adapter with explicit model IDs,
  `nvidia-nim` / `nvidia-hosted` aliases, documented reasoning controls,
  safe transport and sanitized receipts. Preserve unknown identity/accounting
  and zero default retries. Hosted API Catalog use is limited by development
  entitlements; production access is unverified. See `docs/providers/NVIDIA.md`.

- Add an Apodex direct Core text adapter candidate for 0.7.1, with explicit model
  selection, native reasoning, sanitized receipts, CLI/preflight wiring and
  deterministic offline wire/privacy tests. Deep Research SKUs are rejected.
  See `docs/providers/APODEX.md`; no package version change or live inference claim.

- Add a Shanghai AI Lab Atria text adapter proposed for 0.7.1, requiring the
  exact `Atria-Dawn` model ID and using `ATRIA_API_KEY`. Preserve full history,
  reject unverified controls, and keep missing identity/accounting unknown.
  Include deterministic raw-wire, CLI/preflight and credential-custody tests.
  Protect secondary configured credentials and validate normalized preflight
  spellings and configuration changed after construction before transport.
  See `docs/SHANGHAI_AI_LAB.md`; the package version is unchanged.

- Add native Red Hat AI Inference on IBM Cloud chat under `ibm-rhai`, separate
  from Granite model-author names and watsonx hosting. Includes explicit region
  and project configuration, conservative accounting, credential-echo protection
  and deterministic wire/CLI tests. See `docs/PROVIDER_IBM_RHAI.md` for limits.

- Use dated Mistral examples and CLI identity guidance, validate documented per-model efforts, and exclude encoded transport credential diagnostics.

- Add a native Mistral AI Chat Completions adapter (`mistral-ai`, alias `mistral`)
  with account model discovery, sanitized receipts and offline wire regressions.
  See `docs/providers/MISTRAL.md` for supported behavior and limitations.
- Require explicit Mistral model IDs and matching returned identity, reject
  unsupported reasoning token budgets, and scrub configured primary/secondary
  credential echoes from provider results.
- Reject credential-contaminated Mistral actions before parsing or repair,
  including mixed/full JSON Unicode escapes, without rewriting model actions.

- Add a native xAI Responses adapter (`xai`, alias `x-ai`) with full public
  history, sanitized attempt receipts, conservative usage accounting, native
  tick-based cost reporting, keyless wire fixtures, and account model discovery.
  Require explicit nonblank model IDs, reject unsupported thinking budgets during
  preflight, and scrub configured primary/secondary credentials from native
  telemetry, discovery and action text.
  See `docs/PROVIDER_XAI.md` for supported behavior and limits.

- Reject credential-bearing Cohere completions before action parsing or repair,
  preserving clean text and sanitized receipts without substituting an action.

- Add a native Sarvam V1 chat adapter with exact model forwarding, explicit
  reasoning controls, sanitized receipts and deterministic raw-wire tests.

- Reject unsupported MiniMax thinking controls and blank model IDs locally; exclude raw/decoded primary and secondary credential echoes before action parsing and from response/error identifiers.

- Add a native MiniMax direct Chat Completions adapter with CLI/preflight wiring,
  separated reasoning retained privately for explicit action repairs, and
  provider-specific error, refusal, truncation and accounting checks. Preserve
  full supplied history and native defaults; never substitute a model or route.
- Document the verified MiniMax API, regions and model lifecycle caveats; add
  deterministic keyless wire and privacy regressions for the 0.7.1 adapter work.

- Add a native Fireworks Chat Completions adapter for the 0.7.1 review: explicit
  model resources, CLI/preflight aliases, native reasoning controls, sanitized
  attempt receipts, validated usage and zero default retries. Include documented
  raw-wire fixtures and deterministic error, privacy and artifact regressions.
  Package/contract versions remain unchanged; live availability is unverified.

- Add native Z.ai international and Zhipu China standard Chat Completions adapters,
  explicit reasoning controls, conservative accounting and deterministic wire tests.
- Remove the `zhipuai-coding-plan` catalogue alias so it cannot activate standard
  API billing. Coding Plan endpoints remain unsupported. See `docs/PROVIDER_ZAI.md`.

- Add a native Snowflake Cortex Chat Completions adapter with explicit account
  configuration, exact native model IDs, and `cortex`/`snowflake-cortex` aliases.
- Preserve full history, native defaults, explicit reasoning controls, sanitized
  per-attempt receipts, unknown accounting, and zero default retries. Reject
  refusals, truncated output, and responses without an explicit terminal stop.
- Add deterministic Snowflake wire/CLI/preflight/privacy tests and official API
  research notes in `docs/providers/SNOWFLAKE.md`. No package version change.

- Add a native Poolside-hosted Chat Completions adapter with explicit model IDs,
  CLI/preflight/discovery aliases, native thinking on/off controls, sanitized
  attempt receipts and deterministic wire regressions. Missing accounting stays
  unknown; native costs and safe automatic retries remain unverified. See
  `docs/POOLSIDE.md` for official sources and restricted-reference limitations.

- Add the Xiaomi MiMo direct Chat Completions adapter (`xiaomi`, `mimo`,
  `xiaomi-mimo`), `MIMO_API_KEY`, and Models discovery. Preserve exact model IDs,
  provider defaults and full supplied history. Retain unknown identity/accounting
  and sanitized failure receipts; reject filtered, truncated and tool-call output.
  See [the MiMo guide](docs/providers/XIAOMI_MIMO.md) for sources and scope.

- Send an explicit typed message item to the Perplexity Agent API. Retain and
  test rejection of mixed search/tool output and unverified model-specific efforts.

## v0.9.1

- Add separately versioned native multi-unit matches for 22 arenas, with a
  3-unit block, keyless CLI, trusted local Python seat policies, sealed per-seat
  history, and authenticated settled-boundary continuation.
- Add explicit validation and offline public-journal rendering for native
  artifacts. Disallowed private facts and unscored interrupted results remain
  outside the public score. Ordinary v1 match/artifact handling remains unchanged.
- Add private-field-safe native Auction; original registered rules and historical
  scoring are unchanged. No new provider, PyPI, Rust, or hosted Platform rollout
  is included. See [native matches](docs/NATIVE_MATCHES.md).

## v0.9.0 - 2026-11-15

- Add closed typed contracts, deterministic schema exports, generated TypeScript
  and no-secret examples for separately labeled unscored board recovery,
  non-executing preparation, private lineage and display-only public results.
  Historical routing/build/provider assurance remains unverified; historical
  spend and the missing final physical call count remain unknown. See
  [board recovery](docs/BOARD_RECOVERY.md).

- Support only separately labeled legacy 0.6.2 Tic-Tac-Toe, Connect Four and
  Othello recovery. Preserve private originals and unverified historical assurance;
  validate new call receipt pins and expose only safe display-only projections.
- Generate Core-lite response metadata from Python authority and restore strict
  deterministic parity without changing game algorithms or historical fixtures.
- Align two regression tests with the existing interruption/fallback policy;
  no runtime timeout-policy change is included.
- Choose a minor version for additive public recovery APIs and contracts. No new
  Hanabi, topology, Rust or catalogue work is included. GitHub-first delivery;
  PyPI publication and Platform rollout are separate and are not performed here.

## v0.8.1 - 2026-11-14

- Add an explicit, separately hash-bound child execution policy for chess
  continuation. Native-horizon policy uses the existing 240-ply arena horizon
  without rewriting the source's historical execution cutoff, rules or history.
- Version new continuation lineage as v2 while retaining historical v1 readers.
  Bind child budgets to the manifest and preserve immediate-source budgets across
  repeated continuation. Omitting the policy still preserves the source cutoff.

## v0.8.0 - 2026-11-13

- Add the direct Krutrim Cloud text adapter with explicit model IDs, native CLI
  dispatch/preflight, full history, conservative raw-wire receipts and keyless
  fixture tests. Unsupported reasoning/routing controls fail locally; unknown
  accounting and model identity remain unknown.

### Chess continuation

- Add explicit, chess-only continuation from a verified interrupted archive.
  Reconstruct the accepted prefix without provider calls; keep new receipts
  separate from byte-preserved historical receipts and record private lineage.
  Continued runs are labeled and cannot enter official evaluation.
- Extend action provenance with `reconstructed_action`; consumers must not
  count reconstructed actions as newly paid or proven provider actions.
  See [chess continuation](docs/CHESS_CONTINUATION.md) for integration boundaries.

## v0.7.0 - 2026-11-04

- Remove implicit framework model-thinking/output budgets and per-game reasoning selection.
- Preserve full supplied history with explicit legacy prompt compatibility.
- Separate advisory preflight readiness from catalogue/accounting policy; retain strict opt-in checks.
- Enforce no OpenRouter provider fallback on wire even without a route order.
- This does not guarantee a fixed backend across calls. Stronger OpenRouter
  backend pinning/evidence and individual provider adapters are deferred to 0.7.1.
- Preserve invocation-scoped receipts and reject unsafe/ambiguous automatic retry.
- Improve output recovery, request/nonce/cursor safety and actionable CLI diagnostics.
- See `docs/internal/release-0.7.0.md` for compatibility, unresolved decisions and release gates.
- CS252A/numeric-profile/optimization changes and new provider adapters are excluded.

- Invalid runs are no longer published as a win (#225, reported by pm25coder).
  When a run is not valid for scoring, `public_result_summary.json` and
  `official_result.json` report `primary_score: null`,
  `scores_by_player: null` and `scoring_status: "excluded_invalid_run"`, with
  the board result kept under `outcome.board_winner` and
  `score.board_scores_by_player` plus the reason codes and fallback,
  agent-error and illegal-action counts. Fallback, `invalid-match` and
  truncated runs publish `winner: null`. The behaviour predates 0.6.2 (0.6.1
  artifacts show it).
- `score.json` metrics for invalid runs: `best_score` and
  `confidence_interval` are `null`, `sample_size` is 0, `scoring_status` is set
  and `raw_best_score` keeps the board value.
- `metrics.best_score` is now the evaluated player's score. It previously took
  the maximum over all seats, so an opponent's win could appear as the
  evaluated player's best score.
- CLI `summary.winner` and the replay viewer's Winner row follow the public
  result summary. Excluded runs show `scoring_status`/`board_winner` in the CLI
  and an "excluded from scoring" label in the viewer.
- Compatibility retained for 0.7.0: top-level `score.json` `winner`,
  `primary_score` and `scores_by_player` remain raw diagnostic board fields.
  Consumers must check scoring validity; invalid public/official summaries keep
  those scored fields null. Error-forfeit remains invalid for scoring, with its
  raw board outcome retained. Fallback exits remain unchanged unless
  `--require-scoring-valid` is used. No nullable top-level score schema is introduced.

## v0.6.2 - 2026-10-11

- Add one tested lab quickstart, sample classification/checksum inventory,
  private/public custody guidance, Platform Labs handoff and canonical docs
  index. Replace mislabeled/truncated or legacy-HMAC newcomer samples with
  current complete keyless Local fixtures and evidence-only publication shapes.
  Add an explicit source-distribution include list and community templates.
- Bump the remaining historically changed card/Bargaining/Dilemma arenas to
  1.0.1; preserve already advanced arena versions. Add all-50-arena versioned
  trajectory fingerprints to native CI. Historical 0.5.1 version collisions
  remain producer-specific and are documented in docs/ARENA_VERSIONING.md.
- Document bounded Gomoku/Pentago initial-prompt overrides for enumerated
  legal actions, count compact observation UTF-8 bytes correctly and gate all
  initial-state budgets in native CI. CLI options now include meaningful help.
- Escape untrusted replay JSON and unknown chess piece text; browser checks
  cover mixed-case script terminators and injected element attempts.

- Enforce elapsed provider deadlines through queue admission and streamed
  response bodies, bounded by the complete action budget across retries. Cancel
  expired HTTP streams. Worker/no-SIGALRM Runner calls return at their deadline,
  discard late actions and quarantine unfinished callbacks within bounded capacity.
  Arbitrary in-process callbacks cannot be forcibly terminated; see artifacts docs.

- Replay HTML keeps controls reachable first, supports frame-navigation keys
  and preserves move focus. Responsive labeled boards and readable public state
  summaries replace overflowing cells and JSON fallbacks; zero actions retain
  their identity, and chess details appear only when supplied. Browser CI covers
  all 50 arenas at mobile/tablet/desktop widths.

- Backgammon 1.1.0 fixes bearing-off and maximum/larger-die legality, preserves
  the die associated with ambiguous bear-off tokens, and records blocked rolls
  as explicit passes. Passes advance the compact 160-action episode limit.

- Alien-shooter 1.1.0 resolves collisions after both motion phases and slows
  descent to once per twelve actions. An exhaustive formation check verifies a
  public-observation policy reaches the full score in every initial layout.

- Auction 1.1.0 retains negative utility, uses a fixed affine score scale,
  alternates tied allocations by seed parity, and reports the match winner by
  utility separately from the item recipient. Negotiation 1.1.0 enforces reserve
  utilities and uses a ten-unit price grid to retain feasible deals for all seeds.

- Core-lite aligns canonical state/action hashes, action wrappers, seeds and
  structured terminal/malformed failures with its documented Python parity scope.
  A compiled cross-runtime CI check covers both supported games and all
  deterministic response fields. Both TypeScript source packages are private.
- Paddle-ball 1.1.0 raises the episode limit to 400 actions for the reachable
  ten-bounce target. Ultimate Tic-Tac-Toe 1.1.0 draws on decided local boards
  without a global line. Morris is explicitly compact with a 120-action limit;
  catalogue examples now use legal tokens from the initial seed-1 position.

- Trim pasted provider-key whitespace, reject invalid header credentials
  before calls, and redact credential echoes in provider errors.
- Preflight now checks that a catalogue provider has a Core inference adapter
  and a compatible text game agent. Abort inline retry waits exceeding five
  seconds while retaining the original failed attempt receipt.

- Align solo arena seats and terminal results with the solo contract; benchmark
  success is separate from competitive winners (adapter versions 1.0.1).
  Classify boxing/hockey as head-to-head, allow Goofspiel/Mahjong draws, and
  disclose compact Backgammon/Battleship/Crazy Eights rules.
- Cribbage 1.1.0 pairs consecutive even/odd seeds with the same deal and opposite
  dealers. Both seats retain explicit scores; use both seeds in comparisons.

- Add table-seat CLI agents, explicit run IDs with safe overwrite, and optional
  `--require-scoring-valid` status for automation that needs a scoreable match.
- Remove ignored catalogue include flags: full JSON already includes help,
  rendering and animation. Text availability now summarizes counts; renderer
  text uses actual replay/timeline fields.
- Correct artifact layout, signing-key format, reserved Arena events and the
  random-agent example. Historical topology counts describe their release;
  the 0.5.1 catalogue changed to 13 solo / 31 head-to-head / 6 multi-seat games.
  Hanabi now uses a cooperative topology.

- Gin Rummy 1.0.1 fixes ace-low/disjoint meld evaluation and final stock discard
  cancellation; cancelled hands award no points. The compact hand and omitted
  full-match rules are documented.

### Compatibility

- `AgentServer.run()` and `eslams agent serve` now bind `127.0.0.1` by default.
  Containers/remote callers requiring exposure must explicitly opt in with
  `--host 0.0.0.0` or `run(host="0.0.0.0")`; the sample `/act` and `/health`
  endpoints remain unauthenticated.

- Core 0.5.1 terminal/replay validation tightened the historical boundary:
  some 0.2.0–0.5.0 artifacts require producer-version historical inspection.
  Current strict scoring checks remain enforced; see `docs/ARTIFACTS.md`.
- Public Official planning fails clearly when no eligible models are selected.
  Use Battlefield planning for BYO-key showcase cases. Supplied plans, empty
  merges and malformed inputs fail before aggregate output is written.
- Publication exports deduplicate artifact identities and omit local input
  paths. Provider projections preserve per-model usage and distinguish known
  partial costs from complete totals. Arena CLI accepts saved start/step outputs.

- Core 0.6.2 requires Python 3.10 or newer. Patched FastAPI/Starlette,
  pytest and build/publishing tools require it; cryptography and runtime
  dependency floors now select current patched versions. Published historical
  Core versions and artifacts are unchanged. Upgrade with
  `python -m pip install --upgrade eslams-core==0.6.2` in a Python 3.10+ environment.

### Fixed

- Latest pointers use relative symlinks installed atomically. Concurrent runs
  retain their result paths, relocation preserves links, and unavailable
  symlink privileges produce a warning after successful artifact writing.

- Commit-based source archives embed Git provenance; packaged provenance tests
  also work in an extracted sdist without Git. Both Python packages include
  `py.typed`, and fixture tests resolve their paths independently of the cwd.
- Distribution CI checks metadata and isolated wheel/sdist consumers outside
  the checkout on Linux, Windows and macOS, then runs the extracted sdist suite.
- README links use absolute repository URLs on PyPI and accurately describe
  TypeScript sources as repository integrations rather than wheel contents.

- Cribbage 1.0.1 corrects show scoring; Pentago 1.0.1 preserves placement wins
  before rotation; Othello 1.0.1 allows passes without truncating legal play.
- Chess 1.2.0 makes draw claims explicit actions and keeps automatic fivefold/
  75-move adjudication and checkmate precedence. FEN fullmove numbers no longer
  count toward the runner action horizon in injected/resumed positions.
- Leduc and both Texas Hold'em arenas 1.0.1 split tied showdown scores only
  among best hands and advance a matched betting round after a final fold.

- Canonical schema and text writers use explicit LF newlines across platforms.
  Git checkout attributes preserve `.eslams` archives as binary data.
- Contributor commands cover POSIX and Windows virtual environments and both
  TypeScript packages. The value-free environment reference includes the final
  authentication/session/debug/signing settings and documents explicit loading.
- CI adds native Windows/macOS checks and audits current/direct-floor dependency
  sets without advisory ignore lists. Workflow actions are pinned and workflow
  lint downloads are checked against a fixed SHA-256 digest. Publish ref inputs
  remain literal data and reject CR/LF. Releases publish through the
  existing PyPI trusted-publisher workflow.

- Agent/provider HTTP responses are streamed within a 1 MiB limit and must use
  identity encoding. Invalid Unicode and nonfinite numeric values are rejected
  before artifact logging; explanations are limited to 16 KiB. Model confidence
  is validated rather than silently clamped. Canonical JSON refuses NaN/Infinity.

- Every arena rejects boolean, float, string and null seeds. Signed integers
  (including zero, negative seeds and large seeds) retain their commitment
  across steps; runner HTTP integer fields no longer silently coerce values.

- Shogi 1.0.1 uses the standard rook/bishop opening squares and filters moves
  and drops that expose its own king. Xiangqi 1.0.1 filters moves exposing the
  general, including cannon checks.
- Compact Hanabi 1.1.0 ends after one final turn per seat following the last
  draw and disallows discarding with eight clues. Both seats share a team score;
  even a perfect game has no individual winner. Cooperative catalogue topology
  and result contracts use new v2 schemas in schema bundle v5; existing
  competitive/solo v1 schemas retain their meaning. Hanabi is excluded from
  head-to-head battlefield and Official evaluation surfaces.

- Manifest and signature paths are confined to the artifact root. Expanded
  artifact links/special members are rejected before reading payloads; archive
  member reads use the same bounded extractor. Invalid reports make every
  scoring/publication eligibility flag false.
- External replay HTML validates content first. `--diagnostic` explicitly
  permits inspection with a visible untrusted warning; embedded previews
  instruct viewers to validate the complete artifact.
- Invalid signing key IDs fail before agents run or outputs are created.

- Arena sessions require a configured secret of at least 32 characters. The
  explicit local development opt-in is refused in production/staging. Envelopes
  authenticate private state and must stay on trusted servers. Existing unsigned
  session states and runner snapshots without game/ruleset binding cannot resume.
- Runner HTTP routes require fresh HMAC request signatures and reject repeated
  nonces. The separate-process `runner session-*` CLI workflow is removed; use
  the library in one process or the authenticated HTTP service.

- Sealed commitments stay hidden from opponent history, public traces and live
  session events until the reveal phase. Auditor evidence retains raw actions.
- Model-seat legal actions remain private, and public state views no longer
  carry legal action lists. Human action lists are for the active human
  recipient and must be routed privately by the Platform.
- Battleship fleets now draw independently from each full grid (arena 1.1.0).
- Agent servers bind to `127.0.0.1` by default. Container and remote callers
  must pass `--host 0.0.0.0` (or `host="0.0.0.0"` in Python) explicitly.
  Ports must be integers from 1 to 65535; ephemeral port zero is unsupported.

- Public replay export, publication export, and uploaded replay fixture
  generation no longer delete an existing output directory. They refuse
  existing destinations and input/output aliases, stage writes separately,
  and install the completed directory after success. Concurrent Core exporters
  cannot claim the same destination. Use a new output directory for each export;
  historical artifact bytes remain unchanged.
- Replay and golden exports refuse implicit file overwrite. `--overwrite`
  explicitly permits replacing output files, but replay always refuses its
  source or an alias. Expanded-artifact replays are rendered beside the
  artifact, preserving hashed members. Replay rejects ignored extra arguments;
  the documented `replay validate-public <package>` compatibility command stays
  supported.
- Archive readers prevalidate portable member names and refuse links,
  duplicate/aliased paths, special members and extraction overwrites. Limits
  are 64 MiB compressed, 4,096 members, 64 MiB per file and 256 MiB total
  decompressed, enforced before and during extraction. Temporary extraction
  directories are removed on CRC, I/O and interruption failures. Existing
  nonarchive files now report unsupported input instead of "file not found".
- The installed `eslams` command and `python -m eslams.cli` now report expected
  user/file errors consistently with exit 1. Set `ESLAMS_DEBUG=1` for the full
  traceback; unexpected programming errors remain visible. Early-closing output
  pipes terminate without a BrokenPipeError traceback.

- Artifact directories and archives are built under temporary names before
  installation. Failed writes and interrupts leave prior artifacts intact;
  overwrite refuses unrelated directories. Traversal/stat errors and symlink
  members fail closed. ZIP members use a fixed portable timestamp.

- Artifact fixtures preserve sibling directories and existing latest pointers,
  accept ordinary filenames independent of run IDs, and expose `--overwrite`.

- `agent test` reports endpoint failures and illegal/malformed responses in
  its `ok` flag, exit status and diagnostic counts.

- Nonpositive or noninteger turn caps are rejected before output creation.
  Nonterminal games stopped by the Runner are marked `run_truncated` and cannot
  score or publish evidence as complete cases. Diagnostic replay remains valid;
  artifact validation rejects scoring claims unsupported by terminal replay.

- Runner rejects invalid shard ranges and nonpositive/noninteger action time
  budgets before creating outputs, instead of silently clamping budgets.

- Plan shard counts must be positive integers, at most the number of cases
  (one diagnostic shard for an empty plan), and no more than 1024.

- Action legality uses strict JSON types: boolean and floating-point aliases
  cannot impersonate integer moves or bypass illegal-action failure policies.

## v0.6.1 - 2026-07-31

### Fixed

- Embedded the immutable release source commit into wheel and source
  distributions so deterministic schema exports no longer depend on a runtime
  Git checkout.
- Unified schema-manifest and runner-health provenance behind one fail-closed
  source, including linked worktrees and clean installed environments.

### Validation

- Added a package portability regression that builds a wheel through the source
  distribution, installs it outside a Git checkout, exports schemas twice, and
  requires byte equality with the source-checkout export.

## v0.6.0 - 2026-07-31

### Breaking changes

- Changed the default agent-error and illegal-action policies from fallback to
  `invalid-match`. Any fallback action now permanently makes a run unscoreable,
  including signed artifacts.
- Added `interactive`, `smoke`, and `official_eval` execution profiles.
  `official_eval` rejects fallback policies and provider-local retries because
  the official orchestrator owns whole-case retry policy.
- Replaced deterministic execution IDs with unique
  `run_<arena>_<utc-timestamp>_<short-uuid>` IDs. The deterministic
  configuration identity is now stored separately as `match_fingerprint`.
- Refused existing artifact output paths unless `--overwrite` is explicit.
- Advanced provider receipt writers to `eslams.provider.receipt.v2`, provider
  attempts to `eslams.provider-attempt.v2`, run integrity to
  `eslams.run-integrity.v2`, usage summaries to `eslams.usage-summary.v2`, and
  schema bundle metadata to `eslams-schema-bundle-v4`. Core retains tested read
  compatibility for historical 0.5/v1 receipts.

### Added

- Added stable failure classes, action provenance, logical-action IDs,
  deterministic physical-attempt IDs, positive case-attempt indexes, explicit
  attempt kinds, parent attempt linkage, and gap-free attempt-ledger checks.
- Added the fail-closed `official-case` artifact profile. It checks signatures,
  Core scoring validity, fallback/agent-error counts, evaluated-seat provider
  status, model identity, usage/cost completeness, and exact trace/replay/
  receipt reconciliation with no orphan applied attempts.
- Added native OpenRouter Chat Completions support with provider pinning,
  fallback disabled, raw-wire parsing, request identity, normalized usage, and
  native `usage.cost` capture.
- Added native Amazon Bedrock Converse support with configurable region,
  bearer-token auth, literal model version separators, raw-wire parsing, and
  endpoint-pinned model identity.
- Added documented raw REST fixtures and fault matrices for OpenAI Responses,
  Anthropic Messages, Gemini `generateContent`, OpenRouter Chat Completions,
  and Bedrock Converse.
- Added registry-only and account-aware live provider preflight modes, live
  model listing, minimal inference/action parsing/usage checks, first-class
  OpenRouter/Bedrock registry identities, and lifecycle metadata.
- Added canonical reasoning-inclusion, cached-token, provider-total, usage
  source, and cost source semantics. Non-finite, negative, missing, or
  incoherent accounting fails closed.
- Added immutable `eslams.price-card-reference.v1` contracts. Bare rate-card
  strings no longer make cost complete.
- Added redacted CLI provider failure summaries with the exact artifact
  diagnostics path, `--reasoning`, OpenRouter/Bedrock controls,
  `--case-attempt-index`, `--rate-card-reference`, and `--overwrite`.
- Added JSON Schemas and generated TypeScript contracts for run integrity,
  action provenance, physical provider attempts, usage summaries, and price-card
  references.
- Added separate gameplay-valid and proof/publication-eligible claims. Missing
  usage, cost, attempt-ledger, or model-identity evidence now fails publication
  eligibility closed without rewriting a clean gameplay verdict.

### Fixed

- Stopped synthesizing resolved model identity from the requested model;
  unknown identity remains null unless attested by a provider response or a
  deliberately pinned endpoint.
- Preserved sanitized request ID, status, usage, and cost evidence when an HTTP
  200 response fails wire-schema parsing.
- Classified action-repair failures as `action_repair` physical attempts rather
  than primary calls.
- Classified the first provider attempt of a whole-case retry as `case_retry`
  and preserved the distinct `action_repair` lineage.
- Corrected Anthropic manual/adaptive thinking payloads and token-budget rules,
  and removed incompatible temperature/manual fields for adaptive models.
- Prevented reasoning-token double counting and double billing while retaining
  provider-reported totals and documented cross-provider derivations.
- Recursively removed credential-bearing keys and redacted bearer/query-secret
  values from caller-supplied HTTP agent endpoint metadata before persistence.
- Rejected credential-bearing provider endpoint URLs and recursively rejected
  sensitive fields or unredacted secret values in externally supplied receipts.
- Constrained explicit run IDs to portable path-safe identifiers, refused
  artifact symlink escapes, and limited `latest.eslams*` replacement to symlinks
  so real files and directories are never removed during publication.
- Made the public TypeScript contract barrel resolvable by NodeNext ESM
  consumers and added a package self-reference compile regression.

### Validation

- Added fail-closed mutation coverage across all 50 arenas, a 20-turn
  all-failure regression, signed-fallback rejection, attempt-join tamper tests,
  all-provider fault injection, accounting coherence tests, schema lifecycle
  tests, and deterministic event-ID tests.
- Release gates cover Python 3.9–3.12, pytest, Ruff, mypy, TypeScript contract
  typecheck, wheel/sdist build, `twine check`, and deterministic schema export.

## v0.5.1 - 2026-07-05

### Fixed

- Fixed result-corrupting arena bugs in card rank ordering, Backgammon bear-off
  die consumption, Chess repetition handling, forfeit terminal replay events,
  and strict model action parsing.
- Made artifact IDs reproducible for identical seeded runs by moving volatile
  timing data to an unhashed sidecar and tightening validator checks for
  terminal score/replay consistency, unlisted files, and unverified signatures.
- Hardened live Arena session transport with signed opaque session envelopes
  and env-gated debug observations.
- Corrected compact arena semantics for Blackjack, Bargaining, Prisoner's
  Dilemma, and Crazy Eights.
- Improved provider receipts, retry behavior, reasoning controls, Google/Gemini
  identity handling, usage extraction, and pricing metadata.

## v0.5.0 - 2026-06-24

### Added

- Added explicit Core 0.5 game topology, surface, result, help, render,
  animation, and usage contracts.
- Classified the 50-game catalogue into 12 solo-score benchmarks, 29
  head-to-head Arena/Battlefield games, and 9 multi-seat table games.
- Exported Core 0.5 schemas and enriched game catalogue rows with machine
  readable playability, seat, result, renderer, and help metadata.

### Changed

- Bumped Core package/version metadata to `0.5.0`, runner defaults to
  `eslams-runner:0.5.0`, and schema bundle metadata to
  `eslams-schema-bundle-v3`.

### Validation

- Added Core/Platform catalogue alignment coverage for topology, surfaces,
  and browser play availability.

## v0.4.0 - 2026-06-11

### Added

- Added Core step contract v2 with deterministic `coreStep` request/response
  semantics, canonical state/action/legal-action/observation hashes, compact
  legal-action views, replay events, terminal summaries, and per-stage timings.
- Added compact observation and prompt package generation with stable prefix
  blocks, per-turn dynamic blocks, action output JSON schemas, prompt hashes,
  and approximate token estimates.
- Added shared model-action parsing with invalid-action taxonomy, corrective
  retry prompts, `action_id` support, and streaming `action_ready` detection.
- Added persistent runner-session support with hot in-memory state,
  create/step/snapshot/ping/close APIs, and FastAPI route wiring for runner
  containers.
- Added `python -m eslams_core.bench arena-step ...` and `eslams bench
  arena-step` benchmark harnesses for Core step timings and payload sizes.
- Added observation budget reports, golden Core fixture generation, engine
  capability metadata, and speculative-precompute eligibility metadata.
- Added production-fail-closed seed derivation and runner request signing
  helpers.
- Added Platform TypeScript contract artifacts under `packages/core-contracts`
  and a gated `@eslams/core-lite` TypeScript package for tic-tac-toe and
  connect-four parity work.

### Changed

- Bumped Core package/version metadata to `0.4.0`, runner defaults to
  `eslams-runner:0.4.0`, and schema bundle metadata to
  `eslams-schema-bundle-v2`.
- Extended schema export with Core step request/response, prompt package,
  replay event, runner-session, and observability schemas.
- Enriched runner health output with warm status, loaded game count, and
  uptime while preserving existing hash fields.

### Validation

- Added v0.4.0 tests for Core step v2, prompt packages, shared model-action
  parsing, runner sessions, seed/signing security, budgets, golden fixtures,
  schema export, generated contract artifacts, and engine capability gates.

## v0.3.2 - 2026-06-10

### Security

- Replaced runner artifact HMAC signatures with Ed25519 signature v2 for
  official-publication trust. Legacy HMAC signatures remain readable as
  `legacy_hmac` history, but they no longer satisfy official bundle validation.
- Added in-process agent timeout enforcement so local agents cannot exceed
  `time_budget_ms` without a timeout marker.

### Fixed

- Preserved `max_turns=0` as an explicit zero-turn run instead of falling back
  to arena defaults.
- Fixed primary scores to track the evaluated player (`player_1`) rather than
  the highest seat score.
- Fixed multi-player forfeit scoring so remaining seats keep their scores and
  the forfeiting seat is isolated.

### Changed

- Bumped Core package/version metadata to `0.3.2` and runner defaults to
  `eslams-runner:0.3.2`.
- Added GitHub Actions CI for pytest, Ruff, and mypy.

## v0.3.1 - 2026-06-10

### Security

- Hardened `.eslams` archive validation against zip path traversal and
  concurrent validation races by validating every archive member before
  extracting into a unique temporary directory.

### Fixed

- Logged Arena transition exceptions while keeping public transport failures
  generic.
- Fixed Checkers multi-jump continuation, including forced-piece legal actions.
- Rejected missing explicit agents for arenas with more than two players.
- Preserved literal edge backticks when parsing fenced JSON model responses.
- Guarded malformed Backgammon move parsing and corrupt public replay JSONL rows.
- Made catalogue export skip and warn on missing metadata rows instead of
  crashing.
- Generated replay HTML player panels from replay data instead of hardcoding two
  player IDs.

### Changed

- Bumped Core package/version metadata to `0.3.1` and runner defaults to
  `eslams-runner:0.3.1`.

## v0.3.0 - 2026-06-09

### Added

- Added lightweight live Arena session APIs:
  `start_session`, `step_session`, and `legal_actions_page`.
- Added public JSON schemas for Arena start results, step results, legal-action
  pages, action descriptors, and live Arena events.
- Added CLI commands for live Arena transport:
  `eslams arena start`, `eslams arena step`, and
  `eslams arena legal-actions-page`.
- Added public-safe legal action descriptors for all 50 registered games,
  including stable action tokens, labels, groups, categories, prompt labels,
  and deterministic sort keys.
- Added canonical live `display_frame` projection using the same display-frame
  shape as public replay packages.
- Added public-safe live Arena events for session start, action acceptance,
  state application, model-turn requests, human-turn readiness, completion, and
  failure cases.
- Added paged/searchable legal-action descriptor output for large action sets.
- Added all-50 Arena start/step contract tests, public-safety checks, paging
  tests, failure tests, CLI tests, timing assertions, and representative golden
  fixtures.

### Changed

- Bumped Core package/version metadata to `0.3.0` and runner defaults to
  `eslams-runner:0.3.0`.
- Documented the v0.3.0 Arena transport contract, server-owned
  `session_state` boundary, browser-safe fields, and release/tag instructions.
- Narrowed public safety scanning so action descriptor `token` and
  `prompt_label` are allowed only inside action descriptor rows.

### Validation

- `python3 -m pytest -q`
- `python3 -m ruff check .`
- `python3 -m mypy src`

## v0.2.0 - 2026-06-09

### Added

- Added a versioned `eslams.contracts` package with deterministic schema export
  for artifact manifests, validation summaries, replay events/manifests,
  provider receipts, eval plans, progress events, resume checkpoints, official
  results, publication bundles, runner jobs, and catalogue rows.
- Added deterministic `schema_bundle_manifest.json` output for
  `eslams schemas export`, including Core package version, git commit when
  available, schema bundle version, schema hashes, and deterministic build id.
- Added schema coverage for catalogue renderer rows, catalogue availability
  rows, schema bundle manifests, and public display-frame rows.
- Added artifact validation profiles for runner bundles, official bundles,
  Battlefield bundles, and public replay packages, with no-secret JSON summaries.
- Added public replay exports with actor metadata, participant metadata, state
  hash status, replay completeness counters, public reasoning rows, and recursive
  public-output safety scanning.
- Added `replay/display_frames.jsonl` public-safe projections and optional-file
  manifest rows for public replay packages.
- Added `eslams runner result --artifact --artifact-uri --job-id` and
  `eslams run --runner-result-json --artifact-uri` for canonical
  `RunnerJobResult` emission.
- Added provider runtime controls for timeout, connect/read timeout, retries,
  retry backoff, synchronous concurrency limits, rate limits, generic gateway
  base URLs, and normalized redacted provider receipts for success and failure.
- Added provider-backed HTTP-agent status semantics:
  `provider_ok`, `provider_receipt_missing`, `provider_usage_unavailable`,
  `local_agent`, and `agent_error`.
- Added model and game catalogue exports with official eval, Battlefield, and
  Arena eligibility, explicit absence reasons, and all-50 renderer vocabulary
  metadata.
- Added Platform-aligned public game identity fields, category labels, variants,
  difficulty, maturity, player counts, and model provider-control capability
  metadata.
- Added deterministic official, Battlefield, and public-match planning helpers
  with shard partitioning, resume checkpoint checks, and JSONL progress events.
- Added runner/container contracts, runner health output, and stateless Arena
  transport helpers for all registered games.
- Added trusted interactive state rehydration with strict hash validation by
  default and non-strict repair diagnostics for server-owned interactive state.
- Added publication bundle export and validation for uploaded replay,
  Battlefield sample, and official proof workflows without storage/database
  dependencies.
- Added deterministic fixtures for artifacts, provider receipt scenarios, public
  replay JSONL, official plans, and a Battlefield sample publication bundle.

### Changed

- Extended runner artifacts additively with public sidecars, validation summaries,
  official result sidecars, metadata-only broadcast manifests, provider usage
  aggregation, and scoring safety fields.
- Split validity and eligibility fields across artifacts, public summaries,
  official result merges, and publication bundles so evidence rows do not imply
  ranked leaderboard eligibility.
- Kept `.eslams` artifacts zip-compatible and backward-compatible while adding
  Platform-facing public contracts.
- Updated docs for Platform contracts, artifact profiles, public replay packages,
  provider runtime behavior, catalogue commands, publication bundles, and
  release/tag instructions for `v0.2.0`.

### Validation

- `python3 -m pytest -q`
- `python3 -m ruff check .`
- `python3 -m mypy src`
- Deterministic schema export comparison
- Publication bundle validation
- Legacy `run` -> `validate` -> `replay` CLI smoke
