# Core-lite

This in-tree TypeScript source package implements the `standard` tic-tac-toe
and connect-four rulesets. Python Core remains the official evaluation authority.
Both TypeScript packages are private and are not published to npm. They are
excluded from Python distributions; use a checkout and the provided path aliases.

`createInitialState(gameId, "standard", seed)` accepts a signed decimal seed
string within JavaScript's safe integer range, including zero. Invalid seeds,
unsupported games, and unsupported rulesets throw configuration errors. Python
supports larger integer seeds; Core-lite rejects these rather than rounding them.

`applyAction(state, action)` accepts integer moves, exact action-token strings,
and the contract's `actionId`, `action_id`, `token`, `compact`, or `payload`
wrappers. It returns structured errors for terminal, malformed, or stale-hash
states. It preserves its input snapshot. Scores use Python float formatting
when hashed; SHA-256 consumes UTF-8 bytes. Transport diagnostics are excluded
from the canonical state fields.

### Numeric portability

A new arena score is a finite binary64 value. Zero has the spelling `0.0`,
including a negative zero input. Integral scores use a decimal point below
magnitude `1e16`. Use exponential notation below `1e-4` for nonzero scores,
and from `1e16` upward. Exponents have an explicit sign and at least two
digits. Examples include `1000.0` for either `1000` or `1e3`, `1e-05` for
`0.00001` and `1e+20` for `1e20`. Python rejects integer score inputs outside
the safe range. Pass large values only when the source schema declares a float.
The parity check compares new score encodings across a JSON round trip.

Keep the original bytes of existing signed envelopes and the original numeric
types of historical snapshots. Verification continues to use the existing
encoding. An ordinary JavaScript JSON parse loses the distinction between
integer `1000` and float `1000.0`. The score rule applies to fields with a
declared float type. Applying it to arbitrary document fields would require
a versioned encoding agreement among writers and verifiers.

CI compiles the runtime and runs `scripts/verify_core_lite.py` against freshly
generated Python fixtures. The check compares every deterministic response field
for both games, wins/draws, all supported action forms, and zero/negative/large
safe integer seeds. Wall-clock timestamps, timing values, and error prose are
excluded. Core-lite provides the `ids` legal-action response and default public
compact observation; it does not expose Python's complete CoreStepRequest API,
deadlines, HTTP service, session signatures, or official-run artifact generation.
