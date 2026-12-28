import json

import pytest
from test_loop import DONE
from test_phase5_team import model

from smok.cli import parser, run_cli


async def test_cli_worker_reports_and_json_default(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("smok.cli.create_adapter", lambda c: model(c.name, [DONE]))
    common = ["-C", str(tmp_path), "--no-log", "--no-checkpoints", "--json"]
    args = parser().parse_args(common + ["--delegate", "Explore", "--yes"])
    assert await run_cli(args) == 0
    events = [json.loads(s) for s in capsys.readouterr().out.splitlines()]
    result = next(e["data"] for e in events if e["type"] == "team_report")
    assert result["workers"][0]["reason"] == "complete"
    assert events[-1]["data"]["reason"] == "complete"


@pytest.mark.parametrize(
    "args",
    [
        ["--council", "Task", "-p", "Other"],
        ["--check", "true", "-p", "Task"],
        ["--judge", "local/judge", "--oracle", "Question"],
    ],
)
async def test_cli_conflicting_team_options_fail(tmp_path, args):
    with pytest.raises(ValueError):
        await run_cli(parser().parse_args(["-C", str(tmp_path), *args]))


async def test_prompt_is_jsonl_by_default(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("smok.cli.create_adapter", lambda c: model(c.name, [DONE]))
    args = parser().parse_args(["-C", str(tmp_path), "-p", "Hello", "--no-log", "--no-checkpoints"])
    assert await run_cli(args) == 0
    events = [json.loads(s) for s in capsys.readouterr().out.splitlines()]
    assert events[0]["type"] == "turn_started"
    assert events[-1]["data"]["reason"] == "complete"
