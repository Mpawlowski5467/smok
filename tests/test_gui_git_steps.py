"""Commit, push and pull request from Review, against real repositories and a stand-in gh."""

import json
import os
import subprocess
import threading
import time

import pytest
from fastapi.testclient import TestClient
from test_gui import ORIGIN, login, setup, wait_for

from smok.gui.git_steps import environment, readable, web_address
from smok.state import state_path

IDENTITY = {
    "GIT_AUTHOR_NAME": "Ada",
    "GIT_AUTHOR_EMAIL": "ada@example.test",
    "GIT_COMMITTER_NAME": "Ada",
    "GIT_COMMITTER_EMAIL": "ada@example.test",
}


@pytest.fixture(autouse=True)
def own_git_setup(tmp_path_factory, monkeypatch):
    """The steps use the user's Git settings, so give them some that are not the developer's."""
    home = tmp_path_factory.mktemp("home")
    (home / ".gitconfig").write_text("[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name, value in IDENTITY.items():
        monkeypatch.setenv(name, value)
    return home


def git(root, *args):
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()


def project(tmp_path, *, commit=True):
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text(".smok/\nbuild/\n")
    (root / "app.py").write_text("one\ntwo\n")
    (root / "old.py").write_text("old\n")
    if commit:
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "Start")
    return root


def with_remote(tmp_path, root, name="origin"):
    remote = tmp_path / f"{name}.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    git(root, "remote", "add", name, str(remote))
    git(root, "push", "-q", name, "main")
    git(root, "remote", "set-head", name, "main")
    return remote


class Steps:
    """One open task, and the three steps as Review asks for them."""

    def __init__(self, root):
        self.service, app = setup(root)
        self.client = TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN})

    def __enter__(self):
        self.client.__enter__()
        login(self.client)
        self.id = self.client.post("/api/sessions", json={}).json()["id"]
        self.path = f"/api/sessions/{self.id}"
        return self

    def __exit__(self, *error):
        return self.client.__exit__(*error)

    def look(self):
        response = self.client.get(self.path + "/git")
        assert response.status_code == 200, response.text
        return response.json()

    def commit(self, *paths, view=None, message="Change it", **more):
        view = view or self.look()
        rows = {row["path"]: row for row in view["files"]}
        return self.client.post(
            self.path + "/git/commit",
            json={
                "head": view["head"],
                "branch": view["branch"],
                "files": [{"path": path, "id": rows[path]["id"]} for path in paths],
                "message": message,
                **more,
            },
        )

    def push(self, view=None, **more):
        view = view or self.look()
        return self.client.post(
            self.path + "/git/push",
            json={
                "head": view["head"],
                "branch": view["branch"],
                "remote": view["remote"]["name"],
                "url": view["remote"]["url"],
                **more,
            },
        )

    def events(self):
        view = self.client.get(self.path).json()
        return [event["data"] for event in view["events"] if event["type"] == "git_step"]


def test_look_lists_changes_and_leaves_the_repository_as_it_was(tmp_path):
    root = project(tmp_path)
    (root / "app.py").write_text("one\nTWO\n")
    (root / "old.py").unlink()
    (root / "new *.py").write_text("new\n")
    (root / ".env").write_text("TOKEN=hidden\n")
    (root / "build").mkdir()
    (root / "build" / "out").write_text("ignored\n")
    (root / "same.py").write_text("x\n")
    git(root, "add", "same.py")
    git(root, "commit", "-q", "-m", "Same")
    os.utime(root / "same.py", (1, 1))
    before = git(root, "status", "--porcelain=v2"), git(root, "count-objects", "-v")
    with Steps(root) as steps:
        view = steps.look()
    assert view["state"] == "ready" and view["branch"] == view["default_branch"] == "main"
    assert view["author"] == "Ada <ada@example.test>"
    assert view["last_commit"]["subject"] == "Same"
    assert {row["path"]: row["change"] for row in view["files"]} == {
        ".env": "added",
        "app.py": "changed",
        "new *.py": "added",
        "old.py": "deleted",
    }
    assert [row["path"] for row in view["files"] if row["secret"]] == [".env"]
    assert "-two\n+TWO\n" in view["diff"] and "+++ b/new *.py" in view["diff"]
    assert view["remote"] == {"name": None, "several": False}
    # Not even the content of a file that is never committed may stay behind in Git.
    assert (git(root, "status", "--porcelain=v2"), git(root, "count-objects", "-v")) == before


def test_the_diff_reads_like_the_other_diffs_in_review(tmp_path):
    root = project(tmp_path)
    (root / "a b.txt").write_text("-- a\n++ b\nno end")
    (root / "empty").write_text("")
    (root / "gone").write_text("")
    (root / "run.sh").write_text("true\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "More")
    # Content that looks like the lines around a diff stays content.
    (root / "a b.txt").write_text("- a\n++ b\ndiff --git a/x b/x\n")
    (root / "gone").unlink()
    (root / "none").write_text("")
    (root / "picture").write_bytes(b"\0\1")
    (root / "run.sh").chmod(0o755)
    git(root, "add", "-A")
    assert readable(git(root, "diff", "--cached", "--no-renames") + "\n").splitlines() == [
        "--- a/a b.txt\t",
        "+++ b/a b.txt\t",
        "@@ -1,3 +1,3 @@",
        "--- a",
        "+- a",
        " ++ b",
        "-no end",
        "\\ No newline at end of file",
        "+diff --git a/x b/x",
        "Empty file: gone",
        "Empty file: none",
        "Binary file changed: picture",
        "File type or permissions changed: run.sh",
    ]
    assert readable("") == ""
    last = "diff --git a/none b/none\nnew file mode 100644\nindex 0000000..e69de29\n"
    assert readable(last) == "Empty file: none\n"


def test_commit_takes_only_the_chosen_files_and_keeps_what_else_is_staged(tmp_path):
    root = project(tmp_path)
    (root / "app.py").write_text("one\nTWO\n")
    (root / "old.py").unlink()
    (root / "new *.py").write_text("new\n")
    (root / "new b.py").write_text("not this one\n")
    (root / "staged.py").write_text("mine\n")
    git(root, "add", "staged.py")
    with Steps(root) as steps:
        response = steps.commit(
            "app.py", "old.py", "new *.py", message="Fix it\n\n# 12 is the ticket"
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["commit"] == git(root, "rev-parse", "HEAD")
        assert (result["files"], result["differs"], result["new_branch"]) == (3, [], False)
        assert steps.events() == [result]
        messages = steps.client.get(steps.path).json()["state"]["messages"]
        assert "The user committed 3 files" in messages[-1]["content"][0]["text"]
        assert {row["path"] for row in steps.look()["files"]} == {"new b.py", "staged.py"}
    assert git(root, "log", "-1", "--format=%an <%ae>%n%B") == (
        "Ada <ada@example.test>\nFix it\n\n# 12 is the ticket"
    )
    assert git(root, "show", "--name-status", "--format=", "HEAD").splitlines() == [
        "M\tapp.py",
        "A\tnew *.py",
        "D\told.py",
    ]
    assert git(root, "diff", "--cached", "--name-only") == "staged.py"


def test_commit_is_refused_when_the_files_or_the_branch_are_not_what_was_shown(tmp_path):
    root = project(tmp_path)
    (root / "app.py").write_text("seen\n")
    with Steps(root) as steps:
        view = steps.look()
        (root / "app.py").write_text("something else\n")
        response = steps.commit("app.py", view=view)
        assert response.status_code == 409
        assert "app.py changed since you looked" in response.json()["detail"]

        view = steps.look()
        git(root, "commit", "-q", "--allow-empty", "-m", "From a terminal")
        assert "The branch changed" in steps.commit("app.py", view=view).json()["detail"]

        view = steps.look()
        git(root, "switch", "-q", "-c", "elsewhere")
        assert "The branch changed" in steps.commit("app.py", view=view).json()["detail"]

        assert "Write a message" in steps.commit("app.py", message=" \n").json()["detail"]
        assert steps.events() == []
    assert git(root, "log", "--format=%s").splitlines() == ["From a terminal", "Start"]


def test_a_file_saved_while_the_commit_is_prepared_is_not_committed(tmp_path, monkeypatch):
    from smok.gui import git_steps

    root = project(tmp_path)
    (root / "app.py").write_text("seen\n")
    looked = git_steps.look

    async def look_then_save(folder):
        view = await looked(folder)
        (root / "app.py").write_text("saved just after\n")
        return view

    with Steps(root) as steps:
        view = steps.look()
        monkeypatch.setattr(git_steps, "look", look_then_save)
        response = steps.commit("app.py", view=view, new_branch="fix")
        assert response.status_code == 409
        assert "app.py changed since you looked" in response.json()["detail"]
    assert git(root, "branch", "--format=%(refname:short)") == "main"
    assert git(root, "log", "--format=%s") == "Start"


def test_names_that_are_hard_to_read_do_not_break_the_list(tmp_path):
    root = project(tmp_path)
    # As macOS names a screenshot, with a narrow space that cannot be broken.
    odd = "Shot 10.00\u202fPM\nzażółć.txt"
    (root / odd).write_text("x\n")
    # Not every file system can hold this name, but an index can.
    blob = git(root, "hash-object", "-w", "app.py")
    subprocess.run(
        ["git", "update-index", "--index-info"],
        cwd=root,
        input=b"100644 " + blob.encode() + b"\tbad\xff.txt\n",
        check=True,
    )
    git(root, "commit", "-q", "-m", "Bad name")
    with Steps(root) as steps:
        view = steps.look()
        assert [row["path"] for row in view["files"]] == [odd]
        assert view["more_files"] == 1
        assert steps.commit(odd).json()["files"] == 1
        messages = steps.client.get(steps.path).json()["state"]["messages"]
        assert "The user committed 1 file as" in messages[-1]["content"][0]["text"]


def test_a_change_too_long_to_show_is_cut_at_a_line(tmp_path, monkeypatch):
    monkeypatch.setattr("smok.gui.git_steps.MAX_DIFF", 2000)
    root = project(tmp_path)
    (root / "app.py").write_text("".join(f"line {index}\n" for index in range(5000)))
    (root / "old.py").write_text("changed\n")
    with Steps(root) as steps:
        view = steps.look()
        assert view["diff_truncated"] and len(view["diff"]) < 2000
        assert view["diff"].splitlines()[-1].startswith("+line ")
        assert all(row["id"] for row in view["files"])


def test_commit_on_a_new_branch_leaves_the_main_one_alone(tmp_path):
    root = project(tmp_path)
    (root / "app.py").write_text("changed\n")
    start = git(root, "rev-parse", "HEAD")
    with Steps(root) as steps:
        for name in ("main", "bad name", "@{-1}", "-x", "HEAD"):
            assert steps.commit("app.py", new_branch=name).status_code == 409
        assert git(root, "branch", "--format=%(refname:short)") == "main"
        result = steps.commit("app.py", new_branch="fix/it").json()
        assert (result["branch"], result["new_branch"]) == ("fix/it", True)
        assert steps.look()["branch"] == "fix/it"
    assert git(root, "rev-parse", "main") == start != git(root, "rev-parse", "fix/it")


def test_a_hook_that_refuses_leaves_the_index_and_the_branch_as_they_were(tmp_path):
    root = project(tmp_path)
    hook = root / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho 'app.py:1 is not tidy' >&2\nexit 1\n")
    hook.chmod(0o755)
    (root / "app.py").write_text("untidy\n")
    (root / "new.py").write_text("new\n")
    (root / "staged.py").write_text("mine\n")
    git(root, "add", "staged.py")
    before = git(root, "status", "--porcelain=v2", "--branch")
    with Steps(root) as steps:
        assert steps.look()["hooks"] == ["pre-commit"]
        response = steps.commit("app.py", "new.py", new_branch="tidy")
        assert response.status_code == 409
        assert "app.py:1 is not tidy" in response.json()["detail"]
        assert git(root, "status", "--porcelain=v2", "--branch") == before
        assert git(root, "branch", "--format=%(refname:short)") == "main"

        # A hook that changes what goes in is told, because it is not what was shown.
        hook.write_text("#!/bin/sh\necho tidy > app.py\ngit add app.py\n")
        result = steps.commit("app.py", "new.py").json()
        assert result["differs"] == ["app.py"]
    assert git(root, "show", "HEAD:app.py") == "tidy"


def test_hooks_are_found_where_the_project_keeps_them(tmp_path):
    root = project(tmp_path)
    (root / ".husky").mkdir()
    (root / ".husky" / "commit-msg").write_text("#!/bin/sh\n")
    (root / ".husky" / "commit-msg").chmod(0o755)
    git(root, "config", "core.hooksPath", ".husky")
    (root / "part").mkdir()
    with Steps(root) as steps:
        assert steps.look()["hooks"] == ["commit-msg"]
    with Steps(root / "part") as steps:
        assert steps.look()["hooks"] == ["commit-msg"]


def test_first_commit_and_a_detached_head(tmp_path):
    root = project(tmp_path, commit=False)
    with Steps(root) as steps:
        view = steps.look()
        assert view["head"] is None and view["branch"] == "main" and view["last_commit"] is None
        assert "current branch" in steps.commit("app.py", new_branch="x").json()["detail"]
        assert steps.commit("app.py", "old.py").status_code == 200
        git(root, "switch", "-q", "--detach")
        view = steps.look()
        assert view["branch"] is None
        assert "No branch" in steps.commit(".gitignore").json()["detail"]
        assert steps.commit(".gitignore", new_branch="kept").json()["branch"] == "kept"


def test_a_project_inside_a_larger_repository_commits_only_its_own_files(tmp_path):
    root = project(tmp_path)
    (root / "part").mkdir()
    (root / "part" / "own.py").write_text("own\n")
    (root / "app.py").write_text("outside\n")
    with Steps(root / "part") as steps:
        view = steps.look()
        assert [row["path"] for row in view["files"]] == ["own.py"]
        assert "+++ b/own.py" in view["diff"]
        assert steps.commit("own.py").json()["differs"] == []
    assert git(root, "show", "--name-only", "--format=", "HEAD") == "part/own.py"
    assert "app.py" in git(root, "status", "--porcelain")


def test_files_that_cannot_be_committed_here_say_why(tmp_path, monkeypatch):
    monkeypatch.setattr("smok.gui.git_steps.MAX_FILE", 100)
    root = project(tmp_path)
    (root / "huge.bin").write_bytes(b"x" * 101)
    git(tmp_path, "init", "-q", str(root / "vendored"))
    (root / "vendored" / "a").write_text("a")
    with Steps(root) as steps:
        rows = {row["path"]: row for row in steps.look()["files"]}
        assert "larger than 50 MB" in rows["huge.bin"]["obstacle"]
        assert "repository of its own" in rows["vendored/"]["obstacle"]
        assert all(row["id"] is None for row in rows.values())
        response = steps.client.post(
            steps.path + "/git/commit",
            json={
                "head": git(root, "rev-parse", "HEAD"),
                "branch": "main",
                "files": [{"path": "huge.bin", "id": "x"}],
                "message": "Big",
            },
        )
        assert "can’t be committed here" in response.json()["detail"]


def test_an_unfinished_merge_is_left_to_the_terminal(tmp_path):
    root = project(tmp_path)
    git(root, "switch", "-q", "-c", "other")
    (root / "app.py").write_text("theirs\n")
    git(root, "commit", "-q", "-am", "Theirs")
    git(root, "switch", "-q", "main")
    (root / "app.py").write_text("ours\n")
    git(root, "commit", "-q", "-am", "Ours")
    subprocess.run(["git", "merge", "other"], cwd=root, capture_output=True)
    with Steps(root) as steps:
        view = steps.look()
        assert view["unfinished"] == "a merge"
        assert view["files"][0]["obstacle"] == "It has a merge conflict."
        response = steps.client.post(
            steps.path + "/git/commit",
            json={
                "head": view["head"],
                "branch": "main",
                "files": [{"path": "app.py", "id": "x"}],
                "message": "Merge",
            },
        )
        assert "Finish a merge" in response.json()["detail"]


def test_folders_without_a_repository(tmp_path):
    root = tmp_path / "plain"
    root.mkdir()
    (root / "hello.py").write_text("before\n")
    with Steps(root) as steps:
        view = steps.look()
        assert (view["state"], view["can_initialize"]) == ("none", True)
        # A copy inside a repository must not commit to the project around it.
        git(root, "init", "-q")
        git(root, "add", "hello.py")
        git(root, "commit", "-q", "-m", "Start")
        copy = state_path(root, "branches", "0" * 32)
        copy.mkdir(parents=True)
        steps.service.sessions[steps.id].root = copy
        view = steps.look()
        assert (view["state"], view["can_initialize"]) == ("none", False)
        assert "a copy of the project" in view["message"]


def test_push_sends_what_was_shown_and_sets_the_upstream(tmp_path):
    root = project(tmp_path)
    remote = with_remote(tmp_path, root)
    (root / "app.py").write_text("changed\n")
    with Steps(root) as steps:
        steps.commit("app.py", message="First", new_branch="fix")
        (root / "old.py").write_text("changed too\n")
        steps.commit("old.py", message="Second")
        view = steps.look()
        where = view["remote"]
        assert (where["name"], where["ahead"], where["behind"]) == ("origin", 2, 0)
        assert where["exists"] is False
        assert [row["subject"] for row in where["commits"]] == ["Second", "First"]
        assert where["branch_commits"] == where["commits"]

        assert steps.push(view, head="0" * 40).status_code == 409
        assert steps.push(view, url="elsewhere").status_code == 409
        assert git(remote, "branch", "--format=%(refname:short)") == "main"

        response = steps.push(view)
        assert response.status_code == 200, response.text
        result = response.json()
        assert (result["commits"], result["new_branch"]) == (2, True)
        assert steps.events()[-1] == result
        where = steps.look()["remote"]
        assert (where["ahead"], where["exists"], where["commits"]) == (0, True, [])
        assert len(where["branch_commits"]) == 2
    assert git(remote, "rev-parse", "fix") == git(root, "rev-parse", "HEAD")
    assert git(root, "rev-parse", "--abbrev-ref", "fix@{upstream}") == "origin/fix"


def test_push_never_goes_to_a_branch_of_another_name(tmp_path):
    root = project(tmp_path)
    remote = with_remote(tmp_path, root)
    # Tracking main is what `git switch -c topic origin/main` sets up.
    git(root, "switch", "-q", "-c", "topic", "--track", "origin/main")
    git(root, "commit", "-q", "--allow-empty", "-m", "Topic")
    start = git(remote, "rev-parse", "main")
    with Steps(root) as steps:
        assert steps.push().status_code == 200
    assert git(remote, "rev-parse", "main") == start
    assert git(remote, "rev-parse", "topic") == git(root, "rev-parse", "HEAD")


def test_push_does_not_overwrite_commits_that_are_not_here(tmp_path):
    root = project(tmp_path)
    remote = with_remote(tmp_path, root)
    git(tmp_path, "clone", "-q", str(remote), "second")
    git(tmp_path / "second", "commit", "-q", "--allow-empty", "-m", "From elsewhere")
    git(tmp_path / "second", "push", "-q")
    git(root, "commit", "-q", "--allow-empty", "-m", "Here")
    theirs = git(remote, "rev-parse", "main")
    with Steps(root) as steps:
        response = steps.push()
        assert response.status_code == 409
        assert "has commits that are not here" in response.json()["detail"]
        # Once fetched, it is known before trying.
        git(root, "fetch", "-q")
        assert steps.look()["remote"]["behind"] == 1
        assert "Pull them in a terminal first" in steps.push().json()["detail"]
    assert git(remote, "rev-parse", "main") == theirs


def test_addresses_never_show_a_saved_password(tmp_path):
    root = project(tmp_path)
    git(root, "remote", "add", "origin", "https://ada:hunter2@127.0.0.1:1/ada/tool.git")
    with Steps(root) as steps:
        view = steps.look()
        assert view["remote"]["url"] == "https://127.0.0.1:1/ada/tool.git"
        response = steps.push(view)
        assert response.status_code == 409
        assert "hunter2" not in response.text + json.dumps(view)


@pytest.mark.parametrize(
    ("url", "name"),
    [
        ("https://github.com/ada/tool.git", "ada/tool"),
        ("https://ada:token@github.com/ada/tool", "ada/tool"),
        ("git@github.com:ada/tool.js.git", "ada/tool.js"),
        ("ssh://git@github.com:22/ada/tool.git/", "ada/tool"),
        ("https://gitlab.com/ada/tool.git", None),
        ("https://github.com.example.test/ada/tool.git", None),
        ("https://example.test/github.com/ada/tool", None),
        ("/srv/git/tool.git", None),
    ],
)
def test_only_github_addresses_name_a_repository(url, name):
    assert web_address(url) == name


def test_nothing_else_starts_while_a_commit_is_made_and_it_can_be_stopped(tmp_path):
    root = project(tmp_path)
    marker = tmp_path / "started"
    hook = root / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\ntouch '{marker}'\nsleep 30\n")
    hook.chmod(0o755)
    (root / "app.py").write_text("changed\n")
    (root / "new.py").write_text("new\n")
    before = git(root, "status", "--porcelain=v2", "--branch")
    with Steps(root) as steps:
        view, answers = steps.look(), []
        thread = threading.Thread(
            target=lambda: answers.append(steps.commit("app.py", "new.py", view=view))
        )
        thread.start()
        deadline = time.monotonic() + 10
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        prompt = {"action": "prompt", "data": {"prompt": "Hello"}}
        refused = steps.client.post(steps.path + "/actions", json=prompt)
        assert refused.status_code == 409 and "making a commit" in refused.json()["detail"]
        assert "still making a commit" in steps.commit("app.py", view=view).json()["detail"]
        assert steps.client.post(steps.path + "/git/stop").status_code == 200
        thread.join(10)
        assert answers[0].status_code == 409
        assert "Nothing was committed" in answers[0].json()["detail"]
        assert git(root, "status", "--porcelain=v2", "--branch") == before
        assert steps.client.post(steps.path + "/actions", json=prompt).status_code == 202
        wait_for(steps.client, steps.id, lambda value: not value["busy"])


def test_stop_after_the_commit_is_made_reports_and_records_it(tmp_path):
    root = project(tmp_path)
    marker = tmp_path / "started"
    hook = root / ".git" / "hooks" / "post-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\ntouch '{marker}'\nsleep 30\n")
    hook.chmod(0o755)
    (root / "app.py").write_text("changed\n")
    before = git(root, "rev-parse", "HEAD")
    with Steps(root) as steps:
        view, answers = steps.look(), []
        thread = threading.Thread(target=lambda: answers.append(steps.commit("app.py", view=view)))
        thread.start()
        deadline = time.monotonic() + 10
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert steps.client.post(steps.path + "/git/stop").status_code == 200
        thread.join(10)
        made = git(root, "rev-parse", "HEAD").strip()
        assert made != before.strip()
        assert answers[0].status_code == 200, answers[0].text
        assert answers[0].json()["commit"] == made
        events = steps.client.get(steps.path).json()["events"]
        assert [e["data"]["commit"] for e in events if e["type"] == "git_step"] == [made]


def test_git_answers_in_english_and_hooks_keep_the_encoding(tmp_path, monkeypatch):
    monkeypatch.setenv("LC_ALL", "de_DE.UTF-8")
    monkeypatch.setenv("LANGUAGE", "de")
    env = environment(tmp_path)
    assert env["LC_MESSAGES"] == "C" and "LC_ALL" not in env and "LANGUAGE" not in env
    assert env["LANG"] == env["LC_CTYPE"] == "de_DE.UTF-8"


def test_a_check_still_counts_after_its_files_are_committed(tmp_path):
    from smok.evidence import file_signature

    root = project(tmp_path)
    (root / "app.py").write_text("changed\n")
    (root / "new.py").write_text("new\n")
    with Steps(root) as steps:
        before = file_signature(root)
        assert steps.commit("app.py", "new.py", new_branch="fix").status_code == 200
        assert file_signature(root) == before


GH = """#!/usr/bin/env python3
import json, os, sys
state = json.load(open(os.environ["FAKE_GH"]))
args = sys.argv[1:]
assert args[:3] == ["api", "--hostname", "github.com"], args
path, sent = args[3], None
if "--input" in args:
    sent = json.load(sys.stdin)
state.setdefault("calls", []).append([path, sent])
json.dump(state, open(os.environ["FAKE_GH"], "w"))
answer = state["answers"].get(("POST " if sent else "") + path.split("?")[0])
if answer is None:
    print("To get started with GitHub CLI, please run:  gh auth login", file=sys.stderr)
    sys.exit(4)
print(json.dumps(answer["body"]))
if answer.get("status", 200) >= 400:
    print(f"gh: failed (HTTP {answer['status']})", file=sys.stderr)
    sys.exit(1)
"""


@pytest.fixture
def github(tmp_path, monkeypatch):
    """Answers for gh by path, and what it was asked."""
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "gh").write_text(GH)
    (folder / "gh").chmod(0o755)
    saved = tmp_path / "gh.json"
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH", str(saved))

    def answer(**answers):
        saved.write_text(json.dumps({"answers": answers}))

    answer.calls = lambda: json.loads(saved.read_text()).get("calls", [])
    answer.folder = folder
    answer()
    return answer


def repository(name, **more):
    return {
        "full_name": name,
        "default_branch": "main",
        "private": False,
        "owner": {"login": name.split("/")[0]},
        **more,
    }


PULL = {
    "number": 7,
    "title": "Fix it",
    "draft": False,
    "html_url": "https://github.com/ada/tool/pull/7",
}


def on_github(tmp_path):
    """A pushed branch whose remote claims to be on GitHub, though it is a folder here."""
    root = project(tmp_path)
    remote = with_remote(tmp_path, root)
    git(root, "remote", "set-url", "origin", "https://github.com/ada/tool.git")
    git(root, "config", f"url.{remote}.insteadOf", "https://github.com/ada/tool.git")
    git(root, "switch", "-q", "-c", "fix/it")
    git(root, "commit", "-q", "--allow-empty", "-m", "Fix it")
    git(root, "push", "-q", "origin", "fix/it")
    # From here on nothing is sent any more, so the address may show as it is.
    git(root, "config", "--unset", f"url.{remote}.insteadOf")
    return root


def pull_request(steps, **more):
    view = steps.look()
    return steps.client.post(
        steps.path + "/git/pull-request",
        json={
            "head": view["head"],
            "branch": view["branch"],
            "repository": "ada/tool",
            "base": "main",
            "title": "Fix it",
            "body": "Because it was broken.",
            **more,
        },
    )


def test_pull_request_is_opened_with_exactly_what_was_written(tmp_path, github):
    root = on_github(tmp_path)
    answers = {
        "repos/ada/tool": {"body": repository("ada/tool")},
        "repos/ada/tool/pulls": {"body": []},
        "POST repos/ada/tool/pulls": {"body": PULL},
    }
    github(**answers)
    with Steps(root) as steps:
        place = steps.client.get(steps.path + "/git/pull-request").json()
        assert place["state"] == "ready"
        assert place["targets"] == [{"repository": "ada/tool", "base": "main", "private": False}]
        assert github.calls()[-1][0].endswith("&head=ada:fix%2Fit")
        assert not any(sent for _, sent in github.calls())

        assert pull_request(steps, repository="someone/else").status_code == 409
        assert pull_request(steps, base="fix/it").status_code == 409
        assert pull_request(steps, title="  ").status_code == 409
        assert not any(sent for _, sent in github.calls())

        response = pull_request(steps, draft=True)
        assert response.status_code == 200, response.text
        assert response.json()["url"] == PULL["html_url"]
        assert steps.events() == [response.json()]
        assert [sent for _, sent in github.calls() if sent] == [
            {
                "title": "Fix it",
                "body": "Because it was broken.",
                "head": "ada:fix/it",
                "base": "main",
                "draft": True,
            }
        ]

        # One that exists is shown, and a second one is not made.
        github(**{**answers, "repos/ada/tool/pulls": {"body": [PULL]}})
        place = steps.client.get(steps.path + "/git/pull-request").json()
        assert (place["state"], place["pull_request"]["number"]) == ("open", 7)
        assert "already a pull request" in pull_request(steps).json()["detail"]

        # With a commit that is not there yet, it would not be what was reviewed.
        git(root, "commit", "-q", "--allow-empty", "-m", "Later")
        assert "Push the latest commits" in pull_request(steps).json()["detail"]
        assert not any(sent for _, sent in github.calls())


def test_a_fork_offers_the_original_first(tmp_path, github):
    root = on_github(tmp_path)
    parent = repository("original/tool", default_branch="develop")
    github(
        **{
            "repos/ada/tool": {"body": repository("ada/tool", parent=parent)},
            "repos/ada/tool/pulls": {"body": []},
            "repos/original/tool/pulls": {"body": []},
        }
    )
    with Steps(root) as steps:
        place = steps.client.get(steps.path + "/git/pull-request").json()
        assert [(row["repository"], row["base"]) for row in place["targets"]] == [
            ("original/tool", "develop"),
            ("ada/tool", "main"),
        ]


def test_why_a_pull_request_cannot_be_opened_from_here(tmp_path, github, monkeypatch):
    root = on_github(tmp_path)
    with Steps(root) as steps:
        path = steps.path + "/git/pull-request"
        # The stand-in has no answers, which is how it says that nobody is signed in.
        place = steps.client.get(path).json()
        assert place["state"] == "by_hand" and "gh auth login" in place["message"]
        assert place["url"] == "https://github.com/ada/tool/pull/new/fix%2Fit"

        refused = {
            "status": 422,
            "body": {"message": "Validation Failed", "errors": [{"message": "No commits"}]},
        }
        github(
            **{
                "repos/ada/tool": {"body": repository("ada/tool")},
                "repos/ada/tool/pulls": {"body": []},
                "POST repos/ada/tool/pulls": refused,
            }
        )
        answer = pull_request(steps).json()["detail"]
        assert answer == "GitHub said: Validation Failed. No commits"
        assert steps.events() == []

        github(**{"repos/ada/tool": {"body": repository("ada/tool", default_branch="fix/it")}})
        assert steps.client.get(path).json()["state"] == "default"

        monkeypatch.setattr("smok.gui.git_steps.shutil.which", lambda _name: None)
        assert "install" in steps.client.get(path).json()["message"]
        git(root, "switch", "-q", "-c", "unpushed")
        assert steps.client.get(path).json()["state"] == "unpushed"
        git(root, "remote", "set-url", "origin", "https://gitlab.com/ada/tool.git")
        assert steps.client.get(path).json()["state"] == "unsupported"


def test_model_provider_keys_do_not_reach_hooks(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "wrong-index"))
    root = project_without_variable(tmp_path, monkeypatch)
    seen = tmp_path / "seen"
    hook = root / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\nenv > '{seen}'\n")
    hook.chmod(0o755)
    (root / "app.py").write_text("changed\n")
    with Steps(root) as steps:
        assert steps.commit("app.py").status_code == 200
    assert "sk-secret" not in seen.read_text()
    assert "wrong-index" not in seen.read_text()


def project_without_variable(tmp_path, monkeypatch):
    with monkeypatch.context() as clean:
        clean.delenv("GIT_INDEX_FILE")
        return project(tmp_path)


def test_a_watched_task_can_be_looked_at_but_not_committed(tmp_path):
    root = project(tmp_path)
    (root / "app.py").write_text("changed\n")
    with Steps(root) as steps:
        view = steps.look()
        steps.client.delete(steps.path)
        assert steps.look()["files"] == view["files"]
        assert "watch-only" in steps.commit("app.py", view=view).json()["detail"]
