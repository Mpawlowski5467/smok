# Architecture

## Project workflow evidence (0.10)

The separate Phase 10 suite adds multi-file repairs with immutable public tests and
independent graders. Its required shell commands are explicit in both the prompt and
approval policy. `evals.evidence.AttemptEvidence` records request/tool durations and
the file snapshots around each required command. The latest command must succeed
without changing that snapshot, and its hashes must match the final workspace.
Timing remains evaluation-side observation; the core event protocol is unchanged.
See [project workflow reliability](project-workflows.md).

## Setup and release checks (0.9)

`diagnostics` supplies the same report to `smok --doctor` and the authenticated
`POST /api/diagnostics` GUI route. Local checks read configuration through
`Configuration(load_keys=False)`, preserving process environment and workspace state.
Explicit model discovery uses a bounded GET against the configured endpoint, with
redirects disabled and response/error content excluded from reports. Catalog results
remain separate from generation and tool-support verification.

`gui.setup_check` adds an explicit `generate: true` API request and CLI
`--doctor --smoke-model` path. It runs the ordinary Agent with only `read_file` in a
disposable workspace, requiring a random fixture token in the final answer. The run
allows three requests, a 16,000-token budget, at most 512 output tokens per request,
and 45 seconds. It returns usage and generation/tool outcomes; it grants no project
mutation or shell access and makes no broader coding-quality claim.

The standalone `check_release.py` verifies version alignment and archive/source
parity; `check_desktop.py` exercises the bundled server in a disposable workspace.
Neither publishes artifacts. See [setup and local release checks](setup.md).

## Model tuning and evaluations (0.7)

`smok.tuning` defines lean/full prompt guidance, tool-set presets, and edit formats.
The registry resolves its active model configuration on every schema/prepare/execute
operation, so model routing cannot leave a stale tool policy. Model sets intersect
with Plan mode and worker restrictions. Exact edits restrict existing-file writes;
full-file profiles omit edit_file. Cost/context previews use the requested candidate's
prompt and schemas without changing the running agent.

The repository-local `evals` package loads validated fixtures and separate graders.
It runs profile/model matrices against fresh Git workspaces using the normal Agent,
Journal, Checkpoints, and shared RunBudget. Bounded isolated grader processes verify
behavior and a scope check detects unrelated changes. JSONL evidence, provider/estimate
usage, source/task/profile fingerprints, repeats, and paired outcomes feed atomic
JSON/Markdown reports. CI tests the graders against broken seeds and reference repairs;
live model runs stay explicit. See [evaluation and tuning](evaluation.md).
The Phase 13 holdout suite adds fair scheduling, streaming digests, and rectangular
rotation tasks with independent checks. Reports retain interrupted attempts, retries,
and whole-run consumption. Qualification treats an apparent advantage involving
interrupted or retried cases as exploratory; retries do not become independent repeats.

`smok` is the core; `smok.cli` and `smok.gui` are its terminal and local web clients.
The core has no Rich, prompt-toolkit, print, or input calls. FastAPI serializes the
same events and supplies an asynchronous approval callback; React renders the UI.
The Tauri host launches a bundled server and gives its native window the private launch link.

```mermaid
flowchart TD
  CLI[CLI: input, rendering, approvals] --> Agent[Bounded agent loop]
  Desktop[Tauri window and tray] --> GUI[React and Radix UI]
  GUI <-->|WebSocket events / HTTP actions| Server[Local FastAPI server]
  Server --> Agent
  Agent --> Models[Provider adapters]
  Models --> Anthropic[Anthropic Messages SSE]
  Models --> Compatible[OpenAI-compatible Chat Completions SSE]
  Agent --> Checkpoints[Shadow Git checkpoints and review]
  Agent --> Policy[Permission policy and saved rules]
  Agent --> Registry[Schema-validated tools and mode enforcement]
  Registry --> Files[Files and exact edits]
  Registry --> Search[Ripgrep]
  Registry --> Shell[Host or Docker shell]
  Registry --> LSP[Stdio language servers]
  Registry --> Instructions[Scoped AGENTS.md]
  Registry --> Outlines[Tree-sitter map and session todos]
  Registry --> Archives[Retained output store]
  Registry --> Extensions[Declarative extension runtime]
  Extensions --> Catalog[Skills, commands, plugins, recipes]
  Extensions --> Hooks[Before/after hooks through shell backend]
  Extensions --> MCP[Official MCP client: stdio and HTTP]
  MCP --> Browser[Playwright MCP]
  Extensions --> Web[DNS-pinned fetch and configured search]
  Extensions --> Review[Bounded Git diff collection]
  Agent --> Context[Context inspection, compaction, handoff]
  Agent --> Usage[Per-model usage and run budgets]
  Agent --> Journal[Durable JSONL state and resume lock]
  Agent --> Events[Serializable events]
  Events --> CLI
  Events --> Server
  Events --> Journal
```

## Conversation and streaming

`types.py` defines text, validated image, tool-call, and tool-result blocks. Arguments remain raw JSON
until schema validation so malformed calls can receive useful errors. Adapters emit
`text_delta`, `tool_call`, `usage`, and `stop`. The loop buffers tool fragments until
a complete response and withholds execution after stream failure or output truncation.

Each call gets one matching result slot before approval/execution begins, preserving
valid history on cancellation. Models can be switched between turns using shared
text/tool/image history. Images require an explicitly vision-enabled profile.
Signed thinking and provider-specific state are not portable. Checkpoint worker operations run off the event loop; cancellation waits for
the worker before releasing the workspace lock or finishing the snapshot.

## Tool execution

The registry validates schemas and plan/build mode before preparing any action, then
checks mode and approval again at execution. File writes check read hashes and scoped
instructions both before and after the approval wait. Atomic replacement preserves
file permissions and refuses stale contents. Exact edits count overlapping matches
as ambiguous. Ranged reads and writes allow UTF-8 files up to 16 MiB; outputs are bounded.
The registry retains long results and errors before returning a 12,000-character
preview and opaque output ID. `read_output` exposes a paginated archive capability,
without granting general `.smok` file access. Capture/storage limits remain explicit.

`PermissionPolicy` supports ask, auto-edit, and full-auto plus persistent rules.
Remembered file grants are literal paths, commands are literal shell strings, and
server grants are argv lists. Explicit command patterns compare a complete token
sequence and refuse shell operators/substitution. Settings and journals reject
symlinked metadata paths, and workspace tools reserve case aliases of `.git` and
`.smok`. Shell rules bind backend, image, and network configuration; legacy rules
without that scope require renewed approval. Prepared shell actions also reject a
changed execution scope. These are capability checks, not host OS isolation.

`secrets` keeps model-provider credentials out of processes that the model or a
project can start. Host `run_shell` commands, extension hooks, background jobs,
language servers, the Git commands Smok runs itself (checkpoints, worktrees, review,
and experiments), and the doctor's Python startup check start without any
environment variable named as a provider `api_key_env`: the bundled profiles, each
custom profile once it has been resolved, and keys saved in the GUI, plus
`SMOK_API_KEY` and `ANTHROPIC_AUTH_TOKEN`. Git is included because a repository's own
configuration can make it run programs, such as clean filters; the Python check is
included because an interpreter runs its environment's startup hooks. The filter
matches variable names only. Other variables, such as `GITHUB_TOKEN`, pass through,
and a provider key exported under a name that no profile declares is not recognized.
A project's own tests that need a provider key will not see it when Smok runs them.
A child project server starts from the environment as it was before Smok injected any
saved key, so one project's saved keys do not reach another project. Native CLIs
receive a fixed list of variables; when API billing is enabled, Codex additionally
receives only `OPENAI_API_KEY` and Claude Code only `ANTHROPIC_API_KEY` and
`ANTHROPIC_AUTH_TOKEN`. Deterministic tests cover shell commands, extension hooks,
background jobs, language servers, Smok's own Git commands, the doctor's Python
startup check, custom and saved key names, the child-server launch environment, and
native billing keys (`tests/test_secret_environment.py`,
`tests/test_team_robustness.py`, `tests/test_token_savings.py`). Other helper
processes still inherit the full environment: ripgrep, the Docker and SSH clients, and
the one-time creation of a project `.venv`. This removes keys from the child's
starting environment; it is not OS isolation, and a host command can still read any
file your user can read.

Plan mode filters mutation tools out of schemas and rejects guessed or previously
prepared mutation calls. LSP requests are read-only, but the approved server process
runs on the host and can have its own effects. The client rejects `workspace/applyEdit`.
Root and visited nested AGENTS.md files enter the system prompt with scope labels;
new/changed scoped guidance must be read before file edits.

## Checkpoints and self-check

`Checkpoints` uses a separate bare Git repository, index, and commit chain under
`.smok/checkpoints/`. It hashes workspace bytes directly, bypassing filters and hooks,
and never alters the real repository's HEAD/index. Repository ignore rules apply to
untracked files; global/system Git configuration is disabled for checkpoint commands.
Previously captured files remain tracked by the snapshot if ignore rules change.

A lock excludes overlapping Smok turns. Before/after manifests record contents,
symlinks, and full file modes. Undo preflights all changed paths before restoring any,
and attempts rollback if restoration fails. It refuses later conflicting changes,
symlink-parent redirects, and hard-crash turns without an end boundary. Limits and
scope exclusions are documented in the README; this is not a whole-machine rollback.

After related mutations reach a shell check, the core supplies actual snapshot
diffs, a bounded copy of the current user request, and recorded command outcomes.
Without a shell tool, review follows mutations immediately. If the model attempts
to finish before review, the draft completion is withheld until review runs.
The request remains available to review after history dropping or compaction. Full
and lean prompts share guidance to check constraints across affected entry points
and input sources, and to avoid todo bookkeeping for small repairs.
Further changes trigger another review; unchanged
signatures are deduplicated and iterations remain bounded. A final-response check also
detects edits made during generation and withholds an unreviewed completion.
`turn_finished` is held until review and final checkpoint finish. Command previews
list newest evidence first; persistent logs preserve the original order.
Without checkpoints, the fallback reviews only file-tool diffs. Review is model-based,
not independent verification. Deterministic eval checks remain separate.

Successful atomic writes retain the hash of their supplied contents as observed
file state. This allows consecutive edits without a redundant read while preserving
the current-bytes comparison at preparation and approval time. Hooks clear observed
hashes, as do context resets, successful compaction, and session resume. Compaction
appends a notice requiring fresh reads before edits; failed summaries retain the
original history and hashes. Automatic compaction skips its model call when even
an empty valid summary and notice could not shrink the retained conversation.
`context.edit_record` lists which files `write_file` and `edit_file` changed, and which they
never did, from the results in the summarized messages and any earlier summary. The model
reads it last, and the program adds it to the summary as a note, with an open to-do for each
file whose edits all failed. Edits that the user turned down are listed apart and are not
left to do. A model that summarizes may otherwise report a change that was only asked for.
Eval runs reuse the same enforced
`allowed_tools` intersection as workers, exposing only capabilities their approval
callback can authorize; profile presets cannot widen that restriction.

`reliability.within_deadline` applies a monotonic turn deadline while requesting events
from the core iterator. No timeout context remains active while a client renders a
yielded event. The outer routed turn owns one deadline across escalation and shadow
work. Expiry closes the source iterator and completes cancellation/checkpoint cleanup
before recording a `time_limit` outcome. Exact denied-action identities are retained
within a turn before consulting approval policy. An approver that waited in vain returns
`permissions.Unanswered`, which is false like a refusal, and `permission_resolved` then
carries `unanswered: true`. Nobody decided such an action, so it is not retained. The
interface's session waits in vain once: until a person does something in a page
(`POST /api/here`, an answer, or an action they start), it returns `Unanswered` without
asking, and the event also carries `asked: false`. See [reliability](reliability.md).

In 0.10, the iterator also scopes the active deadline through a context variable while
requesting each event. Nested routed work inherits the earliest deadline. Model system
context includes a fresh remaining-time hint in the runtime section, outside the stable
Anthropic cache block; the context variable is restored before
yielding to clients and is not serialized into session history. The hint changes no
approval, timer, or completion rule.

## Processes and LSP

`process.capture` drains bounded output, applies timeouts, and kills the process group
on completion or cancellation. The host shell uses `/bin/sh -c`. Docker shell commands
use an argv-based `docker run`, no automatic image pull, no network by default, a
workspace bind mount, protected metadata overlays, restricted privileges/resources,
and forced container removal during cleanup. Failure never falls back to the host.
Linked Git worktrees and external Git directories represented by a `.git` file are
rejected by Docker shell execution; a standalone clone keeps required metadata within
the workspace boundary. Symlinked metadata is rejected rather than mounted externally.

The LSP client implements bounded Content-Length frames, request IDs/timeouts,
configuration requests, full-text document synchronization, save notifications when
requested, and diagnostics/definition/reference requests. Input positions convert
Unicode character offsets to UTF-16. Versioned stale diagnostics are discarded;
unversioned reports are explicitly marked `version_verified: false`. Server disconnects
fail outstanding requests. Missing diagnostics are not treated as an error-free file.
Language servers are reused per configuration and shut down with the client.
Process-group cleanup also runs when a server's leader has already exited, so surviving
descendants do not escape cleanup solely because the parent crashed.

## Event contract

Events are `{"type": "...", "data": {...}}`; journals add UTC timestamps and begin
with `session_started` and `schema_version: 3`. Schema 2 sessions remain readable.
Current events include:

| Event | Purpose |
| --- | --- |
| `turn_started`, `model_started` | Prompt, mode, selected model, and iteration |
| `text_delta`, `usage` | Visible text and provider usage or reserved estimates |
| `tool_call`, `tool_result` | Call arguments, bounded result, and error flag |
| `diff` | Proposed file change, including automatically approved edits |
| `permission_requested`, `permission_resolved` | Displayed request and decision/source |
| `checkpoint_created`, `checkpoint_finished` | Turn snapshot ID and changed paths |
| `checkpoint_restored` | Successful undo and affected paths |
| `self_check_started` | Changed paths and recorded command outcomes |
| `mode_changed`, `permissions_changed` | Client-selected mode/policy |
| `context_usage`, `context_report` | Preflight count/source and estimated component shares |
| `context_pruned` | Older tool outputs cleared without a model request; count and before/after estimates |
| `compaction_started`, `compaction_finished`, `compaction_skipped` | Compaction and reduction evidence |
| `todos_updated`, `handoff_created`, `session_list` | Planning state, exported path, saved sessions |
| `cost_preview`, `usage_report`, `budget_exhausted` | Configured-price estimates, totals, and limits |
| `extension_report` | Catalog, server listing, or explicit connection result |
| `recipe_step_started`, `recipe_step_finished`, `recipe_stopped` | Workflow progress and stop boundary |
| `session_state`, `session_resumed` | Journal-only durable state and recovery boundary |
| `turn_time_limit` | Deadline explanation after partial-work and usage cleanup |
| `error`, `turn_finished` | Failure detail; complete, time_limit, iteration_limit, stalled, budget_limit, or error |

The core interface is an in-process async iterator. The GUI service owns turn tasks
independently of a browser connection, subscribes to both iterator and team events,
and assigns random approval IDs. Reconnecting clients get a snapshot and pending
requests. Bounded queues resynchronize slow clients. Events are numbered, and a snapshot
gives the number of its last one, so that a client lists none of them twice. CLI journals
can be watched without acquiring their exclusive writer lock. Network events include
`snapshot`, `metadata`, `approval_pending`, `approval_closed`, `idle`, and
`history_restored`.
Owned views carry a monotonic revision to reject stale browser responses. Watchers
subscribe to live events if another tab acquires the session; journal watchers compare
file revision data so segment rotation cannot hide an update with the same record count.

The server binds only 127.0.0.1. A per-launch fragment token bootstraps an HttpOnly,
SameSite cookie with an origin-specific name. Host and Origin checks apply to
HTTP/WebSocket requests; there is no wildcard CORS, external script loading, or native
shell/file IPC grant. Read-only
share capabilities expose frozen, reviewed text projections, never live session APIs.
Configuration edits validate replacement models/extensions before writing, reject
stale browser revisions, and serialize with session lifecycle and actions. Failed writes
attempt rollback and report incomplete recovery. Model source/override metadata and
hidden model names keep selector visibility separate from profile deletion.

Optional `gui.credentials` storage accepts explicit migration to supported OS-backed
keyring implementations. Project-scoped entries are verified by readback before the
legacy local key file is cleared. Once enabled, reads and updates use the pinned OS
backend without plaintext fallback. No secret values are returned to the browser.

The verification endpoint reports the latest live action's file-tool diffs, recorded
commands, completion, and checkpoint. It does not bind checks to final file hashes,
so `final_bytes_verified` remains false. Shell, external, and worker modifications can
be missing from that diff; historical receipts are unavailable. Browser-local acceptance
checklists are user assertions and remain separate from recorded execution evidence.

Images are decoded and format/dimension/size checked before entering history.
Adapters emit native base64 image blocks; local estimates account for pixels rather
than base64 prose. Text compaction, oracle handoffs, and replay omit image bytes with
an explicit marker. Read-only shadow runs are skipped for new image input. PNG/JPEG/
WebP data is retained as private blobs referenced by journal records; it is excluded
from share projections.

## Extension boundary

`extensions.catalog` discovers bounded declarative files under `.smok-extensions`.
It rejects redirected paths, invalid metadata, duplicate names, and reserved commands.
Plugins namespace their contributions; skills expose metadata until explicitly loaded.
`extensions.runtime` owns the catalog, MCP connections, and web settings. Reload builds
a validated set before disconnecting the previous one; failed validation preserves
the old set. No extension Python module is imported into the agent process.

The registry prepares the action and matching hooks together. An exact approval
fingerprint binds arguments, hook commands, backend, and relevant MCP configuration/
schema. File-only approval cannot authorize a newly discovered hook. Hooks receive
bounded JSON on stdin and run through the selected shell backend; after-hook errors
preserve the original action outcome. Plan mode suspends hooks and enforces a local
MCP read-only list independently of server annotations. File-read hashes are cleared
after hooks because they can change arbitrary files.

MCP uses the official SDK in an owning task for each persistent connection. The client
does not enable server-requested sampling, elicitation, automatic OAuth, or automatic
action retries. Disconnects/timeouts require explicit reconnection. Supported media
is saved as bounded artifacts; text and structured data use normal output retention.
The host/remote MCP trust boundary is separate from Docker shell isolation.

Web connections use a custom `httpcore` network backend: resolve once, validate all
addresses, connect to a numeric address, retain the original hostname for TLS. Redirects,
timeouts, content types, and body sizes are bounded; search headers never follow a
redirect. HTML extraction runs no JavaScript. Browser automation comes through MCP.

`extensions.workflows` composes ordinary `Agent.run` streams for commands, recipes,
and reviews. Recipes stop on tool errors/denials and share run budgets. Review uses
plan mode and restores the previous mode on completion or cancellation. The diff
collector disables Git external drivers/textconv, excludes metadata, and handles
staged/unstaged/untracked and merge-base branch scopes. It collects evidence; defect
identification and severity remain model judgments. See [extensions](extensions.md).

## Context, persistence, and budgets

`models.context_limits` parses bounded provider facts separately from allocation
policy. GUI discovery attaches route-matched metadata; session opening, model
switching and idle action preflight resolve it again. Native CLI results can emit
validated `model_context` events. Only the current main-chat model updates its
observation cache; worker observations cannot replace the primary model's budget.
The private cache binds capacities to a verified account/CLI identity and expires
after 24 hours. Native preflight rejects a changed identity before inference.
Ollama's native adapter sends its chosen `num_ctx`; Codex requests the supported raw
window while Smok reserves the catalog's usable percentage. Unknown capacities
remain unknown. Runtime facts never become saved manual profile overrides.

`Context` partitions history at complete tool exchanges. Pins are fresh file content
and remain in the system prompt. The repository outline and todo list are not part of
the system prompt: `Context.volatile` sends them after the conversation on each task
request, next to the remaining-time hint, and they are never written to saved history.
The system prompt therefore no longer changes when the outline or todos change. The
purpose is to keep the request prefix identical between requests, which a provider
prompt cache or a local model's KV cache needs in order to reuse the conversation.
The context X-ray still reports system, schema, history, tool output, summary, map,
pin, and todo shares.

When the estimated input plus the output allowance exceeds `compact_at` of the working
limit, the loop first calls `Context.prune`, which makes no model request. In exchanges
older than the last `keep_recent` groups, each tool result over 1,500 characters is
replaced by its first 300 characters, a note with the original length, and a
`read_output` reference to the full text. The loop emits `context_pruned` with the
number of cleared results and the before/after estimates. The next read of a file whose
`read_file` result was cleared returns the content again. An edit of it requires that
fresh read, unless a later read of the file is still in the conversation. A summary
request is spent only when nothing is left to clear and the context is still over the
threshold.

A model response made only of read-only lookups (`read_file`, `list_dir`, `grep`,
`glob`, `read_output`, `repo_map`) runs them concurrently and returns the results in
call order. A response containing any other tool, an approval request, or a matching
hook runs sequentially as before, so a read after a write observes that write.
Re-reading a file range that was already returned, while the file bytes and its read
record are unchanged, returns a one-line "unchanged" note in place of the content.
The note still satisfies read-before-edit. It is never given twice running for one range:
asked for the same range again, `read_file` returns the content, because a model that
does not go by the note otherwise repeats the call until the step limit. Compaction,
pruning of that read, context drops, undo, a write, and resume all cause the next read to
return the content.
A read that stops before the end of the file ends with the lines left and the offset
to continue from, and so does the note for such a range. Lines are numbered from 1; an
offset of 0 is read as 1 instead of being rejected. An offset past the last line returns
a one-line explanation with no lines; it is not recorded as a read and never gets the
note.

`Repeats` (`src/smok/repeats.py`) ends a turn in which the model does not get away from a
call that can bring nothing: a lookup, a refused edit or write, or a call that was not
allowed. It counts equal calls, once per reply, and starts over after an applied edit.
Lookups also start over after a command or any other tool, after compaction, and when the
result says something new. After five, or after three when one model call is left, that
call is used for an answer. The request carries a message that names the call, the count,
a change that was refused, and the files that were edited in the turn; it is not saved,
and tool calls in the reply are not run. The turn ends as `stalled`, with the `id` of the
last such call in `call` and the count in `times`. Change review is left out, and required
checks are reported as interrupted. A team with another model to hand over to uses its own
`stall_threshold` instead.

The four behaviors before this one are covered by scripted-model tests
(`tests/test_phase12_runtime.py`, `tests/test_context_pruning.py`,
`tests/test_parallel_reads.py`, `tests/test_token_savings.py`), repeats by
`tests/test_repeats.py`.

One of them has also been measured against a live local server. On 30 November 2026,
`scripts/measure_prefix_cache.py` sent Smok's real system prompt, tool schemas, and
serialized messages to Ollama and timed the request that immediately follows a todo
update, three unique repeats per layout, with the server's cache already warm:

| Model | Prompt tokens | Old layout, prompt evaluation | New layout, prompt evaluation |
| --- | ---: | ---: | ---: |
| `qwen2.5-coder:3b` | 8,165 | 6.17 s (5.70–6.74) | 0.15 s (0.15–0.16) |
| `gemma4:26b` | 9,482 | 8.09 s (7.18–8.16) | 0.25 s (0.24–1.30) |

Values are medians with the observed range; the raw runs are in
[evidence](evidence/prefix-cache-gemma4-26b.json) and
[evidence](evidence/prefix-cache-qwen2.5-coder-3b.json). This is one machine, one
synthetic conversation of about 8–9 thousand tokens, and two models; it measures the
server's reported prompt evaluation, not answer quality or a whole task.

Task completion was compared the same day on `ollama/qwen3.6:27b-mlx` with the profile
in `examples/models/phase13-local-validation.yaml`: the current source against a copy
with these four behaviors switched off, on the 13 tasks of the `phase10`, `phase12`,
and `phase13` suites.

| Run | Current source | Copy with the behaviors off |
| --- | ---: | ---: |
| All 13 tasks, three rounds | 27 of 39 | 33 of 39 |
| Replication, the three `phase13` tasks, eight rounds | 11 of 24 | 12 of 24 |
| `streaming-digests` alone | 11 of 20 | 8 of 20 |
| Total | 49 of 83 | 53 of 83 |

The total difference is −4.8 points (95% interval −20 to +10; Fisher exact p = 0.63).
The first run's gap came from two tasks and did not repeat in fresh samples of them.
This rules out a large drop in completion, not a modest one. It tested only the outline
placement and concurrent reads: no case produced an "unchanged" note, one produced a
pruning step, and none changed the todos or the outline, so no caching gain was
expected. One behavior did change: with the outline after the conversation, the model
read the listed files more often, including an empty `__init__.py` in 72 of 83 cases
against 28 of 83. Wall time varied too much between identical blocks to compare. The
later two runs were chosen after seeing the first, and this is one model on one
machine. Per-case results and the patch that defines the copy are in
[evidence](evidence/loop-changes-ab-qwen3.6-27b-mlx.json).

Clearing old tool output and the "unchanged" note were measured on 26 December 2026 in
long sessions on `ollama/gemma4:26b`: the current source against a copy with those two
behaviors switched off, which goes straight to a summary. A session is one conversation
of ten prompts. Each prompt is a ticket against a six-module project of about 1,260
lines and is graded when it ends by a check the model never sees. Gemma ran with its
tested settings except for a 32,768-token working context, half the tested size, so
that the threshold was reached within ten prompts. There were two ticket orders and two
sessions of each per arm, run in pairs.

| Four sessions, 40 prompts per arm | Current source | Copy with both off |
| --- | ---: | ---: |
| Prompts whose ticket passed when the prompt ended | 37 | 28 |
| Tickets passing at the end of the session | 38 | 24 |
| Tickets that had passed and were broken later | 0 | 5 |
| Sessions that ended with the project's tests passing | 3 of 4 | 0 of 4 |
| Prompts that ended normally | 33 | 25 |
| Model requests | 332 | 417 |
| Clearing steps | 40 | 0 |
| Summaries | 10 | 46 |
| Minutes | 61 | 87 |
| Prompt tokens not served from the cache | 1.57 million | 2.48 million |
| Output tokens | 58,164 | 90,689 |

The current source had more tickets passing at the end in all four pairs, and passed
more prompts in three with one tie. The arms were level over the first six prompts, 23
of 24 each, and apart over the last four, 14 of 16 against 5 of 16. The first clearing
step or summary came at the third or fourth prompt of every session. A summary discards
the file content and the read records, so the model reads the files again: 83% of the
file content the copy read was a range it had already been given, against 52% for the
current source. Summary requests took 18 of the copy's 87 minutes. In two sessions the
copy overwrote a whole module within 81 seconds of a summary; one of those writes
replaced a 240-line module with 43 lines and broke four tickets that had passed.

Clearing has a cost of its own. The first request after a clearing step evaluated a
median of 10,129 prompt tokens that the cache could not serve and took 12.7 seconds,
against 3,283 tokens and 6.6 seconds for an ordinary request. The "unchanged" note was
returned 29 times and kept about 214,000 characters of repeated file content out of the
context, but it did not free a model that was stuck: after 13 of those notes the next
request asked again for a range it already had and received another note. The size
estimate that triggers clearing ran a median of 1.20 times the model's own token count
over 688 requests, so clearing began at about 69% of the working context, not 80%.
Gemma did not read the package's `__init__.py` in any session, so the extra reads seen
with Qwen did not appear here; the outline placement was the same in both arms.

This is four sessions per arm on one model, one machine, and one project. A sign test on
four pairs cannot give a two-sided p below 0.125. Fisher exact tests on prompts give
p = 0.02 for prompts passed and p = 0.0003 for tickets at the end, but prompts within a
session are not independent. The two behaviors were switched off together, so their
separate effects are not known. With the tested 65,536-token context the threshold comes
later and both fire less often. Other work ran on the machine, so the minutes are
approximate. The project, the tickets, the patch that defines the copy, and results for
every prompt are in [evidence](evidence/long-session-ab-gemma4-26b.json).

A change to the note was then tried and reverted; most of it came back later that day,
as described below. With it a range got the note once: a repeated request returned the
text, and so did the next read of a file after an edit of it failed to match. Four more
sessions, with only that change, showed no benefit. Notes no longer followed one
another, as the change guaranteed, but the loops continued as repeated full reads: file
content read again in full rose from about 310,000 to about 400,000 characters. 29 of 40
prompts passed, against 37 of 40 for the current source earlier that day. The note did
not cause the eleven failures. Eight of them began with the project's tests already
failing from an earlier prompt. The three that started those runs were a module
overwritten after a summary, an edit refused six times after a clearing step because the
model never read the file again, and a read repeated 24 times with an offset of 0, which
the tool rejects. The two sets of sessions were hours apart and not interleaved. They
also show that four sessions understate how much sessions differ: this arm clears old
output exactly as the current source does and still had one session with 4 of 10. See
[evidence](evidence/long-session-note-change-gemma4-26b.json).

The one-time note was brought back because of what happened in the app. In a task run
there with `gemma4:26b`, all four follow-up messages that met the note asked for the
same file until the 12-step limit and changed nothing. One of them was replayed. With
the note given every time, 4 of 4 continuations spent all 12 steps on that read. With
the note given once, 9 of 9 received the text at the second request and 8 of 9 made the
right change; the ninth wrote a failing test and stopped. The version in use is narrower
than the one tried first: a failed edit does not make the next read return the text, and
the note does not say that asking again will. It has not been run in long sessions, so
the extra re-reading measured above may apply to it. The replays cover one message in
one small project and are not kept as an evidence file.

Two changes to `read_file` came out of those failures and were kept. A read that stops
before the end of the file ends with the lines left and the offset to continue from, and
an offset of 0 is read as line 1. They ran in a second round of twelve sessions: four
slots, each one ticket order run once with the current source, once with the read
change, and once with a third arm described below. With the change, the read after a
partial read began at exactly the next line 15 times out of 39. Without it that never
happened: 0 of 99 partial reads in this round and 0 of 47 in the first. Requests for the
same range again fell from 23 of 52 to 8 of 39, "unchanged" notes from 133 to 32, and
model requests from 455 to 310. No read was rejected for its offset, against 12. No
session with the change sent an offset of 0, so only unit tests cover that half. It
passed 34 of 40 prompts against 20 of 40 for the current source in the same slots.

The pass counts say less than they appear to. The third arm added a refusal for
whole-file writes that cut a long file, but no session in it called `write_file`, so its
added code never ran: in what the harness did, its four sessions are four more with the
current source. They passed 32 of 40. Two sets of sessions without the read change, in
the same four slots, gave 20 and 32 of 40, and the current source had passed 37 of 40
that morning. A session's count turns on one or two early events, such as a module
overwritten or a read repeated until the request limit, and four sessions do not average
them out. This applies to the first comparison above as well. Its direction is supported
by what the copy did, 46 summaries against 10 with the files read again after each, but
38 of 40 was a high draw: over all eight of its sessions the current source has 58 of 80
tickets passing at the end, and the copy was not run in the second round. What the
second round does establish is the read behavior, which is counted per read and not per
session. The write guard was not exercised by this round. See
[evidence](evidence/long-session-read-change-gemma4-26b.json).

One more answer was corrected afterwards. A read that asked for lines past the end of
the file returned an empty range under a heading such as "showing 900-285", was recorded
as a read, and got the "unchanged" note when repeated. Five such reads occurred in one
session without the read change, and one began a run of repeats that used every request
of a prompt. Such a read now gets a one-line explanation and is not recorded. Replayed
at the two recorded moments, four times each, the explanation was followed by another
request past the end in 3 of 8 continuations against 5 of 8, and by 7 such reads against
11. It did not get either prompt done: no continuation passed with either answer. Every
one of their 100 edits failed to match, because the model had copied the space that
follows the `|` after the line number into every line of the text to replace. That
mistake accounts for all 17 unmatched edits of that session and was found in none of the
other 23. See [evidence](evidence/long-session-read-past-end-gemma4-26b.json).

`edit_file` now names that mistake. When the text to replace would match once with one
leading space removed from every line, the refusal says so and points at the separator,
in place of "found no matches. Include more context." It was replayed from the first
such edit in each of that session's three prompts, four times with each text. With the
old text no continuation applied an edit: all 86 further edits carried the extra space,
all twelve continuations ended at the request limit, and none passed. With the new text
11 of 12 applied an edit, the very next one in 9. 9 of 12 passed the prompt's hidden
check, and 16 of 24 tickets seen were passing at the end of the prompt against 0 of 24.
The text did not always work: one continuation repeated the mistake eight more times and
never applied an edit. The three moments come from one conversation, and the mistake was
found in one of 24 sessions that day, so this shows that the text helps when the mistake
happens, not how often it does. See
[evidence](evidence/long-session-edit-message-gemma4-26b.json).

The same space can end up on the empty lines alone. In a trial of the app on 2026-12-27,
`gemma4:26b` sent `README.md` back with one space on every empty line, and 14 edits were
refused for that, 13 of them in one task. The refusal now names this mistake too. That
task was continued from the first such edit of two of its messages, and from the read
just before each, three times each. With the old text 4 of 12 continuations ended with
the sentence added and no stray spaces; in 2 the model sent the same text until the step
limit, and in 6 it wrote the whole file with those spaces in it. With the new text it
was 12 of 12, 4 of them by writing the whole file. After the second message, whose
conversation already held refused edits, it still took two or three refusals. Showing an
empty line as `2 |`, without the space, was tried and dropped: the model then left the
empty line out, and 2 of 3 continuations from the first message ended at the step limit.
This is one task with one model.

Any other `old_text` that is close to a place in the file gets an answer that names that
place and up to four differences: lines it leaves out, lines the file does not have, a
line that reads otherwise, or one that starts with another number of spaces
(`src/smok/tools/edit_hints.py`). If the change from `old_text` to `new_text` can be made
at that place with at most four edits of whole lines, each found exactly once in the file,
the answer holds them as ready arguments. Smok does not apply them itself. The model sends
them, and they are checked and approved like any other edit. Files over 5,000 lines and
edits over 400 are not compared.

In the fifth trial of the app, on 2026-12-27, 65 edits were refused, for 12 different
mistakes: the model kept sending the same text. Five of those moments were continued with
`gemma4:26b`, twice each for up to four replies. With the new answer an edit was applied in
7 of 10 and right in 5; with "Include more context" it was 1 and 1. When one small edit was
offered the model sent it in 4 of 4, when three or four were offered it was right in 1 of 4.
Asking for those one after another was tried for up to seven replies and made no difference:
4 of 6, against 3 of 6 for all at once. The code in the first comparison also told the model
that it had sent the same edit before, which this version does not. This is one project and
one model.

`edit_file` also says what its own earlier edit put in place of the text it is asked
for. Of the 126 edits that found no match in the 24 sessions recorded that day, 54 asked
for text that an earlier edit in the same prompt had replaced, or repeated an edit
already applied, in 21 prompts of 16 sessions. The workspace now remembers the last
eight edits applied to each file. When the text asked for is what one of them replaced,
the refusal quotes what stands there now and asks for the edit again with that text, or
says that the same edit is already applied. It was replayed from the first such edit of
18 prompts. A first version quoted the text only up to 2,000 characters and otherwise
pointed to its lines. It did not meet the comparison fixed beforehand: the next edit of
that file was applied in 10 of 36 continuations against 7 of 36, and the prompt passed
in 15 against 16. Pointed to the lines, the model read the file and then often sent its
old text again. With the limit at 8,000 characters, about one default read, and three
continuations with each text, the next edit of that file was applied in 20 of 54 against
5 of 54, and the prompt's hidden check passed in 27 against 22. The comparison asked for
more of the first and at least as many of the second; the difference in passes alone
could be chance (Fisher exact p = 0.44). The old text was sent again 24 times against
152, and the continuations used 380 model requests against 455. The gain is where the
text is quoted: 20 of 42 against 3 of 42. Where the answer says the edit is already
applied, at four of the 18 moments, 1 of 12 continuations passed against 3 of 12, and 2
of 20 against 5 of 20 over both replays. That is too few to tell either way, and it does
not show that this answer helps. Six edits that used the quoted text were refused all
the same, because pruning had dropped the file's read from the conversation and an edit
then needs a fresh one. The limit was chosen knowing the blocks at these same moments
and has not been tried on other sessions. See
[evidence](evidence/long-session-edit-after-edit-gemma4-26b.json).

The guard was then tested where it applies. The sessions recorded that day hold six
whole-file writes that cut a module to under half its lines, for example 296 lines to
42. Each was replayed: the conversation and the files were restored as they stood just
before the model's reply, the recorded reply was played back, and the model continued
the prompt, three times with the guard and three times without. With the guard the
write was refused once in all 18 continuations. It was never sent again, and no second
cutting write followed. The next step was an edit in 12, of which 9 did not match the
file's text. The file ended the prompt at least as long as before in 17 of 18
continuations. Without the guard it ended shorter in all 18, by 1 to 254 lines, because
the model usually wrote the file out again from what it remembered. The prompt's hidden
check passed in 10 of 18 continuations against 5 of 18 (Fisher exact p = 0.18, and
continuations of one write are not independent). The guard did worse at one of the six
writes, 1 of 3 against 3 of 3: after the refusal the model read the file, received the
"unchanged" note seven to nine times in a row, and ran out of requests. These are
moments chosen because the write happened there, from
four sessions, and only the rest of one prompt was continued. How often the guard fires
in ordinary use is not measured; in four full sessions it did not fire at all. The guard
is adopted: `write_file` refuses, once, a call that would cut a file of 40 lines or more
to under half, and applies the same call if it is sent again. See
[evidence](evidence/long-session-write-guard-gemma4-26b.json).

The Anthropic cache-hit rate and the time saved by concurrent reads have not been
measured with a live model.

Compaction uses a separate tool-free model request and validates a bounded structured
summary before committing it. Failed, truncated, nonreducing, or tool-bearing summaries
leave history intact. Already compacted prefixes alone are never repeatedly summarized.
Large histories can be folded incrementally after switching to a smaller working limit.
Handoff folds a copy of history and exports editable JSON without replacing the session.

The journal saves state before action execution, after each tool result, after model
usage accounting, and at turn boundaries. Tool-result placeholders make interrupted
snapshots serializable in both provider formats. Resume never replays calls, restores
read hashes, or imports approval grants. `flock` prevents concurrent use of a session;
fsynced state boundaries and partial-tail recovery handle interrupted writes. Records
have a 16 MiB limit. Schema 3 stores image data once under
`.smok/session-images/<sha256>.txt` and validates hashes when hydrating references;
legacy inline image records remain readable. At 256 MiB the active journal rotates
to a numbered archive and a new active segment containing the header and current
state, preserving session identity and locking. All prior segments and image blobs
are retained; total disk usage is not capped by rotation. GUI history uses a bounded
recent window, while replay requires the complete archive sequence. Metadata symlinks
are rejected throughout.
Archive headers and complete tails are checked before replay. A state-size preflight
reserves accounting headroom before generation; oversized prompts are rejected
before history and turn budgets change. Context removal can recover an oversized
in-memory history without spending another model request.

Usage accounting separates provider-reported totals from estimates and tracks each
model across switches. Anthropic input totals include uncached, cache-read, and
cache-creation tokens exactly once. Budget preflight reserves estimated input and the
output allowance; missing final usage reserves the same amount. Compaction, handoff,
and review all use this request path and its call/token/dollar limits. Per-invocation
budgets remain separate from persisted session totals. Dollar amounts require current
explicit prices; local inference is zero API cost. Preflight is not a billing guarantee.

## Protocol references

HTTP transport uses `httpx` and a small SSE parser. API keys are resolved from the
environment at request time. OpenAI uses the stateless Responses API with
`max_output_tokens`; `openai-chat` retains Chat Completions with
`max_completion_tokens`. Other compatible routes default to `max_tokens`.
Anthropic cumulative usage is emitted once per request.

Provider-specific continuation material stays private, bound to its exact model
selector and endpoint. It can persist in local journal state for resume, but does not
appear in GUI transcripts, shares, or cross-model handoffs. Compaction and changes
to the tool/system context can prevent a provider from reusing reasoning or cache.

`connections` hosts separate official-CLI tasks. `gui.connections` exposes authenticated
setup, model discovery, sign-in, polling, approvals, and cancellation. A shared busy
guard prevents Smok chat actions or settings changes from overlapping a native run.
These runs have native permission rules and unknown costs; they do not reuse Smok
chat budgets, checkpoints, or durable session journals. See [connections](connections.md).

- [OpenAI Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)
- [OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling)
- [Anthropic streaming](https://platform.claude.com/docs/en/build-with-claude/streaming)
- [Anthropic token counting](https://platform.claude.com/docs/en/build-with-claude/token-counting)
- [Anthropic prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)
- [Python Tree-sitter bindings](https://github.com/tree-sitter/py-tree-sitter)
- [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)
- [Language Server Protocol 3.17](https://microsoft.github.io/language-server-protocol/specifications/lsp/3.17/specification/)
- [Docker run options](https://docs.docker.com/reference/cli/docker/container/run/)
- [Official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)
- [Playwright MCP](https://github.com/microsoft/playwright-mcp)
- [Brave Search API](https://api-dashboard.search.brave.com/api-reference/web/search/post)

Provider fixtures are synthetic protocol examples, not recordings of live frontier
requests. The optional Python LSP integration test runs a real installed server.

## Teamwork

`team.coordinator.Team` wraps ordinary user turns and attaches the delegate/oracle/
remote tools. It selects mode/role profiles and creates restricted child registries
without nested delegation or executable extensions. Each child has fresh messages,
read grants, output storage, and optional journal. Only bounded summaries/artifact
references enter the parent tool result. Child progress, proposed diffs, and approval
requests flow through the coordinator's event callback; full child exchanges remain
in their journals. Clients should attach that callback alongside consuming `Agent.run`.

`RunBudget.reserve` books token/cost allowances without an intervening await; settlement
removes the reservation and records actual or conservative estimated usage. Every role
shares that budget and a request cap. Child usage also records into the parent session
ledger. A child cannot reset the parent budget or grant itself tools. Approval callbacks
are serialized, and denial prevents automatic escalation.

`team.worktrees` captures private snapshot commits with a temporary index, pins them
under `refs/smok/snapshots`, and creates detached worktrees for independent edits.
The main HEAD/index remain unchanged. Git hooks/filters are disabled for capture and
checkout. `team.lab` validates council candidates, constrains judge selection to eligible
results, accepts explicitly reviewed patches with baseline/conflict checks, and replays
recorded user tasks from initial snapshots. Retained reports expose interrupted runs.

`team.jobs` drains background process output into bounded rings and owns process-group/
container cleanup. `team.remote` sends a validated snapshot and bounded allocation over
SSH to a disposable Docker-shell worker; the response is data and a patch, never an
instruction to apply changes. Unknown remote usage retains the allocated charge.

New events include `task_started`, `replay_snapshot`, `model_routed`, `escalation`,
`worker_started`, `worker_finished`, `shadow_started`, `shadow_finished`, `council_started`,
`council_finished`, `replay_started`, `replay_finished`, `candidate_accepted`, and
`team_report`. Internal attempts are labeled in `turn_started`; only user tasks feed
replay. See [teamwork](teamwork.md) for exact limits and protocol behavior.
