# Coding evals

Start with the [model results overview](../docs/model-results.md) for recorded
outcomes and their limits. Version 0.12.2 adds bounded recovery and explicit sampling
controls. The [parser follow-up](../docs/phase12-parser-resolution.md) records **3/3**
complete passes with an explicit 64K-context Gemma profile; its 32K-context validation
remains **1/3**. These are known regressions, separate from the original comparison
and from fresh-project qualification. Failed pilots and fixed validations are retained.

## Evidence rules

These rules apply to every suite. Results recorded before them keep their original
reports; older verdicts in `docs/` were produced under the earlier, weaker rules.

**Repeats.** `run.py` defaults to `--repeats 3`, and to a shared cap of 400 model
requests per repeat unless `--max-requests` is given. `--repeats 1` stays available for
a quick smoke run. Any report or qualification with fewer than three repeats per task
carries a warning, and one repeat cannot measure flakiness at all.

**Pass rates.** Each summary row (`report.json` `summary`, and the tables in
`report.md`) gives the pass count, the sample size (cases, distinct tasks, repeats per
task), the pass rate, and its Wilson 95% interval. Intervals count each case once;
repeats of one task are correlated, so read them as optimistic. `task_majority_*` gives
the same interval with tasks as the unit. `per_task` and `flaky_tasks` list tasks whose
repeats disagree.

**Capability and process.** `passed` still requires everything. It is now also split:
`capability_passed` is the independent grader plus the scope check; `process_passed` is
harness compliance: a completed turn, the task's `expected_tools`, self-run project
checks on the final files, and undo/self-check for tasks that require them. A model
that writes a correct repair but never runs the project tests fails process, not
capability.

**Efficiency.** Summaries aggregate per-case data: input and output tokens per solved
case (all tokens spent in the group, failures included, divided by passing cases),
cache-read ratio (`cache_read_input_tokens / input_tokens`), tool-error rate (failed or
denied tool calls over all tool calls), median model calls to a pass, median seconds
to a pass, and median seconds overall.

**Comparisons.** `qualify.py` tests paired per-task outcomes with an exact two-sided
sign test; with one repeat per task this is the exact McNemar test. Repeats are
combined per task before testing because they are not independent samples. The verdict
is `candidate_supported` only with no observed regression, at least six distinct tasks
(fewer can never reach p < 0.05), and a significant test (p < 0.05) for the pass gain,
or for time on shared passes together with a median time reduction of at least 10%.
An observed advantage that misses these thresholds is `insufficient_evidence`. The
result's `statistics` block records the counts and p-values. The test is not corrected
for trying many candidates; treat one significant result among many attempts with care.

**Prompt hints.** By default the runner tells the model which files it may change and
the exact project check commands, which overstates how well a model localises a fault
by itself. `--no-hints` withholds both. Scope is still enforced (out-of-scope writes are
denied, and any out-of-scope change fails the case), shell commands stay limited to the
task's exact allowlist, and the runner executes the withheld checks itself on the final
files; that result replaces the self-run requirement and counts towards capability. The
variant is recorded as `prompt_hints` (`full` or `none`) in the run specification, every
result, and every summary. `--compare` refuses to mix variants unless
`--compare-mixed-hints` is given, and a run cannot be resumed under the other variant.
`--no-hints` removes only what the runner adds: several task prompts and fixture guides
name the files or the test command themselves.

```sh
uv run python evals/run.py --suite phase13 --split holdout --no-hints \
  --model ollama/YOUR_INSTALLED_MODEL --allow-tools --allow-shell
```

## Holdout hygiene and private holdout sets

The holdout tasks in this repository are public and have been reused across many
recorded runs, so they work as a regression set, not as unseen evidence. Reports label
them `public holdout (reused)` and attach a warning. For evidence about unseen tasks,
keep a private set outside the repository:

```text
~/smok-private-holdout/      any directory outside this repository
  tasks.json                 a JSON list of tasks, same schema as phase13_tasks.json
  checks/<task-id>.py        independent graders named by each task's "check_file"
  solutions.json             {"<task-id>": {"<path>": "<repaired content>"}}
```

Each task needs `id`, `prompt`, `files` (the broken fixture), `allowed_changes`, and
`check_file` (or an inline `check`); `shell_commands` and `verification_commands` are
optional and follow the in-repo rules. Omit `split` or set it to `holdout`. Task IDs
must not reuse IDs from the selected suite. `solutions.json` (or another file given
with `--holdout-solutions`) is used only for the authoring check and is never shown to
a model.

```sh
# Offline authoring check: every seed must fail, every reference solution must pass.
uv run python evals/run.py --holdout-tasks ~/smok-private-holdout/tasks.json \
  --validate-holdout

# Use it: the private tasks replace the suite's in-repo holdout tasks.
uv run python evals/run.py --suite phase7 --split holdout \
  --holdout-tasks ~/smok-private-holdout/tasks.json \
  --model ollama/YOUR_INSTALLED_MODEL --allow-tools

# Or set it once for command-line runs.
export SMOK_EVAL_HOLDOUT="$HOME/smok-private-holdout/tasks.json"
```

Such runs are labelled `private holdout`; the report stores task IDs and fingerprints
but not the location of the set. The loader refuses a tasks file inside this
repository. Reports and evidence under the Git-ignored `evals/results/` contain the
private prompts and fixture files, so do not publish them. A private task stops being
unseen once you have read its failures and changed prompts, profiles, or harness code
in response: retire it to a regression set and write a replacement. Sending a private
task to a hosted provider also discloses it to that provider.

## Offline smoke gate

`tests/test_eval_smoke.py` runs on every pull request and every push to `main`. A
recorded model (no provider, no network) drives the real agent loop through `run.py` and
the real graders on three small tasks with three repeats, and asserts the verdicts, scope
enforcement, flakiness, intervals, and metric fields. It checks that the harness and its
reporting still work; it says nothing about any model's quality.

```sh
uv run pytest -q tests/test_eval_smoke.py
```

The additional `--suite phase13` contains three fresh holdout workflows:
`tenant-round-robin` repairs fair scheduling and input validation,
`streaming-digests` implements bounded file reads and hash selection, and
`rectangular-rotation` checks rectangular shapes and independent deep copies. Each
task permits edits to two package modules, keeps public tests read-only, and requires
the exact public check command after final edits. Independent graders verify edge
cases and scope separately. Adding this suite does not change historical suite results.

```sh
uv run python evals/run.py --suite phase13 --list --split holdout
uv run python evals/run.py --suite phase13 --split holdout \
  --model ollama/YOUR_INSTALLED_MODEL --variant baseline --allow-tools --allow-shell
```

Version 0.12 adds `--suite phase12`: four original projects and alternating complete
model/variant execution order. `qualify.py --candidate-model MODEL` compares two
explicit model/profile pairs within one run and exports a `baseline` or `candidate`
selection. See the [cross-model protocol](../docs/cross-model-qualification.md).

Version 0.11.1 adds `--variant focused-repair` (lean prompt, minimal tools, explicit
no-thinking). Release/join public tests now cover the observed whitespace and nested
aliasing defects; their changed fingerprints cannot be pooled with the original
Phase 11 comparison. See the [regression follow-up](../docs/repair-reliability.md).

Version 0.11 adds `--suite phase11`: four fresh project tasks for profile qualification.
`python evals/qualify.py RUN/report.json` reads a labeled matrix offline, separates
correctness/completion regressions from latency, and exports controls only after an
explicit `--export-profile FILE --select VARIANT`. See the
[qualification protocol and selection rules](../docs/model-qualification.md).

Version 0.7 adds the default `phase7` suite: 20 tasks, split into 15 tuning and five
holdout cases. It supports profile/model matrices, repeats, shared budgets, independent
graders, resumable reports, and paired comparisons. See the [evaluation guide](../docs/evaluation.md).
Older Phase 1/2 tasks and the Phase 3–6 integration scripts remain available explicitly.

Version 0.10 adds `--suite phase10`: six multi-file project workflows with public tests,
independent graders, required execution against final source, and timing evidence.
See the [project workflow guide](../docs/project-workflows.md). These fixtures require
both `--allow-tools` and `--allow-shell`; only their exact documented check command is
approved. The Phase 7 default is unchanged.

Version 0.10.1 adds `--variant no-thinking`, an explicit `reasoning_effort: "none"`
request for compatible models. Provider defaults stay unchanged. The configuration
fixture's public tests now cover CLI-port boundaries; its new task fingerprint must
not be pooled with earlier results. Independent graders are unchanged.

Each task starts in a fresh disposable fixture. The agent uses the same core and tools
as the CLI, including checkpoints and self-check. A separate deterministic check
verifies files and edge cases; a model's claim of success does not count as a pass.

```sh
uv run python evals/run.py --list --split all
uv run python evals/run.py --model ollama/YOUR_INSTALLED_MODEL --variant baseline --variant lean-coding --allow-tools
uv run python evals/run.py --suite phase1 --model anthropic/YOUR_MODEL_ID --allow-tools --task fix-addition

uv run python evals/run.py --suite phase2 --model ollama/YOUR_INSTALLED_MODEL \
  --allow-tools --allow-shell --allow-lsp --max-iterations 16 --task-timeout 360

uv run python evals/phase3.py --model ollama/YOUR_INSTALLED_MODEL \
  --allow-tools --allow-shell --timeout 900

uv run python evals/phase4.py --model ollama/YOUR_INSTALLED_MODEL \
  --allow-tools --timeout 1200

uv run python evals/phase4_browser.py --allow-browser \
  --server /absolute/path/to/playwright-mcp --browser /absolute/path/to/chrome
```

Phase 1's five tasks cover a bug fix, normalization, CSV aggregation, config editing,
and a new utility. Phase 2 adds:

- `search-edit-verify`: glob/grep discovery, scoped AGENTS.md, exact edit, a real check,
  self-review, and restoration of the original fixture through undo.
- `lsp-repair`: Python diagnostics, definitions, references, a targeted fix, refreshed
  diagnostics, self-review, and undo. Install the `lsp` extra first.

`--allow-tools` permits file writes/edits. From 0.8.1, the model sees only authorizable
built-in tools, with the execution restrictions stated before generation. Omitted
tools are also blocked in the core; extensions, hooks, MCP, and background processes
are unavailable in these fixtures. Shell calls remain disabled unless
`--allow-shell` is supplied; server startup needs `--allow-lsp`. Endpoint inference
uses the selected model; frontier runs use your API account. No models, Docker images,
or project dependencies are downloaded by the runner.

Reports contain pass/fail, call count, token totals, timing, successful tool counts,
self-check count, check output, and Phase 2 undo results. Phase 2 additionally requires
specified tools to have succeeded. Events and pre-undo generated files are saved under
Git-ignored `evals/results/`. `check_passed` measures file correctness even at a limit;
`passed` additionally requires a completed turn and the task's tool/undo checks.

Reports also show retained attempt counts, interruptions, unfinished attempts, retries,
and all-attempt budget consumption. Case scores and per-profile summaries use the
final recorded result per case, including failures; a retry is not another independent
repeat. Interrupted work
still contributes to the whole-run budget even if a later attempt finishes the case.
`qualify.py` downgrades an otherwise supported candidate to `exploratory_interrupted`
when its selected comparison includes interrupted, unfinished, or retried attempts.
Run a fresh fixed matrix before using that apparent advantage to select a profile.
These additions preserve earlier reports and results rather than rewriting their scores.

These are smoke evals, not a general coding benchmark. Temporary directories separate
fixture data but do not sandbox host commands or generated Python. Usage includes
repeated context and final/review calls; provider counts are used when available.
The Phase 3 ledger distinguishes provider usage from reserved estimates.

The Phase 3 runner uses a dedicated fixture under its results directory so the actual
resumable sessions and output archives remain inspectable. The fixture has its own
Git repository so parent ignore rules do not suppress checkpoints. It plans a small repair,
retrieves a marker beyond a long tool preview, saves and reopens the session, lowers
the configured working limit to force automatic compaction, and continues the repair.
An independent check verifies arithmetic behavior, the public name, and an unchanged
docstring. It then exports a handoff and checks recall in a fresh session. All model
history comes from the live run; no synthetic warm-up messages are inserted.

The report records each stage, invariant checks, usage ledgers, and both session IDs.
The fixture, JSONL journal, handoff, and archived output remain in `results/.../workspace`.
Do not use these generated files as general configuration or instructions. Run limits
and provider protocol/cache contracts are tested independently in the automated suite.

If the overall deadline interrupts handoff after the repair stages passed, continue
only the export/recall check with `--finish-handoff results/PRIOR_RUN` (use the path
relative to your current directory). The continuation writes a separate report linked
to the initial result; it does not erase the timeout or rerun completed coding stages.

## Phase 4

`phase4.py` creates a separate Git fixture with a declarative plugin, skill, command,
formatter hook, and two-step recipe. The live model repairs arithmetic through the
command/skill, calls a real stdio MCP fixture, searches and fetches a local HTTP source,
writes its exact marker, authors and reloads a skill, runs the recipe, and reviews a
newly introduced regression. Independent checks verify the repair, hook marker,
successful tool calls, retrieved source marker, new catalog entry, completed recipe
steps, and unchanged files during review. A simple finding-content check verifies
that review identified the seeded arithmetic defect; it does not grade general
review quality or severity calibration. Every stage and JSONL event is retained.

`--allow-tools` explicitly approves tools in this disposable fixture, including shell
hooks and local MCP/web operations. It is not an OS sandbox. The local search service
implements the SearXNG JSON response shape; it does not exercise a production search
account. The runner never downloads models, browsers, or MCP servers.

`phase4_browser.py` uses a separately installed Playwright MCP executable and an
existing Chrome/Chromium binary. It launches an isolated headless profile, visits a
temporary loopback counter page, reads its accessibility snapshot, clicks its button,
checks the counter change, and retains a screenshot through Smok's artifact handling.
It does not connect to existing personal tabs or logins. The tested server is
`@playwright/mcp@0.0.83`; schemas are discovered through the same registry as model tools.

## Phase 5

```sh
uv run python evals/phase5.py --model ollama/qwen3.6:27b-mlx --allow-tools
```

Runs parallel fresh-context exploration, council repair/check selection, a routed
primary task, replay of that real task, oracle advice, a shadow comparison, and a
background process in a disposable Git fixture. The council/shadow profiles are aliases
of the same installed local model so the runner needs no frontier key. This validates
coordination, not cross-model quality. Reports distinguish the seven checks and retain
usage, child sessions/worktrees, patches, and the original session. No live SSH or
Docker claim is made by this evaluation; the automated suite validates their protocol
and lifecycle behavior separately.

## Phase 6 GUI

`uv run python evals/phase6.py --model ollama/qwen3.6:27b-mlx --allow-tools`
starts a real local HTTP/WebSocket server around a retained fixture. It approves only
`calculator.py` edits and `python3 -m unittest -q`, then checks streaming, diff review,
workspace assertions, provider usage, and branch/undo.
Reports go to `evals/results/*-phase6/report.json`. The verified run was 6/6 with five
local model requests, one stage of it for the since removed read-only share; details are in `docs/validation.md`.

The independent `npm --prefix web test` suite uses a disposable deterministic model
and installed Chrome on macOS. It does not contact a model provider or record audio.
