"""A file that is always allowed is still asked about when a change removes something."""

import json

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, Model, login, setup, wait_for
from test_loop import DONE, STOP, agent, call

from smok.cli import Terminal
from smok.permissions import PermissionPolicy
from smok.removals import MANY_LINES, removal_words, removals
from smok.settings import ProjectSettings
from smok.types import Event

STOCK = """class Stock:
    def __init__(self, items):
        self.items = items

    def use(self, name, amount):
        self.items[name] -= amount
"""
# What a real model did: the new method took the place of one that was still needed.
WITHOUT_USE = """class Stock:
    def __init__(self, items):
        self.items = items

    def expired(self, today):
        found = []
        for name, date in self.items.items():
            if date < today:
                found.append(name)
        return found
"""
WITH_BOTH = STOCK + "\n    def expired(self, today):\n        return []\n"
RULE = {"tool": "file_edit", "path": "stock.py", "match": "exact"}


@pytest.mark.parametrize(
    "suffix,before,after,names",
    [
        (".py", STOCK, WITHOUT_USE, ["use"]),
        (".py", STOCK, WITH_BOTH, None),
        (".py", STOCK, STOCK.replace("amount\n", "int(amount)\n"), None),
        (".py", STOCK, STOCK.replace("def use", "def take"), ["use"]),
        # Two classes have a method of the same name, and one of them goes.
        (".py", STOCK + STOCK.replace("Stock", "Shelf"), STOCK, ["__init__", "use", "Shelf"]),
        (".ts", "const a = () => 1;\nconst b = 2;\n", "const c = 2;\n", ["a"]),
        (".ts", "export function a() {}\ninterface B {}\n", "interface B {}\n", ["a"]),
        (".md", "# One\n" * 30, "# One\n" * 29, None),
    ],
    ids=["replaced", "added", "edited", "renamed", "same-name", "arrow", "function", "unknown"],
)
def test_a_lost_function_or_class_is_named(suffix, before, after, names):
    found = removals(suffix, before, after)
    assert (found and found["names"]) == names


def test_many_lost_lines_count_where_nothing_has_a_name():
    text = "line\n" * 100
    assert removals(".txt", text, "line\n" * (101 - MANY_LINES)) is None
    assert removals(".txt", text, "line\n" * (100 - MANY_LINES))["lines"] == MANY_LINES
    many = "".join(f"def f{i}(): pass\n" for i in range(30))
    found = removals(".py", many, "")
    assert (len(found["names"]), found["more"]) == (20, 10)
    assert removal_words(found, "a.py") == "This removes f0, f1, f2 and 27 more from a.py."
    assert removal_words({**found, "names": ["a", "b", "c"], "more": 0}, "a.py") == (
        "This removes a, b and c from a.py."
    )
    assert removal_words({"names": ["a"], "more": 0, "lines": 0}, "a.py") == (
        "This removes a from a.py."
    )
    assert removal_words({"names": [], "more": 0, "lines": 25}, "notes.md") == (
        "This makes notes.md 25 lines shorter."
    )


def writes(tmp_path, content, rule, **options):
    (tmp_path / "stock.py").write_text(STOCK)
    settings = ProjectSettings(tmp_path)
    settings.add_rule(rule)
    asked = []

    async def refuse(prepared):
        asked.append(prepared)
        return False

    script = [
        [call("read_file", {"path": "stock.py"}), STOP],
        [call("write_file", {"path": "stock.py", "content": content}), STOP],
        DONE,
    ]
    policy = PermissionPolicy(settings, options.pop("mode", None))
    return agent(tmp_path, script, approver=refuse, policy=policy), asked


async def test_an_always_allowed_file_is_asked_about_before_it_loses_a_function(tmp_path):
    model_agent, asked = writes(tmp_path, WITHOUT_USE, RULE)
    events = [event async for event in model_agent.run("Add expired")]
    assert len(asked) == 1 and (tmp_path / "stock.py").read_text() == STOCK
    request = next(event.data for event in events if event.type == "permission_requested")
    assert request["removes"]["names"] == ["use"] and request["asks_again"] is True


async def test_an_always_allowed_file_takes_ordinary_edits_without_asking(tmp_path):
    model_agent, asked = writes(tmp_path, WITH_BOTH, RULE)
    [event async for event in model_agent.run("Add expired")]
    assert not asked and (tmp_path / "stock.py").read_text() == WITH_BOTH


@pytest.mark.parametrize(
    "rule,mode",
    [
        # A pattern written by hand is for runs where nobody can answer.
        ({"tool": "file_edit", "path": "*.py"}, None),
        ({"tool": "file_edit", "path": "other.py", "match": "exact"}, "auto-edit"),
        ({"tool": "file_edit", "path": "other.py", "match": "exact"}, "full-auto"),
    ],
)
async def test_a_pattern_or_a_mode_that_never_asks_stays_as_it_is(tmp_path, rule, mode):
    model_agent, asked = writes(tmp_path, WITHOUT_USE, rule, mode=mode)
    [event async for event in model_agent.run("Add expired")]
    assert not asked and (tmp_path / "stock.py").read_text() == WITHOUT_USE


async def test_a_first_request_names_what_goes_without_mentioning_a_rule(tmp_path):
    other = {"tool": "file_edit", "path": "other.py", "match": "exact"}
    model_agent, asked = writes(tmp_path, WITHOUT_USE, other)
    events = [event async for event in model_agent.run("Add expired")]
    request = next(event.data for event in events if event.type == "permission_requested")
    assert request["removes"]["names"] == ["use"] and request["asks_again"] is False


@pytest.mark.parametrize("again", [True, False])
def test_the_terminal_says_what_is_removed_before_it_asks(capsys, again):
    data = {
        "name": "write_file",
        "arguments": {"path": "[red]stock.py"},
        "removes": {"names": ["use"], "more": 0, "lines": -4},
        "asks_again": again,
    }
    Terminal().render(Event("permission_requested", data))
    text = " ".join(capsys.readouterr().out.split())
    assert "This removes use from [red]stock.py." in text
    assert ("although the file is always allowed" in text) is again


class Replacing(Model):
    async def stream(self, system, messages, tools):
        script = [
            [call("read_file", {"path": "stock.py"}), STOP],
            [call("write_file", {"path": "stock.py", "content": WITHOUT_USE}), STOP],
            DONE,
        ]
        self.calls += 1
        for event in script[self.calls - 1]:
            yield event


def test_the_app_gets_what_is_removed_and_that_the_file_is_always_allowed(tmp_path):
    (tmp_path / "stock.py").write_text(STOCK)
    ProjectSettings(tmp_path).add_rule(RULE)
    _, app = setup(tmp_path, factory=Replacing)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        login(client)
        identifier = client.post("/api/sessions", json={}).json()["id"]
        path = "/api/sessions/" + identifier
        client.post(path + "/actions", json={"action": "prompt", "data": {"prompt": "Go"}})
        wait_for(client, identifier, lambda view: view["pending"])
        pending = client.get(path).json()["pending"][0]
        assert pending["removes"]["names"] == ["use"] and pending["asks_again"] is True
        client.post(
            path + "/approvals", json={"request_id": pending["request_id"], "decision": "allow"}
        )
        wait_for(client, identifier, lambda view: not view["busy"])
    assert (tmp_path / "stock.py").read_text() == WITHOUT_USE
    rules = json.loads((tmp_path / ".smok" / "settings.json").read_text())["allow_rules"]
    assert rules == [RULE]
