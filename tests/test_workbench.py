import json

import pytest

from smok.state import state_path
from smok.types import Event, ToolCall
from smok.workbench import Workbench


def create(workbench, title="Repair parser", **data):
    return workbench.mutate("create_task", {"title": title, **data})["tasks"][-1]


def test_empty_workbench_recovery_does_not_create_project_metadata(tmp_path):
    workbench = Workbench(tmp_path)
    assert workbench.recover()["revision"] == 0
    assert list(tmp_path.iterdir()) == []


def test_durable_revision_checks_and_atomic_rejected_updates(tmp_path):
    first, second = Workbench(tmp_path), Workbench(tmp_path)
    assert first.snapshot()["revision"] == 0
    task = create(first)
    assert second.snapshot()["tasks"] == first.snapshot()["tasks"]
    with pytest.raises(ValueError, match="another window"):
        second.mutate("update_task", {"id": task["id"], "title": "Lost edit"}, revision=0)
    saved = first.snapshot()
    with pytest.raises(ValueError, match="Unknown tasks"):
        first.mutate(
            "update_task",
            {"id": task["id"], "title": "Lost edit", "dependencies": ["missing"]},
            saved["revision"],
        )
    assert second.snapshot() == saved
    updated = second.mutate("update_task", {"id": task["id"], "title": "Chosen edit"}, 1)
    assert updated["revision"] == 2 and updated["tasks"][0]["title"] == "Chosen edit"


def test_dependency_graph_blocks_execution_and_rejects_cycles(tmp_path):
    workbench = Workbench(tmp_path)
    first = create(workbench, "First")
    second = create(workbench, "Second", dependencies=[first["id"]])
    with pytest.raises(ValueError, match="dependencies first"):
        workbench.start("session", "prompt", {"task_id": second["id"], "prompt": "Go"})
    with pytest.raises(ValueError, match="cycle"):
        workbench.mutate("update_task", {"id": first["id"], "dependencies": [second["id"]]})
    with pytest.raises(ValueError, match="links"):
        workbench.mutate("delete_item", {"collection": "tasks", "id": first["id"]})
    workbench.mutate("update_task", {"id": first["id"], "status": "completed"})
    assert workbench.start("session", "prompt", {"task_id": second["id"]}) == second["id"]
    workbench.finish(second["id"], {"completion": "complete", "checks": []})
    assert workbench.snapshot()["tasks"][1]["status"] == "completed"
    workbench.close()


def test_recovery_preserves_live_owner_and_never_replays_interrupted_commands(tmp_path):
    workbench = Workbench(tmp_path)
    task_id = workbench.start("session", "prompt", {"prompt": "Change files"})
    workbench.observe(
        task_id,
        Event(
            "tool_call",
            {
                "id": "call",
                "name": "run_shell",
                "arguments": '{"command":"touch replayed"}',
            },
        ),
    )
    observer = Workbench(tmp_path)
    assert observer.recover()["tasks"][0]["status"] == "running"
    workbench.close()  # A crashed process releases this same OS lease.
    recovered = observer.recover()["tasks"][0]
    assert recovered["status"] == "needs_review"
    assert recovered["activity"][0]["status"] == "needs_review"
    assert "no command has been replayed" in recovered["recovery"]
    assert not (tmp_path / "replayed").exists()
    assert observer.recover()["revision"] == observer.snapshot()["revision"]


def test_watchdog_is_visible_advice_and_ignores_token_events(tmp_path):
    workbench = Workbench(tmp_path)
    task = workbench.start("session", "prompt", {"prompt": "Repair"})
    before = workbench.snapshot()["revision"]
    for _ in range(20):
        assert workbench.observe(task, Event("text_delta", {"text": "thinking"})) == []
    assert workbench.snapshot()["revision"] == before
    suggestions = []
    for number in range(3):
        identifier = str(number)
        suggestions += workbench.observe(
            task,
            Event(
                "tool_call",
                {
                    "id": identifier,
                    "name": "run_shell",
                    "arguments": '{"command":"false"}',
                },
            ),
        )
        suggestions += workbench.observe(
            task,
            Event(
                "tool_result",
                {
                    "id": identifier,
                    "name": "run_shell",
                    "content": "Exit code: 2",
                    "is_error": False,
                },
            ),
        )
    assert {item["kind"] for item in suggestions} == {"repeated_action", "repeated_failure"}
    assert all(item["automatic_action"] is False for item in suggestions)
    assert workbench.snapshot()["tasks"][0]["status"] == "running"
    workbench.close()


def test_todos_receipt_and_continuation_distinguish_completed_remaining_and_failed(tmp_path):
    workbench = Workbench(tmp_path)
    task = workbench.start("session", "prompt", {"prompt": "Repair"})
    workbench.observe(
        task,
        Event(
            "todos_updated",
            {
                "items": [
                    {"id": "inspect", "text": "Inspect parser", "status": "done"},
                    {"id": "fix", "text": "Fix parser", "status": "pending"},
                ]
            },
        ),
    )
    workbench.observe(
        task,
        Event(
            "tool_call",
            {
                "id": "check",
                "name": "run_shell",
                "arguments": '{"command":"pytest parser"}',
            },
        ),
    )
    workbench.observe(
        task,
        Event(
            "tool_result",
            {
                "id": "check",
                "is_error": True,
                "content": "Missing fixture",
            },
        ),
    )
    state = workbench.finish(
        task,
        {
            "completion": "complete",
            "checks": [
                {"command": "pytest parser", "ok": False},
            ],
        },
    )
    assert state["tasks"][0]["status"] == "needs_review"
    prompt = workbench.continuation(task)
    assert "Completed work: Inspect parser" in prompt
    assert "Remaining work: Fix parser" in prompt
    assert "Failed or cancelled work: pytest parser" in prompt
    assert "Never replay" in prompt
    workbench.close()


def test_scope_decisions_and_explicitly_approved_promises(tmp_path):
    workbench = Workbench(tmp_path)
    workbench.mutate("set_scope", {"level": "cleanup", "constraints": ["Keep public APIs"]})
    decision = workbench.mutate(
        "add_decision",
        {
            "title": "Empty input",
            "options": ["Reject", "Return empty"],
        },
    )["decisions"][0]
    workbench.mutate("resolve_decision", {"id": decision["id"], "resolution": "Return empty"})
    promise = workbench.mutate(
        "add_promise",
        {
            "title": "Empty works",
            "check": "pytest tests/test_empty.py",
            "approved": False,
        },
    )["promises"][0]
    assert "pytest tests" not in workbench.prompt_context()
    workbench.mutate("update_promise", {"id": promise["id"], "approved": True})
    prompt = workbench.prompt_context()
    assert "Keep public APIs" in prompt and "=> Return empty" in prompt
    assert "Explicit check: pytest tests/test_empty.py" in prompt
    assert "not sandbox enforcement" in prompt
    workbench.mutate("update_promise", {"id": promise["id"], "check": "pytest other"})
    assert workbench.snapshot()["promises"][0]["approved"] is False
    with pytest.raises(ValueError):
        workbench.mutate("resolve_decision", {"id": decision["id"], "resolution": "Invented"})


@pytest.mark.parametrize("path", ["../outside", "/tmp", ".smok", ".git", ".env", ".SSH"])
def test_a_note_rejects_traversal_and_protected_paths(tmp_path, path):
    with pytest.raises(ValueError):
        Workbench(tmp_path).mutate("add_annotation", {"text": "A note", "path": path})


def test_a_note_rejects_symlinks(tmp_path):
    (tmp_path / "source").mkdir()
    (tmp_path / "redirect").symlink_to(tmp_path / "source", target_is_directory=True)
    with pytest.raises(ValueError, match="Symlink"):
        Workbench(tmp_path).mutate("add_annotation", {"text": "A note", "path": "redirect"})


def test_a_record_with_the_folders_of_the_removed_experiments_still_opens(tmp_path):
    workbench = Workbench(tmp_path)
    workbench.mutate("create_task", {"title": "Keep me"})
    path = workbench._path()
    old = json.loads(path.read_text())
    old["consumers"] = [{"id": "a" * 32, "name": "Client", "path": "client", "check": "true"}]
    path.write_text(json.dumps(old))
    assert (
        Workbench(tmp_path).mutate("create_task", {"title": "Another"})["tasks"][0]
        == (old["tasks"][0])
    )


def test_handoff_uses_only_selected_safe_text_and_omits_history_and_tool_output(tmp_path):
    (tmp_path / "source.py").write_text("print('safe')\n")
    (tmp_path / "unselected.txt").write_text("PRIVATE UNSELECTED")
    (tmp_path / ".env").write_text("PASSWORD=topsecretvalue")
    (tmp_path / "config.txt").write_text("api_key = sk-abcdefghijklmnopqrstuv")
    (tmp_path / "redirect").symlink_to(tmp_path / ".env")
    workbench = Workbench(tmp_path)
    task = workbench.start("session", "prompt", {"prompt": "Repair"})
    workbench.observe(
        task,
        Event(
            "tool_call",
            {
                "id": "call",
                "name": "run_shell",
                "arguments": '{"command":"echo PRIVATE COMMAND"}',
            },
        ),
    )
    workbench.observe(
        task,
        Event(
            "tool_result",
            {
                "id": "call",
                "content": "PRIVATE TOOL OUTPUT",
                "is_error": False,
            },
        ),
    )
    result = workbench.handoff(
        {"id": "session", "title": "Repair", "messages": "PRIVATE CHAT"},
        ["source.py", ".env", "config.txt", "redirect", "../outside"],
        "consultation",
        "input: [] output: []",
    )
    text = result["text"]
    assert [item["path"] for item in result["files"]] == ["source.py"]
    assert len(result["excluded"]) == 4
    assert "print('safe')" in text and "input: []" in text
    assert "PRIVATE" not in text and "topsecretvalue" not in text
    assert result["external_calls"] is False and result["review_required"] is True
    workbench.close()


def test_metadata_symlinks_and_failed_writes_do_not_overwrite_existing_state(tmp_path, monkeypatch):
    import smok.workbench.store as module

    workbench = Workbench(tmp_path)
    create(workbench)
    saved = workbench.snapshot()

    def fail(*args):
        raise OSError("private failure")

    monkeypatch.setattr(module, "write_json", fail)
    with pytest.raises(ValueError, match="could not be saved"):
        create(workbench, "Must not persist")
    assert workbench.snapshot() == saved
    path = state_path(tmp_path, "workbench", "state.json")
    target = tmp_path / "outside.json"
    target.write_text("untouched")
    path.unlink()
    path.symlink_to(target)
    with pytest.raises(ValueError, match="symlink"):
        workbench.snapshot()
    assert target.read_text() == "untouched"


def test_packet_excludes_configured_credentials_and_handles_symlink_swap(tmp_path, monkeypatch):
    import smok.workbench.packets as packets

    monkeypatch.setenv("PROVIDER_API_KEY", "opaque-value-known-to-service")
    (tmp_path / "config.txt").write_text("opaque-value-known-to-service")
    (tmp_path / "selected.txt").write_text("safe")
    (tmp_path / "private.txt").write_text("PRIVATE CONTENT")
    original = packets._read_selected

    def swapped(root, raw):
        if raw == "selected.txt":
            (tmp_path / raw).unlink()
            (tmp_path / raw).symlink_to(tmp_path / "private.txt")
        return original(root, raw)

    monkeypatch.setattr(packets, "_read_selected", swapped)
    result = Workbench(tmp_path).handoff(
        {"title": "opaque-value-known-to-service"}, ["config.txt", "selected.txt"]
    )
    assert result["files"] == [] and len(result["excluded"]) == 2
    assert "opaque-value" not in result["text"] and "PRIVATE CONTENT" not in result["text"]


async def test_model_tools_only_propose_and_preserve_tool_restrictions(tmp_path):
    from smok.tools.files import ToolError, Workspace
    from smok.tools.registry import ToolRegistry

    registry = ToolRegistry(Workspace(tmp_path))
    assert "ask_project_decision" not in {spec.name for spec in registry.specs}
    registry.workbench = Workbench(tmp_path)
    proposal = ToolCall(
        "choice",
        "ask_project_decision",
        json.dumps(
            {
                "title": "Empty input",
                "options": ["Reject", "Return empty"],
                "reason": "API compatibility",
            }
        ),
    )
    result = json.loads(await registry.execute(registry.prepare(proposal)))
    assert result["record"]["resolution"] is None and result["record"]["source"] == "model"
    with pytest.raises(ToolError, match="Invalid arguments"):
        registry.prepare(
            ToolCall(
                "resolve",
                "ask_project_decision",
                json.dumps(
                    {
                        "title": "Choice",
                        "options": ["A", "B"],
                        "reason": "Reason",
                        "resolution": "A",
                    }
                ),
            )
        )
    registry.allowed_tools = {"read_file"}
    with pytest.raises(ToolError, match="restricted tool set"):
        registry.prepare(proposal)
    await registry.close()


async def test_edit_oscillation_uses_completed_same_path_transitions(tmp_path):
    from smok.tools.files import ToolError, Workspace
    from smok.tools.registry import ToolRegistry

    for path in ("source.py", "other.py"):
        (tmp_path / path).write_text("alpha-state")
    registry = ToolRegistry(Workspace(tmp_path))
    for path in ("source.py", "other.py"):
        registry.workspace.read_file(path)
    workbench = Workbench(tmp_path)
    task_id = workbench.start("session", "prompt", {"prompt": "Repair state"})
    number = 0

    async def edit(path, before, after, *, approved=True):
        nonlocal number
        number += 1
        arguments = json.dumps({"path": path, "old_text": before, "new_text": after})
        identifier = str(number)
        workbench.observe(
            task_id,
            Event(
                "tool_call",
                {
                    "id": identifier,
                    "name": "edit_file",
                    "arguments": arguments,
                },
            ),
        )
        prepared = registry.prepare(ToolCall(identifier, "edit_file", arguments))
        try:
            output = await registry.execute(prepared, approved=approved)
            failed = False
        except ToolError as exc:
            output, failed = str(exc), True
        return workbench.observe(
            task_id,
            Event(
                "tool_result",
                {
                    "id": identifier,
                    "name": "edit_file",
                    "content": output,
                    "is_error": failed,
                },
            ),
        )

    assert not await edit("source.py", "alpha-state", "beta-state")
    assert not await edit("other.py", "alpha-state", "beta-state")
    assert not await edit("other.py", "beta-state", "alpha-state")
    assert not await edit("source.py", "beta-state", "alpha-state", approved=False)
    assert not await edit("./source.py", "beta-state", "alpha-state")
    warnings = await edit("source.py", "alpha-state", "beta-state")
    assert [warning["kind"] for warning in warnings] == ["edit_oscillation"]
    assert warnings[0]["automatic_action"] is False
    task = workbench.snapshot()["tasks"][0]
    assert task["status"] == "running"
    for item in task["activity"]:
        transition = item["edit_transition"]
        assert set(transition) == {"path", "before", "after"}
        assert all(len(value) == 64 for value in transition.values())
    assert (tmp_path / "source.py").read_text() == "beta-state"
    await registry.close()
    workbench.close()


def test_a_full_project_drops_its_oldest_finished_task_that_nothing_needs(tmp_path):
    workbench = Workbench(tmp_path)
    linked = create(workbench, "Linked", status="completed")
    create(workbench, "Needs it", dependencies=[linked["id"]])
    path = state_path(tmp_path, "workbench", "state.json")
    state = json.loads(path.read_text())
    done = {**state["tasks"][0], "dependencies": []}
    state["tasks"] += [{**done, "id": f"done-{i}", "title": f"Done {i}"} for i in range(498)]
    path.write_text(json.dumps(state))
    kept = create(workbench, "New", dependencies=["done-0"])
    tasks = [task["id"] for task in workbench.snapshot()["tasks"]]
    assert len(tasks) == 500 and tasks[-1] == kept["id"]
    assert linked["id"] in tasks and "done-0" in tasks and "done-1" not in tasks
    # Nothing that still has to be done makes room for something new.
    state = json.loads(path.read_text())
    for task in state["tasks"]:
        task["status"] = "planned"
    path.write_text(json.dumps(state))
    with pytest.raises(ValueError, match="tasks limit"):
        create(workbench, "One too many")
