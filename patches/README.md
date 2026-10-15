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

## Stable core and external control

`scripts/build_qmt_core.py` specializes the locally reviewed embedded baseline
into a fixed, native-SDK-disabled pipe core. Its `--base` is the archived
reviewed flat strategy, and `--tools-dir` is the pinned upstream build tools.
Those local inputs and generated account/key-bearing bundles are not committed.
Do not apply this builder to an arbitrary upstream version or an already
specialized core. This remains separate from the normal pinned .53 deployment.

QMT keeps native API binding, query/submit/cancel translation, execution and
quote callbacks, pipe handling, short-lived request deduplication, and basic
account/type/resource checks. The generated application container holds native
adapters only: it has no signal source, strategy loop, strategy ledger, price
selection, or allocation engine. The periodic callback only drains RPC and
flushes native execution events. Existing callback publication is retained.

The external coordinator owns strategy budgets, ownership, persistent order
intent, fee reconciliation, business scheduling, and recovery. Test code and
JSON parameters also run outside QMT. Changing a symbol, history window,
adjustment flag, strategy rule, or test sequence therefore does not rebuild
the QMT bundle. A change to native bindings or pipe protocol still does.

`src/qmt_bridge/pipe_control.py` supplies a one-shot external transport adapter.
Its constructor does no I/O; callers explicitly fetch and validate deployment
metadata. Reads work without a control key. Submit/cancel and the nonfinancial
`control_probe` require session-bound HMAC over all parameters and the RPC
request ID, a short expiry and single-use nonce. Explicit `prepare_history`
uses the same authentication and calls only the bound native
`down_history_data` once for one security and a bounded daily/minute window.
Its result does not certify data completeness; validate the subsequent bars.

Only the existing central coordinator may own financial calls. The adapter is
not a new strategy-facing trading endpoint and does not replace durable
idempotency, budgets, trading-session checks or recovery. On timeout or a
changed QMT session, reconcile the original intent before any new decision.
The adapter never automatically retries or silently rebinds. SDK method aliases
must be canonicalized by the external broker adapter; it is not yet a drop-in
replacement for every upstream XtTrader method.

For routine external query tests, `scripts/qmt_core_readonly.py` accepts an
explicit method and a JSON parameter file. It only connects with `--live`;
financial and arbitrary executable methods are always rejected. For example:

```text
python scripts/qmt_core_readonly.py --upstream-src /path/to/pinned/upstream/src --account-id 12345678 --pipe-name qmt_gate_core --method get_market_data_ex --params-file data/bar-params.json --output data/bar-result.json
```

Without `--live`, this validates the command without connecting. Results stay
in ignored `data/`. `control_probe` additionally requires `--key-file`; the
key is never written into test results. No trading or historical preparation
is exposed by this read-only CLI.

The bundle deliberately does not read external Python or execute supplied
code. It requires a clean QMT session for core replacement. Offline tests
exercise the actual generated loader, native adapter construction, callbacks,
authorization and service dispatch with fake native I/O; these do not establish
that QMT permits the added standard-library authentication functions. Verify
the new deployment with queries and `control_probe` before financial use.

The first stable-core deployment has now passed live named-pipe identity and
nonfinancial HMAC checks, including refusal of a wrong key and a reused nonce.
External JSON queries returned account/position data, existing order and trade
records, closing ticks/five levels, prepared daily bars with `none` and `front`,
and closing minute bars after explicitly enabling native subscription. Initial
unsubscribed minute reads were empty; some returned minutes have zero volume,
so they do not all establish actual trading activity. The daily window did not
test a corporate-action boundary. The events pipe connected and an owned quote
subscription was removed cleanly; no new quote/trade frames were observed in
the post-close check. No new order, cancellation, history preparation or normal
strategy business ran during this validation. Financial dispatch and new
execution callbacks after this refactor remain unverified.

`src/qmt_bridge/core_broker.py` provides the external `.65` SDK `client.call`
facade for the central coordinator. It maps the narrow cash-stock SDK aliases
to canonical signed/read methods and preserves stable financial request IDs.
It does not connect, read a key, start business loops or migrate the normal
gateway. The existing coordinator still owns persistent intent and budgets.
The facade preserves three bridge settlement timeout/not-found responses as
uncertain exceptions rather than letting the SDK turn them into an explicit
negative cancellation acknowledgment. It never retries them. A cancellation
is complete only after authoritative terminal order and fill reconciliation.

The first post-refactor working-order test verified one native submission,
same-key suppression, and reconnection of only the controller's own RPC client.
Cancellation reached the native terminal request/response path, but remained
working in independent native queries; its closure has not passed. A separate
offline reproduction also found an inherited upstream settlement-watch cache
that can hide a fresher query. These are recorded as unresolved observations,
not evidence of a successful cancel or permission to send another test order.
