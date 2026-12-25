"""The no-hints prompt variant and private holdout sets of the evaluation runner."""

import json

import pytest

from evals import reporting, run, suite
from smok.types import Event

PROJECT = next(t for t in suite.load_tasks("phase10") if t["id"] == "config-precedence")
REPAIR = json.loads((suite.HERE / "phase10_solutions.json").read_text())["config-precedence"]
COMMAND = PROJECT["verification_commands"][0]
HINTS = (
    "Allowed file changes",
    "Run each of these project checks",
    "Only these exact shell commands",
    json.dumps(PROJECT["allowed_changes"]),
    json.dumps(PROJECT["verification_commands"]),
)


def options(*flags):
    return run.parser().parse_args(["--allow-tools", *flags])


def test_no_hints_prompt_withholds_allowed_files_and_verification_commands():
    full = run.execution_guidance(PROJECT, options("--allow-shell"))
    assert all(hint in full for hint in HINTS)
    bare = run.execution_guidance(PROJECT, options("--allow-shell", "--no-hints"))
    assert not any(hint in bare for hint in HINTS)
    assert COMMAND not in bare and "unittest" not in bare
    assert not any(path in bare for path in PROJECT["allowed_changes"])
    # The model still learns that restrictions exist, so denials are not a surprise.
    assert "every other shell command is denied" in bare and "other changes are denied" in bare
    assert run.hint_variant(options()) == "full"
    assert run.hint_variant(options("--no-hints")) == "none"


def test_no_hints_prompt_still_lists_permitted_commands_that_are_not_checks():
    task = {**PROJECT, "shell_commands": ["ls", COMMAND]}
    bare = run.execution_guidance(task, options("--allow-shell", "--no-hints"))
    assert 'permitted: ["ls"].' in bare and COMMAND not in bare
    unchecked = {"shell_commands": ["ls"], "allowed_changes": ["a.py"]}
    assert 'permitted: ["ls"].' in run.execution_guidance(unchecked, options("--allow-shell"))
    static = run.execution_guidance(suite.load_tasks()[0], options("--no-hints"))
    assert "Shell execution is disabled" in static and "calculator.py" not in static
    assert "other changes are denied" in static


class Scripted:
    """Replays tool calls and then finishes, recording every system prompt it was shown."""

    def __init__(self, calls):
        self.calls = list(calls)
        self.systems = []

    def __call__(self, config):
        self.config, self.name = config, config.name
        return self

    async def stream(self, system, messages, tools):
        self.systems.append(system)
        if self.calls:
            name, arguments = self.calls.pop(0)
            data = {"id": f"c{len(self.systems)}", "name": name, "arguments": json.dumps(arguments)}
            yield Event("tool_call", data)
            reason = "tool_calls"
        else:
            yield Event("text_delta", {"text": "Finished. No checks were run."})
            reason = "stop"
        yield Event("usage", {"input_tokens": 50, "output_tokens": 5})
        yield Event("stop", {"reason": reason})


def repair(files):
    calls = []
    for path, content in files.items():
        calls += [("read_file", {"path": path}), ("write_file", {"path": path, "content": content})]
    return calls


async def attempt(tmp_path, calls, *flags, task=PROJECT):
    model = Scripted(calls)
    result = await run.evaluate(
        task,
        run.resolve_model("local/fixture"),
        options("--allow-shell", *flags),
        tmp_path / "attempt",
        factory=model,
    )
    return result, model


async def test_hinted_run_separates_a_correct_repair_from_missing_self_verification(tmp_path):
    result, model = await attempt(tmp_path, repair(REPAIR))
    assert all(hint in model.systems[0] for hint in HINTS)
    assert result["prompt_hints"] == "full" and result["verification"]["mode"] == "agent"
    # The files are right, but the model never ran the check it was told to run.
    assert result["check_passed"] and result["capability_passed"]
    assert result["process"] == {
        "completed": True,
        "expected_tools": True,
        "self_verification": False,
    }
    assert not result["process_passed"] and not result["passed"]


async def test_no_hints_run_enforces_scope_and_runs_the_checks_itself(tmp_path):
    outside = ("write_file", {"path": "tests/extra.py", "content": "x = 1\n"})
    result, model = await attempt(tmp_path, [outside, *repair(REPAIR)], "--no-hints")
    assert model.systems and not any(hint in text for text in model.systems for hint in HINTS)
    assert result["prompt_hints"] == "none"
    assert result["denials"] == 1 and result["scope"]["passed"]
    assert sorted(result["scope"]["changed"]) == sorted(REPAIR)
    verification = result["verification"]
    assert verification["mode"] == "runner" and verification["passed"]
    assert verification["agent_passed"] is False and verification["commands"] == []
    assert [(row["command"], row["ok"]) for row in verification["runner_commands"]] == [
        (COMMAND, True)
    ]
    (check,) = verification["runner_commands"]
    assert check["before"] == check["after"] == verification["final_files_fingerprint"]
    assert check["matches_final_files"]
    assert result["capability_passed"] and result["process_passed"] and result["passed"]
    assert result["process"] == {"completed": True, "expected_tools": True}


async def test_no_hints_run_fails_when_the_withheld_checks_fail(tmp_path):
    result, _ = await attempt(tmp_path, [], "--no-hints")
    verification = result["verification"]
    assert verification["mode"] == "runner" and not verification["passed"]
    assert verification["runner_commands"][0]["ok"] is False
    assert result["process_passed"] and not result["capability_passed"] and not result["passed"]


async def test_no_hints_rejects_successful_command_that_changes_graded_source(tmp_path):
    # Both commands exit successfully and the edit is in scope. Only the original
    # repair, however, was seen by the grader and the first check.
    commands = [COMMAND, "printf 'broken = True\\n' > launch/config.py"]
    task = {**PROJECT, "shell_commands": commands, "verification_commands": commands}
    calls = [*repair(REPAIR), ("run_shell", {"command": COMMAND})]
    result, _ = await attempt(tmp_path, calls, "--no-hints", task=task)
    assert result["scope"]["passed"] and result["process_passed"]
    assert not result["check_passed"] and "files changed" in result["check_output"]
    assert not result["capability_passed"] and not result["passed"]
    verification = result["verification"]
    first, second = verification["runner_commands"]
    assert first["ok"] and second["ok"]
    assert first["before"] == first["after"] == second["before"]
    assert second["before"] == verification["graded_files_fingerprint"]
    assert second["after"] != second["before"]
    assert not first["matches_final_files"] and not second["matches_final_files"]
    assert not verification["passed"] and not verification["commands"][0]["matches_final_files"]
    artifacts = tmp_path / "attempt/files"
    assert verification["final_files_fingerprint"] == suite.digest(suite.snapshot(artifacts))


async def test_no_hints_skips_remaining_checks_after_the_fixture_changes(tmp_path):
    commands = ["printf 'broken = True\\n' > launch/config.py", "printf 'should not run'"]
    task = {**PROJECT, "shell_commands": commands, "verification_commands": commands}
    result, _ = await attempt(tmp_path, repair(REPAIR), "--no-hints", task=task)
    verification = result["verification"]
    assert [row["command"] for row in verification["runner_commands"]] == commands[:1]
    assert not verification["passed"] and not result["passed"]


@pytest.mark.parametrize("flags", [(), ("--no-hints",)])
async def test_grader_that_rewrites_an_allowed_file_cannot_certify_it(tmp_path, flags):
    task = {
        **PROJECT,
        "check": PROJECT["check"] + "\nopen('launch/config.py', 'w').close()\n",
    }
    result, _ = await attempt(tmp_path, repair(REPAIR), *flags, task=task)
    assert result["scope"]["passed"] and not result["check_passed"]
    assert "files changed" in result["check_output"]
    assert not result["capability_passed"] and not result["passed"]
    if flags:
        assert result["verification"]["runner_commands"] == []


def private_set(root, **changes):
    (root / "checks").mkdir(parents=True, exist_ok=True)
    (root / "checks/double.py").write_text(
        "from double import double\n\nassert double(2) == 4 and double(-3) == -6\n"
    )
    task = {
        "id": "private-double",
        "prompt": "Fix double(x) in double.py so that it returns twice its argument.",
        "files": {"double.py": "def double(x):\n    return x + 2\n"},
        "allowed_changes": ["double.py"],
        "check_file": "checks/double.py",
        **changes,
    }
    (root / "tasks.json").write_text(json.dumps([task]))
    fixed = {"private-double": {"double.py": "def double(x):\n    return 2 * x\n"}}
    (root / "solutions.json").write_text(json.dumps(fixed))
    return root / "tasks.json"


def test_private_holdout_loads_from_outside_the_repository(tmp_path):
    path = private_set(tmp_path / "private")
    (task,) = suite.load_private_holdout(path)
    assert task["split"] == "holdout" and task["holdout_source"] == "private"
    assert task["category"] == "private-holdout" and "double(-3)" in task["check"]
    again = suite.load_private_holdout(str(path))[0]
    assert again["fingerprint"] == task["fingerprint"] and len(task["fingerprint"]) == 64
    (tmp_path / "private/checks/double.py").write_text("assert True\n")
    assert suite.load_private_holdout(path)[0]["fingerprint"] != task["fingerprint"]
    # In-repo tasks keep their fingerprints and are never marked private.
    assert all("holdout_source" not in t for t in suite.load_tasks())


@pytest.mark.parametrize(
    "problem",
    ["in-repo", "missing", "tune", "escape", "symlink", "empty", "mapping", "no-check", "syntax"],
)
def test_private_holdout_rejects_unsafe_or_malformed_sets(tmp_path, problem):
    path = private_set(tmp_path / "private")
    if problem == "in-repo":
        path = suite.HERE / "phase7_tasks.json"
    elif problem == "missing":
        path = tmp_path / "absent.json"
    elif problem == "tune":
        path = private_set(tmp_path / "private", split="tune")
    elif problem == "escape":
        (tmp_path / "outside.py").write_text("assert True\n")
        path = private_set(tmp_path / "private", check_file="../outside.py")
    elif problem == "symlink":
        (tmp_path / "private/checks/double.py").unlink()
        (tmp_path / "outside.py").write_text("assert True\n")
        (tmp_path / "private/checks/double.py").symlink_to(tmp_path / "outside.py")
    elif problem == "empty":
        path.write_text("[]")
    elif problem == "mapping":
        path.write_text("{}")
    elif problem == "no-check":
        task = json.loads(path.read_text())[0]
        del task["check_file"]
        path.write_text(json.dumps([task]))
    else:
        (tmp_path / "private/checks/double.py").write_text("def broken(:\n")
    with pytest.raises(ValueError):
        suite.load_private_holdout(path)


async def test_private_holdout_replaces_public_holdout_only_when_requested(
    tmp_path, capsys, monkeypatch
):
    path = private_set(tmp_path / "private")
    public = {t["id"] for t in suite.load_tasks() if t["split"] == "holdout"}
    listing = ["--list", "--split", "holdout"]
    assert await run.main([*listing, "--holdout-tasks", str(path)]) == 0
    assert capsys.readouterr().out.split() == ["private-double", "holdout", "private-holdout"]
    assert await run.main(["--list", "--split", "all", "--holdout-tasks", str(path)]) == 0
    listed = set(capsys.readouterr().out.split())
    assert "private-double" in listed and "fix-addition" in listed and not public & listed
    # The environment variable applies only when the entry point passes the environment.
    monkeypatch.setenv(suite.HOLDOUT_ENV, str(path))
    assert await run.main(listing) == 0
    assert set(capsys.readouterr().out.split()[::3]) == public
    assert await run.main(listing, environ={suite.HOLDOUT_ENV: str(path)}) == 0
    assert capsys.readouterr().out.split()[0] == "private-double"
    clash = private_set(tmp_path / "clash", id="ttl-cache")
    with pytest.raises(SystemExit):
        await run.main([*listing, "--holdout-tasks", str(clash)])
    with pytest.raises(SystemExit):
        await run.main(["--validate-holdout"])


async def test_private_holdout_can_be_validated_offline(tmp_path, capsys):
    path = private_set(tmp_path / "private")
    flags = ["--holdout-tasks", str(path), "--validate-holdout"]
    assert await run.main(flags) == 0
    assert "1 tasks, 0 problems" in capsys.readouterr().out
    wrong = tmp_path / "wrong.json"
    wrong.write_text(json.dumps({"private-double": {"double.py": "def double(x):\n    return 0"}}))
    assert await run.main([*flags, "--holdout-solutions", str(wrong)]) == 1
    assert "reference solution fails its check" in capsys.readouterr().out
    wrong.write_text(json.dumps({"private-double": {"other.py": "x = 1\n"}}))
    assert await run.main([*flags, "--holdout-solutions", str(wrong)]) == 1
    assert "outside its scope" in capsys.readouterr().out
    wrong.write_text("{}")
    assert await run.main([*flags, "--holdout-solutions", str(wrong)]) == 1
    assert "no reference solution" in capsys.readouterr().out
    solved = private_set(tmp_path / "solved", files={"double.py": "def double(x): return 2 * x\n"})
    assert await run.main(["--holdout-tasks", str(solved), "--validate-holdout"]) == 1
    assert "already passes its check" in capsys.readouterr().out
    command = 'python3 -B -c "from double import double; assert double(1) == 2"'
    checked = private_set(
        tmp_path / "checked", shell_commands=[command], verification_commands=[command]
    )
    assert await run.main(["--holdout-tasks", str(checked), "--validate-holdout"]) == 0
    checked = private_set(
        tmp_path / "checked", shell_commands=["false"], verification_commands=["false"]
    )
    assert await run.main(["--holdout-tasks", str(checked), "--validate-holdout"]) == 1
    assert "reference solution fails 'false'" in capsys.readouterr().out


async def run_holdout(tmp_path, monkeypatch, files, *flags):
    monkeypatch.setattr(run, "HERE", tmp_path / "out")
    # Resume compares source fingerprints; keep it independent of unrelated edits in the tree.
    monkeypatch.setattr(run, "source_fingerprint", lambda: "source-sha")
    code = await run.main(
        ["--model", "local/fixture", "--allow-tools", "--split", "holdout", *flags],
        factory=lambda config: Scripted(repair(files))(config),
    )
    directory = max((tmp_path / "out/results").iterdir())
    return code, directory, json.loads((directory / "report.json").read_text())


async def test_reports_distinguish_private_from_reused_public_holdout(tmp_path, monkeypatch):
    path = private_set(tmp_path / "private")
    fixed = json.loads((tmp_path / "private/solutions.json").read_text())["private-double"]
    code, directory, report = await run_holdout(
        tmp_path, monkeypatch, fixed, "--holdout-tasks", str(path), "--repeats", "1"
    )
    assert code == 0 and report["results"][0]["passed"]
    assert report["spec"]["holdout"] == {
        "source": "private",
        "label": "private holdout",
        "tasks": 1,
    }
    assert report["results"][0]["holdout_source"] == "private"
    assert report["summary"][0]["split_label"] == "private holdout"
    assert len(report["warnings"]) == 1 and "Only 1 repeat(s)" in report["warnings"][0]
    # The location of the private set is not written into the shareable report.
    assert str(tmp_path / "private") not in (directory / "report.json").read_text()
    assert "private holdout" in (directory / "report.md").read_text()

    solution = json.loads((suite.HERE / "solutions.json").read_text())["ttl-cache"]
    code, directory, report = await run_holdout(
        tmp_path, monkeypatch, solution, "--task", "ttl-cache", "--no-hints"
    )
    assert code == 0 and len(report["results"]) == 3
    assert report["spec"]["holdout"]["label"] == "public holdout (reused)"
    assert {row["holdout_source"] for row in report["results"]} == {"public"}
    assert report["summary"][0]["split_label"] == "public holdout (reused)"
    assert len(report["warnings"]) == 1 and "reused" in report["warnings"][0]
    rendered = (directory / "report.md").read_text()
    assert (
        "public holdout (reused)" in rendered and "> **Warning:** The in-repo holdout" in rendered
    )
    # The prompt variant is recorded everywhere and cannot be changed on resume.
    assert report["prompt_hints"] == report["spec"]["prompt_hints"] == "none"
    assert {row["prompt_hints"] for row in report["results"]} == {"none"}
    assert report["summary"][0]["prompt_hints"] == "none" and "**no hints" in rendered
    flags = ["--model", "local/fixture", "--allow-tools", "--split", "holdout"]
    flags += ["--task", "ttl-cache", "--resume", str(directory)]
    with pytest.raises(ValueError, match="unchanged"):
        await run.main(flags)
    assert await run.main([*flags, "--no-hints"]) == 0
    with pytest.raises(ValueError, match="prompt-hint variants"):
        other = tmp_path / "hinted.json"
        other.write_text(json.dumps({**report, "spec": {**report["spec"], "prompt_hints": "full"}}))
        reporting.compare_reports([directory / "report.json", other])
