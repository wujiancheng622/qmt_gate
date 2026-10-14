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

`xtquant-big-convert-0.3.65-flat-global-capture.patch` fixes a separate omission
in the flat-entry generator: the handwritten list did not capture QMT's
injected historical-data supplement functions. It uses the runtime's existing
`capture_qmt_injected_funcs(globals())` instead, as the regular upstream entry
already does. Capturing a function does not invoke it or change RPC permissions.
The pipe generator derives its template from this flat-entry generator.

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

Follow-up validation of the global-capture fix exercised the actual generated
entry, runtime capture and RPC factory in 25 offline success/failure checks.
In QMT, the injected Boost.Python history functions were then observed as the
same objects in the entry and all three bound layers. A single, explicitly
bounded QMT-native daily-data supplement was followed by three genuine prior
trading-day bars, with dates, positive prices, trading volume and amount checked.
The native SDK remained disabled; no external prices were substituted.

Current-session minute bars and the current daily bar also returned valid data.
A multi-day request returning only today's row is partial coverage, not a
history pass. A separate three-case offline replay through the actual SDK
preserved the successful wire data and its date index without hidden downloads.

These results do not establish complete bridge compatibility. Long historical
ranges, batch supplementation, execution-error callbacks, partial fills and
in-flight failures have not been validated. The deprecated direct native
`get_local_data` still returned empty, while the tested `get_market_data_ex`
and legacy `get_market_data` paths read the prepared historical bars correctly.
Generic hot replacement is not validated: a top-level native query failed
without a QMT callback context. The successful trading probe used a clean
terminal session; later controlled read-only phase transitions verified owned
resource shutdown. Final fee confirmation and upper-layer consumer catch-up
are separate, unfinished checks.

Account settings, credentials, order manifests, databases, and raw verification
records are intentionally not included in this patch.
