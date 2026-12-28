"""Use a scripted model and the real CLI, routing, approvals and local command runner."""

import json

import pytest
from test_loop import DONE, STOP, ScriptedModel, call

from smok import cli


def arguments(root, *flags):
    return cli.parser().parse_args(["-C", str(root), "-m", "local/fixture", *flags])


def script(monkeypatch, *turns):
    model = ScriptedModel(turns)
    monkeypatch.setattr(cli, "create_adapter", lambda _: model)
    return model


def events(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


async def test_prompt_requires_every_named_command_after_the_edit(tmp_path, monkeypatch, capsys):
    commands = ["test -f answer", "grep -qx '42' answer"]
    script(
        monkeypatch,
        [call("write_file", {"path": "answer", "content": "42\n"}), STOP],
        [
            call("run_shell", {"command": commands[0]}, "first"),
            call("run_shell", {"command": commands[1]}, "second"),
            STOP,
        ],
        DONE,
    )
    args = arguments(
        tmp_path,
        "-p",
        "Write the answer and check it.",
        "--yes",
        "--require-check",
        commands[0],
        "--require-check",
        commands[1],
    )
    assert await cli.run_cli(args) == 0
    records = events(capsys)
    report = [e["data"] for e in records if e["type"] == "required_checks"][-1]
    assert report["passed"] and not report["retrying"]
    assert report["checks"] == [{"command": command, "status": "passed"} for command in commands]
    assert records[-1]["data"]["reason"] == "complete"
    assert (tmp_path / "answer").read_text() == "42\n"


@pytest.mark.parametrize("requested", [False, True])
async def test_requiring_a_check_neither_runs_nor_approves_it(
    tmp_path, monkeypatch, capsys, requested
):
    command = "touch forbidden"
    turns = [[call("run_shell", {"command": command}), STOP]] if requested else []
    script(monkeypatch, *turns, DONE)
    args = arguments(
        tmp_path,
        "-p",
        "Do the task.",
        "--require-check",
        command,
        "--no-self-check",
        "--max-iterations",
        str(len(turns) + 1),
    )
    assert await cli.run_cli(args) == 2
    records = events(capsys)
    report = [e["data"] for e in records if e["type"] == "required_checks"][-1]
    assert not report["passed"] and not report["retrying"]
    assert report["checks"] == [
        {"command": command, "status": "denied" if requested else "missing"}
    ]
    assert records[-1]["data"]["reason"] == "checks_unmet"
    assert not (tmp_path / "forbidden").exists()


@pytest.mark.parametrize(
    "flags",
    [
        ["--mode", "plan", "-p", "Explain"],
        ["--review"],
        ["--command", "review"],
        ["--council", "Task"],
        ["--runner"],
        ["--doctor"],
    ],
)
async def test_unsupported_require_check_fails_before_creating_a_session(tmp_path, flags):
    with pytest.raises(ValueError, match="--require-check"):
        await cli.run_cli(arguments(tmp_path, *flags, "--require-check", "true"))
    assert not (tmp_path / ".smok").exists()


@pytest.mark.parametrize("mode", ["--cleanup", "--cleanup-apply", "--gui"])
def test_non_session_entry_points_reject_checks(tmp_path, monkeypatch, capsys, mode):
    monkeypatch.setattr(
        cli.sys, "argv", ["smok", "-C", str(tmp_path), mode, "--require-check", "true"]
    )
    assert cli.main() == 1
    assert "--require-check" in capsys.readouterr().err
    assert not (tmp_path / ".smok").exists()


@pytest.mark.parametrize("command", ["", "a\nb", "x" * 501])
async def test_invalid_checks_fail_before_creating_a_session(tmp_path, command):
    with pytest.raises(ValueError):
        await cli.run_cli(arguments(tmp_path, "-p", "Run", "--require-check", command))
    assert not (tmp_path / ".smok").exists()


async def test_resumed_plan_requires_explicit_build_and_checks_are_not_sticky(
    tmp_path, monkeypatch, capsys
):
    script(monkeypatch, DONE, [call("run_shell", {"command": "true"}), STOP], DONE, DONE)
    assert await cli.run_cli(arguments(tmp_path, "--mode", "plan", "-p", "Plan")) == 0
    options = ["--continue", "--require-check", "true", "-p", "Run"]
    with pytest.raises(ValueError, match="--mode build"):
        await cli.run_cli(arguments(tmp_path, *options))
    assert await cli.run_cli(arguments(tmp_path, *options, "--mode", "build", "--yes")) == 0
    assert any(e["type"] == "required_checks" for e in events(capsys))
    assert await cli.run_cli(arguments(tmp_path, "--continue", "-p", "Explain")) == 0
    assert not any(e["type"] == "required_checks" for e in events(capsys))


async def test_interactive_checks_apply_to_the_next_prompt_only(tmp_path, monkeypatch, capsys):
    model = script(monkeypatch, [call("run_shell", {"command": "test -d ."}), STOP], DONE, DONE)
    lines = iter(
        [
            "/checks list",
            "/checks clear",
            "/mode plan",
            "/checks add forbidden",
            "/mode build",
            "/checks add test -d .",
            "/checks",
            "/mode plan",
            "Blocked until Build",
            "/mode build",
            "Check",
            "/checks",
            "Explain",
            "/exit",
        ]
    )

    class Input:
        def __init__(self, **options):
            assert "/checks" in options["completer"].words

        async def prompt_async(self, *args, **kwargs):
            return next(lines)

    monkeypatch.setattr(cli, "PromptSession", Input)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    opts = arguments(tmp_path, "--yes", "--require-check", "initial")
    assert await cli.run_cli(opts) == 0
    text = capsys.readouterr().out
    assert "initial" in text
    assert "Switch to /mode build" in text and "Pending checks require Build mode" in text
    assert text.count("[passed] test -d .") == 1
    assert text.count("No checks required for the next prompt.") == 2
    assert len(model.histories) == 3


def test_terminal_shows_retry_and_incomplete_result_without_interpreting_markup(capsys):
    terminal = cli.Terminal()
    terminal.render(
        cli.Event(
            "required_checks",
            {
                "checks": [{"command": "echo [red]sample[/red]", "status": "missing"}],
                "passed": False,
                "retrying": True,
            },
        )
    )
    terminal.render(cli.Event("turn_finished", {"reason": "checks_unmet"}))
    text = capsys.readouterr().out
    assert "[missing] echo [red]sample[/red]" in text
    assert "Asking the model" in text
    assert "Turn incomplete" in text
