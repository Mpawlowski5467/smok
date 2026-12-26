# Workbench

Open **Workbench** from the project toolbar. Plan, Lab, Review, and Handoff share
project records in `.smok/workbench`. This is an unreleased extension to 0.12.2.
It adds usable, bounded versions of the seventeen approved ideas. The table below
states the implemented behavior and its limits, rather than implying autonomous
correctness or general model qualification.

| Idea | Available workflow | Boundary |
| --- | --- | --- |
| Resolve model disagreement with evidence | Lab → Test competing hypotheses: enter two predictions and a discriminating command; inspect measured support or an inconclusive result. | Predictions and experiment are explicitly supplied. A matching prediction is not proof of its explanation. |
| Compare working implementations | Lab → Compare implementations runs the identical command against disposable current/checkpoint/council variants; Browser can compare two local URLs with the same journey. | Outputs, screenshots and text differences are evidence, not an automatic winner. Dependencies excluded from copies may need explicit setup. |
| Turn demonstrated behavior into a check | Browser journeys export an inspectable Playwright test; Review stores approved project promises; Lab accepts a deliberately broken patch as a negative control. | Test files and app startup remain explicitly reviewed setup. A failing negative control may have unrelated causes. |
| Undo by purpose | Lab → Preview a targeted undo selects checkpoint paths and generates a reverse patch against current files, preserving nonconflicting later work. | Text files only; conflicts are refused. It is a proposal, not an automatically applied semantic undo. |
| Consult a frontier model with a small example | Handoff → Consultation previews selected files and a synthetic example, then sends the exact reviewed text to the selected configured model. | No tools, implicit repository reads or chat history. API/provider billing applies. Filtering cannot prove text is secret-free. |
| Evidence that ages with the project | Promise and undo evidence include source/environment fingerprints. Review recomputes freshness after source changes. | Only recorded paths and observed environment are covered; dependencies, remote services and secret values are excluded. |
| Point at the running UI | Browser captures expose screenshot element selection, selectors, bounded DOM context, errors and optional page-provided source hints; attach a project note. | Separate fresh local-browser contexts; hints are unverified. The app must already be running. |
| Choose the size of a change | Plan stores small repair, cleanup or redesign plus constraints. Model context refreshes this guidance each iteration. | Scope is prompt guidance; permission controls remain the enforcement mechanism. |
| See task dependencies and progress | Plan shows durable tasks, dependencies, steps, live actions, receipts and links back to chats. | This is an explicit dependency graph; it does not infer an entire plan from arbitrary project history. |
| Review by behavioral outcome | Review groups named outcomes with paths and recorded check evidence; the model can propose outcomes as it works. | Outcome labels are proposals. Recorded commands alone do not establish final-file correctness. |
| Resolve decisions without losing other work | The decision tray records options and resolutions while the current run continues. The model can request a decision and reads current resolutions on subsequent iterations. | Pending decisions appear in guidance; they do not silently grant tool permission. |
| Resume durable work after interruption | Tasks retain completed steps and uncertain actions. Exact owner leases distinguish a crash from another live Smok instance. | Interrupted work requires inspection and explicit continuation; commands are never automatically replayed. |
| Continue across Smok, Codex and Claude Code | Handoff creates an inspectable context packet and starts a selected engine while retaining task identity, approvals and evidence. | Native engines access the selected main workspace under their displayed permissions. This is context transfer, not migration of proprietary engine state. |
| Detect a run that is going in circles | Repeated tool failures, repeated commands and edit oscillation produce recorded suggestions and visible status. | Suggestions are conservative; the watchdog does not invent a repair or silently spend on another model. |
| Rehearse compatibility with consumers | Register workspace subdirectories and their checks; Lab tests baseline and patched copies. | Up to five explicitly registered consumers. Patch paths are relative to each consumer; no discovery of unrelated repositories. |
| Rehearse failures | Lab runs owned disposable failed-command, timeout and server-exit fixtures. | It does not kill the real Smok server or prove recovery of arbitrary external applications. |
| Give the dragon a useful role | Its state reflects work, approvals, failures and missing activity; click it to reach relevant controls. | Inactivity is an observation, not proof that a model is stuck. |

## A practical first pass

1. In Plan, add the task, choose scope and list constraints. Add dependencies when
   a task must wait for another to complete. Continue an eligible task in the current chat.
2. Use Lab to investigate a disagreement or compare a candidate. Review each command
   approval: the displayed directory is a disposable copy. Host execution still has
   host permissions; choose Docker in Settings when an OS isolation boundary is needed.
3. In Review, name the behavior that changed and associate its paths and checks.
   Add a promise only for a repeatable check you understand, approve it, and recheck.
4. For another engine, prepare a Handoff packet, inspect exclusions and edit the
   outgoing text. Choose the destination and execute only after reviewing it.
   Consultation is the separate text-only route.

The workbench uses existing authenticated GUI routes and session approvals. A run
occupies the session until it completes or is stopped, and settings changes cannot
overlap it. Experiment execution requires Build mode; native Plan-mode transfers
are read-only. Saved commands, artifacts and notes are local project data. They are
not uploaded simply by opening the Workbench.

## Evidence and restart behavior

Runs distinguish **denied**, **timed out**, **failed**, **inconclusive**, **measured**
and **verified** outcomes. A returned experiment or an exit code alone does not
mark its task complete. Measurements stay open for review; an intentionally failed
command in a failure rehearsal is a measurement of that expected failure.
Verified promise checks cover their captured source and observed environment,
not general correctness. Their evidence becomes stale when those inputs change.

Task dependencies unlock only after a completed task or a verified check with
current evidence. When you select **Checks** for a Build prompt, Plan records those
requirements with the task. **Continue** in Smok carries them into the next attempt
with fresh evidence and the usual permissions. Start a new prompt to change the list.
A successful retry of the same required command can resolve a previous failure.
Unrelated failed actions and unfinished steps still require review.

Verification requires matching observations from the main project. A branch,
worker or external engine cannot satisfy the main project's checks. Later edits
make the evidence stale and block dependent tasks until the check is repeated or
the user reviews the work. [Required checks](cli.md#required-checks) cover only
the commands and files observed. Users can explicitly mark reviewed work complete. The
Verified status is reserved for recorded check evidence. Older experiment records
that incorrectly treated a denial or measurement as completed are relabeled when
loaded, while later manual status decisions are preserved.

Council and edit workers require the project to be the Git repository root. Their
preflight runs before inference and explains how to initialize a fresh project or
open its repository root. Explicit initialization creates Git metadata only; it
does not stage files, create a commit, or alter an existing repository.

The revision-checked shared record is `.smok/workbench/state.json`; each execution
also has an atomic run file in `.smok/workbench/runs`. A different live process is
not treated as crashed. An interrupted record is shown for review and no shell
command is resumed by startup. Continue sends a new explicit turn using current
files and saved task context.

The GUI shows recent run artifacts; older run files remain local. Core collections
are bounded and report when older items must be removed. There is no automatic
deletion of historical artifacts. Browser captures may contain project data and
should be reviewed before sharing, like other evidence.

For optional browser setup, see [Setup](setup.md#optional-browser-lab) and the
[browser workflow](gui.md#workbench-browser-journeys). Native engine authentication
and permission limits are described in [model connections](connections.md).

The exported journey uses `pytest-playwright`; install that in the target test
environment, set `BASE_URL` to the already running local app, and review the test
before executing it. The Smok browser extra installs Playwright itself.
