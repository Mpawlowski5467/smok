# Roadmap

Based on the [supplied Smok harness game plan](harness-gameplan.pdf) (October 18, 2026). Keep each phase
usable before expanding the scope. This file distinguishes implemented code from
release exit checks and future features.

## Engineering priorities for 15 December 2026

The shared coding loop now supports [required checks](cli.md#required-checks) in
Build prompts. The CLI, chat and Workbench distinguish a model finishing an answer
from the selected commands passing on the observed files. An unmet check keeps
the task in review. The next work should establish how reliably this helps people
finish real tasks.

| Priority | Work | Evidence needed to close it |
| --- | --- | --- |
| 1 | Qualify the checked workflow on fresh multi-file repairs, features and refactors. Include interruption during approval, restart and Continue. | Freeze tasks, profiles and limits before inference. Compare the same models with and without required checks. Publish independent correctness, edit scope, current checks, completion, latency and usage separately. Preserve every failure. |
| 2 | Extend first-use diagnostics from a file read to a checked edit and undo in a disposable project. | The probe requests only a fixture change and one exact check. Demonstrate success, denial, missing tool support and timeout with the original project untouched. Keep inference explicitly opt-in. |
| 3 | Support larger repositories efficiently. | Measure file scan latency and peak memory near the 5,000-file and 256 MiB limits. Offer explicit file scope with visible exclusions and prove that an edit inside that scope invalidates every affected check. |
| 4 | Qualify additional providers and the packaged application. | Exercise streaming, permissions, cancellation, recovery and accounting on each advertised route. Repeat native lifecycle and checked-edit tests on each supported platform. Resolve artwork rights, signing and installer gates before distribution. |

The [November experiment](engineering-model-results.md) passed the known byte-range
case 3/3 with Gemma. Both models scored 5/6 on the three fresh tasks after an audit
corrected a grader error. The original combined gate failed. Those results predate
required checks in normal chats and do not qualify this revision.

## Earlier plans and results

The 29 November [Workbench implementation](workbench.md) covers the seventeen
approved product ideas with explicit limits and project-local evidence. It is an
unreleased implementation increment, not a claim that every broader historical
milestone or model qualification gate below is complete.

The [28 November engineering status](current-status.md) records the subsequent
reliability implementation and remaining gates. The proposal and historical records
below retain their original scope; partially validated milestones are not complete.

## Product direction — October 21, 2026

Smok should turn an unfamiliar project into something the user can run, understand,
change, and verify, using their choice of local or hosted intelligence.
The next milestones prioritize dependable completion and a clear daily workflow.
Version targets below are proposed sequencing, not promised release dates.
All unchecked items are planned; the historical implementation record follows below.

### Current baseline: 0.12.2

The CLI, browser UI, and Apple Silicon desktop app share a Python coding loop with
approvals, diffs, checkpoints/undo, sessions, context controls, and budgets. Model
profiles, role routing, workers/councils, MCP, skills, recipes, browser tools, and
optional Docker/SSH execution already exist. Extend these foundations rather than
reimplementing them as new features.

The October baseline recorded 614 passing Python tests plus frontend, browser,
package, and local native checks. See [validation](validation.md). These are recorded
results, not checks rerun for this roadmap edit. Fresh-task model reliability remains
a gap: the audited Phase 12 comparison passed Qwen 4/8 and Gemma 1/8 attempts. The
later 64K Gemma parser result is 3/3 on a known regression, not general qualification.
Hosted-provider quality and broader runtime/platform validation remain open.

### Proposed sequence

| Milestone | Main outcome | Priority |
| --- | --- | --- |
| 0.13 | Reliable task completion, guided setup, qualified provider profiles | Now |
| 0.14 | GitHub-to-working-project MVP and clear change/verification workspace | Next |
| 0.15 | Codex backend pilot, controlled escalation, project workflows and task queue | After the core workflows qualify |
| Research | Reproducible demos, evidence-linked memory, outcome-based routing, and behavioral previews | Validate small prototypes before committing |
| Wider release | Licenses, secure credential storage, verified integrations/platforms, signed installers | Release gates across milestones |

## Phase 13: dependable coding and model setup — proposed 0.13

- [x] Record repeated byte-range validation on the [frozen November runtime](engineering-model-results.md#known-byte-windows-regression).
- [ ] Qualify on fresh multi-file fixes, small features, refactors, and interrupted/resumed
      tasks, with frozen inputs and independent graders; keep tuned regressions separate.
- [ ] Report correctness, verification on final bytes, completion, latency, and cost
      separately. Publish the sample size and limitations for every profile recommendation.
- [x] Extend setup diagnostics with an explicit, bounded generation/tool-use smoke test
      in a disposable workspace; distinguish connection success from coding capability.
- [ ] Offer measured profiles with context/hardware requirements and easy explicit
      selection. Do not silently promote a profile or infer quality from model discovery.
- [x] Add a [provider capability matrix](provider-capabilities.md) covering streaming, tools, reasoning controls,
      images, usage reporting, cancellation, and context limits.

Exit: a reproducible fresh-task report with predeclared acceptance thresholds,
no unexplained deterministic regressions, and an end-to-end first-use flow that
verifies a selected model and completes a checked edit. A successful setup probe
must not be presented as broad model qualification.

### Frontier models and external agent backends

Users should be able to choose local models, Claude, Kimi (Moonshot), and OpenAI
models, and eventually run tasks through Codex. Treat two integration types separately:

| Integration | Plan | Evidence needed before claiming support |
| --- | --- | --- |
| Claude model API | Qualify the existing Anthropic adapter and expose clear setup | Live tools, streaming, accounting, cancellation, and representative coding tasks |
| Kimi model API | Add a named Moonshot provider/profile using the documented compatible API | Provider-specific tool/reasoning behavior, usage, errors, and live coding checks |
| OpenAI model API | Qualify existing compatibility support; add Responses support where required by the selected models | Native response/tool lifecycle, supported controls, usage, and live task checks |
| Codex agent backend | Pilot the official local app-server integration in Phase 15 | Authentication, approvals, events, resume, cancellation, workspace changes, and budget limitations |
| Other providers | Keep custom endpoints and existing Gemini/OpenRouter routes; qualify incrementally | A published tested-capability record per route |

- [ ] Make endpoint, model, credential source, local/hosted status, and measured support
      visible in setup and the session header; use available model IDs rather than stale aliases.
- [ ] Keep provider API credentials distinct from subscription or agent-backend sign-in.
      Use supported authentication; do not assume a chat subscription provides API access.
- [ ] Preserve provider-specific state within its backend; use a compact evidence handoff
      when switching execution engines rather than pretending raw histories are interchangeable.
- [ ] Show unknown cost as unknown, respect advertised limits, and state where an external
      backend cannot enforce Smok's per-call budgets or permission semantics.

Planning references, checked October 21, 2026:
[Codex app-server](https://learn.chatgpt.com/docs/app-server),
[Claude APIs and agent SDKs](https://platform.claude.com/docs/en/cli-sdks-libraries/overview),
and [Kimi API overview](https://www.kimi.ai/help/kimi-api/api-overview).
Codex integration is a separate execution backend, not another Chat Completions model name.
Prefer a version-pinned local stdio pilot; review the documented experimental boundaries.

## Phase 14: from GitHub link to working project — proposed 0.14

**User outcome:** “Here is a GitHub link, owner/repo, or project name. Set it up and
show me how to use what it does.” For example, a web app opens with its main flow
checked; a CLI processes a sample input; a library runs a documented usage example.
Cloning, installing dependencies, or observing a running process alone is not success.

- [ ] Resolve URLs and owner/repo directly. For an ambiguous name, show candidate
      repositories with owner, description, license, and link before choosing one.
- [ ] Inspect README/setup guidance, manifests, lockfiles, runtime requirements,
      services, environment variables, license, and expected resource needs.
- [ ] Present a concrete setup plan: chosen revision, destination, environment,
      dependency commands, required credentials/services, startup, and success check.
- [ ] Start with public Python and Node CLI/web projects on Apple Silicon macOS.
      Identify unsupported stacks and required hardware/services honestly.
- [ ] Clone into a dedicated folder, record the commit, and use project-local dependency
      environments. Respect existing approval policy for install scripts and commands;
      repository content cannot grant itself additional permissions or secret access.
- [ ] Configure placeholders or sample data where documented; ask for truly missing
      secrets without putting them into generated reports or model context unnecessarily.
- [ ] Install, build, launch, and perform a representative functional check. Capture
      the URL, command, or output artifact that demonstrates the project's main purpose.
- [ ] Diagnose failures with bounded repair attempts and reviewable setup patches;
      keep upstream source changes explicit and preserve original evidence.
- [ ] Save a project runbook with revision, environment, commands, configuration names,
      checks, logs, start/stop actions, and cleanup ownership. Support resume after failure.
- [ ] Provide “Open”, “Run again”, “Stop”, and “Remove setup” actions with a preview of
      managed resources; preserve user data and describe side effects beyond file undo.

Exit: a fixed representative matrix of Python/Node CLI and web repositories completes
from clean workspaces, including restart and functional demonstration. Include failure
cases for missing credentials, unsupported platforms, ambiguous names, occupied ports,
and interrupted installs. Report blocked/partial outcomes rather than claiming success.
Public deployment, arbitrary system installers, and support for every repository are
outside this first milestone.

### Priority: GitHub setup plus replayable demos

Treat these as one flagship workflow: paste a repository, get a verified working
example, then reproduce it later. Promote the minimum replayable-demo experiment
into the Phase 14 MVP; richer export/sharing remains exploratory.

- [ ] Save the setup revision, environment requirements, dependency locks where
      available, startup command, sample inputs, and functional check as a local recipe.
- [ ] Replay that recipe in a fresh managed environment and compare expected behavior;
      surface unavailable dependencies and upstream drift as explicit outcomes.
- [ ] Keep credentials and personal sample data out of exported recipes. Include
      provenance and required external services without implying a fully offline bundle.

Exit: at least one supported CLI and one supported web project can each be set up,
functionally demonstrated, stopped, and reproduced from the saved recipe in clean
environments. Publish the broader supported-project matrix separately.

### Daily coding experience

- [x] Add a [changes and verification view](gui.md) joining diffs, touched files, actual
      check results, outstanding checks, completion status, and checkpoint restore.
- [ ] Save per-project test/lint/start commands, preferred profiles, context pins, and
      workflows using the existing settings and recipe infrastructure.
- [x] Show a task receipt with what changed, what was exercised, what
      remains unverified, and how to reproduce the result.

## Phase 15: controlled teamwork and repeatable work — proposed 0.15

- [ ] Pilot Codex as an external execution backend using the integration contract above.
- [ ] Expose existing local-first escalation in the UI: reason for switching, destination,
      context to be sent, and budget impact; retain explicit user controls and a local-only mode.
- [ ] Add a task queue and worktree dashboard for progress, checks, conflicts, candidate
      comparison, cancellation, and explicit acceptance of changes.
- [ ] Package useful workflows such as “fix failing tests”, “review this change”, and
      “set up this repository” with editable inputs and verifiable completion criteria.

Exit: users can follow and stop work, understand which engine acts on which files,
and inspect verification evidence before accepting a candidate. Engine switching must
not silently widen permissions, lose task constraints, or double-count usage.

## Distinctive feature experiments

These are product hypotheses, not claims that no other harness implements them.
Prioritize the first two because they extend Smok's setup and evidence foundations.

| Idea | User experience | Smallest useful experiment |
| --- | --- | --- |
| Reproducible project demo | Save “this repo actually works” as a replayable setup and functional demo, not just a chat transcript | Export a secret-free runbook pinned to a commit; replay it in a clean environment and detect drift |
| Evidence-linked project memory | Remember decisions, constraints, and known fixes with links to files/checks; flag facts when supporting code changes | Store a few approved facts with source hashes; invalidate stale entries after edits and support correction/deletion |
| Outcome-based model routing | Learn which of the user's configured models completes this project's task types within their budget | Opt-in local scorecard from verified outcomes; compare to fixed routing on held-out tasks before enabling suggestions |
| Behavioral change preview | Show how a feature behaves before and after an edit through the same sample inputs or UI flow | Capture a deterministic CLI/API example or browser journey on both revisions, alongside the diff |

Success measures: clean replay rate, stale-memory detection, verified completion per
unit cost/time, and whether users can spot behavioral regressions from the preview.
Do not rank models by their own confidence or treat model agreement as proof.

### Additional discovery backlog

These ideas are candidates for user feedback and small prototypes, not committed
release scope. They should build on the existing checkpoints, recipes, worktrees,
review, and model routing. No market-exclusivity claim is implied.

| Idea | Concrete user experience | First prototype and success criterion |
| --- | --- | --- |
| Turn a demonstration into a regression test | “This flow works now; make sure future changes keep it working.” Convert a recorded demo into an editable test | Generate one browser or CLI test from a reviewed example; show it passes the baseline and fails a deliberately broken variant without overfitting to incidental output |
| Explain a failure before spending on another repair | A failure card separates environment, dependency, configuration, and code problems, with evidence and the next diagnostic step | Handle missing runtime, occupied port, missing key, and failing assertion fixtures; label uncertain diagnoses and avoid repeating a disproven repair |
| Try an upstream update without risking my working copy | “Can I upgrade this GitHub project?” Replay its saved demo against the new revision in isolation and show changes | Compare old/new revisions with identical fixtures in separate environments; report regressions and keep the current setup until explicit acceptance; exclude irreversible data migrations from the prototype |
| Find a small alternative to an oversized dependency | “I only need the PDF extraction part.” Identify a documented library/CLI entry point and build a minimal wrapper | Demonstrate one narrow use case through a supported interface with provenance, license notes, and a test; avoid copying arbitrary upstream internals |
| Show competing implementation choices | “Show me the simplest option and the most extensible option.” Compare two working candidates against the same acceptance checks | Reuse council worktrees for two bounded candidates; display behavior, changed-file count, dependencies, and check results; user chooses explicitly |
| Stop when the task is demonstrably done | Agree on observable acceptance checks before a long task, then show which criteria have evidence | Create an editable task contract with required checks and constraints; distinguish passed, failed, unverified, and waived criteria without treating model self-assessment as proof |

Recommended exploration order: demonstration-to-test first, failure diagnosis second,
and upstream-update rehearsal third. Together they extend the initial setup into a
repeatable maintenance loop: get it running, preserve working behavior, and update it.
Acceptance contracts can be prototyped alongside the verification view. Alternative
implementations and minimal dependency wrappers are later experiments.

## Wider release gates

- [x] Select Apache-2.0 for source and documentation.
- [ ] Resolve artwork permissions and confirm distribution naming.
- [ ] Validate live hosted providers, Docker execution, and the SSH runner before
      advertising those paths as tested; retain route-specific limitations.
- [ ] Move saved credentials toward OS-backed secure storage with explicit migration.
- [ ] Define supported platforms, validate them, and sign/notarize applicable installers.
- [ ] Keep deterministic CI separate from explicit, budgeted live-model qualification.

## Historical implementation milestones

The following Phase 1–12 record is retained for provenance. Earlier unchecked exit
checks remain open unless later evidence explicitly closes them.

## Phase 1: terminal foundation

- [x] Python 3.12 package, uv environment, CLI entry point
- [x] Provider-neutral message blocks and events
- [x] Streaming Anthropic and OpenAI-compatible adapters
- [x] Bounded agent loop
- [x] Read, write, list, and shell tools
- [x] Per-action write and shell approval
- [x] `/model`, `/clear`, `/exit`, `/help`
- [x] Local JSONL event logs and one-task CLI mode
- [x] Protocol/tool/core tests and five coding eval tasks
- [ ] Live same-task validation on Qwen through Ollama and Claude through Anthropic

The first implementation also brings forward read-before-write hashes, file diffs,
line-range reads, and path confinement because they make the initial write tool safer.
Phase 2 extends these checks to targeted edits and undo.

## Phase 2: everyday coding

- [x] Exact, unique-string edits with unified diffs
- [x] Numbered/ranged reads and read-before-edit hashes
- [x] Ripgrep search and file globs
- [x] Ask, auto-edit, and full-auto permissions with per-project saved rules
- [x] Tab plan/build toggle with mutation enforcement in the core
- [x] Root and scoped AGENTS.md instructions, including freshness checks
- [x] Shadow Git checkpoints and conflict-aware `/undo`
- [x] LSP diagnostics, definition, and references; Python server integration
- [x] Self-check pass using actual diffs and recorded command results
- [x] Optional Docker shell backend with default network isolation
- [ ] Live Docker container validation (local daemon is stopped)

Implementation is complete; validation evidence and remaining endpoint/runtime checks
are recorded in [validation](validation.md). The GUI can begin after this phase.

## Phase 3: context and sessions

- [x] Durable JSONL state, `--resume`, `--continue`, and session listing
- [x] Provider usage, Anthropic preflight counting, and labeled local estimates
- [x] Retained large tool outputs with paginated retrieval by archive ID
- [x] Automatic/manual structured compaction at complete exchange boundaries
- [x] Anthropic prompt-cache breakpoints and cache-aware usage accounting
- [x] Tree-sitter repository map for Python, JavaScript, and TypeScript
- [x] Persistent todo tool, including plan-mode support
- [x] Editable handoff export and fresh-session import
- [x] Per-run token/dollar budgets, turn caps, and shared model-call caps
- [x] CLI context X-ray with pin/drop and configured-price comparison
- [ ] Live frontier token-count/cache-hit billing validation (API key unavailable)

Model-specific context limits and price data are explicit profile settings; built-in
working limits are conservative defaults, not model specifications. Preflight counts
and local heuristics remain estimates. See [validation](validation.md) for checks.

## Phase 4: extensions

- [x] Official Python MCP SDK; configured stdio and Streamable HTTP servers
- [x] Lazy startup, namespaced tools, per-call approvals, and local plan-mode allowlists
- [x] Skill metadata discovery and on-demand instruction loading
- [x] Before/after shell hooks, failure blocking, backend reuse, and approval scopes
- [x] Markdown slash commands and parameterized prompt templates
- [x] Declarative plugin bundles with namespaced skills, commands, hooks, and recipes
- [x] Agent-authored extensions and atomic mid-session reload
- [x] Sequential recipes sharing budgets and stopping on errors or denial
- [x] Uncommitted/branch Git review through a temporary plan-mode workflow
- [x] Bounded web fetching and Brave/SearXNG search
- [x] Playwright MCP browser navigation, interaction, snapshots, and screenshot retention
- [x] Live local-model extension workflow and isolated browser validation
- [ ] Production Brave search request (API key not configured)

Implementation and setup are documented in [extensions](extensions.md), with tests
and live evidence in [validation](validation.md). Browser/MCP effects are outside
workspace undo, and model review findings still require human judgment.
Any integration with Veil should be a separate, explicit adapter-layer feature.

## Phase 5: local and frontier teamwork

- [x] Fresh-context workers with enforced tool restrictions and asyncio concurrency
- [x] Model routes per role and plan/build mode
- [x] Local-first escalation on failed commands, repeated calls, or iteration limits
- [x] Compact evidence handoffs, denial-aware routing, and shared concurrent budgets
- [x] On-demand oracle and read-only local shadow comparisons
- [x] Two/three-model councils with isolated worktrees, checks, and optional judge
- [x] Explicit candidate acceptance with conflict checks and undo
- [x] Session-owned background processes with bounded output polling and cleanup
- [x] Bounded SSH runner protocol with Docker-only remote shells and patch return
- [x] Logged-task replay on isolated snapshots with optional system-prompt experiments
- [x] JSONL by default for `smok -p`, CLI commands, examples, and validation
- [ ] Live local-to-frontier comparison (frontier API key unavailable)
- [ ] Live homelab SSH/Docker validation (runner not configured; daemon stopped)

See [teamwork](teamwork.md) and [validation](validation.md). Shadow scores measure
text agreement, not correctness. Worktrees isolate files but are not host-command
sandboxes. Remote jobs return reviewable patches and never merge automatically.

## Phase 6: GUI and desktop

- [x] Loopback FastAPI server and React/shadcn-style Radix components over WebSockets
- [x] Streaming chat, collapsible tool calls, and per-change accept/reject approvals
- [x] Reconnectable approval controls with exact-scope always-allow rules
- [x] Model/session pickers, CLI watching, context pin/drop, usage and cost previews
- [x] Checkpoint restoration and isolated branches with saved conversation context
- [x] Settings forms for model profiles, API keys, MCP servers, and permission rules
- [x] Validated drag/drop images and vision payloads in both provider adapters
- [x] Reviewed, revocable, expiring read-only local session links
- [x] Browser dictation with review-before-send and explicit compatibility handling
- [x] Background activity, workflow controls, and bounded process output inspection
- [x] Self-contained Tauri macOS app with workspace picker, native window, and tray
- [x] Backend tests, desktop/mobile browser checks, and live local-model GUI evaluation
- [ ] Live frontier vision and physical microphone transcription checks
- [ ] Native validation on Intel macOS/Linux; signing and notarization for distribution

See [GUI setup and boundaries](gui.md) and [validation](validation.md). Share links
remain on loopback. Voice availability and speech-service privacy depend on the browser.
The local native build is usable; external distribution remains a release task.

## Phase 7: evaluation and model tuning

This milestone extends the original six-phase plan, as requested after Phase 6.

- [x] Twenty coding tasks with independent graders and explicit changed-file scope
- [x] Fifteen tuning tasks and five separate holdout tasks
- [x] CI checks that reject broken fixtures and accept reference solutions
- [x] Lean/full prompts, enforced tool-set presets, and exact/whole-file edit controls
- [x] Settings forms, routed model behavior, session persistence, and profile-aware previews
- [x] Repeated model/profile matrices with recorded source/task/config fingerprints
- [x] Atomic JSON/Markdown reports, paired comparisons, and complete usage/cost accounting
- [x] Shared run budgets, per-task deadlines, and compatible interrupted-run resume
- [x] Live local-model tuning and held-out validation, with failures retained
- [ ] Frontier model comparison and repeated multi-model quality measurements

See [evaluation and model tuning](evaluation.md). Small fixture results are not public
benchmark scores; profiles are never silently promoted to workspace defaults.

## Phase 8: reliability and completion

This milestone follows the Phase 7 timeout findings and the user's selected scope.

- [x] Review current edits before the next response, with fresh review after further changes
- [x] Avoid redundant final-response review requests and repeated scans after reads
- [x] Remember denied actions per turn across equivalent file tools and shell timeouts
- [x] Optional turn deadlines spanning routing, approvals, tools, and model responses
- [x] Preserve partial edits, checkpoints, valid history, and usage on expiry
- [x] CLI flags, saved session limits, GUI controls, and explicit incomplete outcomes
- [x] Cancellation, denial, review, CLI, and GUI regression coverage
- [x] Focused live replay of selected Phase 7 failures, including retained failures
- [x] Rebuilt and verified native/package artifacts, including the macOS bundle signature
- [x] Retain known written bytes for consecutive edits while detecting external changes
- [x] Advertise and enforce fixture execution capabilities before generation
- [x] Repeated interval/CSV completion under the original 180-second deadline
- [x] Stronger interval boundary checks, saved-repair rescoring, and fresh validation

See [reliable completion and turn limits](reliability.md). In 0.8.1, all six original
interval/CSV replay turns completed within the deadline, and CSV passed all three
checks. Stronger grading exposed two interval boundary errors; three fresh attempts
then passed the clarified contract in 77–96 seconds. Historical failures and grading
limitations remain recorded in [validation](validation.md). Broader repeated,
multi-model, and fresh held-out measurements remain open work.

## Phase 9: setup and release readiness

This milestone builds on Phase 8 with first-use guidance and repeatable local validation.

- [x] Read-only `--doctor` diagnostics with human-readable and JSON output
- [x] Explicit, bounded model discovery without generation or automatic installation
- [x] Configuration/credential checks with secret-safe reports and actionable fixes
- [x] Desktop welcome/sidebar setup checks and a path back to model settings
- [x] Reusable archive verification for source parity, version alignment, and private-file exclusion
- [x] Reusable native bundled-server checks in a disposable workspace
- [x] Package checks in CI after frontend and distribution builds
- [x] Setup guide separating local checks, model discovery, and actual generation

Validation and built artifacts are recorded in [validation](validation.md). Local
artifact checks do not certify public-release readiness; signing, artwork permissions, other
platforms, and the outstanding live integrations remain explicit release work.

## Phase 10: project workflow reliability

This milestone extends evaluation to multi-file changes with real project test commands.

- [x] Six new standard-library projects, with four tuning and two held-out cases
- [x] Read-only public tests, scoped guidance, and separate independent graders
- [x] Explicit shell opt-in and exact permitted check commands in the model's context
- [x] Successful project checks must cover the final source snapshot
- [x] Monotonic event times and per-request/tool timing, including interrupted work
- [x] Remaining-time guidance during bounded turns, including routed primary work
- [x] Source package validation includes the new suite, references, and graders
- [x] Regression, live replay, workflow, and local artifact validation
- [x] Public CLI-port boundary regressions and current-request coverage in reviews
- [x] Explicit reasoning control in compatible profiles, CLI sessions, and model settings
- [x] Three complete passing replays each for CLI-port and manifest regressions
- [ ] Further completion and correctness tuning, validated on additional fresh tasks

See [project workflow reliability](project-workflows.md). Evaluation distinguishes
correctness, actual verification, and completion. The original dependency-ordering
holdout is now a known regression case; further tuning on it is not held-out evidence.
Both final dependency-ordering replays passed within 180 seconds. The six new project
attempts passed four cases under a separate 300-second limit. The 0.10.1 follow-up
passed all three repeats each for configuration CLI-port validation and manifest
completion under that same limit, using the opt-in no-thinking profile. The public
configuration tests were strengthened; its task fingerprint changed. Model defaults
remain unchanged. Full outcomes, retained failures, and the limits of these known-task
measurements are recorded in [validation](validation.md).

## Phase 11: model qualification and profile selection

This milestone compares provider-default and no-thinking settings on new projects,
then makes explicit profile selection easier without changing workspace defaults.

- [x] Four fresh project fixtures with public checks and independent graders
- [x] Reference checks and plausible faulty repairs exposing independent coverage
- [x] Labeled effective profiles and task splits in the frozen evaluation plan
- [x] Offline qualification with complete paired coverage and separate split analysis
- [x] Separate correctness/completion regressions and shared-pass latency comparisons
- [x] Explicit YAML export of tested controls without connection or default settings
- [x] Fixed local comparison: four tasks, two profiles, two repeats, original 300-second limit
- [x] Updated validation evidence and verified local app/packages
- [x] Release/join regression coverage, bounded empty-response recovery, and explicit repair profile
- [x] Three complete passes for each current regression fixture with the same opt-in Gemma profile
- [x] Additional fresh tasks across models in Phase 12

See [model qualification](model-qualification.md) for the predeclared comparison and
selection rules. No profile is automatically promoted; inspected cases become known
regressions rather than remaining fresh holdouts.

The original local comparison passed 5/8 no-thinking attempts and 2/8 default attempts:
three paired gains and no paired regressions. The candidate remains opt-in. Release
selection failed all attempts, and join completion was inconsistent; there is no
general reliability or speed claim. The [paired results](model-qualification-results.md)
and [validation](validation.md) retain these failures and explain the selection limits.

The 0.11.1 [repair follow-up](repair-reliability.md) records three complete release
passes and three complete join passes in separate fixed validations using the same
Gemma no-thinking profile, runtime, and 300-second/16-call limits. Public regressions
now cover the observed syntax, validation, ordering, and nested-copy defects.
All failed trials and the interrupted wording experiment remain recorded; the
Qwen27 profile still failed release selection. Model defaults remain unchanged,
and these known-task results do not establish general model reliability.

## Phase 12: fresh-project qualification across models

This milestone compares the installed Gemma and Qwen repair profiles on four new
projects and makes the model/profile pair an explicit selection.

- [x] Four fresh projects with immutable public checks and independent graders
- [x] Failing seeds, passing references, and faulty repairs proving independent coverage
- [x] Alternating complete model/variant order across tasks and repeats
- [x] Cross-model qualification with matched coverage and separate regression/latency evidence
- [x] Explicit role-based YAML export to the selected model without default changes
- [x] Fixed comparison: four projects, two installed models, two repeats
- [x] Recorded results, local package/app checks, and updated usage guidance

See [cross-model qualification](cross-model-qualification.md). These projects become
known regressions after inspection; the milestone does not imply general model
superiority or automatically promote a model.

The run recorded all 16 planned attempts without adaptive changes or reruns. The
[post-run contract audit](phase12-contract-audit.md) gives **Qwen 4/8 and Gemma 1/8**
complete passes. It corrected one false pass in the frozen grader's deletion-shape
coverage and rechecked every saved repair without inference. Original reports remain
intact. The comparison verdict is a tradeoff; defaults remain unchanged.

## Phase 12 repair follow-up: 0.12.1–0.12.2

- [x] Public input/parser regressions and thirteen faulty repairs rejected by both checks
- [x] Offline coverage replay of all sixteen original saved repairs, without inference
- [x] Stable request prefixes with transient, accounted countdown hints
- [x] Related edits reach a check before review; unreviewed completion stays withheld
- [x] Complete automated regression suite, retained trial receipts, and model results guide
- [x] Repeated Gemma rename/event passes on the recorded earlier runtime
- [x] Compaction reread notice, bounded truncation recovery, and remaining-call hints
- [x] Explicit temperature/top-p settings, saved profiles, and legacy-report exports
- [x] Fixed live parser validation of the published review sequence and recovery revisions
- [x] Command-parser completion: 3/3 with the final runtime and explicit 64K Gemma profile
- [ ] Repeated byte-range completion on the final runtime
- [ ] Additional fresh projects for qualification after tuning

See the [repair follow-up](phase12-repair.md),
[parser recovery trials](phase12-parser-resolution.md), and [model results](model-results.md).
All failed pilots, the interrupted Qwen3.8 run, and changed experimental limits remain
visible. Each live result belongs to its recorded runtime and controls. Completed
validation runs can contain failed cases; they do not by themselves establish reliability.
The final 64K parser plan passed all three attempts; the same runtime's 32K plan
passed 1/3. The working-context change is explicit and does not change global defaults.

## Source preview and future releases

The public source repository is [Mpawlowski5467/smok](https://github.com/Mpawlowski5467/smok).
It is a development preview with setup, capability, evaluation, and contribution guides.
This does not publish a package or a signed desktop installer.

Before wider distribution, resolve artwork permissions, confirm package naming,
complete live provider and platform exit checks, and finish signing/notarization.
Measured local model support and remaining reliability work are documented separately
from implemented adapter routes in the [model results](model-results.md).
