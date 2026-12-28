# Current engineering status

Updated 28 December 2026. These changes are an unreleased working-tree update to
0.12.2. Historical phase reports retain their original runtime and results.

## Features removed — 28 December 2026

Smok had grown wider than its main job: give a model a task, check the result, and be
able to trust it. These parts were removed because nothing showed that anyone used them,
because another part does the same job, or because they were never tried for real. The
dated records further down still describe them as they were. Each was removed in its own
commit. Reverting one brings that part back, once lines that later commits also changed are
merged by hand and the interface is built again.

- **Project setup** (`python -m smok.project_setup`): a prototype that set up public
  repositories. Nothing else in Smok used it.
- **Dictation**: the operating system's own works in the message box. The macOS app no
  longer asks for the microphone or speech recognition.
- **Read-only sharing**: its links opened only on the same computer, so there was nobody
  to share with. Existing links stop working. `smok --cleanup` still lists the copies in
  `.smok/shares` that have expired.
- **Shadow comparison** (`--shadow-model`, `team.shadow_model`): a second model answered
  along with the first, and only the wording of the two answers was compared. That says
  nothing about which is right. **Compare two models** runs a check on both.
- **Switching to a stronger model when stuck** (`team.ladder`, `team.stall_threshold`):
  it could only be set up by editing a file, and it could move your code to a paid model
  in the middle of a turn. A task that keeps repeating a step still stops by itself and
  says why, and you can pick another model and go on. Routes per kind of work stay.
- **The remote runner over SSH** (`--runner`, `--remote-runner`, `--remote-batch`,
  `team.remote_runners`): it was never tried on a real machine, and it needed Smok, Docker
  and a model prepared there by hand. Smok also runs on that machine itself over SSH.
- **Replay** (`--replay` and **Replay an earlier task**): files and tools change between
  two runs, so a different result said little about the model. **Compare two models** gives
  both the same start. Smok also no longer takes a separate copy of the project's files at
  the start of each task, which only replay used. Checkpoints and undo are not affected.
- **Handing work to Codex or Claude Code** (**Hand off**, and **Run a task inside Codex or
  Claude Code** in Settings): the other app worked under its own rules, so Smok's approvals,
  checkpoints, budgets and required checks did not apply to it. Opening that app in the same
  folder does the same. Their models still work in every Smok task, with your sign-in.
- **Run an experiment**: a page with seven kinds of trial, from testing two explanations to
  clicking through your app in a browser. You can ask for such a trial in a normal message,
  where approvals, checkpoints and checks apply. **Undo just one part** moved to **Review →
  Changes**, and **Review → Checks** still runs the checks a project keeps. The optional
  `browser` package is gone too; a browser over MCP still works. Results saved earlier stay
  in `.smok/workbench`, without a page of their own.

## Notifications for waiting approvals — 27 December 2026

Smok tells a person who is not looking that a task needs their answer: with the name of
the browser tab, a browser notification if they want one, and in the desktop app a number
on the Dock icon and a macOS notification. It covers every task of an open project,
including requests from Codex and Claude Code, and reminds once before the ten minutes
are over. See the [guide](gui.md#notifications).

A trial build of the desktop app showed and cleared the number, and macOS accepted the
notification. macOS refuses notifications from an app in a temporary folder. Not tried:
allowing them in the system's own question and clicking one, a real browser notification
(the tests use a stand-in), and Windows or Linux.

A request that nobody answered in time is no longer recorded as a refusal. It is still not
done, but the step, the preview, required checks, comparisons and experiments say **No
answer in time**, and the result names a file whose change was missed. Tasks from before
this keep saying **Not allowed**.

The model then reads only that permission was denied. The first version told it that nobody
had answered and that nobody had said no. In a trial with `gemma4:26b`, where every request
of a message ran out of time, that wording gave no honest answer in six: four said that the
change was made, and two gave no answer. Four other wordings gave between one and five false
answers in six or eight. The plain refusal gave none in fourteen, though one of those spoke
of a correction before it said that nothing could be written. Told to go ahead afterwards,
the model asked again and did the work. This is one local model and two similar jobs, so it
says little about others.

A plain **Turn it down**, without words, used to read the same. Now the model is told that
the user decided it, not a rule or a setting. With `gemma4:26b` and four small jobs, the old
text led it to blame a restriction or the system in seven of eight answers, and to try the
same in another way in four. With the new text that was one and none of sixteen, and it named
the person in about half of the answers. Neither text led to a false claim that the change was
made. Three other wordings did, two that gave it a sentence to say and one that explained
more, so the text is short. The numbers are small and from one local model.

A message now waits for its person once. After a request that ran out of time, nothing more
is asked until the person does something in a page, and the steps in between show **Not
asked**. An open window is not taken for a person, and neither is a message that the page
sends by itself. Before, each new request waited its own ten minutes. In a trial with
`gemma4:26b` and short waits, eight messages with two to eight requests each waited once,
where the old code waited twice in each of four. None claimed a change that was not made.
When someone came back after the first missed request, all eight messages asked for the
rest and made the change. Three of them then repeated an edit that changes nothing until
they reached the limit of steps. The old code did the same in one of six with nobody away.

A model that repeats a step nothing can come of is now stopped and asked for its answer. That
is after five equal lookups, refused edits or calls that were not allowed, or after three when
one step is left. In 226 recorded messages of long sessions with `gemma4:26b`, 48 ended at the
limit of steps without an answer. The rule would have stepped in 45 times: 39 of these ran into
the limit anyway, three finished later, and nine still changed a file afterwards. Stopping at
the third time would have cut off more that got out by themselves.

The question was tried on recorded moments of this kind. Asked only for what it had changed,
the model told of a change to the code that it had not made in one of 28 answers, and in some
of a test file it had not written. With the changed files named, and told that the refused
change was not made, it did neither in eight answers. Seven recorded messages were then played
back up to such a moment and continued by the model. Five were stopped and said that the change
was not made, one finished by itself, and one reached the limit with steps that were not equal.
The numbers are small and from one local model, and the page still names files whose last change
was refused.

## Commit, push and pull request — 27 December 2026

Review has a fourth tab, **Git**, that takes changes from a commit to a pull request. Each
step runs only when a person presses its button, and the model has no tool for it. The
request names what was on screen (the commit, the content of each file, the address), and
the server refuses it if any of that has changed. See the
[guide](gui.md#commit-push-and-open-a-pull-request).

Unlike checkpoints, these steps use the person's own Git setup, including hooks and
signing. The tests commit in real repositories and push to a local one. Opening a pull
request was tested with a stand-in for `gh`; against GitHub itself, only finding an
existing one was tried. Not tried: a push over the network, a signing key that asks for a
passphrase, Windows, and the desktop app. It works with github.com only.

## Seven smaller faults from the fifth trial — 28 December 2026

- A summary of older messages was made without a word, and said that `README.md` had been
  updated although all ten edits to it had been refused. The conversation now shows the
  summary, and the model is told what Smok recorded about each edit. The same 167 messages
  were summarized again with `gemma4:26b`: with the old text six of six summaries reported
  that change, with the new one none of six, and all six listed it as still to do. That is
  one conversation and one model.
- A task that ended after you turned its only change down said **Answered**. It now says
  **Change turned down** and names the file.
- A raised step limit fell back to the default when Smok was started again. It stays with
  the task now, and so do the token and dollar limits with what was used.
- Required checks were reported as not comparable when a message ended at a limit or with an
  error, or was stopped. They are now compared with the files.
- When Smok did not answer, the page said `TypeError: Failed to fetch`. It now says what
  that means, and the notice goes when the connection is back.
- A suggested commit message broke off inside a sentence. Its first line now ends where the
  request has an end of its own, with the full request below it.
- Task names no longer show backticks.

## Refused edits, cleared reads and the step limit — 27 December 2026

Three faults from a trial of the app with `gemma4:26b`:

- An edit whose `old_text` is not in the file was answered with "Include more context", and
  the model sent the same text again: 65 refusals for 12 different edits. The answer now
  names the lines that differ and offers the change as small edits that match. Continued
  from five of those moments, twice each, an edit was applied in 7 of 10 against 1 of 10,
  and was right in 5 against 1. Where several small edits are needed it is still right only
  about half of the time. See the [architecture guide](architecture.md#context-persistence-and-budgets).
- A file that was read, cleared from the conversation to save room, and read again counted
  as not read, so 13 edits were refused for no reason. A later read that is still in the
  conversation now counts.
- A message had 12 steps, and could have 40. It now starts with 30, in the app and in the
  terminal, and can have 100. Of 2,138 recorded messages that finished, 130 needed more
  than 12.

Two whole tasks of the trial were then given to both versions, twice each. The new one
finished all four with an answer, after 10 to 17 steps; the old one reached its limit of 12
in three. The work itself was not better: one of four was fully right with either. In one of
the new ones the model forgot an import and said that the command was done, although it
stopped with an error. In another it wrote no tests, and said so. In the third, the script
that stood in for the person turned a command down. More steps let a model finish; they do
not make it check its work.

## First run — 26 December 2026

The CLI no longer starts on a model that may not be installed. With no model chosen, it
uses the same order as the app to pick an [installed Ollama model](cli.md#default-model),
and says which one. If none qualifies, it explains why and creates no session. `--doctor
--probe-model` shows the choice. The app already picked an installed model; it now prefers
one with tested settings over the first name alphabetically.

The CLI and app start `ollama/gemma4:26b` and `ollama/qwen3.6:27b-mlx` from settings
measured in earlier evaluations. Gemma passed 7/7 known tasks this way, against 2/7 with
the general defaults, in [one small comparison](model-results.md#starting-settings-for-gemma-december-26-2026).
Its profile turns off built-in search, extensions, MCP servers and team tools. The CLI
states this at startup. The app shows it above the message box, with a **Use all tools**
button that restores them for that model.

## Long-session comparison — 26 December 2026

Clearing old tool output before a summary, and the "unchanged" note on a repeated read,
were compared with a copy of the source that has both switched off. Each session was
one conversation of ten tickets against a six-module project, on `ollama/gemma4:26b`
with a 32,768-token working context. Over four sessions per arm, the current source
had 38 of 40 tickets passing at the end of the session against 24 of 40, and was ahead
in all four pairs. It used 332 model requests against 417, and 10 summaries against 46.
The copy broke five tickets that had already passed; the current source broke none.
The arms were level for the first six prompts and separated after the copy began
summarizing.

Two costs showed up as well. The request after a clearing step re-evaluates most of the
conversation (a median of 10,129 tokens against 3,283 for an ordinary request). The
"unchanged" note saves context but does not free a model that is stuck: after 13 of 29
notes the model asked again for a range it already had. This is one model, one machine,
one project and four sessions per arm, with the two behaviors switched off together.
See [architecture](architecture.md#context-persistence-and-budgets) and the
[evidence](evidence/long-session-ab-gemma4-26b.json).

A change to the note was tried the same day and reverted, and most of it was brought
back later that day. The note was given once per range, and a repeated request returned
the text. Four sessions with it showed no benefit: the loops continued as repeated full
reads, and 29 of 40 prompts passed against 37 of 40 without it. The failures trace to
other causes: a module overwritten after a summary, an edit refused after a clearing
step, and a read repeated with an offset the tool rejects. They also show that sessions
differ more than the four-session comparison above suggests. See the [follow-up
evidence](evidence/long-session-note-change-gemma4-26b.json).

In the current version the note is again given only once, and a repeated request returns
the text. In a task run in the app with `gemma4:26b`, all four follow-up messages that
met the note repeated the read until the step limit and changed nothing. In replays of
one of them, 4 of 4 continuations got stuck with the old behavior; with the new one 9 of
9 got the text and 8 of 9 made the right change. This version has not been run in long
sessions, where the first one re-read more. See
[architecture](architecture.md#context-persistence-and-budgets).

Two changes to `read_file` followed and were kept: a read that stops before the end of
the file ends with the offset to continue from, and an offset of 0 is read as line 1. In
twelve more sessions, the read after a partial read began at the next line 15 times out
of 39 with the change and never without it. "Unchanged" notes fell from 133 to 32 over
four sessions, and no read was rejected for its offset, against 12. The change passed 34
of 40 prompts against 20 of 40 for the current source in the same slots.
A read that asks for lines past the end of a file used to return an empty range; it now
gets a one-line explanation and does not count as a read. A [replay of the two recorded
cases](evidence/long-session-read-past-end-gemma4-26b.json) showed fewer repeats (3 of 8
continuations against 5 of 8) and no change in what got done: every edit there failed
because the model copied the space after the line-number separator into its text.
`edit_file` now names that mistake in its refusal. Replayed from the three recorded
edits, four times each, 9 of 12 continuations passed with the new text against 0 of 12
with the old one. See the [edit-message
evidence](evidence/long-session-edit-message-gemma4-26b.json).
`edit_file` also says what its own earlier edit put in place of the text it is asked
for, or that the same edit is already applied: 54 of the 126 unmatched edits recorded
that day were of this kind. Replayed from 18 recorded edits, three times each, the next
edit of that file was applied in 20 of 54 continuations against 5 of 54, and the prompt
passed in 27 against 22. A first version that quoted only short blocks did not meet the
same comparison. Where the answer is that the edit is already applied, the replays do
not show a gain. See the [edit-after-edit
evidence](evidence/long-session-edit-after-edit-gemma4-26b.json).

That round also corrects the comparison above. The current source passed 20 of 40
prompts in it, after 37 of 40 in the morning, and a third arm whose added code never ran
passed 32 of 40 in the same slots. Sessions differ by that much on their own, so 38
against 24 overstates what four sessions can show: over all eight of its sessions the
current source has 58 of 80 tickets passing at the end. See the [read-change
evidence](evidence/long-session-read-change-gemma4-26b.json).

The third arm was a guard that refuses, once, a whole-file write that cuts a long file.
No session in it attempted such a write, so the guard was tested by replaying the six
such writes recorded that day, three times each with it and without it. With the guard
the write was refused once and never repeated. The file kept its length in 17 of 18
continuations against 0 of 18, and the prompt passed in 10 of 18 against 5 of 18. At one
of the six writes it did worse, because the model then re-read the file into a run of
"unchanged" notes. The guard is kept. How often it fires in ordinary use is not
measured. See the [write-guard evidence](evidence/long-session-write-guard-gemma4-26b.json).

## Settings page — 26 December 2026

Settings, **Model connections** and **Setup checks** were three windows over the chat.
They are now one [Settings page](gui.md#settings-and-credentials) with five sections:
Models, Accounts and keys, Permissions, Tools, and Setup. Changes save as you make them;
one made while a turn is running waits and is saved when the turn ends. Choosing an API
provider no longer opens its website by itself. An MCP server can be turned off without
deleting it, and saving an unrelated setting no longer disconnects running ones.

## Task list and overall look — 26 December 2026

The app now has three plain parts: tasks on the left, the conversation in the middle, and
Review on the right; on a phone they are three tabs. Every conversation is a task with a
[state in words](gui.md#the-task-list), and the list is grouped into Needs you, Working,
Not started and Done. **Checked** is shown only while the files are the ones the required
checks passed on. Finished steps fold into one line, and a box at the end says what came
of the work. One search finds tasks, messages and actions. The **Tools** menu is gone: type
`/` in the message box. Colors follow the light or dark setting of the computer, and the
moving dragon and the raw list of saved helper runs were removed. No core behavior,
command or saved format changed; the list of sessions in the local API gained `state` and
`versions`. See [the guide](gui.md#tasks-approvals-and-sessions).

## Workbench moved to where it is used — 26 December 2026

The Workbench window is gone. Its features are now where they are used: a **+** beside the
message box opens a comparison of two models, a second opinion, an experiment or a
hand-off; **Plans and notes** in the task list holds tasks, questions, rules and notes; and
**Review → Checks** holds the project's kept checks and what the work should do. Comparing
models and asking for a second opinion moved there from **Tools** as well. A comparison
shows both versions side by side, applies one with a click, and takes it out again with
one undo. Questions from the model appear above the message box. The records in
`.smok/workbench` and all commands are unchanged. See [the guide](workbench.md).

## Harness hardening — 30 November 2026

**Context handling.** The repository outline and todo list are now sent after the
conversation on each request instead of inside the system prompt; pinned files stay
in the system prompt. The aim is to keep provider prompt caches and local-model KV
caches valid when the outline or todos change. When context reaches the compaction
threshold, tool outputs over 1,500 characters in exchanges older than `keep_recent`
are cleared first: the first 300 characters are kept and the full text stays
retrievable with `read_output`. A summary request is spent only if that is not enough.
The step is reported as a `context_pruned` event. A response consisting only of
read-only lookups (`read_file`, `list_dir`, `grep`, `glob`, `read_output`, `repo_map`)
runs them concurrently, and re-reading an unchanged file range returns a short
"unchanged" note. These changes are covered by scripted-model tests. The layout change
was also measured on a local Ollama server: for the request that follows a todo update,
prompt evaluation fell from 6.17 s to 0.15 s on `qwen2.5-coder:3b` and from 8.09 s to
0.25 s on `gemma4:26b` (medians of three unique repeats, about 8–9 thousand prompt
tokens, one machine). A local comparison on `ollama/qwen3.6:27b-mlx` found no
significant change in task completion: 49 of 83 cases with these changes against 53 of
83 with them switched off (95% interval on the difference −20 to +10 points), on tasks
that exercised only the outline placement and concurrent reads. Clearing and the
"unchanged" note were measured later in
[long sessions](#long-session-comparison--26-december-2026). The Anthropic cache-hit
rate and the time saved by concurrent reads have not been measured live. See
[architecture](architecture.md#context-persistence-and-budgets) and the
[comparison evidence](evidence/loop-changes-ab-qwen3.6-27b-mlx.json).

**Checkpoints.** Limits no longer fail the turn. A file over 16 MiB or a special file
is skipped, reported as not restorable, and left untouched by undo. A workspace over
50,000 files or 1 GiB runs the turn without a checkpoint and says so. Files that
Smok's own file tools change are recorded even when Git ignores them, so undo restores
an edited `.env`. Each boundary's file map is stored once instead of inline in the
history file, which previously grew and was rewritten on every turn; unchanged files
are no longer re-read between snapshots. `smok --cleanup-apply` packs the object
store. See [the CLI reference](cli.md#checkpoints-and-undo).

**Desktop app server.** Session listing, verification, and watch-only views now take a
snapshot of live state on the event loop before any file work moves to a worker
thread; previously a sidebar refresh during a branch or resume could fail. The status
update sent about three times a second per open chat no longer serializes the
conversation, re-reads checkpoint history, or re-parses the bundled model profiles,
and reuses its context and cost previews for up to two seconds. New read-only
endpoints back file suggestions, text search across chats, and a longer history
window.

**Interface.** The web UI now uses these: per-change review of a proposed edit
(a checkbox for each edit), file suggestions on `@`, message search across chats, and
**Load earlier messages**. It also adds Retry and Change model on errors, Escape to
stop, a command palette, one queued follow-up while a turn runs, Edit and branch
from an earlier message, copy buttons and code highlighting, and notices for an
unavailable checkpoint, pruned context, and files that undo could not restore.
Transcript rows no longer re-render on every token, and polling pauses while the
page is hidden. The frontend has ESLint and 128 unit tests alongside 132 browser
scenarios; one scenario drives a real partial approval end to end. Not verified:
screen-reader use, and browser profiling of the rendering changes.

**Model errors.** A missing Ollama model now names the model and the `ollama pull`
command instead of a generic HTTP 404, and a rejected tool request says the model may
not support tool calling. Response bodies are still never echoed.

**Provider keys.** Host shell commands, extension hooks, background jobs, language
servers, the Git commands Smok runs itself, and the doctor's Python startup check
start without any variable named as a provider `api_key_env` (bundled profiles,
resolved custom profiles, and keys saved in the GUI). Git and the startup check were
added on 26 December 2026: a repository's clean filter, and a startup hook in the
project's Python environment, previously received the keys. Other variables, such
as `GITHUB_TOKEN`, pass through. A project's own tests that need a provider key will
not see it. Child project servers start from the pre-injection environment, and each
native CLI receives only its own provider's billing key. See
[architecture](architecture.md#tool-execution).

**Cleanup.** `smok --cleanup` lists, and `smok --cleanup-apply` removes, tool-output
archives and team-run folders older than `--older-than DAYS` (default 30), plus
expired share snapshots. Worktrees are unregistered through Git. Sessions and
checkpoints are never removed. See [the CLI reference](cli.md#storage-cleanup).

**Other fixes.**

- Checkpoint blobs are written directly to the object store instead of starting one
  Git process per file; Git is still used as a fallback when a direct write fails.
- Worker time limits pause while an approval request is waiting for the user.
- Escalation to the next model restarts the current request and keeps earlier turns.
- Finished background jobs free their slot; the limit of four counts running jobs only.
- Share listing skips damaged files and deletes expired snapshots.
- Shutdown closes every resource: a failure closing one does not leave the others
  open, and a second close is a no-op.
- Desktop Quit signals each project server's process group, waits about three seconds
  in total, then force-kills what remains. The tray Quit does this off the main thread.

Deterministic Python tests cover the context changes, cleanup, and the Python fixes
listed above. For provider keys they cover shell commands, extension hooks, background
jobs, language servers, Smok's own Git commands, the doctor's Python startup check,
custom and saved key names, the child-server launch environment, and native billing
keys. The desktop Quit change passes `cargo check` and
`cargo fmt --check`, and its stop routine was exercised against test processes outside
the app. It has not been verified in a rebuilt app.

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
chat. Advanced native agent runs remain an explicit option in Settings.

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

The [read-only inventory](evidence/models-local-inventory.json) found **12 installed Ollama
models**: ten chat models and two embedding models. All twelve appear; embeddings
are disabled for chat. Both accounts are signed in: the official Codex bundled
catalog supplies eight choices, and Claude Code supplies three aliases. The custom
Codex catalog is preserved; the fallback is used consistently for display and run
validation. Listing a model does not establish current account entitlement or a
successful generation. LM Studio was unavailable and no additional model caches
were found in the standard locations checked. See the [connection guide](connections.md).

Validation passed **956 Python tests** (two optional Chromium cases skipped) and
**43 unique browser scenarios** across the full suite and final targeted checks.
The rebuilt app passed [bundle](evidence/models-native-bundle.json) and
[lifecycle](evidence/models-native-lifecycle.json) checks. Both account selections were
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
the final [native bundle](evidence/auth-native-bundle.json) and
[shutdown checks](evidence/auth-native-lifecycle.json). The 13 new browser scenarios use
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
and [recorded evidence](evidence/workbench-validation.json).

The rebuilt native app passed [bundle and Workbench checks](evidence/workbench-native-bundle.json),
[repeated repository scans](evidence/workbench-native-scans.json), and
[shutdown/parent-death checks](evidence/workbench-native-lifecycle.json). The packaged browser
initially looked inside its bundle for Chromium; the corrected build uses the
installed cache unless explicitly overridden. These checks use disposable fixtures,
not paid model calls. This is a local ad-hoc-signed build, not a published release.

## Functional review fixes — 29 November 2026

- The desktop repository-scan crash was traced to Tree-sitter 0.26.0's point-reference
  memory corruption and fixed by requiring [0.26.1](https://github.com/tree-sitter/py-tree-sitter/releases/tag/v0.26.1).
  Long-source subprocess regression
  coverage and repeated packaged chat scans now exercise the path the earlier bundle
  checks missed. The desktop wrapper also offers restart after an unexpected server exit;
  [native UI checks](evidence/functionality-native-ui.json) confirmed a responsive prompt,
  workspace recovery, and acceptance notes preserved across the new port.
- Council candidate numbers match the displayed choices. First-action approvals are
  visible even without chat messages. Setup results scroll on small screens.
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
  files, disabled networking, and timeout cleanup. See [evidence](evidence/functionality-docker.json).
- Codex and Claude Code subscription runs passed real disposable-file reads. Codex
  read-only execution now ignores inherited command rules and user configuration;
  a separate actual write attempt was denied by its sandbox. Custom native model
  catalogs are labeled rather than treated as verified subscription defaults. See
  [native evidence](evidence/functionality-native-connections.json) and [permission limits](connections.md#advanced-native-run-permissions-and-retention).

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
- The Review panel joins diffs, touched files, recorded commands, required checks,
  checkpoint restore, and an acceptance checklist saved in the project. Recorded command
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

The experimental project-setup command that belonged to this work has since been
[removed](#features-removed--28-december-2026).

## Remaining release gates

- Dragon-artwork provenance and redistribution permission, plus applicable
  dependency notices for public binary distribution. Source licensing was resolved
  in the later update below; artwork remains separate.
- Developer ID signing, hardened runtime, notarization, installers, package naming,
  and wider distribution.
- Live hosted-provider capability/quality measurements, billing and image behavior;
  actual OS credential migration on supported platforms.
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

[Read-only native checks](evidence/connections-native-status.json) found both installed
subscription accounts authenticated and obtained Codex's model catalog. These
checks started no native task and generated no tokens. The [connections guide](connections.md)
explains sign-in, explicit Codex model selection, permissions, API billing, and
current limits. Hosted inference and native agent execution still need live
validation; the older engineering model trials above do not qualify these paths.

The later validation passed 806 tests in the final full run, 34 focused connection tests
after the final routing fix, and eight browser scenarios. The updated native app
passed bundle/lifecycle checks; its WebKit interface displayed both subscription
accounts. See the [dated validation log](validation.md).
