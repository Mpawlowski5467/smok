# Smok documentation

[Project overview and quick start](../README.md)

[Current engineering status and remaining release gates](current-status.md)

## Use Smok

| Guide | Covers |
| --- | --- |
| [Setup and troubleshooting](setup.md) | First task, diagnostics, model discovery, common fixes, and local release checks. |
| [Model connections](connections.md) | API providers, native Codex and Claude Code sign-in, model discovery, and billing boundaries. |
| [Tasks, comparisons, experiments and hand-offs](workbench.md) | What used to be the Workbench: durable tasks and questions, comparing models, experiments, browser evidence, kept checks, and reviewed hand-offs. |
| [Provider capability evidence](provider-capabilities.md) | Implemented routes, tested behavior, and live validation still needed. |
| [Experimental project setup](project-setup.md) | Review a pinned Python/Node setup plan, execute an explicit functional check, and replay it. |
| [CLI and configuration](cli.md) | Commands, providers, permissions, context, budgets, sessions, tools, and undo. |
| [Browser and desktop](gui.md) | Launching the app, approvals, models/keys, images, voice, sharing, and native builds. |
| [Extensions](extensions.md) | MCP, skills, hooks, commands, recipes, plugins, web tools, and browser integration. |
| [Teamwork](teamwork.md) | Routes, workers, councils, candidate review, background work, replay, and SSH runners. |
| [Deadlines and completion](reliability.md) | Turn limits, denial handling, review, interrupted work, and recovery. |

## Understand the evidence

Start with [model results](model-results.md) for the measured outcomes and their limits.

| Guide | Evidence |
| --- | --- |
| [Automatic context limits](context-limits-2026-11-29/README.md) | Reported capacity, allocation policy, latest Opus failure investigation, live probes, and final automated/native validation. |
| [November engineering results](engineering-model-results.md) | Frozen fresh trials, separate byte-range regressions, and the preserved contract audit. |
| [Evaluation and tuning](evaluation.md) | Phase 7's 20 tasks, tool/prompt/edit controls, bounded runs, and reports. |
| [Project workflows](project-workflows.md) | Six Phase 10 multi-file projects and verification on final source bytes. |
| [Within-model qualification](model-qualification.md) | Phase 11 default/no-thinking comparison and explicit profile export. |
| [Release/join repair follow-up](repair-reliability.md) | Known regressions, failed pilots, stronger coverage, and fixed validations. |
| [Cross-model qualification](cross-model-qualification.md) | Phase 12 model/profile pairing and selection rules. |
| [Phase 12 contract audit](phase12-contract-audit.md) | Corrected grading and all 16 original attempts. |
| [Phase 12 repair follow-up](phase12-repair.md) | Input-validation results, parser failures, runtime changes, and retained trials. |
| [Command-parser recovery](phase12-parser-resolution.md) | Compaction recovery, sampling audit, explicit profiles, and subsequent parser trials. |
| [Validation log](validation.md) | Dated automated, browser, native, package, and live integration checks. |
| [Evaluation commands](../evals/README.md) | Running suites, opt-ins, artifacts, and historical integration scripts. |

Committed JSON receipts are kept in `docs/evidence/`. They summarize local measurements
and identify source/configuration snapshots by hash. Their raw `evals/results/` paths
identify local retained evidence, not files available in a fresh clone. Receipts are not
rewritten after capture, so a path recorded inside one as `docs/<name>.json` refers to
the file now at `docs/evidence/<name>.json`. Repeated known tasks and adaptive pilots
are kept separate from the original fresh-task comparisons.

## Develop Smok

- [Contributing](../CONTRIBUTING.md): development setup, checks, and evaluation rules.
- [Architecture](architecture.md): shared agent core, adapters, tools, persistence, and UI.
- [Roadmap](roadmap.md): implemented phases, remaining validation, and release work.
- [Brand assets](brand.md): supplied dragon artwork and its uses.
- [Original game plan](harness-gameplan.pdf): the source design document; current behavior
  and remaining work are described by the guides and roadmap.
