"""Comparable measurements, paired regressions, and readable local reports."""

import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

if __package__:
    from .stats import (
        RECOMMENDED_REPEATS,
        flakiness,
        paired_sign_test,
        proportion,
        task_outcomes,
    )
else:
    from stats import (
        RECOMMENDED_REPEATS,
        flakiness,
        paired_sign_test,
        proportion,
        task_outcomes,
    )

PUBLIC_HOLDOUT = "public holdout (reused)"
PRIVATE_HOLDOUT = "private holdout"
HINT_LABELS = {
    "full": "full hints (allowed files and verification commands shown to the model)",
    "none": "no hints (allowed files and verification commands withheld; scope is still "
    "enforced and the runner executes the checks itself)",
}


def attempt_summary(report, case_ids=None):
    """Keep restarted attempts visible without treating them as independent repeats."""
    attempts = [
        row for row in report.get("attempts", []) if case_ids is None or row.get("id") in case_ids
    ]
    counts = Counter(row.get("id") for row in attempts)
    return {
        "recorded": len(attempts),
        "interrupted": sum(row.get("status") == "interrupted" for row in attempts),
        "unfinished": sum(row.get("status") == "running" for row in attempts),
        "retries": sum(max(0, count - 1) for count in counts.values()),
        "retried_cases": sorted(key for key, count in counts.items() if key and count > 1),
    }


def attempt_notes(report):
    attempts = attempt_summary(report)
    lines = [
        f"Attempts retained: {attempts['recorded']}; interrupted: {attempts['interrupted']}; "
        f"unfinished: {attempts['unfinished']}; retries: {attempts['retries']}. "
        "Case scores below use the final recorded attempt per planned case. "
        "Retries are not additional independent repeats.",
    ]
    usage = report.get("budget", {}).get("usage")
    if usage:
        lines.append(
            f"All-attempt run consumption (including interruptions): "
            f"{usage['requests']} requests, "
            f"{usage['input_tokens'] + usage['output_tokens']} tokens; "
            f"known API cost ${usage.get('known_cost_usd', 0):.4f}"
            + (" + unpriced requests." if usage.get("unpriced_requests") else ".")
        )
    return lines


def capability_passed(row):
    """Independent correctness and scope checks, whatever the harness-process criteria say."""
    if "capability_passed" in row:
        return bool(row["capability_passed"])
    return bool(row.get("check_passed", row["passed"])) and bool(
        row.get("scope", {}).get("passed", True)
    )


def process_passed(row):
    """Harness-process compliance: completion, expected tools, self-verification, undo."""
    if "process_passed" in row:
        return bool(row["process_passed"])
    return bool(
        row["stop_reason"] == "complete"
        and row.get("tool_checks_passed", True)
        and row.get("verification", {}).get("passed", True)
        and ("undo_passed" not in row or (row["undo_passed"] and row.get("self_checks", 0) > 0))
    )


def ratio(numerator, denominator, digits=4):
    return round(numerator / denominator, digits) if denominator else None


def split_label(split, cases):
    """In-repo holdout tasks are public and reused; never present them as unseen."""
    if split != "holdout":
        return split
    private = all(c.get("holdout_source") == "private" for c in cases)
    return PRIVATE_HOLDOUT if cases and private else PUBLIC_HOLDOUT


def case_statistics(cases):
    """Intervals, flakiness, the capability/process split, and efficiency for one group."""
    solved = [c for c in cases if c["passed"]]
    outcomes = task_outcomes(cases)
    repeats = [row["repeats"] for row in outcomes.values()]
    flaky = flakiness(outcomes)
    rate = proportion(len(solved), len(cases))
    capability = proportion(sum(capability_passed(c) for c in cases), len(cases))
    process = proportion(sum(process_passed(c) for c in cases), len(cases))
    majority = proportion(
        sum(2 * row["passed"] > row["repeats"] for row in outcomes.values()), len(outcomes)
    )
    usage = [c.get("usage", {}) for c in cases]
    tokens_in = sum(u.get("input_tokens", 0) for u in usage)
    tokens_out = sum(u.get("output_tokens", 0) for u in usage)
    cache_read = sum(u.get("cache_read_input_tokens", 0) for u in usage)
    errors = sum(c.get("tool_errors", 0) for c in cases)
    calls = errors + sum(sum(c.get("tools", {}).values()) for c in cases)
    hints = sorted({c.get("prompt_hints", "full") for c in cases})
    warnings = []
    if repeats and min(repeats) < RECOMMENDED_REPEATS:
        warnings.append(
            f"Only {min(repeats)} repeat(s) per task (fewer than {RECOMMENDED_REPEATS}): "
            "results are exploratory and flakiness is poorly measured."
        )
    if len(hints) > 1:
        warnings.append("Cases mix prompt-hint variants and must not be pooled.")
    return {
        "tasks": len(outcomes),
        "min_repeats": min(repeats, default=0),
        "max_repeats": max(repeats, default=0),
        "pass_rate": rate["rate"],
        "pass_rate_ci95": rate["ci95"],
        "capability_passed": capability["successes"],
        "capability_rate": capability["rate"],
        "capability_ci95": capability["ci95"],
        "process_passed": process["successes"],
        "process_rate": process["rate"],
        "process_ci95": process["ci95"],
        "task_majority_passed": majority["successes"],
        "task_majority_rate": majority["rate"],
        "task_majority_ci95": majority["ci95"],
        "per_task": outcomes,
        "repeated_tasks": flaky["repeated_tasks"],
        "flaky_tasks": flaky["flaky_tasks"],
        "flakiness_rate": flaky["rate"],
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "cache_read_input_tokens": cache_read,
        "input_tokens_per_solved": ratio(tokens_in, len(solved), 1),
        "output_tokens_per_solved": ratio(tokens_out, len(solved), 1),
        "cache_read_ratio": ratio(cache_read, tokens_in),
        "tool_calls": calls,
        "tool_errors": errors,
        "tool_error_rate": ratio(errors, calls),
        "median_iterations_to_pass": median(
            c.get("iterations", c.get("usage", {}).get("requests", 0)) for c in solved
        )
        if solved
        else None,
        "median_seconds_to_pass": round(median(c["seconds"] for c in solved), 2)
        if solved
        else None,
        "median_seconds": round(median(c["seconds"] for c in cases), 2) if cases else None,
        "prompt_hints": hints[0] if len(hints) == 1 else "mixed" if hints else None,
        "warnings": warnings,
    }


def summarize(results):
    groups = defaultdict(list)
    for row in results:
        groups[(row["model"], row["variant"], row["split"])].append(row)
    rows = []
    for (model, variant, split), cases in sorted(groups.items()):
        statistics = case_statistics(cases)
        label = split_label(split, cases)
        if label == PUBLIC_HOLDOUT:
            statistics["warnings"].append(
                "The in-repo holdout is public and has been reused across many runs; "
                "treat it as a regression set, not as unseen evidence."
            )
        rows.append(
            {
                "model": model,
                "variant": variant,
                "split": split,
                "split_label": label,
                "passed": sum(c["passed"] for c in cases),
                "total": len(cases),
                "completed": sum(c["stop_reason"] == "complete" for c in cases),
                "checks_passed": sum(c.get("check_passed", False) for c in cases),
                "project_checks_required": sum(
                    bool(c.get("verification", {}).get("required")) for c in cases
                ),
                "project_checks_passed": sum(
                    bool(c.get("verification", {}).get("required")) and c["verification"]["passed"]
                    for c in cases
                ),
                "requests": sum(c["usage"]["requests"] for c in cases),
                "tokens": sum(
                    c["usage"]["input_tokens"] + c["usage"]["output_tokens"] for c in cases
                ),
                "estimated_requests": sum(c["usage"]["estimated_requests"] for c in cases),
                "unpriced_requests": sum(c["usage"]["unpriced_requests"] for c in cases),
                "known_cost_usd": sum(c["usage"]["known_cost_usd"] for c in cases),
                "seconds": round(sum(c["seconds"] for c in cases), 2),
                **statistics,
            }
        )
    return rows


def paired(results):
    baseline = {
        (r["model"], r["task"], r["repeat"]): r for r in results if r["variant"] == "baseline"
    }
    groups = defaultdict(lambda: {"compared": 0, "wins": [], "regressions": [], "token_delta": 0})
    advantages = defaultdict(lambda: defaultdict(int))
    for row in results:
        before = baseline.get((row["model"], row["task"], row["repeat"]))
        if row["variant"] == "baseline" or before is None:
            continue
        key = (row["model"], row["variant"], row["split"])
        group = groups[key]
        advantages[key][row["task"]] += bool(row["passed"]) - bool(before["passed"])
        group["compared"] += 1
        label = f"{row['task']} (repeat {row['repeat']})"
        if row["passed"] and not before["passed"]:
            group["wins"].append(label)
        if before["passed"] and not row["passed"]:
            group["regressions"].append(label)
        group["token_delta"] += sum(
            row["usage"][k] - before["usage"][k] for k in ("input_tokens", "output_tokens")
        )
    return [
        {
            "model": k[0],
            "variant": k[1],
            "split": k[2],
            **v,
            "sign_test": paired_sign_test(advantages[k]),
        }
        for k, v in sorted(groups.items())
    ]


def cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def table_row(values):
    return "| " + " | ".join(cell(v) for v in values) + " |"


def shown(value, suffix=""):
    return "n/a" if value is None else f"{value:g}{suffix}"


def percent(value):
    """One-decimal percent, rounded half up from a rate stored with four decimals."""
    return "n/a" if value is None else f"{(round(value * 10000) + 5) // 10 / 10:.1f}%"


def rate_text(rate, interval):
    """A pass rate is never shown without its Wilson 95% interval."""
    if rate is None:
        return "n/a"
    return f"{percent(rate)} ({percent(interval[0])[:-1]}–{percent(interval[1])})"


def prompt_hints(report):
    """Reports written before the option existed always showed the hints."""
    return report.get("spec", {}).get("prompt_hints", "full")


def report_warnings(report, summary=None):
    """Cautions that must accompany every rendering of these results."""
    rows = summarize(report["results"]) if summary is None else summary
    return list(dict.fromkeys(text for row in rows for text in row["warnings"]))


def markdown(report):
    summary = summarize(report["results"])
    hints = prompt_hints(report)
    lines = [
        "# Smok coding evaluation",
        "",
        f"Status: **{report['status']}** · "
        f"{len(report['results'])}/{len(report['plan'])} cases recorded.",
        "",
        f"Prompt variant: **{HINT_LABELS.get(hints, hints)}**. "
        "Results from different prompt variants are not comparable.",
        "",
        *attempt_notes(report),
        "",
    ]
    warnings = report_warnings(report, summary)
    if warnings:
        lines += [line for text in warnings for line in (f"> **Warning:** {text}", "")]
    lines += [
        "| Model | Variant | Split | Pass | Calls | Tokens | Estimated calls "
        "| Known API cost | Seconds |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in summary:
        cost = f"${row['known_cost_usd']:.4f}" + (" + unpriced" if row["unpriced_requests"] else "")
        lines.append(
            table_row(
                [
                    row["model"],
                    row["variant"],
                    row["split_label"],
                    f"{row['passed']}/{row['total']}",
                    row["requests"],
                    row["tokens"],
                    row["estimated_requests"],
                    cost,
                    row["seconds"],
                ]
            )
        )
    lines += [
        "",
        "## Pass rates and reliability",
        "",
        "| Model | Variant | Split | Cases (tasks × repeats) | Pass rate (Wilson 95%) "
        "| Capability | Process | Flaky tasks |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for row in summary:
        repeats = (
            str(row["min_repeats"])
            if row["min_repeats"] == row["max_repeats"]
            else f"{row['min_repeats']}–{row['max_repeats']}"
        )
        flaky = (
            "not measurable (one repeat)"
            if not row["repeated_tasks"]
            else f"{len(row['flaky_tasks'])}/{row['repeated_tasks']}"
            + (": " + ", ".join(row["flaky_tasks"]) if row["flaky_tasks"] else "")
        )
        lines.append(
            table_row(
                [
                    row["model"],
                    row["variant"],
                    row["split_label"],
                    f"{row['total']} ({row['tasks']} × {repeats})",
                    rate_text(row["pass_rate"], row["pass_rate_ci95"]),
                    rate_text(row["capability_rate"], row["capability_ci95"]),
                    rate_text(row["process_rate"], row["process_ci95"]),
                    flaky,
                ]
            )
        )
    lines += [
        "",
        "Pass requires both columns to its right. Capability is the independent grader and "
        "scope check (plus the runner's own project checks when hints are withheld); process "
        "is harness compliance: a completed turn, expected tools, self-run project checks, "
        "and undo. Intervals count each case once; repeats of one task are correlated, so "
        "they are optimistic. A task is flaky when its repeats disagree.",
        "",
        "## Efficiency",
        "",
        "| Model | Variant | Split | Input tokens / solved | Output tokens / solved "
        "| Cache-read ratio | Tool errors | Median calls to pass | Median seconds to pass "
        "| Median seconds |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in summary:
        lines.append(
            table_row(
                [
                    row["model"],
                    row["variant"],
                    row["split_label"],
                    shown(row["input_tokens_per_solved"]),
                    shown(row["output_tokens_per_solved"]),
                    percent(row["cache_read_ratio"]),
                    f"{row['tool_errors']}/{row['tool_calls']}"
                    + (
                        ""
                        if row["tool_error_rate"] is None
                        else f" ({percent(row['tool_error_rate'])})"
                    ),
                    shown(row["median_iterations_to_pass"]),
                    shown(row["median_seconds_to_pass"]),
                    shown(row["median_seconds"]),
                ]
            )
        )
    lines += [
        "",
        "Tokens per solved case divide all tokens spent in the group, failures included, by "
        "its passing cases. Cache-read ratio is cache-read input tokens over input tokens. "
        "Tool errors include denied calls.",
        "",
        "## Paired comparisons with baseline",
        "",
    ]
    for row in paired(report["results"]):
        test = row["sign_test"]
        lines.append(
            f"- {cell(row['model'])} / {row['variant']} / {row['split']}: "
            f"{row['compared']} paired cases, {len(row['wins'])} wins, "
            f"{len(row['regressions'])} regressions, {row['token_delta']:+,} tokens. "
            f"Per-task sign test over {test['tasks']} tasks: {test['candidate_ahead']} ahead, "
            f"{test['baseline_ahead']} behind, {test['tied']} tied, p = {test['p_value']:.4f} "
            f"({'significant' if test['significant'] else 'not significant'} at "
            f"{test['alpha']})."
        )
        if row["regressions"]:
            lines.append("  Regressions: " + ", ".join(row["regressions"]) + ".")
    lines += [
        "",
        "## Case results",
        "",
        "| Task | Split | Variant | Repeat | Pass | Code check | Project checks "
        "| Stop | Calls | Seconds | Evidence |",
        "| --- | --- | --- | ---: | --- | --- | --- | --- | ---: | ---: | --- |",
    ]
    for row in report["results"]:
        lines.append(
            table_row(
                [
                    row["task"],
                    row["split"],
                    row["variant"],
                    row["repeat"],
                    "PASS" if row["passed"] else "FAIL",
                    "PASS"
                    if row.get("check_passed")
                    else "FAIL"
                    if "check_passed" in row
                    else "unrecorded",
                    ("PASS" if row["verification"]["passed"] else "FAIL")
                    if row.get("verification", {}).get("required")
                    else "not required",
                    row["stop_reason"],
                    row["usage"]["requests"],
                    row["seconds"],
                    row["evidence"],
                ]
            )
        )
    timed = [row for row in report["results"] if "timing" in row]
    if timed:
        lines += [
            "",
            "## Observed time",
            "",
            "| Task | Variant | Repeat | Model wait/stream | Tools (including approvals) "
            "| Other work | Interrupted stage |",
            "| --- | --- | ---: | ---: | ---: | ---: | --- |",
        ]
        for row in timed:
            timing = row["timing"]
            interrupted = [
                kind
                for kind, key in (("model", "model_requests"), ("tool", "tool_calls"))
                if any(item["outcome"] == "interrupted" for item in timing[key])
            ]
            lines.append(
                table_row(
                    [
                        row["task"],
                        row["variant"],
                        row["repeat"],
                        f"{timing['model_seconds']:.2f}s",
                        f"{timing['tool_seconds']:.2f}s",
                        f"{timing['other_work_seconds']:.2f}s",
                        ", ".join(interrupted) or "none",
                    ]
                )
            )
        lines += [
            "",
            "Times are observed by the eval client, including event handling and stream cleanup; "
            "they are not server compute measurements. Approval time is included in tool time. "
            "Setup and grading/cleanup are recorded separately in JSON. Older attempts without "
            "timing data are omitted. Project checks must succeed against the final file snapshot; "
            "an earlier success followed by changed files does not qualify.",
        ]
    lines += [
        "",
        "Tuning and holdout results are separate. Pass means independent correctness, scope, "
        "and completion checks passed. These small fixtures are not a public benchmark or proof "
        "of general model quality. Fewer than three repetitions are exploratory; repeat before "
        "adopting a profile, and use `qualify.py` for a paired test before calling one profile "
        "better. Local API cost excludes hardware and electricity. Cache usage and execution "
        "order affect timing. No defaults are changed by this report.",
        "",
    ]
    return "\n".join(lines)


def save_report(directory, report):
    report["summary"] = summarize(report["results"])
    report["paired"] = paired(report["results"])
    report["attempt_summary"] = attempt_summary(report)
    report["prompt_hints"] = prompt_hints(report)
    report["warnings"] = report_warnings(report, report["summary"])
    for name, value in (
        ("report.json", json.dumps(report, indent=2) + "\n"),
        ("report.md", markdown(report)),
    ):
        temporary = directory / (name + ".tmp")
        temporary.write_text(value)
        temporary.replace(directory / name)


def compare_reports(paths, *, allow_mixed_hints=False):
    reports = [json.loads(Path(p).read_text()) for p in paths]
    if not reports or any(r.get("schema_version") != 2 for r in reports):
        raise ValueError("Comparison requires Phase 7 report schema 2.")
    variants = {prompt_hints(report) for report in reports}
    if len(variants) > 1 and not allow_mixed_hints:
        raise ValueError(
            "Reports used different prompt-hint variants ("
            + ", ".join(sorted(variants))
            + "); their scores are not comparable."
        )
    fingerprints = {}
    lines = [
        "# Smok report comparison",
        "",
        "| Report | Status | Source | Hints | Model | Variant | Split | Pass "
        "| Pass rate (Wilson 95%) | Calls | Tokens |",
        "| --- | --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    warnings = []
    for path, report in zip(paths, reports, strict=True):
        for case in report["results"]:
            previous = fingerprints.setdefault(case["task"], case["task_fingerprint"])
            if previous != case["task_fingerprint"]:
                raise ValueError(f"Task {case['task']} changed; its scores are not comparable.")
        summary = summarize(report["results"])
        warnings += report_warnings(report, summary)
        for row in summary:
            lines.append(
                table_row(
                    [
                        Path(path).parent.name,
                        report["status"],
                        report["source_fingerprint"][:10],
                        prompt_hints(report),
                        row["model"],
                        row["variant"],
                        row["split_label"],
                        f"{row['passed']}/{row['total']}",
                        rate_text(row["pass_rate"], row["pass_rate_ci95"]),
                        row["requests"],
                        row["tokens"],
                    ]
                )
            )
    if len(variants) > 1:
        warnings.append(
            "These reports mix prompt-hint variants; differences between them include the "
            "effect of the withheld hints, not only the model or profile."
        )
    for text in dict.fromkeys(warnings):
        lines += ["", f"> **Warning:** {text}"]
    lines += [
        "",
        "Only overlapping task fingerprints are comparable. Compare the same task set and "
        "repeats; incomplete runs and source revisions are shown above. Totals alone do not "
        "establish a quality improvement: overlapping intervals are not evidence of a "
        "difference, and `qualify.py` applies a paired test within one run.",
        "",
    ]
    return "\n".join(lines)
