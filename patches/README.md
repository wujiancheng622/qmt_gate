# Isolated Big QMT pipe probe

`xtquant-big-convert-0.3.65-isolated-pipe.patch` preserves the source changes
used by the isolated simulation probe against upstream commit
`0aca9d5ac15f5cce3a44e24e6acd0bb100aaae77` (0.3.65).

This is a **probe-only source patch**, not an installed-client upgrade or a
production migration. It requires native SDK access to be disabled. Do not
apply it to a normal deployment that intentionally enables that SDK.

The patch:

- Passes the native-access setting to the separately constructed RPC provider.
- Enforces a disabled setting even when a native module is already cached.
- Disables native access in the probe's fallback download provider.
- Checks the actual RPC and application providers before starting the service.
- Removes automatic startup market diagnostics and financial warmup calls.

It does not configure an account, authorize trading, change terminal security
controls, or supply the probe's separate request and ownership guards. Those
guards and an inline single-file build are still required for a running probe.
Never paste this diff into QMT as strategy code.

In a separate checkout of the exact upstream revision, review before applying:

```text
git apply --check /path/to/xtquant-big-convert-0.3.65-isolated-pipe.patch
git apply /path/to/xtquant-big-convert-0.3.65-isolated-pipe.patch
```

Validation performed:

- Clean application check against that exact upstream source.
- Python 3.6 syntax and compilation of both patched source files.
- Exact AST comparison of all four changed functions with the tested probe.
- Actual provider-construction checks covering enabled, disabled, cached and
  injected native modules, plus the fallback constructor (7 scenarios).
- Probe initialization checks rejecting unsafe providers before service start
  and verifying no automatic data calls in the safe case (3 scenarios).
- A clean-session simulation run exercised account/position queries, quotes,
  order acceptance, cancellation, a fill, and native/SDK execution callbacks.

These results do not establish complete bridge compatibility. Historical
minute/daily bars still returned unusable zero-filled rows in the tested local
read cases; their retrieval path remains under investigation. Hot replacement
of a previously running bridge is not validated: a top-level native query
failed without a QMT callback context. The successful trading probe used a
clean terminal session. Final fee confirmation and upper-layer consumer
catch-up are separate, unfinished checks.

Account settings, credentials, order manifests, databases, and raw verification
records are intentionally not included in this patch.
