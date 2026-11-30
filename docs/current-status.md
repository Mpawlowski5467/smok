# Current engineering status

Updated 30 November 2026. These changes are an unreleased working-tree update to
0.12.2. Historical phase reports retain their original runtime and results.

## Automatic model context limits — 30 November 2026

Smok discovers reported limits and separates model capacity, runtime allocation or
default, requested size, working budget and response allowance. Settings defaults
to Automatic; explicit manual preferences remain available. Unknown capacity stays
Unknown. Ollama requests `num_ctx` per call with bounded automatic growth; Codex uses
its installed catalog's supported override and usable percentage. Claude Code learns
the runtime window from validated results and restores verified account/version-bound
observations for up to 24 hours. Model switches retain complete tool exchanges and
compact history when needed. See [the guide](gui.md#automatic-context-limits).

The latest Opus task failed on an unexpected native tool result at 74.9% of the old
budget, without recorded context exhaustion. A bounded replay passed; defensive
protocol handling was strengthened, but the original offending frame is unavailable.
Opus now shows a verified 1,000,000-token working budget. A live Codex check accepted
872,000 requested tokens with 828,400 usable; local Gemma passed a tool round trip.
The small Qwen coding model honored its allocation but failed tool use twice.

Final validation: **1,477 Python tests passed, 3 skipped; 99 browser scenarios passed**.
Source fingerprints remained stable in both final runs. TypeScript, Ruff, builds,
native bundle/lifecycle checks and direct Mac UI verification passed. The app is open
on the original Opus task, with no new prompt sent. These small probes do not establish
full-window stress performance. [Report and evidence](context-limits-2026-11-29/README.md).

## Project home, chat management, and visual refresh — 29 November 2026

Smok now opens to a project welcome screen. Recent folders can be reopened, and a
short guide creates a new folder and `PROJECT.md` from the project's goal, audience,
type, and preferred stack. The project button now opens a pop-up over the workspace,
including the creation guide. Desktop projects switch within one window and retain
their views and drafts; browser projects switch in the current tab. Each project
keeps its independent server, so background work continues. The registry lives
outside repositories and preserves concurrent updates.

The workspace uses warm graphite panels, copper accents, and a dragon entrance for
new chats. Successful live replies have a small completion cue; reduced-motion
settings disable animation. Chat rows have local hover/focus previews and reversible
Trash with Undo and restore. Busy turns, background processes, and external journal
writers block deletion; no conversation files are erased.

Validation passed **1,073 Python tests** (three optional integrations skipped) and
**67 unique browser scenarios** across the full and final focused runs. The rebuilt
Mac app passed bundle/lifecycle checks. Native verification confirmed exactly one
window, project creation inside the popup, and preservation of the selected chat,
model, and unsent draft when switching back. No model request was submitted.

See [projects](projects.md), [chat management](sessions.md), and the latest
[validation log](validation.md#single-window-project-switcher-unreleased-0122-source).

## Shared chat across connected models — 29 November 2026

The **Active model** picker now switches local, API, and connected OpenAI/Anthropic
models inside the same Smok session. It preserves conversation history, drafts,
file pins, tool results, todos, and checkpoints. The ordinary composer, Plan/Build,
permissions, context, Workbench, review, share, and workflow controls remain available.
The separate account workspace and its run selector have been removed from the main
chat. Advanced native agent runs remain an explicit option in Connections.

Subscription inference uses the official, unmodified CLIs with built-in tools
disabled in an empty temporary directory. Structured tool requests return to Smok's
existing tool and approval loop. Account responses arrive after structured completion;
native token/output limits are estimates, and no USD subscription price is assumed.
Model listing still does not guarantee account entitlement. Provider ranking determines
the initial account choice; users can select another listed model in the same chat.

Validation passed **1,019 Python tests** (three optional integrations skipped) and
**45 unique browser scenarios**. Actual GPT-6.1 Sol and Claude Sonnet tool round trips
passed. Haiku's tool formatting failed safely; GPT-5.5 was unavailable to this account.
The rebuilt app passed bundle/lifecycle checks and is open on this project with
GPT-6.1 Sol selected in the regular chat. Workbench and Workspace tools were opened
successfully with account models selected.

See the [connection guide](connections.md#connected-subscriptions-in-smok-chats) and the latest
[validation log](validation.md#shared-account-chat-unreleased-0122-source).

## Initial unified model picker — 29 November 2026 (superseded above)

The main **Active model** picker now includes connected OpenAI and Anthropic
accounts, installed local models, configured API catalogs, and saved profiles.
Refresh discovers newly installed models without saving profiles or generating text.
Selecting an account model opens its native composer, output, approvals and stop
control in the main workspace. Each native message is a separate run; it does not
inherit Smok chat history, budgets or checkpoints. Existing native permission and
billing checks still apply. Model changes are locked while a run or switch is pending.

The [read-only inventory](models-local-inventory.json) found **12 installed Ollama
models**: ten chat models and two embedding models. All twelve appear; embeddings
are disabled for chat. Both accounts are signed in: the official Codex bundled
catalog supplies eight choices, and Claude Code supplies three aliases. The custom
Codex catalog is preserved; the fallback is used consistently for display and run
validation. Listing a model does not establish current account entitlement or a
successful generation. LM Studio was unavailable and no additional model caches
were found in the standard locations checked. See the [connection guide](connections.md).

Validation passed **956 Python tests** (two optional Chromium cases skipped) and
**43 unique browser scenarios** across the full suite and final targeted checks.
The rebuilt app passed [bundle](models-native-bundle.json) and
[lifecycle](models-native-lifecycle.json) checks. Both account selections were
verified in the native interface; Smok is open with GPT-6.1-Sol selected and no
prompt submitted. See [validation details](validation.md#unified-model-picker-unreleased-0122-source).

## Provider browser sign-in — 29 November 2026

Provider selection now starts the supported authorization path. OpenAI and Anthropic
use the installed official Codex and Claude Code login flows, with completion,
cancellation, expiry and recovery in the Connections dialog. Those accounts enable
native agent runs. OpenRouter uses direct PKCE authorization and OS credential
storage for Smok API chats. Other hosted presets open their official key console;
the API-key step remains explicit. See the [connection guide](connections.md).

Validation passed **938 Python tests** (two unrelated opt-in Chromium cases skipped),
**33 browser UI scenarios**, production builds, Ruff, local package checks, and
the final [native bundle](auth-native-bundle.json) and
[shutdown checks](auth-native-lifecycle.json). The 13 new browser scenarios use
simulated authorization; tests do not sign into real accounts or make paid model
requests. The rebuilt app is open on Model connections and detects the existing
Codex account. See [validation details](validation.md#provider-browser-sign-in-unreleased-0122-source).

## Workbench — 29 November 2026

The seventeen approved ideas now have initial workflows in Plan, Lab, Review, and
Handoff. [The feature guide](workbench.md) lists each workflow and its boundary:
durable tasks and recovery, scope and decisions, measured experiments, browser
evidence and annotations, project promises, outcome review, and reviewed model or
native-engine transfers. Textual undo remains a proposal; scope is guidance;
consumer checks cover explicitly registered project subdirectories.

Final validation passed **899 Python tests**, **20 browser UI scenarios**, and
**10 optional browser-lab checks**, including actual Chromium and frozen-mode cache
behavior. The six Workbench UI scenarios passed again after the final Codex field
validation. Two opt-in Chromium cases are skipped in the default full Python run
and passed in the explicit browser run. TypeScript, production builds, Ruff and
local package checks passed. See [validation](validation.md#workbench-unreleased-0122-source)
and [recorded evidence](workbench-validation.json).

The rebuilt native app passed [bundle and Workbench checks](workbench-native-bundle.json),
[repeated repository scans](workbench-native-scans.json), and
[shutdown/parent-death checks](workbench-native-lifecycle.json). The packaged browser
initially looked inside its bundle for Chromium; the corrected build uses the
installed cache unless explicitly overridden. These checks use disposable fixtures,
not paid model calls. This is a local ad-hoc-signed build, not a published release.

## Functional review fixes — 29 November 2026

- The desktop repository-scan crash was traced to Tree-sitter 0.26.0's point-reference
  memory corruption and fixed by requiring [0.26.1](https://github.com/tree-sitter/py-tree-sitter/releases/tag/v0.26.1).
  Long-source subprocess regression
  coverage and repeated packaged chat scans now exercise the path the earlier bundle
  checks missed. The desktop wrapper also offers restart after an unexpected server exit;
  [native UI checks](functionality-native-ui.json) confirmed a responsive prompt,
  workspace recovery, and acceptance notes preserved across the new port.
- Council candidate numbers match the displayed choices. First-action approvals are
  visible even without chat messages. Setup results scroll on small screens, and
  settings fields cannot accept edits while an earlier save is pending.
- Unrelated model/connection settings preserve each session's permission mode and
  selected primary model, including after GUI/CLI resume. Invalid image submissions
  fail before clearing the draft.
- Checkpoints include initialized submodules and nested Git repositories while
  preserving their Git metadata and ignore rules. Nonempty uninitialized submodules
  fail with an actionable message before edits begin.
- Acceptance notes are saved with the workspace, with revision checks for concurrent
  edits and a guarded import of old browser-local notes. Completed verification
  receipts survive restart and cover checkpointed shell writes and applied patches;
  isolated worker changes remain separately attributed. Command success still does not
  prove coverage of final file bytes.
- Real Docker validation passed workspace writes, protected metadata, read-only system
  files, disabled networking, and timeout cleanup. See [evidence](functionality-docker.json).
- Codex and Claude Code subscription runs passed real disposable-file reads. Codex
  read-only execution now ignores inherited command rules and user configuration;
  a separate actual write attempt was denied by its sandbox. Custom native model
  catalogs are labeled rather than treated as verified subscription defaults. See
  [native evidence](functionality-native-connections.json) and [permission limits](connections.md#native-permissions-and-retention).

The final full Python run passed 841 tests; all 14 browser scenarios passed. Hosted
model qualification, SSH, and physical microphone checks remain unverified.

The dated [validation log](validation.md) records final checks and remaining live
integration limits. The earlier sections below retain their original results.

## Delivered in this update

- File tools, search, and repository maps reject case aliases of protected Git and
  Smok metadata. Repository-map candidates prioritize focus and matching paths
  before the 500-file parsing limit.
- Session controls and sockets reject stale responses; drafts stay with their
  session. Separate local servers keep independent authentication cookies. Settings
  changes serialize with session actions and roll back failed writes.
- Checkpoints handle file, directory, and symlink transitions while protecting
  subsequent edits. Compaction measures original and candidate histories with the
  same image-aware estimator.
- Journals rotate bounded segments, deduplicate image blobs, and read older schema-2
  sessions. Archives are retained; there is no automatic disk-retention policy.
- Process-group cleanup includes descendants whose LSP leader has already exited.
  Remembered shell approvals bind to the backend, image, and network settings.
  Legacy unbound rules require renewed approval. Docker rejects external Git
  metadata rather than mounting it from outside the workspace.
- Native macOS reopening restores the hidden window; shutdown allows enough time
  for the server's graceful cleanup. Bundled-server checks exercise parent death
  and normal shutdown while a real background child is running.
- Changes and verification joins diffs, touched files, recorded commands, completion,
  checkpoint restore, and a browser-local acceptance checklist. Recorded command
  success is explicitly separate from proof that final file bytes were tested.
- Model settings distinguish hidden profiles and local overrides. Blank prices
  remain unknown. Secondary dialogs load separately.
- Setup supports an explicit generation and tool-use smoke check. Optional OS
  credential migration verifies readback before removing the legacy key file; no
  real user credentials were migrated during development.
- CI includes macOS Python tests and Rust compilation. Evaluation reports expose
  interrupted/retried attempts and their full budget; such samples cannot silently
  support a qualification recommendation.

See [setup](setup.md), [CLI](cli.md), [GUI](gui.md), and
[architecture](architecture.md) for usage and migration details.

## Validation and limits

The final regression run passed 712 Python tests and six browser scenarios. The dated
[validation log](validation.md) records automated checks, browser tests,
local model trials, and the native bundle checks for this update. Fresh repair,
feature, and refactoring fixtures have public tests, independent graders, reference
solutions, and deliberately faulty solutions that expose public-test blind spots.
The [fresh model results](engineering-model-results.md) were originally Qwen 4/6
and Gemma 5/6; a preserved post-run grader audit yields 5/6 for each. The original
combined qualification gate failed. The separate known byte-range regression
passed 3/3. No defaults were promoted, and two genuine validation failures remain
in the fresh-task evidence.

The project-setup workflow is an experimental, explicit plan/execute/replay CLI for
public Python and Node repositories. It does not establish general support for
arbitrary repositories, production services, or unattended setup.

## Remaining release gates

- Dragon-artwork provenance and redistribution permission, plus applicable
  dependency notices for public binary distribution. Source licensing was resolved
  in the later update below; artwork remains separate.
- Developer ID signing, hardened runtime, notarization, installers, package naming,
  and wider distribution.
- Live hosted-provider capability/quality measurements, billing and image behavior;
  actual OS credential migration on supported platforms; physical microphone use.
- Docker/SSH runtime integration and platform coverage beyond the local Apple
  Silicon machine. Linked Git worktrees require a standalone clone for Docker shell.
- Broader fresh-task qualification, interruption/resume model trials, long-duration
  storage/load measurements, and automatic verification of final source bytes in
  the everyday GUI workflow.

External agent backends, automatic escalation, queues, persistent project memory,
and richer behavioral previews remain conditional roadmap work. They are not
implemented or qualified by this reliability update.

## Later licensing update — 28 November 2026

The owner selected [Apache-2.0](../LICENSE) for Smok's original source code and
documentation. [NOTICE](../NOTICE) records the scope and attribution; Python
package metadata declares the license and includes both files. The supplied
dragon artwork, copies, and derived icons are excluded pending
[provenance and reuse permission](brand.md). This decision does not change the
frozen engineering results above or certify a public binary release.


## Later model-connections update — 28 November 2026

The **Connections** panel adds saved API models and separate runs through the
installed, official Codex and Claude Code tools. API presets include OpenAI,
Anthropic, Gemini, xAI, Mistral, DeepSeek, Moonshot/Kimi, Z.ai, OpenRouter,
Together, Fireworks, Groq, Cerebras, Ollama, local servers, and custom compatible
endpoints. Discovery does not generate tokens or certify a model's tool support.
OpenAI uses native Responses; `openai-chat` preserves Chat Completions access.
Provider-specific continuation data is retained privately for tool round trips.

Native runs default to read-only, have a time limit and cancellation, and cannot
overlap Smok chat actions or settings changes. Their costs are unknown and they
use native account limits rather than Smok chat budgets. Their history is volatile;
Smok journals and checkpoints do not capture those runs. Native task resume,
automatic escalation, and native-to-Smok history transfer are not implemented.

[Read-only native checks](connections-native-status.json) found both installed
subscription accounts authenticated and obtained Codex's model catalog. These
checks started no native task and generated no tokens. The [connections guide](connections.md)
explains sign-in, explicit Codex model selection, permissions, API billing, and
current limits. Hosted inference and native agent execution still need live
validation; the older engineering model trials above do not qualify these paths.

The later validation passed 806 tests in the final full run, 34 focused connection tests
after the final routing fix, and eight browser scenarios. The updated native app
passed bundle/lifecycle checks; its WebKit interface displayed both subscription
accounts. See the [dated validation log](validation.md).
