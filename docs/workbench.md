# Tasks, comparisons, experiments and hand-offs

These features used to share one window called **Workbench**. Each is now where it is
used, and they still share the project records in `.smok/workbench`:

- **+** beside the message box starts something: **Compare two models**, **Get a second
  opinion**, **Run an experiment** or **Hand off**. Each opens a page over the chat.
- **Plans and notes**, at the bottom of the task list, holds the project's tasks, questions, rules and notes.
- **Review → Checks** holds the checks the project keeps, and what the current work should do.
- A question or a permission request appears above the message box, or on the page that is open.

A page covers only the chat, so Review stays usable beside it; on a phone it fills the
screen. **Back to the task** or Escape returns to the conversation, which keeps running and
keeps its draft. What you typed on a page is there when you come back, until the app
reloads. Command/Ctrl+K lists every page, and still finds them by the word "workbench".

This is an unreleased extension to 0.12.2. It adds usable, bounded versions of the
seventeen approved ideas. The table states the implemented behavior and its limits, rather
than implying autonomous correctness or general model qualification.

| Idea | Where it is and what it does | Boundary |
| --- | --- | --- |
| Resolve model disagreement with evidence | + → Run an experiment → Test two explanations: enter two explanations, what each predicts, and one command. The result says which one it fits, or that it settles nothing. | Predictions and experiment are explicitly supplied. A matching prediction is not proof of its explanation. |
| Compare working implementations | + → Compare two models: two or three models do the same task in separate copies and run the same check. You see each one's changes and use one, or none. Check an earlier version runs one command on your files and on an earlier version of them. | A passing check is evidence, not an automatic winner. Only a version that finished, changed something and passed can be used. Dependencies excluded from copies may need explicit setup. |
| Turn demonstrated behavior into a check | Try it in a browser exports an inspectable Playwright test. Review → Checks keeps approved project checks. Try out a check confirms that a command fails on a version broken on purpose. | Test files and app startup remain explicitly reviewed setup. A failing broken version may have unrelated causes. |
| Undo by purpose | + → Run an experiment → Undo just one part selects files and a checkpoint, and shows a reverse patch against current files that preserves nonconflicting later work. | Text files only; conflicts are refused. It is a proposal, not an automatically applied semantic undo. |
| Consult a frontier model with a small example | + → Get a second opinion → Only what I send shows the exact text, with the files you named, and sends it to the chosen model after you confirm that you read it. **This project** instead lets the model read files and the last answer. | "Only what I send" has no tools, implicit repository reads or chat history. API/provider billing applies. Filtering cannot prove text is secret-free. |
| Evidence that ages with the project | Kept checks and undo previews include source/environment fingerprints. Review recomputes freshness after source changes and says **Out of date**. | Only recorded paths and observed environment are covered; dependencies, remote services and secret values are excluded. |
| Point at the running UI | The picture from Try it in a browser can be clicked to find a part of the page, with its selector, bounded DOM context, errors and an optional source hint. Save a note about it for Smok. | Separate fresh local-browser contexts; hints are unverified. The app must already be running. |
| Choose the size of a change | Plans and notes → How far Smok should go stores one of three levels plus rules to keep. Model context refreshes this guidance each iteration. | It is prompt guidance; permission controls remain the enforcement mechanism. |
| See task dependencies and progress | Plans and notes shows durable tasks, what they wait for, their steps, what was done, check results and links back to chats. | This is an explicit dependency graph; it does not infer an entire plan from arbitrary project history. |
| Review by behavioral outcome | Review → Checks → What this work should do groups named outcomes with their files and recorded check evidence; the model can propose outcomes as it works. | Outcome labels are proposals. Recorded commands alone do not establish final-file correctness. |
| Resolve decisions without losing other work | A question from the model appears above the message box once its turn is over. Every question and answer is under Plans and notes → Questions for you. The model reads current answers with your next message. | Open questions appear in guidance; they do not silently grant tool permission. |
| Resume durable work after interruption | Tasks retain completed steps and uncertain actions. Exact owner leases distinguish a crash from another live Smok instance. | Interrupted work requires inspection and explicit continuation; commands are never automatically replayed. |
| Continue across Smok, Codex and Claude Code | + → Hand off prepares an inspectable message and starts the chosen app while retaining task identity, approvals and evidence. | Codex and Claude Code access the selected main workspace under their displayed permissions. This is context transfer, not migration of proprietary engine state. |
| Detect a run that is going in circles | Repeated tool failures, repeated commands and edit oscillation produce suggestions that are recorded with the task. | Suggestions are conservative; the watchdog does not invent a repair or silently spend on another model. |
| Rehearse compatibility with consumers | + → Run an experiment → Check what depends on this tries a change in baseline and patched copies of registered folders, with their own checks. | Up to five explicitly registered folders. Patch paths are relative to each one; no discovery of unrelated repositories. |
| Rehearse failures | + → Run an experiment → Rehearse a failure runs owned disposable failed-command, timeout and server-exit fixtures. | It does not kill the real Smok server or prove recovery of arbitrary external applications. |
| Give the dragon a useful role | The line below the response reflects work, approvals and failures. After 90 seconds without anything new it says so. The moving dragon of earlier versions is gone; the logo is still. | Inactivity is an observation, not proof that a model is stuck. |

## A practical first pass

1. In **Plans and notes**, add the task, choose how far Smok should go and list rules to
   keep. Let a task wait for another when it must. **Continue here** starts an eligible
   task in the current chat.
2. Use **Run an experiment** to settle a disagreement, or **Compare two models** when two
   attempts are worth the time. Review each command approval: the displayed directory is a
   disposable copy. Host execution still has host permissions; choose Docker in Settings
   when an OS isolation boundary is needed.
3. In **Review → Checks**, name the behavior that changed and associate its files and
   commands. Keep a check only when it is repeatable and you understand it.
4. For another app, use **Hand off**: read the message, see what was left out and edit it.
   It can be sent only after you confirm that you read it; any later change asks again.

These pages use existing authenticated GUI routes and session approvals. A run occupies
the session until it completes or is stopped, and settings changes cannot overlap it.
Experiments require Build mode; hand-offs from Plan mode are read-only. Saved commands,
artifacts and notes are local project data. Opening a page uploads nothing.

## Comparing models

Both versions stay in `.smok/team/runs/RUN_ID/` as described in
[teamwork](teamwork.md#model-council). **Use this version** applies only to files that are
still as they were when the comparison started, and creates a checkpoint, so **Undo and
pick again** takes it out while nothing else has happened since. A comparison made in
another chat or in the terminal is under **Use a version from an earlier comparison**.
Closing the page does not stop the models; **Stop** does.

## Evidence and restart behavior

Runs distinguish **denied**, **unanswered** (nobody answered the request in time),
**timed out**, **failed**, **inconclusive**, **measured** and **verified** outcomes. A
returned experiment or an exit code alone does not mark its task complete. Measurements stay open for review; an intentionally failed
command in a failure rehearsal is a measurement of that expected failure.
Verified promise checks cover their captured source and observed environment,
not general correctness. Their evidence becomes stale when those inputs change.

Task dependencies unlock only after a completed task or a verified check with
current evidence. When you select **Checks** for a Build prompt, those requirements are
recorded with the task. **Continue here** carries them into the next attempt
with fresh evidence and the usual permissions. Start a new prompt to change the list.
A successful retry of the same required command can resolve a previous failure.
Unrelated failed actions and unfinished steps still require review.

Verification requires matching observations from the main project. A branch,
worker or external engine cannot satisfy the main project's checks. Later edits
make the evidence stale and block dependent tasks until the check is repeated or
the user reviews the work. [Required checks](cli.md#required-checks) cover only
the commands and files observed. Users can explicitly mark reviewed work complete. The
**Checked** status is reserved for recorded check evidence. Older experiment records
that incorrectly treated a denial or measurement as completed are relabeled when
loaded, while later manual status decisions are preserved.

Council and edit workers require the project to be the Git repository root. Their
preflight runs before inference and explains how to initialize a fresh project or
open its repository root. Explicit initialization creates Git metadata only; it
does not stage files, create a commit, or alter an existing repository.

The revision-checked shared record is `.smok/workbench/state.json`; each execution
also has an atomic run file in `.smok/workbench/runs`. A different live process is
not treated as crashed. An interrupted record is shown for review and no shell
command is resumed by startup. **Continue here** sends a new explicit turn using current
files and saved task context.

The GUI shows recent run artifacts; older run files remain local. Core collections
are bounded and report when older items must be removed. There is no automatic
deletion of historical artifacts. Browser captures may contain project data and
should be reviewed before sharing, like other evidence.

For optional browser setup, see [Setup](setup.md#optional-browser-lab) and the
[browser workflow](gui.md#browser-journeys). Native engine authentication
and permission limits are described in [model connections](connections.md).

The exported journey uses `pytest-playwright`; install that in the target test
environment, set `BASE_URL` to the already running local app, and review the test
before executing it. The Smok browser extra installs Playwright itself.
