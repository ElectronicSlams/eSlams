# Provider Guide

The native adapters below use secret-free artifacts and raw HTTP APIs. Their
parsers are pinned to documented REST envelopes rather than SDK convenience
properties.

The 0.7.1-targeted [Moonshot/Kimi native adapter](PROVIDER_MOONSHOT.md) also
supports direct Chat Completions, regional endpoint selection, and account
model discovery through `MOONSHOT_API_KEY`.


The prospective 0.7.1 IBM Cloud `watsonx` adapter adds direct base-model chat
with IAM authentication and explicit project/space and region configuration.
See [watsonx.ai configuration and verified wire scope](PROVIDER_WATSONX.md).

The proposed 0.7.1 [native Cohere adapter](providers/cohere.md) adds
`cohere:<model>` / `cohere-ai:<model>` using `COHERE_API_KEY` and native Chat v2.
Its research note documents controls, discovery, accounting, and identity limits.


The prospective 0.7.1 `ibm-rhai` adapter adds Red Hat AI Inference on IBM Cloud
under a distinct hosting namespace. Granite author names do not select a host.
See [configuration, wire sources and limitations](PROVIDER_IBM_RHAI.md).

Mistral AI is also available through its direct API; see the
[Mistral adapter guide](providers/MISTRAL.md) for scope, research and limitations.

For the native xAI Responses adapter (`xai`, alias `x-ai`), see the
[research, setup and limits](PROVIDER_XAI.md).

See the [Perplexity Agent adapter](PERPLEXITY.md) for the explicit-model,
tool-free REST path. It requires `PERPLEXITY_API_KEY` and an exact model ID.

Databricks native serving-endpoint chat is documented in [DATABRICKS.md](DATABRICKS.md),
including explicit workspace/deployment configuration, reasoning, and accounting limits.

eSlams Core has native provider support for OpenAI, Anthropic, Google Gemini,
OpenRouter, Amazon Bedrock, Fireworks, and [Z.ai and Zhipu](PROVIDER_ZAI.md).
Snowflake Cortex uses account-scoped credentials and endpoints. See
[Snowflake Cortex](providers/SNOWFLAKE.md) for its native wire details.
The adapters use documented REST response envelopes.

[Xiaomi MiMo](providers/XIAOMI_MIMO.md) supports explicit native thinking controls
and has offline REST fixture coverage.

See [direct Baichuan](providers/BAICHUAN.md) for availability and accounting limits.

## Runtime limits and registry snapshots

In one process, native model actions share admission slots when the
provider, model, effective endpoint URL and selected credential match.
Changing credential or gateway gets an independent budget. No credential
or endpoint text is kept in the rate table. Concurrent calls for one scope
must agree on the concurrency limit. Idle semaphores are reclaimed and
expired rate slots are pruned on admission of a new scope. A worker with
4,096 pending rate scopes rejects a new one until capacity returns.

`eslams.providers.load_provider_registry()` caches the packaged catalogue.
Model lookups and lists return detached records, including nested pricing
and capability fields. The public mappings are read-only.
`eslams.providers.reload_provider_registry()` refreshes the cache for future
lookups after packaged data changes. Existing agents keep their snapshots.
An arena ID can be registered only once in a given `ArenaRegistry`.

## Provider Matrix
| CLI agent | Credential environment variable | Endpoint contract | Response text path | Model identity evidence |
| --- | --- | --- | --- | --- |
| `qwen:<model>` | `DASHSCOPE_API_KEY` | native DashScope text generation | `output.choices[0].message.content` | unknown (no native response model field) |
| `moonshot-ai:<model>` / `kimi:<model>` | `MOONSHOT_API_KEY` | Kimi Chat Completions | `choices[0].message.content` | response `model` |
| `azure:<deployment>` | `AZURE_AI_API_KEY` (or explicit Entra token) | Azure v1 Chat Completions | `choices[0].message.content` | response `model`; see [setup](AZURE_FOUNDRY.md) |

| `xai:<model>` (alias `x-ai`) | `XAI_API_KEY` | Responses | typed assistant `output[].content[]` `output_text` parts | response `model` |
| `openai:<model>` | `OPENAI_API_KEY` | Responses | typed `output[].content[]` `output_text` parts | response `model` |
| `anthropic:<model>` | `ANTHROPIC_API_KEY` | Messages | `content[]` text blocks | response `model` |
| `gemini:<model>` | `GEMINI_API_KEY` | `generateContent` | `candidates[].content.parts[]` text | `modelVersion` |
| `openrouter:<vendor/model>` | `OPENROUTER_API_KEY` | Chat Completions | `choices[0].message.content` | response `model` |
| `liquid-ai:<exact-model>` (alias `liquid`) | `LIQUID_API_KEY` | Liquid direct Chat Completions | `choices[0].message.content` | response `model`, if present |

| `upstage:<model>` | `UPSTAGE_API_KEY` | direct Chat Completions | `choices[0].message.content` | response `model` |
| `inception:<model>` | `INCEPTION_API_KEY` | Direct Mercury Chat Completions | `choices[0].message.content` | response `model` |

| `watsonx:<exact-model-id>` | `WATSONX_API_KEY` (IAM exchange) | IBM `/ml/v1/text/chat` | `choices[0].message.content` | response `model_id` |

| `ibm-rhai:<exact-model-id>` | `IBM_RHAI_API_KEY` | IBM project-scoped Chat Completions | `choices[0].message.content` | response `model` |
| `mistral-ai:<model>` (alias `mistral`) | `MISTRAL_API_KEY` | native Chat Completions | string or typed text chunks in `choices[0].message.content` | response `model` |
| `writer:<model>` | `WRITER_API_KEY` | Writer `/v1/chat` | `choices[0].message.content` | response `model` |

| `zai:<model>` | `ZAI_API_KEY` | Z.ai Chat Completions | `choices[0].message.content` | response `model` |
| `zhipu:<model>` | `ZHIPU_API_KEY` | Zhipu China Chat Completions | `choices[0].message.content` | response `model` |
| `bedrock:<model-id>` | `AWS_BEARER_TOKEN_BEDROCK` | Converse | `output.message.content[]` text | explicitly pinned endpoint model |
| `stepfun:<model>` | `STEPFUN_API_KEY` | direct Chat Completions (`api.stepfun.ai`) | `choices[0].message.content` | response `model` |
| `arcee-ai:<exact-model-id>` (alias `arcee`) | `ARCEE_API_KEY` | Arcee Platform direct Chat Completions | `choices[0].message.content` | response `model` |
| `reka-ai:<model>` (alias `reka`) | `REKA_API_KEY` | Reka Chat Completions | `choices[0].message.content` | response `model` |

| `meituan:<model>` / `longcat:<model>` | `LONGCAT_API_KEY` | native LongCat Chat Completions | `choices[0].message.content` | response `model` |
| `baidu:<exact-model-api-name>` | `QIANFAN_API_KEY` | Qianfan Chat Completions | `choices[0].message.content` | response `model` |
| `tencent-hunyuan:<model>` / `hunyuan:<model>` | `TENCENTCLOUD_SECRET_ID` + `TENCENTCLOUD_SECRET_KEY` | signed native ChatCompletions | `Choices[0].Message.Content` (optional `Response` wrapper) | unknown; no attested model field |
| `byteplus:<model-or-endpoint-id>` | `BYTEPLUS_API_KEY` | ModelArk Chat, ap-southeast-1 | `choices[0].message.content` | concrete response `model`; an `ep-*` alone leaves weights unknown |
| `sensetime:<model>` (alias `sensenova`) | `SENSENOVA_API_KEY` | SenseNova Token Plan Chat Completions | `choices[0].message.content` | response `model` |
| `nvidia:<exact-model-id>` | `NVIDIA_API_KEY` | NVIDIA-hosted Chat Completions | `choices[0].message.content` | response `model` |

| `apodex:<model>` | `APODEX_API_KEY` | Direct Core Chat Completions | `choices[0].message.content` | response `model` |
| `shanghai-ai-lab:Atria-Dawn` | `ATRIA_API_KEY` | Atria Chat Completions | `choices[0].message.content` | reported model only; null when absent |
| `sarvam:<model>` / `sarvam-ai:<model>` | `SARVAM_API_KEY` | Sarvam V1 Chat Completions | `choices[0].message.content` | response `model` |
| `minimax:<model>` | `MINIMAX_API_KEY` | direct Chat Completions | `choices[0].message.content` | response `model` |

| `fireworks:<model-resource>` | `FIREWORKS_API_KEY` | Chat Completions | `choices[0].message.content` | response `model` |
| `databricks:<endpoint>` | `DATABRICKS_TOKEN` | Model Serving Chat Completions | `choices[0].message.content` | response `model`, if supplied |
| `snowflake:<native-model-id>` | `SNOWFLAKE_TOKEN` | Cortex Chat Completions | `choices[0].message.content` with `finish_reason=stop` | response `model` only |
| `iflytek:<model>` | `IFLYTEK_API_PASSWORD` | Spark HTTP | `choices[0].message.content` | optional response `model`; otherwise unknown |
| `poolside:<model-id>` | `POOLSIDE_API_KEY` | Poolside-hosted Chat Completions | `choices[0].message.content` | response `model` |
| `xiaomi:<model>` (`mimo`, `xiaomi-mimo`) | `MIMO_API_KEY` | MiMo direct Chat Completions | `choices[0].message.content` | response `model` |
| `baichuan-ai:<model>` (`baichuan` alias) | `BAICHUAN_API_KEY` | Baichuan Chat Completions | `choices[0].message.content` | response `model`, if supplied |
| `perplexity:<model>` | `PERPLEXITY_API_KEY` | Agent REST API | typed `output[].content[]` text | response `model` |
| `krutrim:<exact-model-id>` | `KRUTRIM_CLOUD_API_KEY` | direct Chat Completions | `choices[0].message.content` | response `model` |
| `ai21-labs:<model-id>` | `AI21_API_KEY` | AI21 Studio Chat Completions | `choices[0].message.content` | unknown in documented envelope |

| `kuaishou:<model-or-endpoint>` / `kwaipilot:<model-or-endpoint>` | `STREAMLAKE_API_KEY` | StreamLake Chat Completions | `choices[0].message.content` | response `model` |

| `relace:<model-id>` | `RELACE_API_KEY` | Open Models Chat Completions | `choices[0].message.content` | response `model` |

| `naver:<model-id>` | `CLOVASTUDIO_API_KEY` | native Chat Completions v3 | `result.message.content` | model pinned in direct endpoint |

| `perceptron:<model>` | `PERCEPTRON_API_KEY` | Direct Chat Completions | `choices[0].message.content` | response `model` |

| `contextual-ai:<model>` | `CONTEXTUAL_API_KEY` | Generate | `response` string | unavailable (null) |

| `ant-group:<model>` (also `bailing`) | `ANT_LING_API_KEY` | direct Ant Ling Chat Completions | `choices[0].message.content` | response `model` |

| `morph:<model-id>` | `MORPH_API_KEY` | Chat Completions | `choices[0].message.content` | response `model` only |

| `huawei:<model-id>` | `HUAWEI_MAAS_API_KEY` | Huawei MaaS OpenAI-compatible Chat | `choices[0].message.content` | response `model` |

The [StepFun adapter notes](providers/STEPFUN.md) document endpoint/region scope,
model variants, controls, error handling, usage and raw-wire fixture provenance.
Step Plan and the Chinese `.com` endpoint are separate contracts, not aliases.

The 0.7.1 candidate [Arcee adapter notes](providers/ARCEE.md) document direct
endpoint provenance, model discovery, native reasoning defaults, accounting
limits and deterministic fixture coverage. Arcee requires an explicit model ID.

The 0.7.1 adapter series adds [Meituan LongCat](providers/LONGCAT.md), including
official API sources, exact aliases, reasoning controls and unresolved native
accounting semantics. LongCat requires an explicit model ID and has no fallback.

For the native Baidu Qianfan adapter, aliases,
domestic endpoint scope, exact controls, accounting and raw-wire provenance are
documented in [BAIDU_QIANFAN.md](BAIDU_QIANFAN.md).

See the [Tencent native Hunyuan guide](providers/TENCENT_HUNYUAN.md) for TC3
signing, separate Tencent products, controls and the announced December 2026
retirement. This adapter does not enable TokenHub or Coding Plan catalogue routes.

See the [SenseNova adapter notes](providers/SENSENOVA.md) for the verified direct API,
reasoning limitations, region evidence, and live availability caveat.

The [NVIDIA hosted adapter](providers/NVIDIA.md) requires an explicit
model ID and is for authorized development/test/evaluation access. The shared
hosted trial is not verified for production. See its provider guide for aliases,
reasoning controls, terms, missing accounting and live-entitlement limitations.

The proposed 0.7.1 [Apodex adapter](providers/APODEX.md) accepts only the two
documented Core model IDs. Apodex Deep Research models run server-side tools and
are outside this adapter. The package version remains 0.7.0 pending release review.

The proposed 0.7.1 [Shanghai AI Lab adapter](SHANGHAI_AI_LAB.md) uses native
reasoning defaults and requires an explicit model ID. Its reasoning accounting
and total usage remain unknown. See that guide for verified service boundaries,
rejected controls and fixture provenance; legacy InternLM controls do not apply.

See [Sarvam direct API](providers/SARVAM.md) for model IDs, controls, accounting,
and primary-source research for the proposed 0.7.1 adapter.

The [MiniMax adapter guide](providers/MINIMAX.md) records current official API
research, regions, reasoning preservation, retry limits and keyless test coverage
for the 0.7.1 adapter work. Its configuration preflight is advisory and makes no
inference request unless `--live` is explicitly requested.

The [Fireworks adapter guide](FIREWORKS.md) documents aliases, exact model resources,
explicit native reasoning controls, accounting, fixture provenance and discovery limits.

Snowflake requires an account origin as well. See [Snowflake Cortex](providers/SNOWFLAKE.md)
for the verified wire contract, provider aliases, configuration, and limitations.

The [Spark adapter guide](providers/IFLYTEK.md) records exact X2/v1 routing,
aliases, authentication, reasoning controls, provider model upgrades, and
accounting limits. It adds no live inference during configuration preflight.

The [Poolside adapter notes](POOLSIDE.md) record current official sources,
thinking controls, exact-model requirements, accounting unknowns and restricted
reference documentation. Poolside uses the native hosted endpoint directly.


The 0.7.1 Krutrim adapter work requires an explicit model ID and leaves
undocumented reasoning/accounting/region semantics unknown. See the
[Krutrim contract research and fixture provenance](providers/KRUTRIM.md).

The proposed 0.7.1 [AI21 Labs adapter](providers/AI21.md) requires an explicit
model ID and rejects unsupported reasoning controls. Its service lifecycle,
accounting limitations, and fixture provenance are documented separately.

The [Relace adapter](providers/RELACE.md) requires an explicit model ID and
native reasoning defaults. It preserves full supplied history and does not
invoke the specialist apply/search endpoints. Its configuration preflight is
offline; live discovery and inference require explicit commands.

The NAVER adapter requires an explicit model ID and follows its own
[setup, reasoning controls, regional access and wire evidence](providers/NAVER.md).
Its defaults preserve full history, provider output limits and provider reasoning policy.
It does not use the historical per-game reasoning behavior described below.

The next-release [Perceptron adapter and evidence](PERCEPTRON.md) requires an
explicit model ID and documents native reasoning controls, finality, usage,
lifecycle, regional uncertainty, and keyless raw-wire validation.

The proposed 0.7.1 [Contextual AI adapter](providers/CONTEXTUAL_AI.md) uses the
standalone Generate endpoint without documents or retrieval. It requires an
explicit model ID and `reasoning=auto`. Its API supplies no per-request identity,
usage or cost attestation; all remain unknown. The linked evidence distinguishes
provider-owned text-only integration support from unverified live availability.

The [Ant Ling guide](providers/ANT_LING.md) records current direct API evidence,
Ling/Ring lifecycle, the separate InclusionAI routed namespace, supported
reasoning controls, and account/region/accounting limitations.

The 0.7.1 adapter workstream adds [Morph direct text inference](MORPH.md).
It requires an explicit model ID and excludes Morph's specialized Apply, search,
compaction and routing models. Package version remains 0.7.0 pending release review.

See [Huawei MaaS / Pangu](providers/HUAWEI.md) for its verified direct Guiyang
endpoint, explicit model requirement, thinking controls, and fixture evidence.

See [Writer direct API](WRITER.md) for its verified wire contract, aliases,
model lifecycle, accounting limitations, and deterministic validation.

An absent provider model identity remains `null`. Core never copies the
requested model into `locked_model_id` as if it came from the response. Bedrock
is the deliberate exception: the literal model ID is part of the signed
Converse endpoint and is recorded with `model_identity_source:
pinned_endpoint`. NAVER v3 similarly names the model in the endpoint path, with
`pinned_endpoint` evidence on successful direct responses. A custom gateway does
not establish NAVER model identity or region. Neither adapter claims an immutable
backend revision from a model alias.

For the proposed 0.7.1 Qwen adapter, see [DashScope setup, supported scope,
regional routing, controls and accounting limits](providers/QWEN.md). `alibaba`,
`alibaba-cn` and `dashscope` are aliases of `qwen`; region selection is explicit.

See the [Upstage adapter guide](providers/UPSTAGE.md) for current primary sources,
reasoning controls, retry limits and keyless verification.

## Setup and Preflight

See [Liquid AI](LIQUID_AI.md) for its direct endpoint, verified sources and
limitations. Liquid requires an explicit model ID and supports native-default
reasoning only. It does not reuse third-party catalog IDs or hosted routes.

Set only the credential needed by the selected provider:

```bash
export OPENAI_API_KEY=...
export ANTHROPIC_API_KEY=...
export GEMINI_API_KEY=...
export OPENROUTER_API_KEY=...
export AWS_BEARER_TOKEN_BEDROCK=...
```

Registry-only preflight is offline and checks local metadata, Arena creation,
and legal-action availability:

```bash
eslams providers preflight \
  --provider openai \
  --model gpt-5-mini \
  --arena tic-tac-toe
```

Its `preflight_mode` is `registry_only`. It does not prove account visibility
or live invocation.

Live preflight adds account model discovery where the provider exposes a Models
API, one bounded inference, legal-action parsing, and normalized usage
extraction:

```bash
eslams providers preflight \
  --provider openai \
  --model gpt-5-mini \
  --arena tic-tac-toe \
  --live

eslams providers models --provider openai --live
```

Review every live check. A missing Models API is reported separately and does
not fabricate account visibility.
Discovery follows Anthropic and Gemini pagination before testing visibility. A missing
key, transport failure, HTTP error, malformed page or pagination limit produces a
structured error; partial results never prove a model absent. Registry-only preflight
rejects retired/unavailable entries. The Anthropic default is `claude-sonnet-4-6`;
[Anthropic retired Sonnet 4 on June 15, 2026](https://platform.claude.com/docs/en/about-claude/model-deprecations).

GPT-5 mini/nano probes send `reasoning.effort=minimal` and allow 4096 output tokens,
including reasoning. [Omitting effort defaults to medium](https://developers.openai.com/cookbook/examples/gpt-5/gpt-5_new_params_and_tools).
A successful fixture verifies adapter behavior; live account availability still requires
your explicitly requested `--live` check and may incur provider charges.

Adapters inspect provider error/refusal/finish fields before parsing an action. HTTP-200
error bodies follow the same retry policy as their HTTP-status equivalents. Refused
and incomplete output uses the existing `provider_request_rejected` outcome with
`finish_status=refused` or `incomplete`; `finish_reason` retains the native stop code.
Even parseable truncated output is rejected. These cases preserve usage/cost receipts,
never trigger action repair, and never apply an action to the game. Refusal prose and
raw error-body text are excluded from receipts.

## Catalogue scope and identities

The full registry includes broker/source namespaces beyond the curated 90-provider
subset. Listing a model does not prove text-action support, direct-adapter support,
account access or Official eligibility. Embeddings, rerankers, moderation and other
non-chat tasks cannot be promoted by a text-modality label or capability override.
[OpenAI embeddings](https://developers.openai.com/api/docs/guides/embeddings),
[Cohere rerankers](https://docs.cohere.com/docs/reranking-best-practices), and the
[NVIDIA EmbedCode](https://huggingface.co/nvidia/NV-EmbedCode-7b-v1) and
[BAAI BGE](https://huggingface.co/BAAI/bge-base-en-v1.5) model cards describe these
distinct tasks. Broker rows with those known identity markers are conservatively
excluded even when upstream data mislabels them as chat.

Public slugs use `[a-z0-9._-]`, start with a letter or digit, and are unique in
the registry. Safe unique existing slugs retain their spelling. Unsafe identifiers
and collisions receive a stable identity hash suffix; consumers should use the
exported slug instead of deriving one by lowercasing the model ID. The model ID
itself keeps its original case.

A source-checkout registry refresh requires an explicit new `--output` snapshot.
Provider filtering narrows that snapshot; it never implicitly shrinks the packaged
registry. Models API listings update identity/availability metadata without
overwriting known capabilities or marking unknown tasks game-supported.

## Running Each Adapter

```bash
eslams run --arena tic-tac-toe \
  --agent openai:gpt-5-mini --opponent first-legal

eslams run --arena tic-tac-toe \
  --agent anthropic:claude-sonnet-4-6 --opponent first-legal

eslams run --arena tic-tac-toe \
  --agent gemini:gemini-2.5-flash --opponent first-legal

eslams run --arena tic-tac-toe \
  --agent openrouter:openai/gpt-5-mini \
  --openrouter-provider-order "Amazon Bedrock" \
  --opponent first-legal

eslams run --arena tic-tac-toe \
  --agent bedrock:amazon.nova-micro-v1:0 \
  --bedrock-region us-east-1 \
  --opponent first-legal
```

OpenRouter sends `allow_fallbacks: false` whenever a provider order is present.
Official plans should pin a route and verify the returned model. Bedrock model
IDs retain a literal colon such as `:0`; the CLI splits `provider:model` on the
first colon and the adapter does not percent-encode the version separator.

## Reasoning Controls

Use `--reasoning disabled`, `enabled`, or `auto`.

- OpenAI sends only reasoning effort declared by the capability registry.
- Anthropic manual thinking requires at least 1,024 budget tokens and a budget
  below `max_tokens`; it uses the required temperature behavior. Claude 4.7+
  and Claude 5 use adaptive thinking and omit manual budget/temperature fields.
- Gemini sends `thinkingConfig` only when the registry says the model accepts
  it and a budget is configured.
- OpenRouter and Bedrock do not receive invented reasoning controls. Their
  provider/model-native behavior is preserved unless a supported contract is
  explicitly added to the registry and adapter.

`auto` enables optional reasoning only for configured Arena families and known
capabilities. The exact effective control is visible in registry metadata; do
not infer it from a model name in official infrastructure.

## Failure and Retry Semantics

Stable provider failures include transport, request rejection, response-schema
mismatch, auth, permission, rate limit, timeout, and unavailability. Action
parsing, legality, and Arena-apply failures have separate classes. Every class
makes the case unscoreable under the fail-closed defaults.

`interactive` runs may opt into deterministic fallback, but every fallback is
recorded as `fallback_action` and permanently invalid for scoring. The
`official_eval` profile rejects fallback policies and nonzero adapter
`max_retries`; whole-case retries belong to the official orchestrator and must
increment `case_attempt_index`.

An action repair is a second physical request with
`attempt_kind: action_repair`. It never overwrites the primary attempt receipt.

## Usage and Cost

Receipts normalize input, cached input, cache read/write, output, reasoning, and
total tokens. `reasoning_included_in_output` is explicit. Inclusive reasoning
is not added or billed twice; separate reasoning is added and priced once.
Provider-reported totals are preserved and validated against the canonical
derivation. Negative, non-finite, missing, or incoherent usage makes the run's
usage incomplete.

OpenRouter's native `usage.cost` is retained with a deterministic provider-cost
contract reference. Registry pricing can estimate other providers, but an
officially complete cost also requires a reviewed, hashed
`eslams.price-card-reference.v1` matching the provider and model:

```json
{
  "schemaVersion": "eslams.price-card-reference.v1",
  "rateCardId": "openai-reviewed-2026-07-31",
  "rateCardHash": "sha256:0000000000000000000000000000000000000000000000000000000000000000",
  "provider": "openai",
  "model": "gpt-5-mini",
  "currency": "USD",
  "sourceUri": "https://example.invalid/reviewed-rate-card.json",
  "effectiveAt": null,
  "retrievedAt": null,
  "complete": true
}
```

Pass the JSON file with `--rate-card-reference`. `--rate-card-id` alone is a
diagnostic label and cannot make cost complete.

## Secrets and Diagnostics

Artifacts and public events never store credential values, authorization
headers, prompts, hidden observations, or raw private provider responses.
Provider error output is bounded and redacted. Full sanitized diagnostics are
written to the exact artifact path printed by the CLI.

After a run:

```bash
eslams validate runs/latest.eslams --profile runner-bundle
eslams replay runs/latest.eslams
```

For an official case, use `--profile official-case`. A signature is necessary
but not sufficient: fallback, agent errors, route mismatch, incomplete
usage/cost, or a broken trace/replay/receipt join still fails validation.

## Elapsed deadlines

`ProviderRuntimeConfig.timeout_ms` bounds each elapsed request attempt, including
rate/concurrency admission, connection, headers and all body chunks. Phase
connect/read limits can expire earlier; trickled bytes do not reset the total.
The `/act` request time budget also bounds the complete action across retries,
rate waits and action repair. Inline retry waits that cannot fit are refused
before another attempt. Timeout receipts retain failed attempt identity and
unknown usage/cost; a partial body is not accepted as an action.

Core uses a shared bounded asynchronous HTTP loop behind its synchronous adapter
API. Expired requests are cancelled and their network streams are closed; it
also works when the caller already has an asyncio loop or is a worker thread.
Network concurrency is bounded to 32 active requests in a process.
## Kuaishou / KwaiPilot KAT (proposed for 0.7.1)

The native `kuaishou:MODEL` and `kwaipilot:MODEL` adapters call StreamLake's
direct text API with an explicit model/endpoint ID. See the
[provider-specific contract and setup](providers/KUAISHOU.md), including region,
reasoning, accounting, and credential-redaction limitations. Kling's media
products are separate.
