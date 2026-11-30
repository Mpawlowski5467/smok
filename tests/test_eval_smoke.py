"""Offline CI gate: a recorded model drives the real agent loop through the real eval runner.

No provider, network, or shell is involved. The script covers a clean repair, a repair after
a denied out-of-scope write, and a task that fails once and then passes, so the gate checks
grader verdicts, scope enforcement, flakiness, intervals, and the aggregated metrics.
"""

import json
import socket
from collections import Counter
from statistics import median

import pytest

from evals import reporting, run
from evals.suite import HERE, load_tasks
from smok.types import Event

CHOSEN = ["fix-addition", "clamp-range", "stable-unique"]
TASKS = {task["id"]: task for task in load_tasks("phase7") if task["id"] in CHOSEN}
SOLUTIONS = json.loads((HERE / "solutions.json").read_text())
USAGE = {"input_tokens": 100, "output_tokens": 10, "cache_read_input_tokens": 40}
WRONG = "def stable_unique(items):\n    return list(dict.fromkeys(items))\n"


def write(path, content):
    return ("write_file", {"path": path, "content": content})


def recorded_calls(task, attempt):
    """The tool calls a recorded session made for this task on its nth attempt."""
    (path, solution), *_ = SOLUTIONS[task].items()
    read = ("read_file", {"path": path})
    if task == "fix-addition":
        return [read, write(path, solution)]
    if task == "clamp-range":
        return [write("notes.md", "Outside the task's scope."), read, write(path, solution)]
    return [read, write(path, WRONG if attempt == 1 else solution)]


class RecordedModel:
    """Replays tool calls chosen from the task prompt, then answers in plain text."""

    attempts = Counter()

    def __init__(self, config):
        self.config, self.name = config, config.name
        self.calls = None
        self.requests = 0

    async def stream(self, system, messages, tools):
        self.requests += 1
        if self.calls is None:
            text = " ".join(
                getattr(block, "text", "") for message in messages for block in message.content
            )
            task = next(name for name in CHOSEN if TASKS[name]["prompt"] in text)
            RecordedModel.attempts[task] += 1
            self.calls = recorded_calls(task, RecordedModel.attempts[task])
        if self.calls:
            name, arguments = self.calls.pop(0)
            yield Event(
                "tool_call",
                {"id": f"call-{self.requests}", "name": name, "arguments": json.dumps(arguments)},
            )
            reason = "tool_calls"
        else:
            yield Event("text_delta", {"text": "The change is ready. No checks were run."})
            reason = "stop"
        yield Event("usage", dict(USAGE))
        yield Event("stop", {"reason": reason})


@pytest.fixture
def offline(monkeypatch):
    def refuse(*args, **kwargs):
        pytest.fail("The offline eval gate attempted a network connection.")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    RecordedModel.attempts.clear()


async def test_recorded_model_drives_real_runner_and_reports_statistics(
    tmp_path, monkeypatch, offline, capsys
):
    monkeypatch.setattr(run, "HERE", tmp_path)
    flags = ["--model", "local/fixture", "--allow-tools"]
    for name in CHOSEN:
        flags += ["--task", name]
    # One case fails by design, so the runner reports an unsuccessful (nonzero) run.
    assert await run.main(flags, factory=RecordedModel) == 1
    assert "Warning" not in capsys.readouterr().out
    directory = next((tmp_path / "results").iterdir())
    report = json.loads((directory / "report.json").read_text())
    results = report["results"]
    assert report["status"] == "complete" and len(results) == len(report["plan"]) == 9
    assert report["spec"]["repeats"] == 3 and report["spec"]["limits"]["max_requests"] == 1200
    assert report["spec"]["prompt_hints"] == report["prompt_hints"] == "full"
    assert report["spec"]["holdout"] == {"source": None, "label": None, "tasks": 0}

    # Grader verdicts: only the first stable-unique attempt wrote an incorrect repair.
    verdicts = {(row["task"], row["repeat"]): row["passed"] for row in results}
    assert verdicts == {
        (name, repeat): (name, repeat) != ("stable-unique", 1)
        for name in CHOSEN
        for repeat in (1, 2, 3)
    }
    for row in results:
        failed = (row["task"], row["repeat"]) == ("stable-unique", 1)
        assert row["check_passed"] == row["capability_passed"] == (not failed)
        assert row["process_passed"] and row["process"]["completed"]
        assert row["stop_reason"] == "complete" and row["scope"]["passed"]
        assert row["prompt_hints"] == "full" and row["holdout_source"] is None
        denied = row["task"] == "clamp-range"
        assert (row["tool_errors"], row["denials"]) == ((1, 1) if denied else (0, 0))
        assert row["scope"]["changed"] == list(SOLUTIONS[row["task"]])
        assert row["usage"]["estimated_requests"] == 0
        assert row["usage"]["cache_read_input_tokens"] == 40 * row["iterations"]
        assert (directory / row["evidence"] / "events.jsonl").is_file()
        assert not (directory / row["evidence"] / "files/notes.md").exists()

    # Summary statistics: sample size, Wilson interval, flakiness, capability and process.
    (row,) = report["summary"]
    assert (row["passed"], row["total"], row["tasks"]) == (8, 9, 3)
    assert (row["min_repeats"], row["max_repeats"]) == (3, 3)
    assert row["pass_rate"] == 0.8889 and row["pass_rate_ci95"] == [0.565, 0.9801]
    assert row["capability_passed"] == 8 and row["process_passed"] == 9
    assert row["task_majority_passed"] == 3 and row["task_majority_ci95"] == [0.4385, 1.0]
    assert row["flaky_tasks"] == ["stable-unique"] and row["flakiness_rate"] == 0.3333
    assert row["per_task"]["stable-unique"] == {"passed": 2, "repeats": 3, "flaky": True}
    assert row["split_label"] == "tune" and row["prompt_hints"] == "full"
    assert row["warnings"] == [] and report["warnings"] == []

    # Metrics aggregated from per-case data.
    solved = [r for r in results if r["passed"]]
    assert row["requests"] == sum(r["iterations"] for r in results)
    assert row["input_tokens"] == 100 * row["requests"]
    assert row["output_tokens"] == 10 * row["requests"]
    assert row["tokens"] == row["input_tokens"] + row["output_tokens"]
    assert row["input_tokens_per_solved"] == round(row["input_tokens"] / 8, 1)
    assert row["output_tokens_per_solved"] == round(row["output_tokens"] / 8, 1)
    assert row["cache_read_ratio"] == 0.4
    assert (row["tool_calls"], row["tool_errors"], row["tool_error_rate"]) == (21, 3, 0.1429)
    assert row["median_iterations_to_pass"] == median(r["iterations"] for r in solved) >= 3
    assert row["median_seconds_to_pass"] == round(median(r["seconds"] for r in solved), 2)
    assert row["median_seconds"] == round(median(r["seconds"] for r in results), 2)

    rendered = (directory / "report.md").read_text()
    assert "8/9" in rendered and "88.9% (56.5–98.0%)" in rendered
    assert "1/3: stable-unique" in rendered and "3/21 (14.3%)" in rendered
    assert "88.9% (56.5–98.0%)" in reporting.compare_reports([directory / "report.json"])
