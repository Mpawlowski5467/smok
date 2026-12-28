# Smok GUI and desktop

For API providers, and to sign in to Codex or Claude Code, open **Settings → Accounts and
keys**.
See the [model connections guide](connections.md) for setup and billing details.

Smok provides a local browser app and a Tauri macOS wrapper. The React client
uses accessible Radix/shadcn component patterns, the supplied dragon artwork, and
the same core events and approval policy as the CLI.

![An edit waiting for approval, with its changes in the Review panel](screenshots/approval-desktop.png)

The browser checks also capture a [new task](screenshots/workspace-desktop.png)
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
opens the start page; `smok --gui` opens the current directory.
`--port 0` chooses an available port. The Python wheel already contains
the built frontend; Node is needed only when changing the frontend or rebuilding it.

For a first task, choose **See setup** on the start page or open **Settings →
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
A restart creates a new launch token; its link can be opened in the same tab. No cloud
service is needed for the interface.

The native build is at:

```text
desktop/src-tauri/target/release/bundle/macos/Smok.app
```

Open it to see the start page, with recent folders and a guided new-project setup.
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

## Tasks, approvals, and sessions

The window has three parts: your tasks on the left, the conversation in the middle, and
**Review** on the right. On a phone they are three tabs at the bottom: **Tasks**,
**Conversation** and **Review**. Colors follow the light or dark setting of your computer.

### The task list

Every conversation is a task. Its state is one short phrase, the same in the list and at
the top of the conversation, and the list is grouped by what matters first:

| Group | States |
| --- | --- |
| Needs you | **Waiting for you**, **Has a question for you**, **Versions to pick from** |
| Working | **Working** |
| Not finished | **Not finished**, **Change turned down**, **Stopped**, **Ended with an error**, **Check not passed** |
| Not started | **Not started** |
| Done | **Checked**, **Answered**, **Done, not checked**, **Check out of date**, **Undone** |

- **Checked** means that every required check passed and that the project's files are
  still the ones it passed on. When a file changes afterwards the task says **Check out of
  date**. A task that changed files without a required check is **Done, not checked**, also
  when the model says it is finished. When the model ran a test itself and it succeeded on
  the files as they are now, the result names that command and offers **Make it a check**.
  It also says so when that command is a check you set earlier in the task, or one the
  project keeps.
- The state is about the whole task, not only its last message. After a question that
  changed nothing, and after an undo, the task goes back to what its earlier messages
  showed, compared again with the files as they are now. It says **Undone** when none of
  its changes are left. Tasks from before this was added show it from their next message.
- The result also names files whose last change by the model was refused, so that it was
  never written, whatever the answer says. A message that tried to change files and changed
  none is **Not finished**. Changes you were asked about and didn't answer in time count
  among these. When nothing was changed because you turned it down, the task says **Change
  turned down** and the result names the files, since the model may say otherwise.
- When a message ends before the work is done, at a limit, with an error or because you
  stopped it, the result still says how each required check stood on the files as they are.
- When a task reaches the limit of steps for one message, the conversation says so, names
  the limit and offers **Raise the limit…**. It starts at 30 steps and goes up to 100, and
  the task keeps the limit you set, also after a restart. If
  the model was repeating itself, it says instead which step it tried and how often.
- When the model makes the same call five times and nothing can come of it, such as an edit
  that does not match the file, Smok stops it and has it write its answer. It does so after
  three when only one step is left, so that the message does not end without a word. The
  conversation names the step. Commands are not counted: they may be waiting for something.
- The list includes sessions started in the terminal. Opening one shows it without taking
  it from the terminal. **Continue here** works once the other owner has released it. A
  task that was never started opens ready to write in, also after Smok was closed. For
  the other direction, choose **Continue in the terminal** in the **…** menu at the top: it
  keeps the history, stops the task's background commands, and shows the command to run.
- The **…** menu also holds **Share a read-only copy**, **Go back to a checkpoint** and
  **Move to Trash**.
- Hover or focus a task for a short local preview. Its Trash button removes it from the
  list; **Undo** or **Trash → Restore** brings it back with its history. Tasks that are
  working or open in another program are protected. See [previews and Trash](sessions.md).
- **Search or jump to…**, or Command/Ctrl+K, finds tasks by name, what was said in them,
  every action, and each section of Settings. Message search covers this project's tasks,
  excluding Trash and tool output, and says when it stopped early.
- **Plans and notes**, **Trash** and **Settings** are at the bottom of the list.

### Writing a message

- Choose **Plan** for investigation or **Build** for changes. Core enforcement stays
  in place even when a client sends a guessed or stale action.
- In **Build**, **Add a check** requires up to eight shell commands for this message.
  Enter one command per line, such as `npm test`. **Remove** clears the list. The model
  sees these commands and must request them through normal approvals. Keep secrets out of
  the list. Waiting messages, **Try again** and **Edit in a copy** keep their own checks.
  A new message starts without them.
- The model's name opens the list of models. **Active model** includes connected
  OpenAI/Anthropic accounts, installed local models, configured API catalogs, and saved
  profiles. Use **Look for models again**, at the end of the list, after installing
  models or changing a connection.
  Embedding models remain visible but cannot be selected. Every model uses the same
  message box and conversation. Switching between local, API, and connected
  subscription models retains history, draft text, context, tools, permissions,
  checkpoints, tasks, and notes. Account model responses appear after each
  structured call completes; they do not stream individual tokens.
  Models, endpoints, vision capability, context/output limits, and configured prices
  are editable in **Settings → Models**.
- When the current model's settings turn tools off, a notice above the message box names
  them. **Use all tools** saves **Tool set** `full` for that model in this project and
  applies it to open tasks; its other settings stay the same. It waits while a turn is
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
- Submit text with Enter; Shift+Enter adds a line. Command/Ctrl+Enter starts a new
  task, and Command/Ctrl+, opens Settings. Turns continue when a browser reloads
  or disconnects. **Stop** cancels the active work and settles reserved usage.
- **+** beside the message box adds an image or mentions a file, and opens the bigger ways
  to get something done: compare two models, get a second opinion, run an experiment, or
  hand off to Codex or Claude Code. Each opens a page over the conversation; see
  [tasks, comparisons, experiments and hand-offs](workbench.md).
- Typing `/` at the start of a message lists the tools: reviewing a change, helpers,
  skills, recipes, your own commands, MCP servers, replays and background commands.
- Typing `@` suggests workspace files (ignore rules apply) and inserts
  the chosen path as plain text. It does not pin the file.
- The line under the message box says when Smok asks before it acts, and changes it.
- While a turn is running you can write one more message and choose **Send next**. It
  waits above the message box and is sent when the turn finishes normally; after an error,
  a stop, or a pending approval it stays there with **Send now** and a cancel button.
- Escape stops the running turn when no dialog or menu is open. In Settings and on the
  pages over the conversation it goes back to the task instead.

### Following the work

- Finished steps are told in one line, such as **Read 2 files, changed 1 file and ran 1
  command**. Open it to see each step with its arguments, output, diff, and approval
  result. Steps that failed are counted in the line. Code blocks have syntax highlighting
  and a copy button.
- The line below the current response shows model, tool, approval, and connection states
  with elapsed time. Open it for the observed action timeline and provider-shared
  reasoning notes. Compatible endpoints and Ollama can expose plaintext reasoning;
  Responses models can expose summaries when a supported reasoning effort is configured.
  Connected CLI models show their observed activity without a reasoning stream. Notes
  remain separate from the answer and shared transcripts; encrypted continuation data and
  signatures are never displayed.
- When the work ends, a box says what came of it: how many files changed, whether the
  checks passed on the files as they are now, and what you can do next, such as **See the
  change**, **Add a check** or **Undo it…**, which names the files first. A check that was
  never run is called that, not failed.
- Errors and interrupted turns offer **Try again**, which resends the last message, and
  **Change the model**. A past message offers **Edit in a copy**, which starts a copy of
  the project at the checkpoint before that message and puts the text back in the message
  box.
- **Load earlier messages** fetches a longer window of the conversation (1,200, then
  3,600, then 6,000 events) and keeps your place.
- Small movements, such as the turning mark of a working task, stop when your computer is
  set to reduce motion.

### Answering Smok

- A request for permission appears in a card above the message box and stays there
  until you answer it, however far you scroll. For a file change the choices are
  **Accept change**, **Always allow this file**, and **Turn it down**; for a command,
  **Run it**, **Always allow this command**, and **Don’t run it**. **Say what to do
  instead…** turns the request down and gives your words to the model, which goes on from
  there. Without words, it is told that you decided this and not a rule or a setting. A
  step you turned down is shown as **Not allowed**, and its details begin with what you
  said. The buttons start working a moment after a new request appears, so a double click
  cannot answer the next one. Saved rules and auto-edit/full-auto modes can approve changes
  without another prompt.
- The proposed edits are in the **Review** panel, under **Changes**. When there are two
  or more separate edits, each has a checkbox and only the ticked ones are written. The
  model is told which were applied and must re-read the file before editing it again. A
  diff longer than 100,000 characters is reviewed as one piece.
- Spaces at the end of a changed line are marked with dots. Where a line differs only in
  spaces or in its line ending, the change says so beside it, and the card counts such
  lines. When the model asks again in the same message for a change you turned down, the
  card tells you, also when only spaces or line breaks are different now.
- **Always allow this file** holds for every task in the project, until you remove it
  under **Settings → Permissions**. Smok still asks before a change to that file that
  removes a function, method or class, or makes the file at least 20 lines shorter, and
  the card says what would go. A renamed function counts as removed. Names are known for
  Python, JavaScript and TypeScript files of up to 256 KiB; other files go by the number
  of lines. Auto-edit, full-auto and patterns you wrote yourself don't ask.
- Always allow saves the core's exact action/file scope, including hook/server context
  where applicable. Shell grants also bind backend, image, and network settings;
  legacy unscoped shell rules need renewed approval. Approvals use unique live request
  IDs; stale IDs cannot grant a later action.
- A request waits for ten minutes, also while the page is closed or reconnecting. The card
  says so when two minutes are left. Without an answer nothing is done, and the step shows
  **No answer in time**, not **Not allowed**. The model reads only that permission was
  denied, and goes on without that step.
- After a request that nobody answered, Smok does not wait for you again until you are
  back, so a message waits ten minutes once, not once for each request. What else needs
  your approval in the meantime is not done either and shows **Not asked**. Smok takes you
  to be back when you move the pointer, click, scroll or press a key in its window, answer
  a request, or send a message. An open window alone does not count, and neither does a
  message you left with **Send next**. From then on Smok asks again. It does not come back
  to the steps it skipped by itself, so tell it if you still want them.
- A question from Smok appears above the message box once its turn is over. Answer it,
  or choose **Not now** and find it later under **Plans and notes**.

### Notifications

When Smok needs your answer in any task of an open project and you are not looking at it,
it tells you:

- **In a browser**, the name of the tab changes to “(1) Smok needs your answer”. For a
  system notification as well, choose **Notify me** when Smok offers it after a request
  you missed, or turn it on under **Settings → Permissions**. The browser then asks for its
  own permission. Click the notification to open the task that asks.
- **In the desktop app**, the Dock icon shows how many requests wait. On macOS a
  notification appears too, once you allow it when the system asks, which happens at the
  first request. On other systems the taskbar entry asks for attention.

Each request is shown once, and once more when two minutes are left before Smok goes on
without it. After that it asks nothing more until you are back. An answered request takes
its notification back. The text names the file or the kind of action and the task, never a
command or the content of a change, since it can appear on a locked screen. A request that
was on your screen when it came does not notify you until the reminder.

The setting holds for every project. It is kept beside the [recent
projects](projects.md#recent-projects), not in the project. A browser remembers its own
permission for one address, so each project you open from the start page keeps the same
port from one start to the next, unless another program uses it.

### Limits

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

**Set limits**, in **Review → Context**, also offers an optional **Seconds for one message**. It covers
routing, approval waits, and active work. Expiry retains completed edits, checkpoints,
and usage and marks the turn incomplete. All limits in this dialog are saved with the
task, together with what it used so far, so a restart neither lifts them nor starts the
count again. Reopen the dialog to change one or leave it blank to clear it. See
[reliability](reliability.md).

Pin a relative file path to retain its fresh contents. Drop a pin or a complete
history group to remove it from the model context. **Shorten the conversation** uses the core's
validated summary workflow. Vision bytes are not included in text summaries; an explicit
marker tells the next turn to ask for the image again when necessary.
Compaction clears earlier file-read records and adds a notice requiring fresh
`read_file` calls before editing existing files. Saved summaries do not grant edits.
A row in the conversation says when a summary took the place of older messages, and opens
to show it. The model writes the summary; which files were changed by edits, and which
edits were not made, comes from Smok's own record.

**Go back to a checkpoint**, in **Review → Changes**, lists the earlier checkpoints.
Each says when it was made and which files changed; checkpoints made before Smok kept
the time show only the files. **Restore** returns files to the end of a completed one,
also one you have undone. It first names the files that would change and asks you to
confirm. It checks later file changes and records the restoration as a new checkpoint,
so it can be undone.
Background processes in the same GUI workspace must be stopped first. Changes made
outside Smok can prevent automatic restoration.

**Review**, at the top right, opens a panel beside the conversation. In windows wider
than 1,000 pixels it appears by itself once a task has messages; in smaller ones it lies
over the conversation until you close it, and on a phone it is a tab. It has four tabs:

- **Changes** shows an edit that is waiting for you, then the files the latest task
  changed, **Undo latest changes…**, worker workspaces, and earlier checkpoints with
  **Restore** and **In a copy**. The files are named before anything is undone. When your
  last message changed nothing, the button says **Undo an earlier change…** instead, and
  **Undo a newer change…** when another task has changed the project since.
- **Checks** shows whether the required checks still hold for the files as they are
  now, the recorded commands, and your own list.
- **Context** shows the working context, pinned files, model routing, usage and cost. It
  also says where the limit comes from: you, Smok, or Smok's tested settings for the
  model.
- **Git** takes changes from a commit to a pull request. See
  [below](#commit-push-and-open-a-pull-request).

Checkpoint comparisons include shell-written files and applied worker patches within
the checkpoint's capture limits. Isolated worker changes have their own workspace labels; they do not imply that a
patch was applied to your project. The latest completed receipt is saved with the
workspace and remains available after restarting or resuming a session. Older
sessions may have no saved receipt.

For a message with checks, the conversation shows each result at the time of the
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
**Your own list** and **Remaining work** are user assessments saved per
session under `.smok/gui/acceptance`, independent of the browser port. Concurrent
edits are checked before saving. If notes from an older version are visible in the
current browser, the panel imports them only into a never-saved checklist and removes
the browser copy only after the workspace save succeeds.
Browser notes from an inaccessible old origin cannot be recovered automatically.
Acceptance notes are not automated validation or shared transcript data.

### Commit, push and open a pull request

**Review → Git** has three steps. Each one runs only when you press its button, and the
button says what it does, such as **Push 2 commits to owner/name**. The model has no tool
for these steps. It can still ask to run `git` as a shell command, under the usual
approvals.

1. **Commit.** Files that this task changed are ticked. Other changes in the project are
   listed but not ticked, and neither is a file whose name suggests a password or a key.
   Open a file to read what would go in. On the main branch of a project with a remote,
   Smok suggests a new branch. The message starts from what you asked for; edit it as you
   like. Only the ticked files are committed, each one whole. Anything else you staged
   stays staged.
2. **Push.** This lists the commits it would send and the address they go to. It pushes to
   the branch of the same name and never forces. If that branch has commits that are not
   here, pull them in a terminal first.
3. **Pull request.** For a repository on github.com. It uses GitHub's own command-line tool
   ([`gh`](https://cli.github.com/)) and the sign-in saved there. Without it, Smok links to GitHub's own form. The description starts from the commits
   and the required checks. A check that failed or is out of date is described that way, and
   a pass is qualified if other uncommitted changes were in the folder.

These steps use your own Git setup: your name, signing, saved sign-in and the project's
hooks. Provider keys are left out. Smok sends along what was on screen, and the server
refuses the step if the branch, a ticked file or the address has changed since. If a hook
refuses a commit, the branch and the staged files go back to how they were. If a hook
changes what is committed, the conversation names those files.

A step can take up to five minutes. A commit blocks new messages in that project until it
ends; **Stop** ends any step. Smok cannot answer a password or passphrase prompt, so do
that once in a terminal. Merges in progress, conflicts, submodules and files over 50 MB are
left to a terminal, and the list holds at most 500 files. A task working in a copy (below)
has no repository to commit to.

**In a copy** exports a completed checkpoint and its saved conversation state into
`.smok/branches/<id>`. The branch has its own files, sessions, and checkpoints. It does
not change the source workspace or its real Git HEAD/index. This is an independent
folder, not a Git branch; it does not copy ignored dependencies or external effects,
and it has no automatic merge-back. Branch lineage and session mapping persist.

Typing `/` in the message box, or Command/Ctrl+K, reaches review, shortening the
conversation, summaries, skills, recipes, custom commands, MCP connection, extension
reload, helpers, replay, and background commands. Comparing
models (a council), using one of the versions, and asking for a second opinion (the oracle)
are under **+** beside the message box. Core approvals still apply. Team configuration
continues to use the Phase 5 settings described in [teamwork](teamwork.md). Helpers
and background commands that are running fold into one line above the message box.
**Output** reads a bounded page of process output; **Refresh latest output** reads the
current tail. A helper's answer is in the conversation, and its changes are under
**Review → Changes** until you accept them.
The versions of a comparison are lettered in the order the models were chosen.
Approvals appear even when the workflow is the first action in an empty session.

## Settings and credentials

Settings is a page of its own, opened from the bottom of the task list or with
Command/Ctrl+,. The task stays as it was underneath, and a running turn continues. **Back
to the task** or Escape returns to it. The page has five sections:

| Section | What it holds |
| --- | --- |
| Models | Every model Smok found, the one new tasks use, and each model's own settings |
| Accounts and keys | Codex, Claude Code and OpenRouter sign-in, API keys, your own servers, and [tasks inside the official apps](connections.md#advanced-native-run-permissions-and-retention) |
| Permissions | When Smok asks, what is always allowed, whether commands run in Docker, and notifications |
| Tools | Web search and MCP servers |
| Setup | The [setup checks](setup.md) and the project's Python |

There is no Save button. A choice saves when you make it, and typed text when you press
Enter or leave the field; Escape brings the saved text back. Changes are saved one at a
time, in order. While a turn is running the page says that the change waits, and saves it
when the turn ends, also after you go back to the task. Closing Smok before then drops
it. A value that cannot be saved stays in its field with the reason. Things with several
parts, such as a new MCP server or a key, have their own button.

An MCP server is a local executable with one argument per line, or a Streamable HTTP
URL. Environment variable names and read-only tool lists are separate fields. HTTP
header values refer to environment variables. Saving never starts a server; a task asks
for a connection when it needs one, and **Connect an MCP server**, after typing `/`, connects one by hand. **Turn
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

**Voice input** starts only after the user chooses **+ → Dictate**. Speech
recognition fills the message box and never submits automatically. The browser may use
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

**… → Share a read-only copy → Show me the text** shows the exact text before **Create
the link**. The steps and what they returned are optional. Images, settings, pins, permission grants,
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
