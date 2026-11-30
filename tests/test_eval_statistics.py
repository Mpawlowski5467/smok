"""Statistics, metric aggregation, and evidence thresholds of the evaluation reports."""

import json

import pytest
from test_phase11_qualification import fail, report_fixture

from evals import qualify, reporting, stats


@pytest.mark.parametrize(
    "successes,total,low,high",
    [
        (0, 10, 0.0, 0.2775),
        (5, 10, 0.2366, 0.7634),
        (8, 10, 0.4902, 0.9433),
        (10, 10, 0.7225, 1.0),
        (1, 1, 0.2065, 1.0),
        (0, 1, 0.0, 0.7935),
        (50, 100, 0.4038, 0.5962),
        (3, 6, 0.1876, 0.8124),
    ],
)
def test_wilson_interval_matches_published_values(successes, total, low, high):
    interval = stats.wilson_interval(successes, total)
    assert interval == pytest.approx((low, high), abs=5e-5)
    assert 0 <= interval[0] <= successes / total <= interval[1] <= 1
    assert stats.proportion(successes, total) == {
        "successes": successes,
        "n": total,
        "rate": round(successes / total, 4),
        "ci95": [low, high],
    }


def test_wilson_interval_has_no_value_without_a_sample_and_rejects_impossible_counts():
    assert stats.wilson_interval(0, 0) is None
    assert stats.proportion(0, 0) == {"successes": 0, "n": 0, "rate": None, "ci95": None}
    for successes, total in [(-1, 3), (4, 3), (1.5, 3), (True, 3), (0, -1)]:
        with pytest.raises(ValueError):
            stats.wilson_interval(successes, total)


@pytest.mark.parametrize(
    "ahead,behind,expected",
    [
        (0, 0, 1.0),  # no discordant pair: no evidence either way
        (1, 0, 1.0),
        (1, 1, 1.0),
        (3, 3, 1.0),
        (5, 0, 0.0625),  # the largest sample that can never reach 0.05
        (6, 0, 0.03125),
        (0, 6, 0.03125),  # two-sided: direction does not change the p-value
        (9, 1, 22 / 1024),
        (10, 2, 158 / 4096),
        (7, 3, 352 / 1024),
    ],
)
def test_exact_mcnemar_sign_test_edge_cases(ahead, behind, expected):
    assert stats.sign_test(ahead, behind) == pytest.approx(expected, abs=1e-12)
    assert stats.sign_test(behind, ahead) == stats.sign_test(ahead, behind)


def test_sign_test_rejects_invalid_counts_and_never_exceeds_one():
    for ahead, behind in [(-1, 2), (1.0, 2), (True, 2)]:
        with pytest.raises(ValueError):
            stats.sign_test(ahead, behind)
    assert all(stats.sign_test(a, b) <= 1 for a in range(12) for b in range(12))


def test_paired_test_uses_tasks_and_ignores_ties():
    six = {f"t{i}": 1 for i in range(6)} | {f"tie{i}": 0 for i in range(4)}
    result = stats.paired_sign_test(six)
    assert (result["tasks"], result["candidate_ahead"], result["tied"]) == (10, 6, 4)
    assert result["p_value"] == 0.03125 and result["significant"]
    assert result["favours"] == "candidate" and "McNemar" in result["method"]
    five = stats.paired_sign_test({f"t{i}": 2 for i in range(5)})
    assert five["p_value"] == 0.0625 and not five["significant"]
    mixed = stats.paired_sign_test({"a": 1, "b": -1, "c": -3})
    assert mixed["favours"] == "baseline" and mixed["baseline_ahead"] == 2
    empty = stats.paired_sign_test({})
    assert empty["p_value"] == 1 and not empty["significant"] and empty["favours"] == "neither"


def case(task, repeat, passed=True, **changes):
    row = {
        "task": task,
        "repeat": repeat,
        "model": "local/fixture",
        "variant": "baseline",
        "split": "tune",
        "passed": passed,
        "check_passed": passed,
        "scope": {"passed": True},
        "tool_checks_passed": True,
        "verification": {"required": [], "passed": True},
        "stop_reason": "complete",
        "seconds": 10,
        "iterations": 4,
        "tools": {"read_file": 2, "write_file": 1},
        "tool_errors": 0,
        "task_fingerprint": task,
        "evidence": f"attempts/{task}-{repeat}",
        "usage": {
            "requests": 4,
            "input_tokens": 1000,
            "output_tokens": 100,
            "cache_read_input_tokens": 250,
            "estimated_requests": 0,
            "unpriced_requests": 0,
            "known_cost_usd": 0.0,
        },
    }
    row.update(changes)
    return row


def test_flakiness_is_per_task_and_unmeasurable_with_one_repeat():
    rows = [
        case("steady", 1),
        case("steady", 2),
        case("flaky", 1),
        case("flaky", 2, passed=False),
        case("broken", 1, passed=False),
        case("broken", 2, passed=False),
        case("single", 1),
    ]
    outcomes = stats.task_outcomes(rows)
    assert outcomes["flaky"] == {"passed": 1, "repeats": 2, "flaky": True}
    assert not outcomes["steady"]["flaky"] and not outcomes["broken"]["flaky"]
    assert stats.flakiness(outcomes) == {
        "repeated_tasks": 3,
        "flaky_tasks": ["flaky"],
        "rate": 0.3333,
    }
    once = stats.flakiness(stats.task_outcomes([case("single", 1)]))
    assert once == {"repeated_tasks": 0, "flaky_tasks": [], "rate": None}


def test_summary_keeps_existing_fields_and_aggregates_per_case_metrics():
    rows = [
        case("a", 1, seconds=4, iterations=3),
        case("a", 2, seconds=6, iterations=5),
        case("a", 3, seconds=8, iterations=9),
        case("b", 1, seconds=2, iterations=2, tool_errors=2),
        case("b", 2, passed=False, seconds=50, iterations=12, tool_errors=1),
        case("b", 3, seconds=20, iterations=7),
    ]
    (row,) = reporting.summarize(rows)
    assert (row["passed"], row["total"], row["requests"], row["tokens"]) == (5, 6, 24, 6600)
    assert row["seconds"] == 90 and row["checks_passed"] == 5 and row["completed"] == 6
    assert (row["tasks"], row["min_repeats"], row["max_repeats"]) == (2, 3, 3)
    assert row["pass_rate"] == 0.8333 and row["pass_rate_ci95"] == [0.4365, 0.9699]
    assert row["task_majority_passed"] == 2 and row["task_majority_ci95"] == [0.3424, 1.0]
    assert row["flaky_tasks"] == ["b"] and row["flakiness_rate"] == 0.5
    assert row["per_task"]["b"] == {"passed": 2, "repeats": 3, "flaky": True}
    assert (row["input_tokens"], row["output_tokens"]) == (6000, 600)
    assert row["input_tokens_per_solved"] == 1200 and row["output_tokens_per_solved"] == 120
    assert row["cache_read_input_tokens"] == 1500 and row["cache_read_ratio"] == 0.25
    assert (row["tool_calls"], row["tool_errors"]) == (21, 3)
    assert row["tool_error_rate"] == round(3 / 21, 4)
    assert row["median_iterations_to_pass"] == 5
    assert row["median_seconds_to_pass"] == 6 and row["median_seconds"] == 7
    assert row["prompt_hints"] == "full" and row["warnings"] == []
    assert row["split_label"] == "tune"


def test_capability_is_reported_separately_from_process_compliance():
    correct_but_unverified = case("a", 1, passed=False, check_passed=True)
    correct_but_unverified["verification"] = {"required": ["check"], "passed": False}
    correct_but_unfinished = case("b", 1, passed=False, check_passed=True, stop_reason="max")
    compliant_but_wrong = case("c", 1, passed=False, check_passed=False)
    out_of_scope = case("d", 1, passed=False, check_passed=False, scope={"passed": False})
    recorded = case("e", 1, passed=False, capability_passed=True, process_passed=False)
    undone = case("f", 1, passed=False, check_passed=True, undo_passed=True, self_checks=0)
    rows = [
        case("ok", 1),
        correct_but_unverified,
        correct_but_unfinished,
        compliant_but_wrong,
        out_of_scope,
        recorded,
        undone,
    ]
    (row,) = reporting.summarize(rows)
    assert row["passed"] == 1
    assert row["capability_passed"] == 5 and row["capability_rate"] == round(5 / 7, 4)
    assert row["process_passed"] == 3 and row["process_ci95"] == [0.1582, 0.7495]
    assert [reporting.capability_passed(r) for r in rows] == [1, 1, 1, 0, 0, 1, 1]
    assert [reporting.process_passed(r) for r in rows] == [1, 0, 0, 1, 1, 0, 0]


def test_summary_without_passes_or_usage_reports_unavailable_metrics():
    rows = [case("a", 1, passed=False, tools={}, usage={**case("a", 1)["usage"]} | zero_tokens())]
    (row,) = reporting.summarize(rows)
    assert row["pass_rate"] == 0 and row["pass_rate_ci95"] == [0.0, 0.7935]
    for key in (
        "input_tokens_per_solved",
        "output_tokens_per_solved",
        "cache_read_ratio",
        "tool_error_rate",
        "median_iterations_to_pass",
        "median_seconds_to_pass",
        "flakiness_rate",
    ):
        assert row[key] is None, key
    assert reporting.summarize([]) == []


def zero_tokens():
    return {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0}


def test_reports_warn_below_three_repeats_and_label_the_public_holdout():
    rows = [case("a", r, split="holdout") for r in (1, 2)]
    (row,) = reporting.summarize(rows)
    assert row["split"] == "holdout" and row["split_label"] == "public holdout (reused)"
    assert any("fewer than 3" in text for text in row["warnings"])
    assert any("reused" in text for text in row["warnings"])
    report = {"status": "complete", "results": rows, "plan": [{}, {}]}
    rendered = reporting.markdown(report)
    assert "> **Warning:** Only 2 repeat(s) per task" in rendered
    assert "public holdout (reused)" in rendered and "Wilson 95%" in rendered
    assert "100.0% (34.2–100.0%)" in rendered and "Cache-read ratio" in rendered
    private = [case("a", r, split="holdout", holdout_source="private") for r in (1, 2, 3)]
    (row,) = reporting.summarize(private)
    assert row["split_label"] == "private holdout" and row["warnings"] == []
    one = reporting.markdown({"status": "complete", "results": [case("a", 1)], "plan": [{}]})
    assert "not measurable (one repeat)" in one and "Only 1 repeat(s)" in one


def test_paired_baseline_comparison_reports_a_per_task_sign_test():
    rows = []
    for index in range(6):
        for repeat in (1, 2):
            rows.append(case(f"t{index}", repeat, passed=False))
            rows.append(case(f"t{index}", repeat, variant="lean"))
    (row,) = reporting.paired(rows)
    assert row["compared"] == 12 and len(row["wins"]) == 12 and not row["regressions"]
    test = row["sign_test"]
    assert (test["tasks"], test["candidate_ahead"], test["p_value"]) == (6, 6, 0.03125)
    assert test["significant"]
    rendered = reporting.markdown({"status": "complete", "results": rows, "plan": rows})
    assert "Per-task sign test over 6 tasks: 6 ahead, 0 behind, 0 tied, p = 0.0312" in rendered
    for row in rows[:20]:
        row["passed"] = True
    assert not reporting.paired(rows)[0]["sign_test"]["significant"]


def saved(tmp_path, name, hints=None):
    report = {
        "schema_version": 2,
        "status": "complete",
        "source_fingerprint": "source-sha",
        "spec": {} if hints is None else {"prompt_hints": hints},
        "results": [case("a", repeat, prompt_hints=hints or "full") for repeat in (1, 2, 3)],
    }
    path = tmp_path / name / "report.json"
    path.parent.mkdir()
    path.write_text(json.dumps(report))
    return path


def test_reports_from_different_prompt_variants_are_not_compared_by_mistake(tmp_path):
    legacy, full, bare = (
        saved(tmp_path, "legacy"),
        saved(tmp_path, "full", "full"),
        saved(tmp_path, "bare", "none"),
    )
    same = reporting.compare_reports([legacy, full])
    assert "100.0% (43.9–100.0%)" in same and "| full |" in same
    with pytest.raises(ValueError, match="prompt-hint variants"):
        reporting.compare_reports([full, bare])
    mixed = reporting.compare_reports([full, bare], allow_mixed_hints=True)
    assert "mix prompt-hint variants" in mixed and "| none |" in mixed


def win(report, tasks):
    """Make the baseline fail the given tasks in every repeat; the candidate passes."""
    for row in report["results"]:
        if row["variant"] == "baseline" and row["task"] in tasks:
            fail(row)


def names(count):
    return {f"project-{index}" for index in range(count)}


def test_significant_paired_gain_on_enough_tasks_supports_the_candidate():
    report = report_fixture(6, 3)
    win(report, names(6))
    result = qualify.qualify(report)
    assert result["verdict"] == "candidate_supported"
    assert result["statistics"]["pass"]["p_value"] == 0.03125
    assert result["statistics"]["enough_tasks"] and result["warnings"][0].startswith("The in-repo")
    assert result["summary"]["baseline"]["pass_rate_ci95"] == [0.0, 0.1759]
    assert result["summary"]["no-thinking"]["pass_rate_ci95"] == [0.8241, 1.0]
    rendered = qualify.markdown(result)
    assert "## Statistical evidence" in rendered and "p = 0.0312 (significant)" in rendered
    assert "public holdout (reused)" in rendered and "100.0% (82.4–100.0%)" in rendered


@pytest.mark.parametrize(
    "tasks,winning,fragment",
    [
        (5, 5, "5 distinct tasks is below the minimum of 6"),
        (3, 3, "3 distinct tasks is below the minimum of 6"),
        (6, 5, "p = 0.0625, required < 0.05"),
        (8, 3, "p = 0.2500, required < 0.05"),
    ],
)
def test_observed_gains_without_significance_are_insufficient_evidence(tasks, winning, fragment):
    report = report_fixture(tasks, 3)
    win(report, names(winning))
    result = qualify.qualify(report)
    assert result["verdict"] == "insufficient_evidence"
    assert fragment in result["reason"]
    assert result["counts"]["win"] == 3 * winning and "regression" not in result["counts"]
    assert "insufficient_evidence" in qualify.markdown(result)


def test_latency_advantage_needs_a_significant_paired_test_too():
    report = report_fixture(6, 3)
    for row in report["results"]:
        if row["variant"] == "no-thinking" and row["task"] == "project-0":
            row["seconds"] = 10.5  # slower on one of six tasks; the median is still 20% lower
    result = qualify.qualify(report)
    assert result["shared_pass_latency"]["median_candidate_time_reduction_percent"] == 20
    test = result["statistics"]["shared_pass_latency"]
    assert (test["candidate_ahead"], test["baseline_ahead"], test["p_value"]) == (5, 1, 0.21875)
    assert result["verdict"] == "insufficient_evidence"
    assert "latency advantage is not significant" in result["reason"]
    assert qualify.qualify(report_fixture(5, 3))["verdict"] == "insufficient_evidence"


def test_qualification_warns_about_few_repeats_and_names_a_private_holdout():
    result = qualify.qualify(report_fixture(6, 2))
    assert result["verdict"] == "candidate_supported"
    assert any("Only 2 repeat(s) per task" in text for text in result["warnings"])
    assert "> **Warning:** Only 2 repeat(s)" in qualify.markdown(result)
    assert result["split_label"] == "public holdout (reused)" and result["prompt_hints"] == "full"
    report = report_fixture(6, 3)
    report["spec"].update(holdout={"source": "private"}, prompt_hints="none")
    report["fingerprint"] = qualify.digest(report["spec"])
    result = qualify.qualify(report)
    assert result["split_label"] == "private holdout" and result["warnings"] == []
    assert result["prompt_hints"] == "none" and "no hints" in qualify.markdown(result)
