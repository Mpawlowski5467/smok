import json
import sys

import pytest

from evals import suite
from smok.process import capture

TASKS = suite.load_tasks("phase13")
SOLUTIONS = json.loads((suite.HERE / "phase13_solutions.json").read_text())


@pytest.mark.parametrize("task", TASKS, ids=lambda task: task["id"])
async def test_fresh_seeds_fail_and_reference_repairs_pass(task, tmp_path):
    suite.write_fixture(tmp_path, task["files"])
    assert not (await suite.check_task(task, tmp_path))[0]
    check = [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-q"]
    assert (await capture(check, tmp_path)).code != 0
    suite.write_fixture(tmp_path, SOLUTIONS[task["id"]])
    public = await capture(check, tmp_path)
    assert public.code == 0, public.output
    passed, output = await suite.check_task(task, tmp_path)
    assert passed, output
    assert suite.scope_check(task, tmp_path)["passed"]


def test_suite_has_fresh_identities_and_immutable_checks():
    existing = {
        t["id"]
        for phase in ("phase7", "phase10", "phase11", "phase12")
        for t in suite.load_tasks(phase)
    }
    assert len(TASKS) == 3 and not existing.intersection(SOLUTIONS)
    assert {t["category"] for t in TASKS} == {
        "project-repair",
        "project-feature",
        "project-refactor",
    }
    for task in TASKS:
        assert set(task["allowed_changes"]) == set(SOLUTIONS[task["id"]])
        assert "tests/test_project.py" not in task["allowed_changes"]
        assert task["check_file"] not in task["files"]


@pytest.mark.parametrize("task", TASKS, ids=lambda task: task["id"])
async def test_independent_grader_rejects_plausible_public_only_repairs(task, tmp_path):
    suite.write_fixture(tmp_path, task["files"])
    repair = dict(SOLUTIONS[task["id"]])
    if task["id"] == "tenant-round-robin":
        path = "queues/scheduler.py"
        repair[path] = repair[path].replace(
            "    groups = group_jobs(jobs)",
            "    if limit == 0:\n        return []\n    groups = group_jobs(jobs)",
        )
    elif task["id"] == "streaming-digests":
        path = "digesting/files.py"
        repair[path] = repair[path].replace(
            "iter(lambda: stream.read(chunk_size), b'')", "[stream.read()]"
        )
    else:
        path = "grids/rotation.py"
        repair[path] = repair[path].replace(
            "[[deepcopy(cell) for cell in row] for row in result]", "deepcopy(result)"
        )
    assert repair != SOLUTIONS[task["id"]]
    suite.write_fixture(tmp_path, repair)
    public = await capture(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-q"], tmp_path
    )
    assert public.code == 0, public.output
    assert not (await suite.check_task(task, tmp_path))[0]


DIGEST_BODY = (
    "    with open(path, 'rb') as stream:\n"
    "        return digest_chunks(iter(lambda: stream.read(chunk_size), b''), algorithm)\n"
)
MANUAL_DIGEST_BODY = (
    "    stream = open(path, 'rb')\n"
    "    try:\n"
    "        return digest_chunks(iter(lambda: stream.read(chunk_size), b''), algorithm)\n"
    "    finally:\n"
    "        stream.close()\n"
)


@pytest.mark.parametrize("variant", ["keyword_mode", "explicit_close", "binary_mode_order"])
async def test_digest_grader_accepts_valid_file_handling_alternatives(tmp_path, variant):
    task = next(task for task in TASKS if task["id"] == "streaming-digests")
    repair = dict(SOLUTIONS[task["id"]])
    path = "digesting/files.py"
    if variant == "keyword_mode":
        repair[path] = repair[path].replace("open(path, 'rb')", "open(file=path, mode='rb')")
    elif variant == "binary_mode_order":
        repair[path] = repair[path].replace("open(path, 'rb')", "open(path, mode='br')")
    else:
        repair[path] = repair[path].replace(DIGEST_BODY, MANUAL_DIGEST_BODY)
    assert repair != SOLUTIONS[task["id"]]
    suite.write_fixture(tmp_path, task["files"])
    suite.write_fixture(tmp_path, repair)
    public = await capture(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-q"], tmp_path
    )
    assert public.code == 0, public.output
    passed, output = await suite.check_task(task, tmp_path)
    assert passed, output


async def test_rotation_grader_accepts_type_error_for_invalid_turns(tmp_path):
    task = next(task for task in TASKS if task["id"] == "rectangular-rotation")
    repair = dict(SOLUTIONS[task["id"]])
    path = "grids/rotation.py"
    repair[path] = repair[path].replace(
        "raise ValueError('turns must be an integer')",
        "raise TypeError('turns must be an integer')",
    )
    assert repair != SOLUTIONS[task["id"]]
    suite.write_fixture(tmp_path, task["files"])
    suite.write_fixture(tmp_path, repair)
    public = await capture(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-q"], tmp_path
    )
    assert public.code == 0, public.output
    passed, output = await suite.check_task(task, tmp_path)
    assert passed, output


@pytest.mark.parametrize("variant", ["accepts_invalid_turns", "wrong_grid_exception"])
async def test_rotation_grader_preserves_input_rejection_contract(tmp_path, variant):
    task = next(task for task in TASKS if task["id"] == "rectangular-rotation")
    repair = dict(SOLUTIONS[task["id"]])
    if variant == "accepts_invalid_turns":
        path = "grids/rotation.py"
        repair[path] = repair[path].replace(
            "raise ValueError('turns must be an integer')", "return []"
        )
    else:
        path = "grids/validation.py"
        repair[path] = repair[path].replace("raise ValueError(", "raise TypeError(")
    assert repair != SOLUTIONS[task["id"]]
    suite.write_fixture(tmp_path, task["files"])
    suite.write_fixture(tmp_path, repair)
    public = await capture(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-q"], tmp_path
    )
    assert public.code == 0, public.output
    assert not (await suite.check_task(task, tmp_path))[0]


@pytest.mark.parametrize(
    "variant", ["integer_tenant", "empty_id", "swallowed_io_error", "unclosed_on_error"]
)
async def test_fresh_grader_rejects_uncovered_contract_failures(tmp_path, variant):
    identifier = (
        "tenant-round-robin" if variant in {"integer_tenant", "empty_id"} else "streaming-digests"
    )
    task = next(task for task in TASKS if task["id"] == identifier)
    repair = dict(SOLUTIONS[identifier])
    if variant == "integer_tenant":
        path = "queues/validation.py"
        repair[path] = repair[path].replace("not isinstance(tenant, str) or ", "")
    elif variant == "empty_id":
        path = "queues/validation.py"
        repair[path] = repair[path].replace("or not identifier ", "")
    elif variant == "swallowed_io_error":
        path = "digesting/files.py"
        replacement = (
            "    try:\n"
            + "\n".join("    " + line for line in DIGEST_BODY.rstrip().splitlines())
            + "\n    except OSError:\n        return None\n"
        )
        repair[path] = repair[path].replace(DIGEST_BODY, replacement)
    else:
        path = "digesting/files.py"
        repair[path] = repair[path].replace(
            DIGEST_BODY,
            "    stream = open(path, 'rb')\n"
            "    result = digest_chunks(iter(lambda: stream.read(chunk_size), b''), algorithm)\n"
            "    stream.close()\n"
            "    return result\n",
        )
    assert repair != SOLUTIONS[identifier]
    suite.write_fixture(tmp_path, task["files"])
    suite.write_fixture(tmp_path, repair)
    public = await capture(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-q"], tmp_path
    )
    assert public.code == 0, public.output
    assert not (await suite.check_task(task, tmp_path))[0]
