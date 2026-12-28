"""Reviewable, explicitly approved setup of pinned public Python/Node repositories.

This host-execution prototype never installs anything while planning, does not start
background services, and never deletes the checkout. Credentials belong in named
environment variables, not command literals; execution output and values are not saved.
"""

import argparse
import asyncio
import hashlib
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from smok.process import capture
from smok.state import write_json

MAX_MANIFEST = 256_000
RESOURCES = (".venv", "node_modules", ".smok-setup")
MANIFESTS = (
    "pyproject.toml",
    "setup.py",
    "requirements.txt",
    "uv.lock",
    "poetry.lock",
    "package.json",
    "package-lock.json",
    "npm-shrinkwrap.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    ".env.example",
    "compose.yaml",
    "docker-compose.yml",
)
VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def validate_environment_names(names):
    for name in names:
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError(
                "Environment inputs must be variable names, never assignments or values."
            )
        if name.upper() in {"PATH", "HOME", "TMPDIR", "VIRTUAL_ENV"} or name.upper().startswith(
            ("GIT_", "PIP_", "NPM_CONFIG_", "PYTHON", "LD_", "DYLD_")
        ):
            raise ValueError("Runtime, loader, and package-manager settings are managed by setup.")


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def repository_url(value):
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", value):
        value = "https://github.com/" + value
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "github.com"
        or parsed.query
        or parsed.fragment
        or parsed.username
        or parsed.password
    ):
        raise ValueError("Use a public HTTPS github.com/owner/repository URL or owner/repository.")
    match = re.fullmatch(r"/([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9_.-]+)/?", parsed.path)
    if not match or match[2] in {".", ".."}:
        raise ValueError("Use a repository URL without a branch, path, or embedded credentials.")
    name = match[2].removesuffix(".git")
    if not name or name in {".", ".."}:
        raise ValueError("Invalid repository name.")
    return f"https://github.com/{match[1]}/{name}.git"


def destination_path(value):
    path = Path(value).expanduser().absolute()
    if path.exists() or path.is_symlink():
        raise ValueError("Choose a new destination; existing files and directories are preserved.")
    if not path.parent.is_dir():
        raise ValueError("The destination parent must already exist.")
    return path.parent.resolve() / path.name


def check_arguments(command):
    arguments = shlex.split(command) if isinstance(command, str) else command
    if (
        not isinstance(arguments, list)
        or not arguments
        or len(arguments) > 100
        or any(not isinstance(arg, str) or "\0" in arg for arg in arguments)
        or sum(map(len, arguments)) > 8000
    ):
        raise ValueError("Supply a functional check as a bounded argv command.")
    if any(arg in {"|", "||", "&&", ";", ">", ">>", "<", "&"} for arg in arguments):
        raise ValueError(
            "Checks use argv, not shell syntax. Supply a script path for compound checks."
        )
    # Obvious credential-bearing forms must use placeholders. Arbitrary program
    # arguments cannot be classified reliably, so the CLI also documents this rule.
    secret = re.compile(r"(?i)(?:password|secret|api[_-]?key|access[_-]?token|authorization)")
    for index, arg in enumerate(arguments):
        if VARIABLE.fullmatch(arg):
            continue
        if "https://" in arg and urlsplit(arg).username:
            raise ValueError("Do not embed credentials in check arguments; use ${ENV_NAME}.")
        if secret.search(arg):
            value = (
                arg.split("=", 1)[1]
                if "=" in arg
                else (arguments[index + 1] if index + 1 < len(arguments) else "")
            )
            if not VARIABLE.fullmatch(value):
                raise ValueError("Credential arguments must use a ${ENV_NAME} placeholder.")
    return arguments


def clean_environment(root, names=()):
    validate_environment_names(names)
    environment = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": str(root / ".smok-setup/home"),
        "TMPDIR": str(root / ".smok-setup/tmp"),
        "LANG": "C.UTF-8",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "/usr/bin/false",
        "GIT_LFS_SKIP_SMUDGE": "1",
        "PIP_CONFIG_FILE": os.devnull,
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_NO_INPUT": "1",
        "NPM_CONFIG_USERCONFIG": os.devnull,
        "NPM_CONFIG_CACHE": str(root / ".smok-setup/npm-cache"),
    }
    for name in names:
        if name not in os.environ:
            raise ValueError(f"Set required environment variable {name}; its value is not saved.")
        environment[name] = os.environ[name]
    return environment


async def run_command(argv, root, *, environment, seconds=120, limit=MAX_MANIFEST):
    # Give setup commands only the explicitly selected environment. Credentials
    # stay out of wrapper argv; shared capture enforces deadlines and cleans up.
    return await capture(
        argv,
        root,
        seconds=seconds,
        limit=limit,
        env=environment,
    )


async def git(root, *arguments):
    result = await run_command(
        [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "credential.helper=",
            "-c",
            "http.followRedirects=false",
            "-c",
            "protocol.file.allow=never",
            "-c",
            "protocol.ext.allow=never",
            *arguments,
        ],
        root,
        environment=clean_environment(root),
    )
    if result.code or result.timed_out or result.truncated:
        raise ValueError(
            "Repository inspection failed or exceeded its limit; no setup commands ran."
        )
    return result.output


async def fetch(root, repository, revision):
    await git(root, "-c", "init.templateDir=", "init", "--quiet")
    await git(
        root,
        "fetch",
        "--quiet",
        "--no-tags",
        "--depth=1",
        "--filter=blob:limit=1048576",
        "--",
        repository,
        revision,
    )
    commit = (await git(root, "rev-parse", "--verify", "FETCH_HEAD^{commit}")).decode().strip()
    if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", commit):
        raise ValueError("Repository did not resolve to a commit.")
    return commit


async def inspect(root, commit):
    entries = (await git(root, "ls-tree", "-z", commit)).split(b"\0")
    files = {}
    for entry in entries:
        if not entry:
            continue
        metadata, name = entry.split(b"\t", 1)
        name = name.decode("utf-8")
        if name.casefold() in RESOURCES:
            raise ValueError(f"Repository contains reserved setup path {name}.")
        if name not in MANIFESTS:
            continue
        mode, kind, oid = metadata.decode().split()
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise ValueError(f"Setup manifest {name} must be a regular file.")
        size = int((await git(root, "cat-file", "-s", oid)).strip())
        if size > MAX_MANIFEST:
            raise ValueError(f"Setup manifest {name} exceeds 256 KB.")
        files[name] = (await git(root, "cat-file", "blob", oid)).decode("utf-8")
    return files


def steps_for(files):
    steps, runtimes, notes = [], {}, []
    python = any(name in files for name in ("pyproject.toml", "setup.py", "requirements.txt"))
    if python:
        if "pyproject.toml" in files:
            metadata = tomllib.loads(files["pyproject.toml"])
            project = metadata.get("project", {})
            if not isinstance(project, dict):
                raise ValueError("pyproject.toml project metadata must be a table.")
            runtimes["python"] = project.get("requires-python", "unspecified")
        else:
            runtimes["python"] = "unspecified"
        steps.append(
            {"name": "python environment", "argv": [sys.executable, "-I", "-m", "venv", ".venv"]}
        )
        if "requirements.txt" in files:
            steps.append(
                {
                    "name": "python dependencies",
                    "argv": [".venv/bin/python", "-m", "pip", "install", "-r", "requirements.txt"],
                }
            )
        if "pyproject.toml" in files or "setup.py" in files:
            steps.append(
                {
                    "name": "python package",
                    "argv": [".venv/bin/python", "-m", "pip", "install", "."],
                }
            )
        notes.append(
            "Python package installation can execute build code. Dependencies may be unpinned."
        )
        if "uv.lock" in files or "poetry.lock" in files:
            notes.append(
                "This pip prototype does not apply uv/Poetry lockfiles; dependency versions "
                "are not reproduced exactly."
            )
    if "package.json" in files:
        package = json.loads(files["package.json"])
        if not isinstance(package, dict):
            raise ValueError("package.json must be an object.")
        manager = package.get("packageManager", "npm")
        if not isinstance(manager, str) or manager.split("@", 1)[0] != "npm":
            raise ValueError(
                "This setup prototype supports npm; the project declares another manager."
            )
        if any(name in files for name in ("pnpm-lock.yaml", "yarn.lock")) and not any(
            name in files for name in ("package-lock.json", "npm-shrinkwrap.json")
        ):
            raise ValueError("Use the project's pnpm/Yarn workflow; this prototype supports npm.")
        engines = package.get("engines", {})
        if not isinstance(engines, dict):
            raise ValueError("package.json engines must be an object.")
        runtimes["node"] = engines.get("node", "unspecified")
        locked = "package-lock.json" in files or "npm-shrinkwrap.json" in files
        steps.append(
            {
                "name": "node dependencies",
                "argv": ["npm", "ci" if locked else "install", "--no-audit", "--no-fund"],
            }
        )
        notes.append("npm installation can execute dependency and project lifecycle scripts.")
        if not locked:
            notes.append("No npm lockfile is present; dependency versions can change on replay.")
    if not steps:
        raise ValueError("No supported root Python or Node package manifest was found.")
    if any(name in files for name in ("compose.yaml", "docker-compose.yml")):
        notes.append("Service configuration exists. Services are not started by this prototype.")
    names = sorted(
        set(re.findall(r"(?m)^\s*([A-Za-z_][A-Za-z0-9_]*)=", files.get(".env.example", "")))
    )
    return steps, runtimes, notes, names


async def make_plan(
    repository, destination, check, *, revision="HEAD", environment_names=(), seconds=600
):
    repository = repository_url(repository)
    destination = destination_path(destination)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", revision) or ".." in revision:
        raise ValueError("Use a branch, tag, or full commit ID without revision expressions.")
    arguments = check_arguments(check)
    names = set(environment_names) | set(VARIABLE.findall(" ".join(arguments)))
    validate_environment_names(names)
    if not isinstance(seconds, int) or isinstance(seconds, bool) or not 1 <= seconds <= 3600:
        raise ValueError("Each setup/check command needs a timeout from 1 to 3600 seconds.")
    with tempfile.TemporaryDirectory(prefix="smok-setup-inspect-") as temporary:
        root = Path(temporary)
        commit = await fetch(root, repository, revision)
        files = await inspect(root, commit)
    steps, runtimes, notes, documented_names = steps_for(files)
    identifier = uuid4().hex
    plan = {
        "version": 1,
        "id": identifier,
        "repository": repository,
        "revision": commit,
        "destination": str(destination),
        "runtime_requirements": runtimes,
        "manifest_sha256": {
            name: hashlib.sha256(text.encode()).hexdigest() for name, text in files.items()
        },
        "steps": steps + [{"name": "functional check", "argv": arguments}],
        "environment_names": sorted(names),
        "documented_environment_names": documented_names,
        "seconds_per_command": seconds,
        "resources": list(RESOURCES),
        "notes": notes,
        "runbook": str(destination.parent / f".{destination.name}.smok-setup-{identifier}.json"),
        "execution": "host; approved commands can execute repository/dependency code",
        "cleanup": "Only unchanged generated dependency/cache directories; "
        "checkout and user files remain.",
    }
    return {**plan, "approval": fingerprint(plan)}


def validate_plan(plan):
    if not isinstance(plan, dict) or plan.get("version") != 1:
        raise ValueError("Unsupported setup plan.")
    if plan.get("approval") != fingerprint(
        {key: value for key, value in plan.items() if key != "approval"}
    ):
        raise ValueError("Setup plan changed; regenerate and review it before approving.")
    if not re.fullmatch(r"[a-f0-9]{32}", plan.get("id", "")):
        raise ValueError("Invalid setup identifier.")
    required = {
        "repository",
        "revision",
        "destination",
        "runbook",
        "steps",
        "resources",
        "environment_names",
        "seconds_per_command",
        "manifest_sha256",
    }
    if not required <= plan.keys() or any(
        not isinstance(plan[key], str)
        for key in ("repository", "revision", "destination", "runbook")
    ):
        raise ValueError("Invalid setup plan fields.")
    if (
        not isinstance(plan["steps"], list)
        or not 2 <= len(plan["steps"]) <= 5
        or any(
            not isinstance(step, dict)
            or set(step) != {"name", "argv"}
            or not isinstance(step["name"], str)
            for step in plan["steps"]
        )
        or plan["steps"][-1]["name"] != "functional check"
    ):
        raise ValueError("Plan must contain install steps followed by a functional check.")
    for step in plan["steps"]:
        check_arguments(step["argv"])
    names = plan["environment_names"]
    if (
        not isinstance(names, list)
        or len(names) > 50
        or any(
            not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name)
            for name in names
        )
        or not set(VARIABLE.findall(" ".join(plan["steps"][-1]["argv"]))) <= set(names)
    ):
        raise ValueError("Invalid environment variable names in setup plan.")
    validate_environment_names(names)
    seconds = plan["seconds_per_command"]
    if not isinstance(seconds, int) or isinstance(seconds, bool) or not 1 <= seconds <= 3600:
        raise ValueError("Invalid command deadline in setup plan.")
    hashes = plan["manifest_sha256"]
    if not isinstance(hashes, dict) or any(
        name not in MANIFESTS
        or not isinstance(value, str)
        or not re.fullmatch(r"[a-f0-9]{64}", value)
        for name, value in hashes.items()
    ):
        raise ValueError("Invalid manifest fingerprint in setup plan.")
    if repository_url(plan["repository"]) != plan["repository"] or not re.fullmatch(
        r"[a-f0-9]{40}|[a-f0-9]{64}", plan["revision"]
    ):
        raise ValueError("Setup plans must pin a public repository commit.")
    destination = Path(plan["destination"])
    expected = destination.parent / f".{destination.name}.smok-setup-{plan['id']}.json"
    if (
        not destination.is_absolute()
        or plan["runbook"] != str(expected)
        or plan["resources"] != list(RESOURCES)
    ):
        raise ValueError("Invalid setup ownership paths.")
    return plan


def resource_signature(path):
    if path.is_symlink() or not path.is_dir():
        raise ValueError("Managed setup resources must remain real directories.")
    digest, count, total = hashlib.sha256(), 0, 0
    for root, folders, files in os.walk(path, followlinks=False):
        folders.sort()
        for name in sorted(folders + files):
            child = Path(root) / name
            relative = child.relative_to(path).as_posix()
            info = child.lstat()
            count += 1
            if count > 100_000:
                raise ValueError(
                    "Resource exceeds the cleanup inspection limit; preserve it manually."
                )
            digest.update(f"{relative}\0{info.st_mode}\0{info.st_size}\0".encode())
            if child.is_symlink():
                digest.update(os.fsencode(os.readlink(child)))
            elif child.is_file():
                total += info.st_size
                if total > 1024 * 1024 * 1024:
                    raise ValueError(
                        "Resource exceeds the cleanup inspection limit; preserve it manually."
                    )
                with child.open("rb") as stream:
                    while chunk := stream.read(1024 * 1024):
                        digest.update(chunk)
            elif not child.is_dir():
                raise ValueError(
                    "Resource contains a special file; automatic cleanup is unavailable."
                )
    return digest.hexdigest()


async def execute_plan(plan, approval):
    validate_plan(plan)
    if approval != plan["approval"]:
        raise ValueError("Explicit approval must match the reviewed plan's SHA256 approval value.")
    destination = destination_path(plan["destination"])
    runbook = Path(plan["runbook"])
    if await asyncio.to_thread(lambda: runbook.exists() or runbook.is_symlink()):
        raise ValueError("A runbook already exists; replay into a new destination.")
    environment = clean_environment(destination, plan["environment_names"])
    receipt = {
        "version": 1,
        "plan": plan,
        "status": "preparing",
        "results": [],
        "owned_resources": {},
    }
    write_json(runbook, receipt)
    destination.mkdir(mode=0o700)
    resources_started = False
    try:
        commit = await fetch(destination, plan["repository"], plan["revision"])
        if commit != plan["revision"]:
            raise ValueError("Fetched revision differs from the approved commit.")
        files = await inspect(destination, commit)
        if {
            name: hashlib.sha256(text.encode()).hexdigest() for name, text in files.items()
        } != plan["manifest_sha256"]:
            raise ValueError("Repository manifests differ from the reviewed plan.")
        if steps_for(files)[0] != plan["steps"][:-1]:
            raise ValueError(
                "Installation commands differ from this manifest's reviewed setup workflow."
            )
        await git(
            destination,
            "-c",
            "filter.lfs.smudge=",
            "-c",
            "filter.lfs.required=false",
            "checkout",
            "--quiet",
            "--detach",
            commit,
        )
        for name in RESOURCES:
            if (destination / name).exists() or (destination / name).is_symlink():
                raise ValueError("Checkout occupies reserved setup paths; no installation was run.")
        resources_started = True
        for directory in ("home", "tmp"):
            (destination / ".smok-setup" / directory).mkdir(parents=True, mode=0o700)
        environment["PATH"] = str(destination / ".venv/bin") + os.pathsep + environment["PATH"]
        receipt["status"] = "running"
        write_json(runbook, receipt)
        for step in plan["steps"]:
            argv = [VARIABLE.sub(lambda match: environment[match[1]], arg) for arg in step["argv"]]
            started = time.monotonic()
            try:
                result = await run_command(
                    argv,
                    destination,
                    environment=environment,
                    seconds=plan["seconds_per_command"],
                    limit=12000,
                )
            except (OSError, ValueError):
                # Launch errors can include argv[0], including expanded credentials.
                raise ValueError(
                    "A setup command could not run; command details are hidden."
                ) from None
            receipt["results"].append(
                {
                    "name": step["name"],
                    "exit_code": result.code,
                    "timed_out": result.timed_out,
                    "seconds": round(time.monotonic() - started, 2),
                }
            )
            write_json(runbook, receipt)
            if result.code or result.timed_out:
                receipt["status"] = "failed"
                break
        else:
            receipt["status"] = "verified"
    except asyncio.CancelledError:
        receipt["status"] = "interrupted"
        raise
    except (OSError, ValueError):
        receipt["status"] = "failed"
        # Provider/process errors and output may contain secrets; persist only status.
        raise
    finally:
        if resources_started and destination.is_dir() and not destination.is_symlink():
            for name in RESOURCES:
                path = destination / name
                if path.exists() and not path.is_symlink():
                    try:
                        receipt["owned_resources"][name] = await asyncio.to_thread(
                            resource_signature, path
                        )
                    except (OSError, ValueError):
                        pass  # Unverified resources are never offered for automatic removal.
        write_json(runbook, receipt)
    return receipt


def cleanup_plan(receipt):
    plan = validate_plan(receipt["plan"])
    destination = Path(plan["destination"])
    if destination.is_symlink() or destination.resolve() != destination:
        raise ValueError("Setup destination was redirected; preserve it for manual inspection.")
    resources = receipt.get("owned_resources", {})
    if set(resources) - set(RESOURCES):
        raise ValueError("Runbook contains an unknown cleanup resource.")
    for name, expected in resources.items():
        if resource_signature(destination / name) != expected:
            raise ValueError(f"Resource {name} changed after setup; user data will be preserved.")
    result = {
        "setup": plan["id"],
        "destination": str(destination),
        "remove": sorted(resources),
        "signatures": resources,
    }
    return {**result, "approval": fingerprint(result)}


def cleanup(receipt, approval):
    reviewed = cleanup_plan(receipt)
    if approval != reviewed["approval"]:
        raise ValueError("Cleanup requires the current cleanup plan's approval value.")
    for name in reviewed["remove"]:
        path = Path(reviewed["destination"]) / name
        if resource_signature(path) != reviewed["signatures"][name]:
            raise ValueError("Resource changed during cleanup; stop and inspect remaining files.")
        shutil.rmtree(path)
    receipt["owned_resources"] = {}
    receipt["cleanup_status"] = "generated resources removed; checkout retained"
    write_json(Path(receipt["plan"]["runbook"]), receipt)
    return receipt


def read_json(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("Setup artifact exceeds 2 MB.")
    return json.loads(raw)


async def main_async(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser(
        "plan", help="Inspect a public repository; do not execute setup code"
    )
    plan.add_argument("repository")
    plan.add_argument("destination", type=Path)
    plan.add_argument("--revision", default="HEAD")
    plan.add_argument(
        "--check", required=True, help="Functional argv command; use ${NAME} for secrets"
    )
    plan.add_argument("--env", action="append", default=[], metavar="NAME")
    plan.add_argument("--seconds", type=int, default=600)
    plan.add_argument("--output", type=Path, required=True)
    execute = commands.add_parser(
        "execute", help="Execute only a reviewed plan with matching approval"
    )
    execute.add_argument("plan", type=Path)
    execute.add_argument("--approve", required=True)
    replay = commands.add_parser(
        "replay-plan", help="Plan a fresh setup at the runbook's pinned revision"
    )
    replay.add_argument("runbook", type=Path)
    replay.add_argument("destination", type=Path)
    replay.add_argument("--output", type=Path, required=True)
    preview = commands.add_parser(
        "cleanup-plan", help="Preview unchanged generated directories only"
    )
    preview.add_argument("runbook", type=Path)
    remove = commands.add_parser(
        "cleanup", help="Remove approved generated directories; preserve checkout"
    )
    remove.add_argument("runbook", type=Path)
    remove.add_argument("--approve", required=True)
    args = parser.parse_args(argv)
    if args.command in {"plan", "replay-plan"}:
        if args.output.exists() or args.output.is_symlink():
            raise ValueError("Choose a new plan output path; existing files are preserved.")
        if args.command == "plan":
            result = await make_plan(
                args.repository,
                args.destination,
                args.check,
                revision=args.revision,
                environment_names=args.env,
                seconds=args.seconds,
            )
        else:
            original = validate_plan(read_json(args.runbook)["plan"])
            result = await make_plan(
                original["repository"],
                args.destination,
                original["steps"][-1]["argv"],
                revision=original["revision"],
                environment_names=original["environment_names"],
                seconds=original["seconds_per_command"],
            )
        write_json(args.output, result)
    elif args.command == "execute":
        result = await execute_plan(read_json(args.plan), args.approve)
    elif args.command == "cleanup-plan":
        result = cleanup_plan(read_json(args.runbook))
    else:
        result = cleanup(read_json(args.runbook), args.approve)
    print(json.dumps(result, indent=2))
    return 1 if result.get("status") in {"failed", "interrupted"} else 0


def main():
    try:
        return asyncio.run(main_async())
    except (OSError, ValueError) as exc:
        # Do not print command output or resolved credentials from subprocess errors.
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
