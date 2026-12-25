# Latest-session native protocol investigation

The latest non-empty Smok chat was `20261129T223305Z-a91180cb`, using the connected
Claude Opus subscription. Its first repository-architecture request completed.
The follow-up request for improvements, including local models, stopped at
**22:35:18 UTC on 29 November 2026** with:

> Native CLI returned an unexpected tool result.

The last reported context was **40,882 estimated input tokens**, with **8,192**
reserved for output, against Smok's old **65,536** working budget: **74.9%**.
No compaction or context-overflow error occurred. The second turn had completed
four read/list operations; it had not invoked local models, run shell commands,
or written project files. Tool output accounted for 31,097 estimated input tokens.

This is evidence of a native response-protocol failure, not proof that the model's
context window was exhausted. The original raw native stream was deliberately not
retained, so the exact rejected block and its ordering cannot be recovered.

## Bounded replay

One subscription-only replay used the saved conversation in memory, with rebuilt
transient instructions and repository context. It retained the original 8,192-token
output allowance and a 90-second deadline. Returned Smok tool requests were never
executed. It passed in **35.014 seconds**; the source journal's bytes were unchanged.
The result reported resolved model `claude-opus-5-5`, runtime `contextWindow`
**1,000,000**, and `maxOutputTokens` **128,000**. Those are runtime observations,
not hardcoded alias assumptions or a separate claim about advertised capacity.

The replay's StructuredOutput call and acknowledgement matched normally. It ran
before parser hardening, so passing is not evidence that hardening fixed the
historical failure. The replay was not byte-identical to the old native request,
and one pass does not establish reliability across every subsequent request.

Only event shapes, context counts and hashes are saved in
[native-protocol-replay.json](native-protocol-replay.json); no conversation text,
tool contents, returned answer or credentials are included.

## Hardening and verification

The parser now reconciles StructuredOutput result references after the complete
stream. This tolerates a result frame arriving before its matching partial or
completed call frame. It still requires every result to match an observed
StructuredOutput call, rejects other native actions and synthetic text, and
validates the final response and usage before exposing any Smok tool request.
Errors report a bounded block type or unmatched-reference count instead of native
contents or IDs.

This is defensive handling of a plausible ordering edge, not a proven explanation
of the historical failure. Anthropic documents StructuredOutput call/result pairs,
including validation retries, and instructs clients to use the final validated
result. [Official structured-output protocol](https://code.claude.com/docs/en/agent-sdk/structured-outputs#recognize-the-structuredoutput-tool-call)

The adapter also emits validated runtime context metadata only when the successful
final Claude result names one unambiguous model. Multi-model or malformed metadata
is ignored. **62 adapter tests passed**, covering ordered and delayed results,
partial frames, retries, duplicate acknowledgements, unmatched IDs, forbidden
actions, synthetic text, invalid usage/envelopes and context observations.
[Test log](native-adapter-tests.log)

Verified native context observations can also survive an app restart. A private
project cache stores only bounded capacities, known source labels, timestamps and
opaque keys bound by the configuration layer to the model route, current native
account identity and CLI version. Native authentication supplies an identity hash
only for an authenticated subscription with a reported account/user ID or email;
the raw identity is not returned to the GUI or stored in this cache. Unknown
identities and API connections remain memory-only.

Cache observations expire after 24 hours; the file is limited to 128 KiB and 200
entries. Corrupt, oversized, redirected, expired or unavailable data is a cache
miss. Writes use a nonblocking lock and atomic replacement, so cache failures do
not interrupt a model response. Fixtures cover restart recovery, identity changes,
expiry, corruption, numeric/source sanitization, bounds, file modes, symlinks and
lock contention. [Cache, identity, adapter and connection test log](native-context-tests.log)

Before a native model request with a bound context identity, preflight verifies
the current subscription identity and CLI version again. A mismatch stops before
generation with a refresh message, preventing an observation from being used or
recorded against a different account or CLI installation. An initial request with
no bound identity remains usable.

For Codex, the per-request `model_context_window` override is sent only when the
resolved metadata provides a valid positive requested capacity within a known
model maximum. It uses the raw requested window, rather than applying Codex's
usable-context percentage twice. Unknown or malformed capacity does not add an
override, and no global CLI configuration changes. Tests cover automatic and
manual budgets, validation bounds, both providers' preflight identity checks and
the absence of inference after a mismatch.

## Live Codex command acceptance

One tiny subscription request passed through the unmodified production adapter
using `codex-cli 0.162.0` and `gpt-6.1-sol`. Fresh account and bundled-catalog
metadata supplied a 272,000-token default, an 872,000-token maximum/request, and a
95% usable fraction: an 828,400-token Smok working budget. The CLI accepted the
per-request override and returned the exact requested marker in **5.669 seconds**.
Reported usage was **6,890 input tokens and 22 output tokens**. No tools were
returned or executed, and the temporary project was unchanged.

The request had a 60-second deadline and a 1,024-token Smok output reserve;
the native CLI does not expose a verified hard completion-token cap here. It used
the provider's default reasoning setting. This checks acceptance of the context
override on a tiny request; it does **not** stress-test a full 872,000-token input.
[Shape-only report](codex-context-probe.json), [execution log](codex-context-probe.log),
and [reproducible script](codex-context-probe.py) contain no private account fields,
conversation text, credentials or native stderr.

## Live Claude observation and restart recovery

A separate tiny Opus subscription request used the real project's configuration
and freshly verified Claude Code identity/version. The unmodified adapter ran in
its empty temporary workspace and returned the exact marker in **1.903 seconds**,
with **2,784 input tokens and 90 output tokens**. Its validated `model_context`
event reported resolved model `claude-opus-5-5`, runtime window **1,000,000** and
maximum output **128,000**.

The observation was passed through `Configuration.observe_context`, creating the
normal private project context cache and lock. A fresh Configuration instance did
not use the cache before identity validation; after binding the verified account
and CLI version, its runtime window and automatic working budget both resolved to
**1,000,000**. Prior cache entries were preserved; the source journal and GUI
settings were unchanged. No tool calls were returned or executed. This probe had
the same 60-second deadline and 1,024-token Smok reserve, without claiming a hard
provider completion cap or a full-window stress test.
[Shape-only report](claude-context-probe.json), [execution log](claude-context-probe.log),
and [reproducible script](claude-context-probe.py).
