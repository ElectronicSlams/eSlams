# Security

Do not report security issues in public GitHub issues.

Report vulnerabilities to security@eslams.com. Include the affected package,
version or commit, reproduction steps, and whether any hidden eval material,
provider credentials, artifacts, or replay data may be exposed.

You can also use GitHub private vulnerability reporting:
https://github.com/ElectronicSlams/eSlams/security/advisories/new

Artifact signatures are provenance checks, not magic trust. A local signature
only proves that the configured keyholder vouched for that artifact; local runs
may be self-signed. Treat signatures as externally trusted only when the public
verification key and keyholder are trusted for the run profile being claimed.

Security-sensitive areas include:

- hidden state leakage
- hidden official eval material
- trace redaction bugs
- artifact-signing bugs
- sandbox escapes
- provider credential handling
- leaderboard verification bypasses

## Provider and Artifact Boundaries

Provider credentials are read only from the documented environment variables.
Do not place credentials in CLI arguments, model registry rows, fixtures,
artifacts, provider receipts, error messages, or public replay packages. Error
bodies are bounded and redacted, but callers should still avoid sending secrets
inside prompts or provider-controlled metadata.

Public provider-attempt events contain routing identity, timestamps, normalized
usage/cost fields, parse/apply status, and request IDs only. They must never
contain prompts, private observations, authorization headers, raw provider
responses, or hidden reasoning. Private audit objects may retain normalized
usage or a raw-usage hash only when deployment policy explicitly permits it.
Provider endpoint identifiers must be absolute HTTPS or local mock URIs without
userinfo, fragments, or credential-bearing query parameters. Receipt validation
recursively rejects sensitive field names and unredacted bearer or URL secrets,
including receipts produced outside Core.

The runner HTTP app (`eslams.runner_server:app`) is the network boundary for
persistent sessions. `eslams runner session-*` is local and in-process. The
HTTP app authenticates callers with HMAC request signatures
(`ESLAMS_RUNNER_REQUEST_SECRET` and `ESLAMS_RUNNER_REQUEST_KEY_ID`). Core does
not embed a runner secret. Rotate by moving the current secret and key id to
the `ESLAMS_RUNNER_REQUEST_SECRET_PREVIOUS` and
`ESLAMS_RUNNER_REQUEST_KEY_ID_PREVIOUS` variables, installing the new pair,
restarting callers, then removing the previous pair. Do not log the secret.
`ESLAMS_RUNNER_REQUEST_ALLOW_UNSIGNED=1` is local-only and is ignored when
`ESLAMS_ENV` is `production`, `prod`, or `staging`.

Arena `session_state` HMACs require `ESLAMS_ARENA_SESSION_SECRET`. A missing or
misconfigured secret fails closed. The development opt-in
`ESLAMS_ARENA_SESSION_ALLOW_DEVELOPMENT_SECRET=1` is refused for those same
`ESLAMS_ENV` values. Do not log the secret or any development constant.
Stale session signatures are rejected. Leave `ESLAMS_ARENA_SESSION_MAX_AGE_SECONDS`
unset to use 86,400 seconds or supply a decimal integer from 1 to 2,592,000
(30 days). `ESLAMS_RUNNER_REQUEST_MAX_AGE_SECONDS` defaults to 300 seconds
and accepts 1 to 86,400 (one day). Explicitly empty or padded values are
configuration errors. These limits apply to separate session and request lifetimes.

Explicit run IDs are portable path-safe identifiers and cannot select paths
outside the configured output directory. Artifact output symlinks are never
followed for overwrite. The `latest.eslams` and `latest.eslams.d` aliases may
replace existing symlinks only; real files and directories are preserved and
cause publication to fail closed.

Official-case validation is fail-closed. A signature does not repair a fallback,
provider failure, missing attempt, incomplete usage/cost record, route mismatch,
or broken trace/replay/receipt join. Downstream systems may make Core validity
stricter; they must never turn an upstream invalid or incomplete run into valid.

Use a reviewed `eslams.price-card-reference.v1` object for complete cost claims.
An arbitrary rate-card string is diagnostic metadata and cannot prove cost
completeness. Treat price-card hashes and sources as signed-plan inputs in
official infrastructure.

## Supported Versions

Security fixes are made on the latest release line. Core 0.6 can read selected
0.5 artifact/receipt history, but historical signatures and contracts do not
gain current official trust merely because they remain readable.

Session envelopes authenticate base64-encoded private JSON; they do not encrypt
it. Never send them to browsers. Human action descriptors are recipient-specific
and need private routing; model action descriptors are omitted from public
session responses. Runner snapshots cryptographically bind the game and ruleset.
The HTTP signature nonce cache is bounded and process-local; multi-worker or
restart-resistant deployments need affinity plus an external replay cache or
request-key rotation.

Artifact readers confine manifest/signature members to the artifact root and
refuse symlink and special members before reading payloads. ZIP reads share
bounded extraction. Invalid validation reports force all scoring/publication
flags false and suppress unverified Official/Grand Slam display claims.
