# Automatic context limits — 29–30 November 2026

This is an unreleased working-tree update to Smok 0.12.2. It supplements, and does
not rewrite, the earlier model audit and Python-startup follow-up. The repository
includes this report and the files it links to. The audit, screenshots, browser traces
and superseded runs are kept locally.

## Implemented behavior

- Automatic context discovery is the default. Reported model capacity, runtime
  allocation/configuration, requested context, working budget and output allowance
  remain distinct. Exact counts, sources, unknown values and manual ceilings are
  visible in the context panel, model picker and Settings.
- Ollama reads `/api/show` and `/api/ps` without generating or loading models. Native
  `/api/chat` sends `num_ctx` on every request. Local automatic growth is bounded at
  32,768 tokens or an already larger reported allocation/configuration, and never
  exceeds a known supported maximum. A large advertised maximum alone does not
  allocate that much memory. Explicit compatibility profiles remain supported.
- The installed Codex catalog distinguishes a 272,000-token default from an
  872,000-token allowed maximum for the available GPT-6/5.6 choices. Its 95% usable
  share yields an 828,400-token Smok working budget and an 872,000-token per-call
  request. This is installed CLI metadata, not a universal OpenAI API limit or proof
  of account entitlement. GPT-5.5 reports a different maximum.
- Claude Code's successful result supplies its runtime context window. Verified
  observations persist for 24 hours and are bound to the model route, account and
  CLI version. Cache failures remain nonfatal; changed identities stop before
  generation and require refreshed discovery.
- Hosted model-list metadata and supported Gemini/LM Studio supplementary endpoints
  supply reported limits. Ordinary OpenAI API model IDs do not establish capacity;
  unreported limits stay Unknown with an explicit fallback. No paid API inference
  was used for this update.
- Model switches retain conversation history. Smaller working windows compact at
  complete tool-exchange boundaries, adjusting the retained tail while preserving
  the latest request. Manual context preferences and original output preferences
  survive refreshes; derived metadata is not saved as an override.

## Most recent failed task

The inspected Opus chat failed with **“Native CLI returned an unexpected tool
result.”** Its last estimate was 40,882 input tokens plus 8,192 response tokens,
74.9% of the former 65,536-token working budget. No context overflow was recorded.
The second turn had read/listed files but had not run local models or modified the
project. The original rejected native frame is not available.

A single bounded subscription replay passed and reported a **1,000,000-token
runtime context window**. No returned tool was executed and the original journal
was unchanged. Parser hardening now reconciles delayed structured-result references
without allowing unknown/native actions through. The replay passed before this
hardening, so the exact historical cause remains unproven. See the
[investigation and evidence](native-protocol.md).

## Verification

The final full Python run passed **1,477 tests**, with three optional tests skipped.
All test files ran across three isolated pytest processes. Source/test fingerprints
were unchanged throughout the run. [Manifest](final-python/python-validation.json),
[shard 1](final-python/python-shard-1.log), [shard 2](final-python/python-shard-2.log),
[shard 3](final-python/python-shard-3.log). Ruff checks and formatting passed.

The final full browser suite passed **99 scenarios in 2.7 minutes**, with unchanged
source fingerprints. [Browser log](final-web/web-tests.log) and
[manifest](final-web/web-validation.json). Earlier failed runs remain preserved;
the final run includes the provider-save correction, a fresh owned-chat test setup,
and the delayed run-budget persistence regression. It ran against stable built
assets; no generation was performed by the browser fixture.

TypeScript and the production Mac build passed. The final bundle passed
[package checks](native-bundle.json), including real packaged Chromium, and
[shutdown/parent-death checks](native-lifecycle.json). The build log lists local
machine paths, so it is not published. Native UI inspection confirmed
the local model's capacity/request distinction and restored the original Opus chat
with a **1,000,000-token automatic working budget**, enabled composer, and retained
historical error. No new chat prompt was sent. [UI observations](native-ui.json).
Small live probes validate the request path and reported metadata, not full-window
stress performance or general model quality. Existing user sessions and the earlier
audit evidence are preserved.

| Live check | Result | Evidence |
| --- | --- | --- |
| Codex / GPT-6.1-Sol subscription | Exact marker; 872,000 raw context override accepted; 828,400 working budget; 5.669 s | [Probe](codex-context-probe.json) |
| Claude Opus subscription | Exact marker; 1,000,000 runtime window and 128,000 output maximum reported; 1.903 s; verified cache recovered by a fresh configuration | [Probe](claude-context-probe.json) |
| Gemma4 26B local | File-tool round trip passed in two calls; observed 8,192 allocation matched request; 8.696 s | [Local report](local-model-validation.md) |
| Qwen2.5 Coder 3B local | Observed 16,384 allocation matched request; initial and stronger-reminder attempts both returned text without the requested tool | [Preserved failure and follow-up](local-model-validation.json) |

All probes were bounded and used existing local/subscription connections. No paid
API inference, model download, global runtime change, or replayed user tool action
occurred. Probe scripts accompany their JSON reports. The Opus cache contains only
validated capacities and an opaque identity-bound key; user journals/settings were
unchanged by the probes.

The initial regressions also exposed provider-save serialization of runtime-only
fields, CLI resume rejecting newly added context fields, and rejected prompts
retaining a refreshed session configuration. Those integration issues were fixed.
Manual/output preferences now survive clamping and explicit CLI overrides; fresh
runtime facts remain separate from historical journal metadata.
Automatic local growth also restores the response allowance reduced for the smaller
allocation, within reported output limits. Recent exchanges are retained when the
request fits its hard window; a smaller window shortens the retained tail only when
needed. A run-budget save now waits for persisted values before closing its dialog.

## Practical limits

Discovery is bounded. Ollama inspects up to 32 model details per catalog refresh,
prioritizing the configured model, while retaining every installed tag and any
reported loaded allocation. Missing, timed-out or ambiguous metadata stays Unknown.
The local automatic ceiling is a conservative allocation policy, not a measurement
of free memory or the largest context your hardware can run. A manual ceiling can
request a larger supported allocation.

Compaction preserves whole tool exchanges. An individual exchange too large for a
selected small window can still require context removal or a larger working budget.
Subscription output allowances remain budgeting estimates, not hard generation
caps. The historical Claude failure's exact frame is unavailable; protocol hardening
and successful probes do not establish that every future response will succeed.

## Primary protocol sources

- [Ollama loaded models](https://docs.ollama.com/api/ps),
  [context length](https://docs.ollama.com/context-length), and
  [native chat](https://docs.ollama.com/api/chat).
- [Codex model metadata](https://github.com/openai/codex/blob/main/codex-rs/protocol/src/openai_models.rs)
  and [override clamping](https://github.com/openai/codex/blob/main/codex-rs/models-manager/src/model_info.rs).
- [Claude model configuration](https://code.claude.com/docs/en/model-config) and
  [structured-output protocol](https://code.claude.com/docs/en/agent-sdk/structured-outputs#recognize-the-structuredoutput-tool-call).
- [Gemini model metadata](https://aistudio.google.com/api-reference/models/list-models),
  [LM Studio models](https://lmstudio.ai/docs/developer/rest/list), and
  [OpenRouter model metadata](https://openrouter.ai/docs/api/api-reference/models/list-all-models-and-their-properties).
