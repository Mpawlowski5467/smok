import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from smok import project_setup as setup
from smok.process import ProcessResult


@pytest.fixture
def repository(tmp_path, monkeypatch):
    source = tmp_path / "upstream"
    source.mkdir()
    subprocess.run(["git", "init", "-q", str(source)], check=True)
    subprocess.run(
        ["git", "-C", str(source), "config", "user.email", "test@example.invalid"], check=True
    )
    subprocess.run(["git", "-C", str(source), "config", "user.name", "Test"], check=True)
    (source / "package.json").write_text(
        json.dumps({"name": "fixture", "engines": {"node": ">=20"}})
    )
    (source / "package-lock.json").write_text('{"lockfileVersion":3}')
    (source / "setup.py").write_text("raise RuntimeError('planning must not execute me')\n")
    (source / ".env.example").write_text("DEMO_TOKEN=placeholder-not-a-real-secret\n")
    (source / "sample.txt").write_text("original")
    subprocess.run(["git", "-C", str(source), "add", "."], check=True)
    subprocess.run(["git", "-C", str(source), "commit", "-qm", "fixture"], check=True)

    async def local_fetch(root, repository, revision):
        assert repository == "https://github.com/example/fixture.git"
        await setup.git(root, "-c", "init.templateDir=", "init", "--quiet")
        await setup.git(
            root,
            "-c",
            "protocol.file.allow=always",
            "fetch",
            "--quiet",
            "--depth=1",
            "--",
            str(source),
            revision,
        )
        return (await setup.git(root, "rev-parse", "FETCH_HEAD")).decode().strip()

    monkeypatch.setattr(setup, "fetch", local_fetch)
    return source


async def planned(tmp_path):
    return await setup.make_plan(
        "example/fixture",
        tmp_path / "checkout",
        ["demo", "${DEMO_TOKEN}"],
        environment_names=["DEMO_TOKEN"],
    )


def fake_installs(monkeypatch, *, fail=False):
    original = setup.run_command
    invoked = []

    async def run(argv, root, *, environment, seconds=120, limit=256_000):
        if argv[0] == "git":
            return await original(argv, root, environment=environment, seconds=seconds, limit=limit)
        invoked.append(argv)
        assert "UNAPPROVED_SECRET" not in environment
        assert environment["DEMO_TOKEN"] == "test-credential"
        if argv[0] == "npm":
            (root / "node_modules").mkdir()
            (root / "node_modules/dependency.js").write_text("installed")
        elif "venv" in argv:
            (root / ".venv").mkdir()
            (root / ".venv/installed").write_text("environment")
        elif argv[0] == "demo":
            assert argv[1] == "test-credential"
            (root / "demonstration.txt").write_text("functional user artifact")
            if fail:
                return ProcessResult(7, b"secret output test-credential", False, False)
        return ProcessResult(0, b"secret output test-credential", False, False)

    monkeypatch.setattr(setup, "run_command", run)
    monkeypatch.setenv("DEMO_TOKEN", "test-credential")
    monkeypatch.setenv("UNAPPROVED_SECRET", "must-not-be-inherited")
    return invoked


async def test_plan_pins_inspected_revision_without_executing_or_creating_destination(
    tmp_path, repository
):
    plan = await planned(tmp_path)
    commit = (await setup.git(repository, "rev-parse", "HEAD")).decode().strip()
    assert plan["revision"] == commit
    assert plan["documented_environment_names"] == ["DEMO_TOKEN"]
    assert not await asyncio.to_thread(Path(plan["destination"]).exists)
    assert [step["name"] for step in plan["steps"]] == [
        "python environment",
        "python package",
        "node dependencies",
        "functional check",
    ]
    assert plan["steps"][-2]["argv"] == ["npm", "ci", "--no-audit", "--no-fund"]
    assert "placeholder-not-a-real-secret" not in json.dumps(plan)


async def test_execution_requires_exact_approval_and_preserves_existing_destination(
    tmp_path, repository
):
    plan = await planned(tmp_path)
    with pytest.raises(ValueError, match="Explicit approval"):
        await setup.execute_plan(plan, "yes")
    assert not await asyncio.to_thread(Path(plan["runbook"]).exists)
    await asyncio.to_thread(Path(plan["destination"]).mkdir)
    (Path(plan["destination"]) / "user.txt").write_text("retain")
    with pytest.raises(ValueError, match="existing"):
        await setup.execute_plan(plan, plan["approval"])
    assert (Path(plan["destination"]) / "user.txt").read_text() == "retain"


async def test_success_checks_functionality_and_saves_no_environment_values_or_output(
    tmp_path, repository, monkeypatch
):
    plan = await planned(tmp_path)
    invoked = fake_installs(monkeypatch)
    receipt = await setup.execute_plan(plan, plan["approval"])
    assert receipt["status"] == "verified" and invoked[-1] == ["demo", "test-credential"]
    saved = await asyncio.to_thread(Path(plan["runbook"]).read_text)
    assert "test-credential" not in saved and "secret output" not in saved
    assert set(receipt["owned_resources"]) == set(setup.RESOURCES)
    preview = setup.cleanup_plan(receipt)
    with pytest.raises(ValueError, match="approval"):
        setup.cleanup(receipt, "yes")
    setup.cleanup(receipt, preview["approval"])
    destination = Path(plan["destination"])
    assert (destination / "sample.txt").read_text() == "original"
    assert (destination / "demonstration.txt").read_text() == "functional user artifact"
    assert (destination / ".git").is_dir()
    assert not any((destination / name).exists() for name in setup.RESOURCES)


async def test_failed_functional_check_never_claims_verified(tmp_path, repository, monkeypatch):
    plan = await planned(tmp_path)
    fake_installs(monkeypatch, fail=True)
    receipt = await setup.execute_plan(plan, plan["approval"])
    assert receipt["status"] == "failed" and receipt["results"][-1]["exit_code"] == 7
    assert await asyncio.to_thread(Path(plan["destination"]).is_dir)


async def test_cleanup_preserves_changes_to_owned_resources(tmp_path, repository, monkeypatch):
    plan = await planned(tmp_path)
    fake_installs(monkeypatch)
    receipt = await setup.execute_plan(plan, plan["approval"])
    destination = Path(plan["destination"])
    preview = setup.cleanup_plan(receipt)
    (destination / "node_modules/user.txt").write_text("user data")
    with pytest.raises(ValueError, match="user data"):
        setup.cleanup(receipt, preview["approval"])
    assert (destination / ".venv").is_dir()  # Preflight all resources before any deletion.
    assert (destination / "node_modules/user.txt").read_text() == "user data"


async def test_replay_plan_uses_original_commit_after_upstream_moves(tmp_path, repository):
    original = await planned(tmp_path)
    (repository / "sample.txt").write_text("new version")
    await setup.git(repository, "add", ".")
    await setup.git(repository, "commit", "-qm", "new upstream")
    replay = await setup.make_plan(
        original["repository"], tmp_path / "replay", ["demo"], revision=original["revision"]
    )
    assert replay["revision"] == original["revision"]
    assert replay["manifest_sha256"] == original["manifest_sha256"]


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/a/b",
        "https://github.com.evil/a/b",
        "https://user:secret@github.com/a/b",
        "file:///tmp/repo",
        "https://github.com/a/b/tree/main",
        "https://github.com/a/b?token=secret",
    ],
)
def test_only_public_https_repository_inputs_are_accepted(url):
    with pytest.raises(ValueError):
        setup.repository_url(url)


def test_credential_arguments_require_environment_placeholders():
    with pytest.raises(ValueError, match="Credential"):
        setup.check_arguments(["demo", "--api-key", "literal-secret"])
    assert setup.check_arguments(["demo", "--api-key", "${API_KEY}"])


async def test_modified_plan_is_rejected_before_any_checkout(tmp_path, repository):
    plan = await planned(tmp_path)
    plan["steps"][-1]["argv"] = ["unapproved-command"]
    with pytest.raises(ValueError, match="changed"):
        await setup.execute_plan(plan, plan["approval"])
    assert not await asyncio.to_thread(Path(plan["destination"]).exists)


@pytest.mark.parametrize("name", [".VENV", "NODE_MODULES", ".SMOK-SETUP"])
async def test_planning_rejects_reserved_resource_case_aliases(tmp_path, repository, name):
    (repository / name).mkdir()
    (repository / name / "tracked.txt").write_text("repository source, not generated")
    await setup.git(repository, "add", ".")
    await setup.git(repository, "commit", "-qm", "reserved resource alias")
    with pytest.raises(ValueError, match="reserved setup path"):
        await planned(tmp_path)
    assert not (tmp_path / "checkout").exists()


async def test_preinstall_failure_does_not_claim_existing_resources(
    tmp_path, repository, monkeypatch
):
    plan = await planned(tmp_path)
    fake_installs(monkeypatch)
    original_git = setup.git

    async def checkout_with_resource(root, *arguments):
        result = await original_git(root, *arguments)
        if "checkout" in arguments:
            (root / ".venv").mkdir()
            (root / ".venv/user.txt").write_text("arrived before setup started")
        return result

    monkeypatch.setattr(setup, "git", checkout_with_resource)
    with pytest.raises(ValueError, match="reserved setup paths"):
        await setup.execute_plan(plan, plan["approval"])
    receipt = setup.read_json(plan["runbook"])
    assert receipt["status"] == "failed" and receipt["owned_resources"] == {}
    preview = setup.cleanup_plan(receipt)
    setup.cleanup(receipt, preview["approval"])
    assert (Path(plan["destination"]) / ".venv/user.txt").read_text() == (
        "arrived before setup started"
    )


async def test_launch_error_does_not_expose_expanded_credential(tmp_path, repository, monkeypatch):
    plan = await setup.make_plan(
        "example/fixture",
        tmp_path / "checkout",
        ["${DEMO_TOKEN}"],
    )
    real_run = setup.run_command
    fake_installs(monkeypatch)
    fake_run = setup.run_command

    async def run(argv, root, **kwargs):
        if argv[0] == "test-credential":
            return await real_run(argv, root, **kwargs)
        return await fake_run(argv, root, **kwargs)

    monkeypatch.setattr(setup, "run_command", run)
    with pytest.raises(ValueError, match="command details are hidden") as failure:
        await setup.execute_plan(plan, plan["approval"])
    assert "test-credential" not in str(failure.value)
    saved = await asyncio.to_thread(Path(plan["runbook"]).read_text)
    assert "test-credential" not in saved
    assert json.loads(saved)["status"] == "failed"


@pytest.mark.parametrize("name", ["HOME", "PATH", "PYTHONPATH", "NPM_CONFIG_PREFIX"])
def test_environment_inputs_cannot_redirect_managed_setup_paths(tmp_path, name):
    with pytest.raises(ValueError, match="managed by setup"):
        setup.clean_environment(tmp_path, [name])
