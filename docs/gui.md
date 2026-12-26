# Smok GUI and desktop

For API providers, and to sign in to Codex or Claude Code, open **Settings → Accounts and
keys**.
See the [model connections guide](connections.md) for setup and billing details.

Smok provides a local browser app and a Tauri macOS wrapper. The React client
uses accessible Radix/shadcn component patterns, the supplied dragon artwork, and
the same core events and approval policy as the CLI.

![An edit waiting for approval, with its changes in the Review panel](screenshots/approval-desktop.png)

The browser checks also capture the [desktop welcome screen](screenshots/workspace-desktop.png)
and [mobile layout](screenshots/workspace-mobile.png).

## Start the app

```sh
uv sync --locked --dev --extra lsp
uv run smok --gui --model ollama/qwen3.6:27b-mlx
# Choose a different workspace, or print the launch link without opening a browser:
uv run smok --gui -C /path/to/project --no-browser --port 8765
```

The tested local model is an existing installation on this machine; choose your own
installed model name. Smok does not download models. `smok-gui` without a workspace
opens the project welcome screen; `smok --gui` opens the current directory.
`--port 0` chooses an available port. The Python wheel already contains
the built frontend; Node is needed only when changing the frontend or rebuilding it.

For a first task, choose **Check setup** on the welcome screen or open **Settings →
Setup**. Opening it runs the local checks, which inspect dependencies, configuration, and
credential presence. **Check**, beside **Connection to the model**, requests a model list
with the configured credentials; it does not generate tokens or verify tool support.
**Test it**, beside **Model answers and can use tools**, sends a
small task in a disposable workspace and verifies a file-read round trip. For direct
API models it allows three requests, a 16,000-token budget, an output allowance of
512 tokens per request, and 45 seconds; hosted API charges may apply. Connected
subscription models use up to three Smok model calls within the deadline, but CLI
internal retries and token/output estimates are not provider hard caps. They consume
subscription allowance. See [setup guidance](setup.md).

Open the **exact launch link**, including its fragment token. The app exchanges it
for a browser-session cookie and removes the token from the address bar. Cookie names
are scoped to the server origin so separate local instances can stay connected. Only
127.0.0.1 is supported; binding to the LAN or using a reverse proxy is not supported.
A restart creates a new launch token. No cloud service is needed for the interface.

The native build is at:

```text
desktop/src-tauri/target/release/bundle/macos/Smok.app
```

Open it to see **Projects**, with recent folders and a guided new-project setup.
The guide asks about the name, location, goal, audience, and preferred technology,
then saves a project brief in a new folder. The app bundles Python, the
server, and the frontend. Git and ripgrep must still be installed on the computer;
Homebrew's standard bin locations are included in the native server's PATH. The tray
menu offers **Show Smok**, **Projects**, and **Quit Smok**. The project button opens a pop-up for
switching, opening, or creating projects in the same window. Each project retains
its chat and draft while its independent server keeps background work running.
Closing the window hides it; quitting stops all project servers, turns, and background
processes and releases session locks. Quit signals each server's process group, allows
about three seconds in total for a clean stop, and then force-kills whatever remains;
this timing has not yet been verified in a rebuilt app. Each server also monitors the native parent
process and shuts down if it disappears. See [projects](projects.md) for switching
in the current browser tab, recent-project storage, and recovery. This local build is ad-hoc signed, not notarized for
external distribution. Apple Silicon macOS is the verified native target.

## Chat, approvals, and sessions

- Choose **Plan** for investigation or **Build** for changes. Core enforcement stays
  in place even when a client sends a guessed or stale action.
- In **Build**, select **Checks** in the composer to require up to eight shell
  commands for this message. Enter one command per line, such as `npm test`.
  **Clear** removes the list. The model sees these commands and must request
  them through normal approvals. Keep secrets out of the list. Queued messages,
  Retry and Edit and branch keep their own checks. A new prompt starts without them.
- Choose a model in the toolbar. **Active model** includes connected OpenAI/Anthropic
  accounts, installed local models, configured API catalogs, and saved profiles.
  Use **Refresh models** after installing models or changing a connection.
  Embedding models remain visible but cannot be selected for chat. Every chat model
  uses the same composer and conversation. Switching between local, API, and connected
  subscription models retains history, draft text, context, tools, permissions,
  checkpoints, tasks, and notes. Account model responses appear after each
  structured call completes; they do not stream individual tokens.
  Models, endpoints, vision capability, context/output limits, and configured prices
  are editable in **Settings → Models**.
- When the current model's settings turn tools off, a notice above the message box names
  them. **Use all tools** saves **Tool set** `full` for that model in this project and
  applies it to open chats; its other settings stay the same. It waits while a turn is
  running. Dismissing the notice hides it for that model until the app reopens. See
  [the default model](cli.md#default-model) for why Gemma starts this way.
- **Advanced** under a model also holds **Instructions from Smok** (prompt style),
  **Tool set** and **Edits** (edit format). See
  [evaluation and tuning](evaluation.md) for their behavior and measured comparisons.
- **Thinking** sets the reasoning effort of compatible models. **The model’s usual
  amount** leaves server behavior unchanged; choose another value only when the model
  supports it. The [local workflow guide](project-workflows.md#reasoning-control-for-the-local-model)
  documents the tested `none` option and its quality/completion measurements.
- **Temperature** and **Top-p** are optional for compatible models. Empty fields use
  endpoint defaults; zero remains an explicit value. These settings are recorded in
  evaluation profiles. See the
  [sampling audit](phase12-parser-resolution.md#sampling-audit).
- Submit text with Enter; Shift+Enter adds a line. Command/Ctrl+Enter creates a new
  session, and Command/Ctrl+, opens Settings. Turns continue when a browser reloads
  or disconnects. **Stop turn** cancels the active work and settles reserved usage.
- **+** beside the message box adds an image or mentions a file, and opens the bigger ways
  to get something done: compare two models, get a second opinion, run an experiment, or
  hand off to Codex or Claude Code. Each opens a page over the chat; see
  [tasks, comparisons, experiments and hand-offs](workbench.md).
- A question from Smok appears above the message box once its turn is over. Answer it,
  or choose **Not now** and find it later under **Tasks and notes** in the sidebar.
- Escape stops the running turn when no dialog or menu is open. In Settings and on the
  pages over the chat it goes back to the chat instead. Command/Ctrl+K opens
  a command palette with the existing actions (new chat, stop, plan/build mode,
  each section of Settings, each page, compact context, focus the composer, recent chats).
- While a turn is running you can submit one follow-up. It waits as a chip above the
  composer and is sent when the turn finishes normally; after an error, a stop, or a
  pending approval it stays queued with **Send now** and a cancel button.
- Typing `@` in the composer suggests workspace files (ignore rules apply) and inserts
  the chosen path as plain text. It does not pin the file.
- Error and interrupted-turn notices offer **Retry**, which resends the last prompt,
  and **Change model**. A past message offers **Edit and branch**, which branches at
  the previous checkpoint of that chat and puts the prompt back in the composer.
- Tool calls expand to show arguments, outputs, diffs, and approval results; the row
  shows the file path or command, and code blocks have syntax highlighting and a copy
  button.
- A request for permission appears in a card above the message box and stays there
  until you answer it, however far you scroll. For a file change the choices are
  **Accept change**, **Always allow this file**, and **Turn it down**; for a command,
  **Run it**, **Always allow this command**, and **Don’t run it**. The buttons start
  working a moment after a new request appears, so a double click cannot answer the
  next one. Saved rules and auto-edit/full-auto modes can approve changes without
  another prompt.
- The proposed edits are in the **Review** panel, under **Changes**. When there are two
  or more separate edits, each has a checkbox and only the ticked ones are written. The
  model is told which were applied and must re-read the file before editing it again. A
  diff longer than 100,000 characters is reviewed as one piece.
- **Load earlier messages** fetches a longer window of the chat (1,200, then 3,600,
  then 6,000 events). The search box in the chat list also searches message text
  across this project's chats, excluding Trash and tool output, and says when the
  scan stopped early.
- Always allow saves the core's exact action/file scope, including hook/server context
  where applicable. Shell grants also bind backend, image, and network settings;
  legacy unscoped shell rules need renewed approval. Approvals use unique live request
  IDs; stale IDs cannot grant a later action. Pending approvals survive reconnects and
  deny after ten minutes.
- The session list includes CLI journals. Selecting a session watches it without
  acquiring the CLI's writer lock. **Resume here** succeeds only after the other
  owner releases it. Use **Release session** in the header to keep history while
  releasing GUI ownership and stopping that session's background processes.
- Hover or focus a chat for a short local preview. Its Trash button removes it from
  the list; **Undo** or **Trash → Restore** brings it back with history intact. Busy
  chats and external writers are protected. See [chat previews and Trash](sessions.md).
- The activity card below the current response shows model, tool, approval, and
  connection states with elapsed time. Expand **Details** for the observed action
  timeline and provider-shared reasoning notes. Compatible endpoints and Ollama can
  expose plaintext reasoning; Responses models can expose summaries when a supported
  reasoning effort is configured. Connected CLI models show their observed activity
  without a reasoning stream. Notes remain separate from the answer and shared
  transcripts; encrypted continuation data and signatures are never displayed.
- The dragon breathes during active work, tilts while awaiting your decision, and
  bounces on successful live completion. Tool rows show running and finished states,
  and the current streamed answer has a small cursor. New chats, panels, buttons,
  and model switches have brief transitions. Saved history, stopped
  turns, and errors do not replay completion animations. Motion follows the system's
  reduced-motion preference.

Up to 12 sessions can be open in one server, with one active GUI action per workspace.
There can be separate active workspaces for branches. Shared checkpoint locks also
protect against overlapping Smok turns in other processes. A browser displays the
latest 400 coalesced events from a bounded history window. Schema 3 journals rotate
their active file at 256 MiB and retain all archived segments; repeated image data is
stored once under `.smok/session-images/`. Preserve the archives and image blobs
together. Rotation keeps the session resumable but does not limit total retained disk
usage. Schema 2 sessions remain readable and upgrade when written.

![Model settings with explicit temperature and top-p](screenshots/settings-tuning.png)

*Captured with the deterministic browser test model. The shown values verify saved
controls; they are not a model-quality recommendation.*

## Automatic context limits

**How much it can read at once**, in **Settings → Models**, shows the budget Smok uses,
including its response allowance. It is found automatically unless you type a size.
Expand **Context limits and sources** in **Review → Context**, the model picker, or
Settings to inspect exact token counts and their sources. Model capacity, last reported
allocation, CLI default context, requested size, and the working budget are separate
values. **Unknown** means the connection has not reported that fact; a fallback is never
presented as a verified model maximum.

Ollama uses reported model metadata and loaded allocation, then sends `num_ctx` with
each native chat request. Automatic mode grows small allocations when needed, up to
32,768 tokens or an already larger reported allocation/configuration, bounded by
the known model maximum. It does not reserve a huge advertised window by default.
Type a size there to request a larger local budget when your hardware permits.
Explicit OpenAI-compatible profiles cannot apply Ollama's native per-call setting.

Codex uses the installed official catalog's maximum and usable percentage, with a
per-call override; its default window is displayed separately. Claude Code reports
its actual runtime window after a successful response. Verified subscription
observations survive restart for up to 24 hours, bound to the model, account and CLI
version. Other provider/local-server limits are used when their metadata endpoints
report them. Discovery itself does not generate text.

Manual settings remain supported and are capped by known limits. Existing explicit
window overrides remain manual until you empty the field. Switching models retains
the chat and recomputes its budget; compaction preserves complete tool exchanges and
the latest request. Token estimates and subscription output allowances remain
estimates, not provider-side hard output caps.

## Context, work, and checkpoints

The right panel shows estimated token shares, pinned files, history groups, routing,
checkpoints, session totals, and configured-price previews. Preflight counts are
labeled separately from estimates. Costs with missing prices remain visibly incomplete;
local inference is $0 **API** cost, excluding hardware/electricity. Run budgets include
worker calls and preserve consumption when their limits change.

Connected Codex and Claude subscription models use the official unmodified CLI as
the model transport. Smok sends the public conversation and tool results, excluding
private provider continuation state. Built-in CLI tools are disabled in an empty
temporary directory; structured tool requests return to Smok's ordinary approval,
tool, checkpoint, and journal flow. The CLI may retry internally. Token budgets and
output allowances remain estimates for these routes, and no Smok USD price is
available. API-authenticated native CLIs do not silently replace subscription access;
use a provider API connection for API billing. The advanced **Native agent runs**
panel remains a separate workflow with its own permissions and transient output.

**Set run budget** also offers an optional **Turn time limit in seconds**. It covers
routing, approval waits, and active work. Expiry retains completed edits, checkpoints,
and usage and marks the turn incomplete. The limit is saved with the session; reopen
the dialog to change it or leave it blank to clear it. See [reliability](reliability.md).

Pin a relative file path to retain its fresh contents. Drop a pin or a complete
history group to remove it from the model context. **Compact context** uses the core's
validated summary workflow. Vision bytes are not included in text summaries; an explicit
marker tells the next turn to ask for the image again when necessary.
Compaction clears earlier file-read records and adds a notice requiring fresh
`read_file` calls before editing existing files. Saved summaries do not grant edits.

**Restore** returns files to the end of a completed checkpoint. It checks later file
changes first and records the restoration as a new checkpoint, so it can be undone.
Background processes in the same GUI workspace must be stopped first. Changes made
outside Smok can prevent automatic restoration.

**Review**, at the top right, opens a panel beside the chat. In windows wider than
1,000 pixels it appears by itself once a chat has messages; in smaller ones it lies
over the chat until you close it. It has three tabs:

- **Changes** shows an edit that is waiting for you, then the files the latest task
  changed, **Undo latest changes…**, worker workspaces, and earlier checkpoints with
  **Restore** and **Branch**.
- **Checks** shows whether the required checks still hold for the files as they are
  now, the recorded commands, and your acceptance checklist.
- **Context** shows the working context, pinned files, model routing, and usage.

Checkpoint comparisons include shell-written files and applied worker patches within
the checkpoint's capture limits. Isolated worker changes have their own workspace labels; they do not imply that a
patch was applied to your project. The latest completed receipt is saved with the
workspace and remains available after restarting or resuming a session. Older
sessions may have no saved receipt.

For a prompt with **Checks**, the transcript shows each result at the time of the
turn. **Review → Checks** compares the latest receipt against the files now: when the
panel opens, when a turn ends, when you return to the window, and when you choose
**Compare with the files now**. **Ask Smok to run it again** starts a new turn with the
same checks. Smok uses the latest exact foreground attempt for each command. A
missing, failed or stale check can prompt one more attempt within the same budget.
A denial, unavailable comparison or running background job blocks a passing result.
Unresolved checks leave the task open for review. See the
[status definitions and scan limits](cli.md#required-checks).

Matching observations cannot establish test coverage or account for external
effects, ignored dependencies or changes reverted between observations.
**Your acceptance checklist** and **Remaining work** are user assessments saved per
session under `.smok/gui/acceptance`, independent of the browser port. Concurrent
edits are checked before saving. If notes from an older version are visible in the
current browser, the panel imports them only into a never-saved checklist and removes
the browser copy only after the workspace save succeeds.
Browser notes from an inaccessible old origin cannot be recovered automatically.
Acceptance notes are not automated validation or shared transcript data.

**Branch** exports a completed checkpoint and its saved conversation state into
`.smok/branches/<id>`. The branch has its own files, sessions, and checkpoints. It does
not change the source workspace or its real Git HEAD/index. This is an independent
folder, not a Git branch; it does not copy ignored dependencies or external effects,
and it has no automatic merge-back. Branch lineage and session mapping persist.

**Tools** exposes review, compaction, handoff, skill/recipe/custom-command parameters,
MCP connection, extension reload, delegate, replay, and background commands. Comparing
models (a council), using one of the versions, and asking for a second opinion (the oracle)
are under **+** beside the message box. Core approvals still apply. Team configuration
continues to use the Phase 5 settings described in [teamwork](teamwork.md). The left
panel shows worker progress, saved team runs, and background jobs. **Output** reads
a bounded page of process output; **Refresh latest output** reads the current tail.
The versions of a comparison are lettered in the order the models were chosen.
Approvals appear even when the workflow is the first action in an empty session.

## Settings and credentials

Settings is a page of its own, opened from the sidebar or with Command/Ctrl+,. The chat
stays as it was underneath, and a running turn continues. **Back to chat** or Escape
returns to it. The page has five sections:

| Section | What it holds |
| --- | --- |
| Models | Every model Smok found, the one new tasks use, and each model's own settings |
| Accounts and keys | Codex, Claude Code and OpenRouter sign-in, API keys, your own servers, and [tasks inside the official apps](connections.md#advanced-native-run-permissions-and-retention) |
| Permissions | When Smok asks, what is always allowed, and whether commands run in Docker |
| Tools | Web search and MCP servers |
| Setup | The [setup checks](setup.md) and the project's Python |

There is no Save button. A choice saves when you make it, and typed text when you press
Enter or leave the field; Escape brings the saved text back. Changes are saved one at a
time, in order. While a turn is running the page says that the change waits, and saves it
when the turn ends, also after you go back to the chat. Closing Smok before then drops
it. A value that cannot be saved stays in its field with the reason. Things with several
parts, such as a new MCP server or a key, have their own button.

An MCP server is a local executable with one argument per line, or a Streamable HTTP
URL. Environment variable names and read-only tool lists are separate fields. HTTP
header values refer to environment variables. Saving never starts a server; a task asks
for a connection when it needs one, and the Tools menu can connect one by hand. **Turn
off** keeps a server's settings and stops offering it, as `"enabled": false` does in
`.smok/settings.json`. Web search is on once its key is saved, and **Turn off** removes
the key.

**Don’t ask**, the mode in which edits and commands run without approval, takes a second
click, and so does removing a key, a server or a model. A change made on older settings is made again
on the newest ones, so two open windows do not undo each other. Updates serialize with
session actions and lifecycle changes; replacements are validated before configuration
is committed. A failed write attempts to restore the previous files and reports any
incomplete restoration. Connected MCP and language servers stay connected unless a
change affects them; saving a key restarts them. Saving a connection or unrelated
setting preserves the session's permission mode and primary model; changing the project
permission default explicitly updates the active sessions in that project. The active
model's plan/build mode and the per-session permission selector remain explicit
controls. Docker must already be available and its image installed; there is no
automatic pull or host fallback. MCP processes still run on the host. Docker shell
commands reject linked Git worktrees and external Git directory pointers; use a
standalone clone. The server does not mount external Git metadata automatically.

Model preferences are saved in `.smok/gui.json`; ordinary permissions and MCP
configuration remain in `.smok/settings.json`. The CLI reads these GUI model defaults
and profiles as well. Explicit `--model`, `--config`, and `--base-url` remain available.
**Hide** removes a model from selectors without deleting its source profile. **Reset**
removes the changes made in the app and returns to the bundled or config-file profile;
a model that exists only in the app has **Remove** instead. The model for new tasks
cannot be hidden.

Keys entered in the UI are stored in `.smok/gui-keys.json` with mode 0600 and private
parent directories. They are excluded from workspace tools and Git/checkpoint snapshots.
This default is a private local file, **not encrypted storage**. To enable optional
OS storage in a source environment, run `uv sync --extra credentials` and launch with
`uv run --extra credentials smok --gui`. Then choose **Move saved keys there**, under
**Your system’s key store is safer** in **Accounts and keys**. The operation accepts
supported OS-backed keyring implementations, scopes entries to this project, verifies
every value by reading it back, and only then clears the local key file. Future
saves/removals use the OS store. It does not silently migrate existing keys or fall back
to a plaintext backend when the OS store is missing or locked. Failure preserves the
local file until migration can finish; incomplete rollback is reported for inspection.

The API returns only configured/saved status. Environment keys also work. Removing
a saved key restores any environment value present before it was loaded. Settings changes
apply between turns; model-profile and key changes also apply to subsequent CLI starts.

## Images and voice

Attach or drop up to four still PNG/JPEG/WebP files, at most 2 MiB each, 4096 pixels
per dimension and 16 megapixels. Retained image context is capped at 6 MiB. The server
validates decoded bytes and media type, rejects animations and URL/path inputs, and
preserves image references and private image blobs with the journal. Enable **Vision
input** only on a compatible model profile. Both Anthropic and OpenAI-compatible
adapters send native image blocks.
A text-only profile refuses image history before a model request.

Image estimates use pixels rather than base64 length; they are not provider-specific
billing formulas. Text handoffs and oracle evidence omit image bytes with a marker.
New image input skips text-only shadow comparisons. Images are not silently forwarded
to delegated text-only workers or reconstructed by session replay.

**Voice input** starts only after the user chooses **Start dictation**. Speech
recognition fills the composer and never submits automatically. The browser may use
an online speech service; the UI discloses this before starting. Support and microphone
permission vary by browser/webview. If unavailable, use the operating system's dictation
shortcut. Smok's server receives the submitted text, not raw microphone audio. Browser
event handling is tested with a speech fixture; physical microphone transcription and
provider vision interpretation remain manual runtime checks.

## Browser journeys

**Try it in a browser**, under **+ → Run an experiment**, runs an explicit sequence of `click`, `fill`,
`press`, and `expect_text` actions against a local application you have already
started. Select one loopback URL, or two URLs to exercise the same sequence in
separate fresh browser contexts. Each action needs one unambiguous selector.
Results include visible text, viewport screenshots, action results, a text diff for
two pages, and an editable Python test using `BASE_URL`. Captures also include up to
150 visible elements with selectors and bounds for screenshot annotations, plus
bounded console and page errors. A page's `data-source` or `data-file` attribute is
an unverified hint; it is not proof that a particular repository file rendered it.

This first version executes a reviewed sequence; it does not passively record your
normal browser, synchronize arbitrary manual interactions, or start application
servers. A successful journey shows only the behavior it exercised. Generated tests
need review and do not prove they detect regressions until checked against a broken
variant. Optional installation steps are in [setup](setup.md#optional-browser-lab).

Each run follows the session's approval policy. It uses no existing browser profile
or cookies and rejects the active Smok server as a target. HTTP resources and
redirects must stay on the selected origin; WebSockets and service workers are
blocked. This can prevent applications that require external assets or streaming
connections from working in the experiment. Password-field recording is rejected.
Only capture applications whose visible project data you intend to retain in the
local run evidence. Other private fields and screenshots are not automatically
redacted.

Journeys are limited to 20 actions, 120 seconds overall, a 1280×720 viewport and
bounded output. Comparing two URLs repeats the sequence from a new context for
each; it does not compare two revisions unless you start those revisions separately.

## Read-only sharing

**Share session → Preview transcript** shows the exact text projection before a link
is created. Tool calls/outputs are optional. Images, settings, pins, permission grants,
and artifact URLs are omitted; configured key values are redacted. Review other project
secrets yourself—automatic redaction is not a general secret detector. The server checks
that the preview digest still matches before creating the immutable snapshot.

Links use random read-only capabilities, expire after seven days, and can be revoked
in the share dialog. They grant no session actions, files, tools, or settings access.
Links work on this computer while its local server runs; they are not public hosting.
The port must match the active server. A new native launch may use another port;
reopen Share to obtain current links. Starting another authenticated browser tab does
not make a shared page editable.

## Development and checks

```sh
npm ci --prefix web
npm --prefix web run build
npm --prefix web run check
npm --prefix web run lint
npm --prefix web run test:unit
npm --prefix web test
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

Browser tests start a disposable server with a deterministic model, never a paid API.
They cover the visible diff lines, reconnect, always-allow rules, pinning, settings,
sharing/revocation, branching, mobile layout, image attachment, and dictation text flow.
On macOS they use installed Chrome; set `SMOK_BROWSER` to another executable, or use
Playwright's bundled Chromium on Linux. No user browser profile is used.

A live, restricted fixture check is available:

```sh
uv run python evals/phase6.py --model ollama/qwen3.6:27b-mlx --allow-tools
```

Build the native app on macOS with Rust, Xcode command-line tools, Node, and Python:

```sh
uv sync --locked --dev --group desktop
npm ci --prefix web
npm ci --prefix desktop
uv run --group desktop python scripts/build_desktop.py
uv run python scripts/check_desktop.py
```

To include optional OS credential storage in the native app, use
`uv sync --locked --dev --group desktop --extra credentials`, then build with
`uv run --group desktop --extra credentials python scripts/build_desktop.py`.
The build collects keyring backends and metadata when the extra is installed; builds
without it still work and report OS credential migration as unavailable.

The script builds the frontend into `src/smok/gui/static`, freezes the server with
PyInstaller, and bundles the matching target-triple sidecar with Tauri. The macOS
configuration uses an ad-hoc signing identity, and the script verifies the complete
bundle signature. It includes the source LICENSE and NOTICE in the app resources. This local build keeps hardened runtime disabled so the one-file
Python sidecar can load its extracted libraries; a release signing configuration must
handle those libraries before enabling hardened runtime and notarization.
Developer ID signing, notarization, package naming, artwork permissions, and
package distribution remain release work. These build commands create local artifacts;
they do not publish a package, deploy a service, or upload a desktop installer.

`scripts/check_desktop.py` verifies the built app in a temporary workspace, including
offline setup checks, authentication, assets, saved deadlines, and clean shutdown.
`scripts/check_release.py` checks wheel/source-archive contents and version alignment
after `uv build`; CI runs it after compiling the frontend. See [local release checks](setup.md#verify-a-local-build).

References: [FastAPI WebSockets](https://fastapi.tiangolo.com/advanced/websockets/),
[shadcn Vite setup](https://ui.shadcn.com/docs/installation/vite),
[Tauri sidecars](https://v2.tauri.app/develop/sidecar/),
[Tauri tray](https://v2.tauri.app/learn/system-tray/),
[OpenAI image inputs](https://developers.openai.com/api/docs/guides/images-vision),
[Anthropic vision](https://platform.claude.com/docs/en/build-with-claude/vision).
