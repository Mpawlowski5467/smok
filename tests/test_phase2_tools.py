import json
from types import SimpleNamespace

import pytest

from smok.cli import mode_bindings
from smok.instructions import Instructions
from smok.journal import Journal
from smok.permissions import PermissionPolicy, command_matches
from smok.settings import ProjectSettings
from smok.tools.files import ToolError, Workspace
from smok.tools.registry import MUTATING, ToolRegistry
from smok.tools.search import Search
from smok.types import ToolCall


def prepare(registry, name, **arguments):
    return registry.prepare(ToolCall("call", name, json.dumps(arguments)))


def test_exact_edit_preserves_crlf_and_requires_fresh_read(tmp_path):
    file = tmp_path / "a.py"
    file.write_bytes(b"first\r\nvalue = 1\r\nlast\r\n")
    workspace = Workspace(tmp_path)
    with pytest.raises(ToolError, match="Read the file"):
        workspace.prepare_edit("a.py", "value = 1", "value = 2")
    workspace.read_file("a.py", offset=2, limit=1)
    edit = workspace.prepare_edit("a.py", "value = 1", "value = 2")
    assert "-value = 1" in edit.diff and "+value = 2" in edit.diff
    workspace.apply_write(edit)
    assert file.read_bytes() == b"first\r\nvalue = 2\r\nlast\r\n"
    workspace.apply_write(workspace.prepare_edit("a.py", "value = 2", "value = 3"))
    assert file.read_bytes() == b"first\r\nvalue = 3\r\nlast\r\n"
    file.write_bytes(b"external change\r\nvalue = 3\r\nlast\r\n")
    with pytest.raises(ToolError, match="Read the file"):
        workspace.prepare_edit("a.py", "value = 3", "value = 4")


@pytest.mark.parametrize("old", ["", "missing", "repeat"])
def test_edit_rejects_empty_missing_and_ambiguous_matches(tmp_path, old):
    (tmp_path / "a").write_text("repeat repeat")
    workspace = Workspace(tmp_path)
    workspace.read_file("a")
    with pytest.raises(ToolError):
        workspace.prepare_edit("a", old, "replacement")


async def test_search_handles_regex_ranges_ignore_files_and_protected_metadata(tmp_path):
    (tmp_path / ".gitignore").write_text("ignored.txt\n")
    (tmp_path / "file.txt").write_text("first\nneedle12\nNEEDLE34\n")
    (tmp_path / "ignored.txt").write_text("needle56")
    (tmp_path / ".hidden.txt").write_text("needle78")
    for directory in [".git", ".smok", ".venv", "node_modules", "nested/.smok"]:
        (tmp_path / directory).mkdir(parents=True)
        (tmp_path / directory / "secret.txt").write_text("needle90")
    search = Search(Workspace(tmp_path))
    result = await search.grep(r"needle\d+", ignore_case=True)
    assert "file.txt:2:needle12" in result and "file.txt:3:NEEDLE34" in result
    assert ".hidden.txt" in result and "ignored.txt" not in result
    for pattern in ["*", "**/*", "*.txt", "**/.smok/**"]:
        result = await search.grep("needle", glob=pattern)
        listing = await search.glob(pattern)
        assert "secret" not in result + listing
    assert await search.grep("not-found") == "No matches."
    assert await search.glob("*.missing") == "No files."
    with pytest.raises(ToolError):
        await search.grep("[invalid")
    with pytest.raises(ToolError, match="outside"):
        await search.glob("*", path="..")
    # A pattern beginning with '-' remains a pattern, never another rg flag.
    assert await search.grep("--follow") == "No matches."


async def test_search_never_follows_symlinks_outside_workspace(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "outside").write_text("secret")
    (root / "link").symlink_to(tmp_path / "outside")
    search = Search(Workspace(root))
    assert await search.grep("secret") == "No matches."
    with pytest.raises(ToolError, match="outside"):
        await search.grep("secret", path="link")


async def test_missing_ripgrep_is_actionable(tmp_path, monkeypatch):
    monkeypatch.setattr("smok.tools.search.shutil.which", lambda _: None)
    with pytest.raises(ToolError, match="Install ripgrep"):
        await Search(Workspace(tmp_path)).glob("*")


async def test_plan_mode_blocks_mutations_even_after_approval(tmp_path):
    tools = ToolRegistry(Workspace(tmp_path))
    pending = prepare(tools, "write_file", path="a", content="blocked")
    tools.set_mode("plan")
    assert not MUTATING & {s.name for s in tools.specs}
    for name in MUTATING:
        with pytest.raises(ToolError, match="Plan mode"):
            prepare(tools, name)
    with pytest.raises(ToolError, match="Plan mode"):
        await tools.execute(pending, approved=True)
    assert not (tmp_path / "a").exists()
    assert "empty" in await tools.execute(prepare(tools, "list_dir"))


def test_tab_toggles_mode_and_refreshes_toolbar(tmp_path):
    from smok.loop import Agent

    agent = Agent(SimpleNamespace(name="fixture/model"), ToolRegistry(Workspace(tmp_path)))
    events, refreshes = [], []
    bindings = mode_bindings(agent, events.append)
    event = SimpleNamespace(app=SimpleNamespace(invalidate=lambda: refreshes.append(True)))
    for expected in ["plan", "build"]:
        bindings.get_bindings_for_keys(("c-i",))[0].handler(event)
        assert agent.tools.mode == expected
        assert events[-1].data["mode"] == expected
    assert len(refreshes) == 2


@pytest.mark.parametrize(
    "command,pattern,allowed",
    [
        ("git status", "git status", True),
        ("pytest tests/test_a.py", "pytest tests/*", True),
        ("git status --short", "git status", False),
        ("git status; touch bad", "git status*", False),
        ("git status && touch bad", "git *", False),
        ("echo $(touch bad)", "echo *", False),
        ("echo `touch bad`", "echo *", False),
        ("git status\ntouch bad", "git *", False),
        ("echo value > bad", "echo *", False),
        ("git status | cat", "git *", False),
        ('echo "hello world"', "echo *", True),
        ('echo "unterminated', "echo *", False),
    ],
)
def test_permission_patterns_match_whole_argv(command, pattern, allowed):
    assert command_matches(command, pattern) is allowed


def test_permission_modes_and_saved_exact_file_rules(tmp_path):
    settings = ProjectSettings(tmp_path)
    tools = ToolRegistry(Workspace(tmp_path), settings=settings)
    edit = prepare(tools, "write_file", path="[a].txt", content="one")
    other = prepare(tools, "write_file", path="a.txt", content="two")
    shell = prepare(tools, "run_shell", command="git status")
    assert not PermissionPolicy(settings).allowed(edit)
    auto = PermissionPolicy(settings, "auto-edit")
    assert auto.allowed(edit) and not auto.allowed(shell)
    assert PermissionPolicy(settings, "full-auto").allowed(shell)
    auto.remember(edit)
    auto.remember(shell)
    loaded = PermissionPolicy(ProjectSettings(tmp_path))
    assert loaded.allowed(edit) and loaded.allowed(shell)
    assert not loaded.allowed(other)
    assert not loaded.allowed(prepare(tools, "run_shell", command="git status; echo changed"))
    settings.set_permissions("auto-edit")
    assert ProjectSettings(tmp_path).permission_mode == "auto-edit"
    assert (tmp_path / ".smok/settings.json").stat().st_mode & 0o777 == 0o600


def test_invalid_settings_and_redirected_metadata_are_rejected(tmp_path):
    directory = tmp_path / ".smok"
    directory.mkdir()
    path = directory / "settings.json"
    path.write_text('{"allow_rules": [{"tool": "run_shell", "command": "ls", "match": "prefix"}]}')
    with pytest.raises(ValueError, match="Invalid allow rule"):
        ProjectSettings(tmp_path)
    path.unlink()
    directory.rmdir()
    (tmp_path / "other").mkdir()
    directory.symlink_to(tmp_path / "other")
    with pytest.raises(ValueError, match="symlink"):
        ProjectSettings(tmp_path)
    with pytest.raises(ValueError, match="symlink"):
        Journal(tmp_path)
    assert not list((tmp_path / "other").iterdir())


async def test_scoped_instructions_block_unseen_and_changed_guidance(tmp_path):
    (tmp_path / "AGENTS.md").write_text("Root instructions.")
    (tmp_path / "src").mkdir()
    local = tmp_path / "src/AGENTS.md"
    local.write_text("Use local conventions.")
    tools = ToolRegistry(Workspace(tmp_path))
    assert "Root instructions" in tools.instructions.build()
    with pytest.raises(ToolError, match="Read src/AGENTS.md"):
        prepare(tools, "write_file", path="src/new.py", content="first")
    prompt = tools.instructions.build()
    assert "Use local conventions" in prompt and "apply within src" in prompt
    pending = prepare(tools, "write_file", path="src/new.py", content="first")
    local.write_text("New instructions.")
    with pytest.raises(ToolError, match="new or changed"):
        await tools.execute(pending, approved=True)
    assert not (tmp_path / "src/new.py").exists()
    assert "New instructions" in tools.instructions.build()
    await tools.execute(
        prepare(tools, "write_file", path="src/new.py", content="first"), approved=True
    )


def test_instruction_budget_is_enforced(tmp_path):
    (tmp_path / "AGENTS.md").write_text("x" * 32769)
    with pytest.raises(ToolError, match="32 KiB"):
        Instructions(Workspace(tmp_path)).build()


def test_exact_edit_rejects_overlapping_occurrences(tmp_path):
    (tmp_path / "a").write_text("aaa")
    workspace = Workspace(tmp_path)
    workspace.read_file("a")
    with pytest.raises(ToolError, match="multiple matches"):
        workspace.prepare_edit("a", "aa", "b")


def test_edit_names_the_space_copied_from_the_line_number_separator(tmp_path):
    (tmp_path / "a.py").write_text(
        "class Ledger:\n    def pick(self):\n        return 1\n\n"
        "    def hold(self):\n        return 2\n"
    )
    workspace = Workspace(tmp_path)
    shown = workspace.read_file("a.py")
    # What a model sends when it copies everything after "|", blank lines included.
    copied = "\n".join(line.split("|", 1)[1] for line in shown.splitlines()[2:5])
    assert copied == "     def pick(self):\n         return 1\n "
    with pytest.raises(ToolError) as refused:
        workspace.prepare_edit("a.py", copied, copied.replace("1", "3"))
    message = str(refused.value)
    assert "one leading space removed from every line" in message
    assert "starts with 5 spaces and the file's starts with 4" in message
    assert message.endswith("from every line of old_text and new_text.")
    # A replacement that is already indented as the file is stays out of the advice.
    with pytest.raises(ToolError, match=r"from every line of old_text\.$"):
        workspace.prepare_edit("a.py", copied, "    def pick(self):\n        return 3\n")
    # Other misses do not get it: absent text, or text ambiguous once trimmed.
    for other in ("     def absent(self):", "         return"):
        with pytest.raises(ToolError) as refused:
            workspace.prepare_edit("a.py", other, "x")
        assert "one leading space" not in str(refused.value)
    corrected = "    def pick(self):\n        return 1\n"
    edit = workspace.prepare_edit("a.py", corrected, corrected.replace("1", "3"))
    assert "        return 3\n" in edit.content


def test_edit_names_spaces_on_the_empty_lines_of_old_text(tmp_path):
    text = "# Pantry\n\nKeeps track.\n\n    list\n    use\n\nThe end.\n"
    (tmp_path / "README.md").write_text(text)
    workspace = Workspace(tmp_path)
    workspace.read_file("README.md")

    def refusal(old, new="x", path="README.md"):
        with pytest.raises(ToolError) as refused:
            workspace.prepare_edit(path, old, new)
        return str(refused.value)

    # What a real model sent again and again: a space on every empty line.
    spaced = text.rstrip("\n").replace("\n\n", "\n \n")
    differs = "old_text was not found, but it differs from the file only in its empty lines. "
    assert refusal(spaced, spaced + "\n \nMore.") == differs + (
        "3 of them have spaces in old_text, and in README.md there is nothing on them. Send the "
        "edit again without those spaces, in old_text and in new_text."
    )
    # Said for one line, at either end of old_text too, and new_text is named only if it has them.
    one = differs + (
        "One of them has spaces in old_text, and in README.md there is nothing on them. Send the "
        "edit again without those spaces."
    )
    for old in ("# Pantry\n \nKeeps", " \nKeeps track.", "Keeps track.\n\t", "use\n  \nThe end."):
        assert refusal(old, "x\n\ny") == one
    # The other way round: the file has spaces there, and old_text does not.
    (tmp_path / "a.py").write_text("def a():\n    x = 1\n    \n    y = 2\n")
    workspace.read_file("a.py")
    assert refusal("    x = 1\n\n    y = 2", path="a.py") == differs + (
        "In a.py, one of them holds other spaces or tabs than in old_text. Send the edit again "
        "with a shorter old_text that leaves the empty lines out."
    )
    # Other misses do not get it: absent text, ambiguous text, nothing but spaces.
    (tmp_path / "twice").write_text("a\n\nb\n\na\n\nb\n")
    workspace.read_file("twice")
    others = [refusal("absent\n \nKeeps"), refusal(" \n "), refusal("a\n \nb", path="twice")]
    others.append(refusal("Keeps track.\n \nThe end."))
    assert not any("only in its empty lines" in other for other in others)
    fixed = workspace.prepare_edit("README.md", text, text + "\nMore.\n")
    assert fixed.content == text + "\nMore.\n"


def test_edit_says_what_an_earlier_edit_put_in_place_of_old_text(tmp_path):
    (tmp_path / "a.py").write_text("def pick():\n    return 1\n\n\ndef hold():\n    return 2\n")
    workspace = Workspace(tmp_path)
    workspace.read_file("a.py")

    def edit(old, new):
        return workspace.prepare_edit("a.py", old, new)

    workspace.apply_write(edit("    return 1\n", "    return sorted(batches)\n"))
    # A revision of that change, sent with the text from before it.
    with pytest.raises(ToolError) as refused:
        edit("    return 1\n", "    return sorted(batches, key=expiry)\n")
    assert str(refused.value) == (
        "old_text is not in a.py any more: an earlier edit_file call changed it. That place "
        "now reads at line 2:\n    return sorted(batches)\n"
        "Send the edit again with this text as old_text."
    )
    # The same edit again.
    with pytest.raises(ToolError, match="already applied.*has new_text at line 2"):
        edit("    return 1\n", "    return sorted(batches)\n")
    # A second edit of the place, then a larger block that still holds the first text.
    workspace.apply_write(edit("sorted(batches)", "sorted(batches, key=expiry)"))
    with pytest.raises(ToolError) as refused:
        edit("def pick():\n    return 1\n", "def pick():\n    return None\n")
    assert "now reads at lines 1-2:\ndef pick():\n    return sorted(batches, key=expiry)\n" in str(
        refused.value
    )
    # Text an edit removed.
    workspace.apply_write(edit("\n\ndef hold():\n    return 2\n", ""))
    with pytest.raises(ToolError, match="an earlier edit_file call removed it"):
        edit("\n\ndef hold():\n    return 2\n", "x")
    # Text that was never there gets another answer.
    with pytest.raises(ToolError, match="no lines there are close to it"):
        edit("    return 3\n", "x")
    # A block the size of a whole function is quoted.
    function = "".join(f"    step_{number} = {number}\n" for number in range(100))
    workspace.apply_write(edit("    return sorted(batches, key=expiry)\n", function))
    with pytest.raises(ToolError, match="now reads at lines 2-101:") as refused:
        edit("    return sorted(batches, key=expiry)\n", "x")
    assert function in str(refused.value)
    # A block longer than a default read is pointed to, not quoted.
    long = "".join(f"    line_{number} = {number}\n" for number in range(600))
    workspace.apply_write(edit(function, long))
    with pytest.raises(ToolError, match=r"Read that place again \(lines 2-601\)") as refused:
        edit("    return sorted(batches, key=expiry)\n", "x")
    assert "line_7" not in str(refused.value)
    # A whole-file write starts over, and so does a change made outside the tools.
    workspace.apply_write(workspace.prepare_write("a.py", "def pick():\n    return 0\n"))
    with pytest.raises(ToolError, match="was not found in a.py"):
        edit("    return 1\n", "x")
    workspace.apply_write(edit("    return 0\n", "    return 5\n"))
    (tmp_path / "a.py").write_text("def pick():\n    return 6\n")
    with pytest.raises(ToolError, match="was not found in a.py"):
        edit("    return 0\n", "x")


README = """# Rides

A log of bike rides on the command line.

    python3 -m rides list
    python3 -m rides service road

The rides are kept in a CSV file.
"""


def refusal(root, old, new="x", *, text=README):
    """What edit_file answers when old_text is not in the file."""
    (root / "a.txt").write_bytes(text.encode())
    workspace = Workspace(root)
    workspace.read_file("a.txt")
    with pytest.raises(ToolError) as refused:
        workspace.prepare_edit("a.txt", old, new)
    message = str(refused.value)
    # The edits it offers must fit, each on its own and all of them one after the other.
    for line in message.splitlines():
        if line.startswith("{"):
            edit = json.loads(line)
            assert edit["path"] == "a.txt"
            workspace.apply_write(workspace.prepare_edit(**edit))
    return message, (root / "a.txt").read_text()


def test_edit_names_the_line_that_differs_and_offers_the_change_alone(tmp_path):
    # What a real model sent 23 times: the whole file without the empty line under its title.
    sent = README.replace("# Rides\n\n", "# Rides\n")
    message, text = refusal(tmp_path, sent, sent.replace("    python3 -m rides service road\n", ""))
    assert message == (
        "old_text was not found in a.txt. The closest place is lines 1-8. It differs from "
        "old_text:\n"
        "- old_text leaves out line 2 of the file, which is empty.\n"
        "The same change as a shorter edit that matches the file. Send this instead:\n"
        '{"path": "a.txt", "old_text": "    python3 -m rides service road\\n", "new_text": ""}'
    )
    assert text == README.replace("    python3 -m rides service road\n", "")
    # Its next idea put the empty line back as well. The file has that one already.
    fixed = README.replace("    python3 -m rides service road\n", "")
    assert refusal(tmp_path, sent, fixed)[1] == fixed


def test_edit_offers_several_places_and_only_whole_lines(tmp_path):
    code = """import sys
from rides.log import Ride, read_rides
from rides.stats import summary


def main(args):
    rides = read_rides(args.file)
    if args.command == "month":
        print(summary(rides))
    return 0
"""
    sent = code.replace(
        "import sys\nfrom rides.log import Ride, read_rides", "from rides.log import Ride"
    )
    asked = code.replace("import sys\n", "").replace("import summary", "import best, summary")
    asked = asked.replace(
        "    return 0", '    if args.command == "best":\n        print(best(rides))\n    return 0'
    )
    message, text = refusal(tmp_path, sent, asked, text=code)
    assert "Send these instead:" in message
    assert text == code.replace("import summary", "import best, summary").replace(
        "    return 0", '    if args.command == "best":\n        print(best(rides))\n    return 0'
    )
    # Two spaces instead of four are part of the right line, but not the line.
    message, _ = refusal(
        tmp_path,
        "def f():\n  return 1\n",
        "def f():\n  return 9\n",
        text="def f():\n    return 1\n",
    )
    assert (
        "- Line 2 of the file, `return 1`, starts with 4 spaces, and in old_text with 2." in message
    )
    assert "Send a shorter edit: only the lines that change" in message and "{" not in message


def test_edit_never_offers_a_change_in_another_place(tmp_path):
    # The line it wants to change is no longer in pick, but there is one like it in hold.
    code = "def pick(rows):\n    rows.sort()\n    return 5\n\n\ndef hold(rows):\n    return 1\n"
    sent = "def pick(rows):\n    rows.sort()\n    return 1\n"
    message, text = refusal(tmp_path, sent, sent.replace("return 1", "return 2"), text=code)
    assert "Line 3 of the file is `    return 5`, and old_text has `    return 1`." in message
    assert "{" not in message and text == code


def test_edit_shows_where_a_long_line_differs(tmp_path):
    line = "The rides are kept in one file with a line for each of them, " * 5
    message, _ = refusal(tmp_path, line + "in kilometres.", text=line + "in miles.\n")
    assert "for each of them, in miles.`, and old_text has `…" in message
    assert "in kilometres.`." in message and len(message) < 400


@pytest.mark.parametrize(
    ("text", "sent", "told"),
    [
        (
            "a = 1\nb = 2\nc = 3\n",
            "a = 1\nb = 5\nc = 3\n",
            "Line 2 of the file is `b = 2`, and old_text has `b = 5`.",
        ),
        (
            "a = 1\nb = 2\n",
            "a = 1\nb = 2\nc = 3\n",
            "old_text has `c = 3` after `b = 2`, and the file does not.",
        ),
        (
            "a = 1\nb = 2\n",
            "import os\na = 1\nb = 2\n",
            "old_text has `import os` at its start, and the file does not.",
        ),
        (
            "a\nb\nc\nd\ne\nf\n",
            "a\nb\ne\nf\n",
            "old_text leaves out lines 3-4 of the file (from `c` to `d`).",
        ),
        (
            "a\n\nb\n\na\n\nb\n",
            "a\n \nb\n",
            "Line 2 of the file is empty, and in old_text it has spaces.",
        ),
        (
            "value = compute(77, 539)\n",
            "value = compute(77, 5)\n",
            "Line 1 of the file is `value = compute(77, 539)`",
        ),
        (
            "a = 1\r\nb = 2\r\n",
            "a = 1\nb = 2\n",
            "the file ends them with \\r\\n, and old_text with \\n.",
        ),
        (
            README,
            "class Ledger:\n    pass\n",
            "no lines there are close to it. Read the file again",
        ),
        ("", "abc", "no lines there are close to it."),
    ],
)
def test_edit_says_how_old_text_differs(tmp_path, text, sent, told):
    assert told in refusal(tmp_path, sent, text=text)[0]


def test_edit_names_at_most_four_differences_of_a_long_text(tmp_path):
    text = "".join(f"value_{number} = {number}\n" for number in range(40))
    sent = text
    for number in range(5, 40, 5):
        sent = sent.replace(f"= {number}\n", f"= {number}0\n")
    message, _ = refusal(tmp_path, sent, text=text)
    assert message.count("\n- Line") == 4 and "\n- and 3 more places.\n" in message
    # Nothing is compared line by line in a very large file.
    huge = "x = 1\n" * 5001
    assert "no lines there are close" in refusal(tmp_path, "x = 1\ny = 2\n", text=huge)[0]


def test_edit_describes_a_long_place_that_an_earlier_edit_changed(tmp_path):
    lines = [f"value_{number} = {number}\n" for number in range(30)]
    (tmp_path / "a.py").write_text("".join(lines))
    workspace = Workspace(tmp_path)
    workspace.read_file("a.py")
    workspace.apply_write(workspace.prepare_edit("a.py", lines[7], ""))
    # The whole file from before that edit, to change a line further down.
    with pytest.raises(ToolError) as refused:
        workspace.prepare_edit(
            "a.py", "".join(lines), "".join([*lines[:20], "new = 0\n", *lines[21:]])
        )
    message = str(refused.value)
    assert message.startswith(
        "old_text is not in a.py any more: an earlier edit_file call changed it. The closest "
        "place is lines 1-29. It differs from old_text:\n"
        "- old_text has `value_7 = 7` after `value_6 = 6`, and the file does not.\n"
    )
    assert '{"path": "a.py", "old_text": "value_20 = 20\\n", "new_text": "new = 0\\n"}' in message
    assert "value_12" not in message


def test_large_file_range_stays_bounded_and_detects_changes_outside_range(tmp_path):
    file = tmp_path / "large"
    file.write_text("unchanged\n" * 200_000 + "target\n")
    workspace = Workspace(tmp_path)
    result = workspace.read_file("large", offset=200_001, limit=1)
    assert len(result) < 200 and "200001 | target" in result
    edit = workspace.prepare_edit("large", "target", "new target")
    file.write_text(file.read_text().replace("unchanged", "modified", 1))
    with pytest.raises(ToolError, match="while waiting"):
        workspace.apply_write(edit)


async def test_headless_plan_blocks_full_auto_and_cli_undo_restores_files(
    tmp_path, monkeypatch, capsys
):
    from test_loop import DONE, STOP, ScriptedModel, call

    from smok.cli import parser, run_cli

    model = ScriptedModel(
        [
            [call("write_file", {"path": "a", "content": "new"}), STOP],
            [call("run_shell", {"command": "touch bad"}), STOP],
            DONE,
        ]
    )
    monkeypatch.setattr("smok.cli.create_adapter", lambda _: model)
    base = ["-C", str(tmp_path), "--json", "--permissions", "full-auto"]
    assert await run_cli(parser().parse_args([*base, "--mode", "plan", "-p", "Plan"])) == 0
    assert not (tmp_path / "a").exists() and not (tmp_path / "bad").exists()
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    results = [e["data"] for e in events if e["type"] == "tool_result"]
    assert all(r["is_error"] and "Plan mode" in r["content"] for r in results)
    model = ScriptedModel([[call("write_file", {"path": "a", "content": "new"}), STOP], DONE, DONE])
    assert await run_cli(parser().parse_args([*base, "-p", "Create"])) == 0
    assert (tmp_path / "a").read_text() == "new"
    assert await run_cli(parser().parse_args([*base, "--undo"])) == 0
    assert not (tmp_path / "a").exists()


async def test_always_approval_is_saved_and_reused(tmp_path):
    from test_loop import DONE, STOP, ScriptedModel, call

    from smok.loop import Agent

    approvals = []

    async def always(request):
        approvals.append(request)
        return "always"

    model = ScriptedModel(
        [
            [call("run_shell", {"command": "true"}), STOP],
            [call("run_shell", {"command": "true"}), STOP],
            DONE,
        ]
    )
    agent = Agent(model, ToolRegistry(Workspace(tmp_path)), approver=always)
    _ = [e async for e in agent.run("Check")]
    assert len(approvals) == 1
    assert ProjectSettings(tmp_path).rules == [
        {
            "tool": "run_shell",
            "command": "true",
            "match": "exact",
            "sandbox": {"backend": "host", "image": "python:3.12-slim", "network": False},
        }
    ]


def test_changed_symlink_target_cannot_redirect_an_approved_edit_or_saved_rule(tmp_path):
    for name in ["a", "b"]:
        (tmp_path / name).write_text("same original")
    link = tmp_path / "link"
    link.symlink_to("a")
    tools = ToolRegistry(Workspace(tmp_path))
    tools.workspace.read_file("link")
    prepared = prepare(tools, "edit_file", path="link", old_text="original", new_text="changed")
    link.unlink()
    link.symlink_to("b")
    policy = PermissionPolicy(tools.settings)
    policy.remember(prepared)
    assert tools.settings.rules[0]["path"] == "a"
    with pytest.raises(ToolError, match="File path changed"):
        tools.workspace.apply_write(prepared.write)
    assert (tmp_path / "b").read_text() == "same original"
