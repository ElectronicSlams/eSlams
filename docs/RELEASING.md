# Python 1.0.1 GitHub wheel to PyPI

The approved distribution is the single public wheel in
[release 480268466](https://github.com/ElectronicSlams/eSlams/releases/tag/v1.0.1).
The immutable source commit is `44e2d7b70e1fedb40744a7431a486b65029dc6fe`.
Check the release receipt and the downloaded wheel against `SHA256SUMS`.
The wheel SHA-256 is
`421c95972ea9d11db56c91a3f11171feb28cd31f2f469b3c49e4e069bf991bb1`.

For this publication only, dispatch `publish.yml` on the reviewed main commit
with the verified digest as `wheel_sha256`. The existing GitHub environment
`pypi` and Trusted Publisher authenticate the upload. The workflow verifies
the source tag, release, asset ID, size, digest and PyPI version absence.
It downloads only the approved wheel. No rebuild, source distribution,
backfill, tag change or Platform rollout is part of this handoff.

If any check fails, reconcile GitHub and PyPI before considering a retry.
Confirm the public PyPI digest, install `eslams-core==1.0.1` in a fresh
environment and verify its embedded source commit and offline CLI behavior.

## Reproducing the build tools

A fresh `python -m pip install -e ".[dev]"` includes Hatchling and supports
`python -m build --no-isolation`. For a repeatable release check, start in
a new virtual environment and install the hash-locked tools instead.
Setuptools builds the source-only chess dependency. The dev extra also sets
a minimum version so older preinstalled copies are upgraded on Python 3.10.
Hatchling builds Core.

```bash
python -m pip install --require-hashes --only-binary=:all: -r scripts/release_tools/bootstrap.txt
python -m pip install --require-hashes --no-build-isolation -r scripts/release_tools/requirements.txt
python -m pip install --no-index --no-build-isolation --no-deps -e ".[dev]"
python -m pip check
npm ci --ignore-scripts --prefix scripts/release_tools
python scripts/server_release_check.py --out ../core-evidence --tsc scripts/release_tools/node_modules/typescript/lib/tsc.js
```

The npm lock includes the integrity value for TypeScript 5.5.4, the compiler
used by the existing CI. The release receipt records installed Python package
names and versions, Node and TypeScript versions and the compiler file digest.
Keep evidence outside the clean checkout. The regular CI dependency matrix
continues to exercise current and minimum resolutions.

Regenerate both Python locks together after reviewing dependency changes.
These commands used uv 0.13.9 with the lowest supported interpreter target.

```bash
uv pip compile scripts/release_tools/bootstrap.in --python-version 3.10 --universal --generate-hashes --no-header --no-annotate -o scripts/release_tools/bootstrap.txt
uv pip compile pyproject.toml --extra dev --python-version 3.10 --universal --generate-hashes --no-header --no-annotate -o scripts/release_tools/requirements.txt
```

The instructions below describe past releases only. The sealed 0.9.0
verifier is retained for historical bundles.

# GitHub-first 0.9.1 handoff

Run release checks from the exact clean 0.9.1 source commit with declared
runtime/build dependencies, including the native local policy and replay tests.
Record artifact digests, embedded source commit, full server verification and
isolated wheel/sdist consumer receipts. The release assets are the reviewed
wheel, sdist and sanitized release evidence. Check both exact draft/GitHub
downloads against the receipt before public release. This release does not
enable hosted agents or Platform traffic.

The previous OIDC workflow and sealed verifier below are limited to **0.9.0**.
They must not be run or edited to dispatch 0.9.1. Do not alter PyPI accounts,
credentials, trust, or publish from the old bundle script. The 0.9.1 route is
GitHub-only unless a separate publication plan is explicitly authorized.

# Python 0.9.0 GitHub release handoff

This is the local 0.9.0 candidate for reviewed additive unscored legacy board
recovery, based on published 0.8.1. The minor version identifies new public APIs
and closed recovery contracts, not a game-rule or timeout-policy change.
Only legacy 0.6.2 Tic-Tac-Toe, Connect Four and Othello recovery is added.
Original artifacts remain private and unchanged; historical assurance remains
unverified and recovered results remain unscored. New-call receipt pins and safe
public projection are validated independently. Hanabi, topology, Rust and
catalogue changes are excluded. Two baseline corrections change tests only.
Core-lite metadata is generated from Python authority; strict parity must pass.
Existing chess continuation and its versioned capability guards are preserved.

Publication, tagging, merging, deployment and inference require the coordinator's
release window. GitHub delivery comes first. Version-pinned publisher metadata
is prepared consistently; no PyPI dispatch, retry or credential change is allowed.

Build and verification run in an isolated operator/server workspace. GitHub
verified-asset delivery is separate from optional PyPI publication. The existing
publisher-only hosted job verifies its handoff; it does not install Core, build
packages or run the suite, and must not be dispatched for this GitHub-only release.
The 0.8.0 base includes verified chess continuation and the already reviewed
Krutrim adapter. Stronger OpenRouter backend enforcement remains deferred.
Invalid raw diagnostic score fields are retained as documented in README.

## Server side

Use a clean exact commit checkout and an isolated Python environment containing
its declared development/build requirements. Provide Node and TypeScript 5.5.4.
Run `scripts/server_release_check.py --out <new-evidence-directory> --tsc <tsc.js>`.
It records commands, statuses, source identity and artifact hashes. The previously
denied elapsed-deadline listener fixture remains excluded; no real-transport
acceptance is inferred. Two CLI failure fixtures use explicit offline mocks.
Package tests reuse the installed build backend with `--no-isolation`.

All admitted checks must pass, including wheel/sdist consumers outside the
checkout. Failures stop the process; do not edit expectations, skip failing
checks, replace historical goldens or retry ambiguous paid inference to obtain a
release. No paid inference is part of the release checks.

Then run `scripts/build_publish_bundle.py` with that receipt and distribution
folder. It rejects missing/failed checks and changed artifacts, binds package
version and source provenance, and creates exactly one new
`eslams-core-0.9.0-publish.zip`. The manifest contains only source/version,
verification-receipt digest and the two artifact filenames/sizes/digests. Keep
full logs and dependency receipts separately; do not upload secrets or unrelated
research/model data.

## Approved GitHub delivery first

The owner requested GitHub delivery first and deferred PyPI. Independent review
and all required guarded checks must pass against the exact clean release
commit, including after a merge changes its provenance. Only then may an
authorized operator push reviewed source, create its matching `v0.9.0` tag and
draft release, and upload the checksum-verified wheel/sdist and release evidence.
Commit CI-skip instructions prevent ordinary hosted push/PR CI; do not invoke
other hosted workflows. Independently read back the asset identities and hashes,
then publish the GitHub release when authorized. The sealed bundle may accompany
the verified distributions, but uploading it does not authorize PyPI dispatch.

Document the exact source commit, package hashes, local/isolated verification
receipt and GitHub release URL. This is GitHub artifact delivery, not a claim of
PyPI availability, Platform rollout or Rust parity. PyPI success is not a
prerequisite for the owner's GitHub-first route. Platform must independently pin
and validate the published distributions and resulting runtime image.

## Optional PyPI publication: blocked, no retry authorized

The earlier PyPI publisher encountered an inactive-organization denial. Do not
dispatch or retry `publish.yml`, create credentials, or broaden publisher trust
as part of this patch. The owner will handle PyPI separately. The version-pinned
publisher metadata remains prepared for consistency, not permission to execute.

If the owner separately resolves that blocker and authorizes publication later,
the existing publisher-only workflow accepts only the reviewed tag, release/asset
IDs and sealed bundle digest. There is no release-event trigger or historical
default ref. Do not invoke the old rebuilding workflow.

The hosted verifier checks the authenticated draft asset metadata, exact tag and
source commit, complete bundle hash, closed manifest, both artifact hashes,
package metadata and embedded source provenance. It rejects duplicate/path/link
members and bounded-expansion violations. It writes only the two distributions
inside the mounted workspace for the pinned PyPA Docker action. It never imports
or executes Core/build code. GitHub CLI handles authenticated asset redirects;
no custom code forwards a repository token to another host.

The job fails if PyPI 0.9.0 already exists or absence cannot be established. The
existing `pypi` environment and job-local `contents:write` / `id-token:write`
permissions are retained. Draft asset reads require the existing contents scope;
the job does not perform repository writes. Its dispatch is now restricted to
the exact `v0.9.0` tag, and no new persistent credential or publisher registration is created.
OIDC authentication failure is a blocker, not permission to create credentials
or broaden trust. Do not dispatch a replacement job blindly after a partial
upload; inspect PyPI file hashes and reconcile first.

If a separately authorized PyPI publication later succeeds, verify both public
PyPI files match the server hashes, install
from PyPI in a fresh environment, and check version/provenance/schema/CLI smoke.
Add that distinct result to the already verified GitHub release evidence. No
cross-file atomic upload guarantee is claimed. Record the actual workflow run,
source commit, package hashes, installation receipt and PyPI status. A successful
Python publication is not a Platform rollout or a Rust parity claim.
