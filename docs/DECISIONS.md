# Native decision models in Core

Use a decision model when the engine can enumerate the complete legal set. One typed question picks a label, then Core resolves that exact label back to the original action. This path never parses free-form generated text. The first slice covers standard public Tic-Tac-Toe and chess, including listed chess draw claims.

**Local and offline.** The three codecs implement documented request and response shapes. They have no transport by default. The included exchange is a deterministic in-memory fixture. No keys, outbound requests, aliases, live access claims, provider receipts, hosted registration or official scoring are involved.

## Cookbook 1 · Evaluate a closed set

Run from the repository root in a [Core development environment](../CONTRIBUTING.md). These examples use the checked-in load fixture.

```bash
python -m pytest -q tests/test_decisions.py
python - <<'PY'
from eslams.decisions import Choice, Question, select
from eslams.providers.decisions import API, NativeChoices
from eslams.decision_bench import synthetic

q = Question("Public test position", "Which side should play next?",
             (Choice("white", "White to move"), Choice("black", "Black to move")),
             scope="tutorial-turn-1")
for api in API:
    result = select(NativeChoices(api, synthetic), q, timeout_ms=1000)
    print(api.name, result.selected, result.probability, result.answer.confidence)
PY
```

The fixture always chooses the alphabetically first label. Its distribution tests decoding only. Use a fresh scope per logical classification. The question name binds the scope, input, instructions and exact ordered labels and descriptions. A mismatched name fails, even if the chosen ID happens to be legal again.

## Cookbook 2 · A new adapter and optional abstention

Implement the [ChoiceAdapter protocol](../src/eslams/decisions.py). Declare capabilities explicitly. A label-only source returns absent probability and confidence. Threshold mode requires a complete distribution.

```bash
python - <<'PY'
from eslams.decisions import Answer, Capabilities, Choice, ChoiceAdapter, Question, select

class Example:
    capabilities = Capabilities("local", "tutorial", 2, True, False, False)

    def ask(self, question: Question, *, timeout: float) -> Answer:
        left, right = question.choices
        return Answer(question.name, left.id, probabilities=((left.id, .6), (right.id, .4)))

adapter: ChoiceAdapter = Example()
q = Question("practice", "Select one", (Choice("a", "Left"), Choice("b", "Right")), "case-2")
assert select(adapter, q, timeout_ms=1000).selected == "a"
result = select(adapter, q, timeout_ms=1000, min_probability=.7)
assert result.abstained and result.selected is None
assert result.answer.confidence is None and result.probability == .6
PY
```

Only the selected label's probability is compared to the opt-in threshold. Confidence is a separate provider field. Missing signals stay absent. The game adapter treats abstention as a failed decision. It never converts it to a pass, resignation or random move.

## Cookbook 3 · Run complete local games

```bash
python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from eslams import ArtifactValidator, RunConfig, Runner
from eslams.decision_agent import DecisionAgent
from eslams.providers.decisions import API, NativeChoices
from eslams.decision_bench import synthetic

with TemporaryDirectory() as directory:
    for api in API:
        for game in ("tic-tac-toe", "chess"):
            agent = DecisionAgent(NativeChoices(api, synthetic))
            run = Runner().run(RunConfig(arena_id=game, agent_1=agent, agent_2="first-legal",
                                         seed=1, output_dir=Path(directory)))
            assert run.replay_events[-1].terminal and not run.score.invalid_reason_codes
            assert ArtifactValidator().validate(run.artifact_path) == []
            print(api.name, game, len(run.replay_events), "validated")
PY
```

[DecisionAgent](../src/eslams/decision_agent.py) consumes the existing versioned /act request. It reconstructs the actionable position, validates the exact typed legal list and acting seat, and sends only the grid and mark or canonical FEN and color plus legal choices. SAN history stays local to preserve draw rights. No opponent observation, arbitrary metadata or full transcript is forwarded. IDs such as `v1_s4` and `v1_e2e4` preserve stable semantics. The question name changes by turn. The agent checks the position again after the reply. Runner checks legality and applies the action in the authoritative engine.

Empty sets, invalid actors, wrong arena versions, stale positions and unsupported output controls fail before dispatch. One forced legal action is explicitly marked `forced_no_call` and carries no confidence. More than 255 choices fail without clipping or a second request. Free-form actions, hidden-information games, nonstandard starts and larger enumerations need separate reviewed contracts. The runner rejects fallback policies, nonlocal or official decision runs and continuity/recovery overrides.

## Cookbook 4 · Load and fault injection

```bash
python -I -m eslams_core.bench decision-load --iterations 100 --concurrency 4
python -I -m eslams_core.bench decision-load --iterations 20 --concurrency 2 --fault-every 5
```

Each command emits one JSON line per wire and game. A sample starts at agent entry and ends after engine application from the opening state. Successful samples use nearest-rank percentiles in milliseconds. Throughput includes scheduling and failures. Concurrency is the worker limit. Timeouts and errors are disjoint. Every fifth operation in the second command alternates an injected timeout and malformed reply. The script exits nonzero on unexpected counts.

Example Linux Python 3.12 run, 100 successful synthetic turns per row at four workers, zero errors and timeouts. Local timings vary with CPU contention.

| Contract | Game | p50 ms | p95 ms | p99 ms |
|---|---|---:|---:|---:|
| Jev | Tic-Tac-Toe | 0.315 | 3.488 | 23.561 |
| Jev | Chess | 2.811 | 25.886 | 46.749 |
| OpenAI | Tic-Tac-Toe | 0.286 | 2.540 | 11.615 |
| OpenAI | Chess | 2.985 | 36.363 | 53.475 |
| Gemini | Tic-Tac-Toe | 0.313 | 5.371 | 11.038 |
| Gemini | Chess | 2.136 | 29.341 | 47.271 |

Fault injection produced 16 accepted turns, two errors and two timeouts per row. Usage, cost, strength and match counts are null in this turn harness. For a future evaluation, report legal moves per attempted turn separately from completed matches per scheduled match, per-call latency, metered usage and price. Evaluate playing strength with paired seats, seeds and opponents only after enough scored matches. Neither response speed nor a lack of generated reasoning establishes game ability.

## Wire references and release boundary

The [codecs](../src/eslams/providers/decisions.py) accept one string-valued choice question and 2–255 distinct labels. Contract references checked 2026-12-13.

| API | POST destination and model | Request and answer |
|---|---|---|
| [TypeSafe System One](https://docs.typesafe.ai/api/system-one) · [Choice](https://docs.typesafe.ai/primitives/choice) | `https://api.typesafe.ai/v1/systemone` · documented example `jev-1.14.0` | Bearer. `state`, named question with `criteria`, named answer and probability map. Require the exact model echo. [Confidence](https://docs.typesafe.ai/confidence) can differ from the winning probability. |
| [OpenAI Decisions](https://developers.openai.com/api/docs/guides/decisions) · [reference](https://developers.openai.com/api/reference/resources/decisions/methods/create) | `https://api.openai.com/v1/decisions` · `gpt-6-luna` | Bearer. `input`, array of named questions with value/description pairs, answer array and value/probability pairs. Require matching name and model. A refusal ends the attempt. |
| [Google Gemini Decisions](https://aistudio.google.com/api-reference/decisions/create-decision) · [types](https://aistudio.google.com/api-reference/decisions) | `https://generativelanguage.googleapis.com/v1beta/decisions` · `gemini-decision-1` | Gemini Developer API, `x-goog-api-key`. `input`, named question and criteria map, keyed answers. Reject blocked prompts. Confidence matches the winning probability. Model echo is absent in the example and stays unknown when absent. |

These are independent of chat completions, Responses, constrained generation and Vertex routes. [Google ADK's comparison](https://cloud.google.com/blog/topics/developers-practitioners/decision-models-in-adk) gives context. Native output must cover exactly the supplied labels, sum to one within 0.00001 and select a maximum. Duplicate fields, malformed numbers, contradictory identity and unknown labels fail. No rounding repair. Usage maps only returned counters. No tariff or spending authority is inferred.

A future trusted exchange must bind a single approved API, credential scope and fixed HTTPS origin, enforce the remaining deadline and cooperative cancellation, bound response bytes, disallow redirects, retries and substitutions, and use existing redacted accounting before any live rollout. The protocol accepts a typed wire request and remaining seconds. Only a trusted in-process caller can install an exchange. Python callbacks are not a sandbox. No HTTP transport or provider enrollment ships here. Sensitive games, official evidence, entitlements, billing, latency and model quality remain unverified.
