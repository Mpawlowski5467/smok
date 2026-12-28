"""Authenticated workbench execution, reviewed transfers and durable run evidence."""

import asyncio
import copy
import hashlib
import json
import logging
import re
from contextlib import aclosing
from dataclasses import replace
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field

from smok.evidence import file_signature, valid_signature
from smok.gui.verification import empty_report, save_report
from smok.state import state_path, write_json
from smok.types import Event, Message, Text
from smok.workbench.lab import Lab, evidence_current, validate_request
from smok.workbench.outcomes import outcome

ACTIVE = {"running", "starting", "awaiting_approval"}
MAX_RESULT = 8_000_000


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Mutation(Body):
    operation: str = Field(min_length=1, max_length=80)
    data: dict = Field(default_factory=dict)
    revision: int = Field(strict=True, ge=0)


# What the app calls each experiment, also in the list of tasks.
EXPERIMENTS = {
    "hypotheses": "Test two explanations",
    "undo": "Undo just one part",
    "compare": "Check an earlier version",
    "browser": "Try it in a browser",
    "promise": "Try out a check",
    "consumers": "Check what depends on this",
    "failure": "Rehearse a failure",
}


class Experiment(Body):
    kind: Literal["compare", "hypotheses", "promise", "undo", "consumers", "failure", "browser"]
    data: dict = Field(default_factory=dict)
    session_id: str = Field(min_length=1, max_length=80)


class Packet(Body):
    session_id: str = Field(min_length=1, max_length=80)
    task_id: str | None = Field(default=None, max_length=80)
    paths: list[str] = Field(default_factory=list, max_length=12)
    purpose: Literal["handoff", "consultation", "capsule"] = "handoff"
    example: str = Field(default="", max_length=20_000)


class Continuation(Body):
    session_id: str = Field(min_length=1, max_length=80)
    task_id: str | None = Field(default=None, max_length=80)
    prompt: str = Field(min_length=1, max_length=100_000)
    engine: Literal["smok", "codex", "claude-code", "consultation"]
    model: str | None = Field(default=None, max_length=200)
    permission: Literal["read-only", "workspace-write"] = "read-only"
    seconds: int = Field(default=300, ge=10, le=900)
    allow_api_billing: bool = False
    packet_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def now():
    return datetime.now(UTC).isoformat()


class Runtime:
    def __init__(self, service, origin):
        self.service, self.origin = service, origin
        self.runs, self.tasks = {}, {}
        directory = state_path(service.root, "workbench", "runs")
        tasks = {task["id"]: task for task in service.workbench.snapshot()["tasks"]}
        if directory.exists():
            for path in sorted(
                directory.glob("*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True
            )[:100]:
                if not re.fullmatch(r"[a-f0-9]{32}\.json", path.name):
                    continue
                path = self.path(path.stem)
                try:
                    with path.open("rb") as stream:
                        raw = stream.read(MAX_RESULT + 1)
                    if len(raw) > MAX_RESULT:
                        continue
                    value = json.loads(raw)
                    if (
                        not isinstance(value, dict)
                        or value.get("id") != path.stem
                        or not all(
                            isinstance(value.get(k), str)
                            for k in ("kind", "status", "session_id", "started_at", "task_id")
                        )
                    ):
                        continue
                    if (
                        value.get("status") in ACTIVE
                        and tasks.get(value.get("task_id"), {}).get("status") != "running"
                    ):
                        value.update(
                            status="interrupted",
                            error="Interrupted run. Inspect its evidence before retrying; "
                            "no command was replayed.",
                            finished_at=now(),
                        )
                        write_json(path, value)
                    self.runs[path.stem] = value
                except (OSError, ValueError):
                    logging.getLogger(__name__).warning(
                        "Could not read workbench run %s", path.stem
                    )
        service.workbench.reconcile_runs(self.runs.values())

    def path(self, identifier):
        if not re.fullmatch(r"[a-f0-9]{32}", identifier):
            raise ValueError("Invalid workbench run ID.")
        return state_path(self.service.root, "workbench", "runs", identifier + ".json")

    def save(self, run):
        if len(json.dumps(run).encode()) > MAX_RESULT:
            raise ValueError("Experiment result exceeds the durable evidence limit.")
        write_json(self.path(run["id"]), run)

    def view(self, identifier):
        self.path(identifier)
        if identifier not in self.runs:
            raise ValueError("This run is no longer available.")
        if identifier not in self.tasks and self.runs[identifier]["status"] in ACTIVE:
            # Another live GUI owns this run. Read its new receipt instead of freezing
            # the watch-only state at this process's startup snapshot.
            try:
                with self.path(identifier).open("rb") as stream:
                    raw = stream.read(MAX_RESULT + 1)
                saved = json.loads(raw) if len(raw) <= MAX_RESULT else None
                if isinstance(saved, dict) and saved.get("id") == identifier:
                    self.runs[identifier] = saved
            except (OSError, ValueError):
                pass
            if self.runs[identifier]["status"] in ACTIVE:
                tasks = self.service.workbench.recover()["tasks"]
                task = next(
                    (row for row in tasks if row["id"] == self.runs[identifier]["task_id"]), None
                )
                if not task or task["status"] != "running":
                    self.runs[identifier].update(
                        status="interrupted",
                        finished_at=now(),
                        error="The owning process stopped. Inspect the task before continuing; "
                        "no command was replayed.",
                    )
                    self.save(self.runs[identifier])
        value = copy.deepcopy(self.runs[identifier])
        # Old receipts used completed to mean the coroutine returned, including denials.
        if value["status"] == "completed" and value.get("result"):
            value["status"] = outcome(value["kind"], value["result"])
        value["owned"] = identifier in self.tasks
        value["pending"] = []
        session = self.service.sessions.get(value.get("session_id"))
        if value["status"] in ACTIVE and value["owned"]:
            if value.get("native_id"):
                native = self.service.connections.snapshot(value["native_id"])
                value["pending"] = native.get("approvals", [])
                value["native_status"] = native["status"]
                value["activity_cursor"] = native.get("cursor", 0)
                value["live_output"] = native.get("output", "")[-16_000:]
            elif session:
                value["pending"] = [entry[1] for entry in session.pending.values()]
        return value

    async def snapshot(self):
        self.service.workbench.recover()
        snapshot = self.service.workbench.snapshot()
        # All primary foreground checks use the same source/environment observation.
        # Hash once per snapshot, even for a long history of checked prompts.
        checked = [
            task
            for task in snapshot["tasks"]
            if task["status"] == "verified" and task.get("required_checks")
        ]
        if checked:
            current = await asyncio.to_thread(file_signature, self.service.root)
            if self.service.background_running(self.service.root):
                current = None
            for task in checked:
                saved = (task.get("receipt") or {}).get("verification") or {}
                if not valid_signature(current) or saved.get("fingerprint") != current["signature"]:
                    task["status"] = "needs_review"
                    task["verification_stale"] = True
        # The source files of each folder, read once for all the results below.
        observed = {}
        runs = sorted(self.runs.values(), key=lambda row: row["started_at"], reverse=True)[:20]
        snapshot["runs"] = [self.view(row["id"]) for row in runs]
        for run in snapshot["runs"]:
            if run.get("result") and run["kind"] in {"promise", "undo"}:
                root = self.service.root_for(run["session_id"])
                run["freshness"] = await asyncio.to_thread(
                    evidence_current, root, run["result"], observed=observed
                )
                if run["status"] == "verified" and not run["freshness"]["current"]:
                    run["status"] = "needs_review"
                    task = next(
                        (task for task in snapshot["tasks"] if task["id"] == run["task_id"]), None
                    )
                    if (
                        task
                        and task["status"] == "verified"
                        and (task.get("receipt", {}).get("verification") or {}).get("fingerprint")
                        == run["result"].get("evidence", {}).get("fingerprint")
                    ):
                        task["status"] = "needs_review"
                        task["verification_stale"] = True
        for promise in snapshot["promises"]:
            latest = next(
                (
                    r
                    for r in sorted(self.runs.values(), key=lambda r: r["started_at"], reverse=True)
                    if r.get("promise_id") == promise["id"] and r.get("result")
                ),
                None,
            )
            if latest:
                promise["receipt"] = latest["result"]
                freshness = await asyncio.to_thread(
                    evidence_current,
                    self.service.root_for(latest["session_id"]),
                    latest["result"],
                    observed=observed,
                )
                promise["stale"] = (
                    not freshness["current"] or latest.get("command") != promise["check"]
                )
        return snapshot

    def begin(self, session, kind, *, task_id=None, title=None, **fields):
        data = {"prompt": title or kind}
        if task_id:
            data["task_id"] = task_id
        identifier = self.service.workbench.start(session.id, kind, data)
        run = {
            "id": uuid4().hex,
            "kind": kind,
            "status": "running",
            "session_id": session.id,
            "task_id": identifier,
            "started_at": now(),
            **fields,
        }
        try:
            self.save(run)
            session.verification = empty_report(completion="running", after=session.verification)
            save_report(session.root, session.id, session.verification)
        except BaseException:
            self.service.workbench.finish(identifier, {"completion": "error"})
            raise
        self.runs[run["id"]] = run
        session.workbench_task_id = identifier
        return run

    def launch(self, session, run, action):
        finished = False

        async def cancelled():
            run.update(status="cancelled")
            if run.get("native_id"):
                try:
                    await self.service.connections.cancel(run["native_id"])
                except (Exception, asyncio.CancelledError):
                    logging.getLogger(__name__).exception("Native handoff cancellation failed")
                    run.update(
                        status="needs_review",
                        error="Native cancellation could not be confirmed. Inspect Settings "
                        "before starting or resuming work; the process may still be running.",
                    )

        def finish():
            nonlocal finished
            if finished:
                return
            finished = True
            try:
                for future, _ in list(session.pending.values()):
                    if not future.done():
                        future.cancel()
                run["finished_at"] = now()
                failures = []
                try:
                    self.save(run)
                except (OSError, ValueError):
                    failures.append("run evidence")
                    run["status"] = "needs_review"
                completion = "action_finished" if run["status"] == "completed" else run["status"]
                receipt = {
                    **empty_report(completion=completion, after=session.verification),
                    "task_id": run["task_id"],
                    "outcome": run["status"],
                    "detail": "Outcome: "
                    + run["status"].replace("_", " ")
                    + ". Its separate evidence records the tested scope; "
                    "it does not verify all workspace contents.",
                }
                if run["status"] == "verified":
                    evidence = run.get("result", {}).get("evidence", {})
                    receipt["verification"] = {
                        key: evidence.get(key) for key in ("fingerprint", "command", "paths")
                    }
                session.verification = receipt
                operations = (
                    (
                        "task completion",
                        lambda: self.service.workbench.finish(run["task_id"], receipt),
                    ),
                    (
                        "experiment index",
                        lambda: self.service.workbench.mutate(
                            "record_experiment",
                            {
                                "kind": run["kind"],
                                "result": {
                                    "run_id": run["id"],
                                    "status": run["status"],
                                    "result_status": run.get("result", {}).get("status"),
                                },
                            },
                        ),
                    ),
                    ("session receipt", lambda: save_report(session.root, session.id, receipt)),
                )
                for label, operation in operations:
                    try:
                        operation()
                    except (OSError, ValueError):
                        failures.append(label)
                if failures:
                    run["persistence_error"] = (
                        "Could not save " + ", ".join(failures) + ". Inspect before continuing."
                    )
                    # A secondary index failure must not prevent other records or cleanup.
                    try:
                        self.save(run)
                    except (OSError, ValueError):
                        pass
                    session._finish_event(Event("error", {"message": run["persistence_error"]}))
            finally:
                if session.task is task:
                    session.task = None
                self.tasks.pop(run["id"], None)
                self._cleanups.pop(run["id"], None)
                session._finish_event(Event("workbench_updated", {"run_id": run["id"]}))
                session._finish_event(Event("idle"))

        async def drive():
            try:
                result = await action()
                run.update(status=outcome(run["kind"], result), result=result)
                if isinstance(result, dict) and isinstance(result.get("error"), str):
                    run["error"] = result["error"][:2000]
            except asyncio.CancelledError:
                await cancelled()
            except Exception as exc:
                logging.getLogger(__name__).exception("Workbench run failed")
                run.update(
                    status="timed_out" if isinstance(exc, TimeoutError) else "failed",
                    error=(
                        "The run reached its time limit. Inspect its evidence before retrying."
                        if isinstance(exc, TimeoutError)
                        else str(exc)[:2000]
                        if isinstance(exc, (ValueError, OSError))
                        else "The experiment failed. Check the local server log."
                    ),
                )
            finally:
                finish()

        if not hasattr(self, "_cleanups"):
            self._cleanups = {}
        self._cleanups[run["id"]] = (cancelled, finish)
        task = asyncio.create_task(drive())
        self.tasks[run["id"]] = session.task = task
        return self.view(run["id"])

    async def cancel(self, identifier):
        self.path(identifier)
        if identifier not in self.runs:
            raise ValueError("This run is no longer available.")
        task = self.tasks.get(identifier)
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            finally:
                if identifier in self.tasks:
                    # Cancellation before drive()'s first instruction skips its finally.
                    # Native startup may already have happened, so cancellation still matters.
                    cancelled, finish = self._cleanups[identifier]
                    try:
                        await cancelled()
                    finally:
                        finish()
        elif self.runs[identifier]["status"] in ACTIVE:
            raise ValueError("This run belongs to another Smok instance. Stop it there.")
        return self.view(identifier)

    async def close(self):
        for identifier in list(self.tasks):
            try:
                await self.cancel(identifier)
            except Exception:
                logging.getLogger(__name__).exception(
                    "Could not close workbench run %s", identifier
                )


def attach_workbench(app: FastAPI, service, origin):
    runtime = service.workbench_runtime = Runtime(service, origin)

    @app.get("/api/workbench")
    async def snapshot():
        return await runtime.snapshot()

    @app.post("/api/workbench")
    async def mutate(body: Mutation):
        service.workbench.mutate(body.operation, body.data, body.revision)
        return await runtime.snapshot()

    @app.post("/api/workbench/run", status_code=202)
    async def experiment(body: Experiment):
        service.person_is_here()
        async with service.operation_lock:
            service.require_idle()
            service.require_no_background_jobs()
            session = service.owned(body.session_id)
            if session.agent.tools.mode == "plan":
                raise ValueError("Switch to Build mode before running an experiment.")
            data = dict(body.data)
            promise_id = data.pop("promise_id", None)
            if promise_id:
                promise = next(
                    (p for p in service.workbench.snapshot()["promises"] if p["id"] == promise_id),
                    None,
                )
                if (
                    body.kind != "promise"
                    or not promise
                    or not promise["approved"]
                    or data.get("command") != promise["check"]
                ):
                    raise ValueError("Choose an approved project promise with its unchanged check.")
            if body.kind == "consumers":
                selected = data.get("consumers")
                registered = {row["id"]: row for row in service.workbench.snapshot()["consumers"]}
                if not isinstance(selected, list) or not 1 <= len(selected) <= 5:
                    raise ValueError("Choose one to five registered consumers.")
                verified = []
                for row in selected:
                    saved = registered.get(row.get("id")) if isinstance(row, dict) else None
                    if not saved or any(
                        row.get(key) != saved[key] for key in ("name", "path", "check")
                    ):
                        raise ValueError(
                            "Consumer settings changed. Refresh and select them again."
                        )
                    verified.append(saved)
                data["consumers"] = verified
            validate_request(body.kind, data, blocked_origins=(origin,))
            lab = Lab(
                session.root,
                session.agent.tools.settings,
                permission_mode=session.agent.policy.mode,
                blocked_origins=(origin,),
            )
            run = runtime.begin(
                session,
                body.kind,
                title=EXPERIMENTS[body.kind],
                promise_id=promise_id,
                command=data.get("command"),
            )
            return runtime.launch(session, run, lambda: lab.run(body.kind, data, session.approve))

    @app.get("/api/workbench/runs/{identifier}")
    async def run(identifier: str):
        return runtime.view(identifier)

    @app.post("/api/workbench/runs/{identifier}/cancel")
    async def cancel(identifier: str):
        return await runtime.cancel(identifier)

    @app.post("/api/workbench/handoff")
    async def handoff(body: Packet):
        if service.root_for(body.session_id) != service.root:
            raise ValueError(
                "Prepare transfers from the main project chat; "
                "branch contents must be reviewed there first."
            )
        result = service.workbench.handoff(
            service.view(body.session_id),
            body.paths,
            body.purpose,
            body.example,
            task_id=body.task_id,
        )
        result["digest"] = hashlib.sha256(result["text"].encode()).hexdigest()
        return result

    @app.post("/api/workbench/continue", status_code=202)
    async def continuation(body: Continuation):
        if not body.prompt.strip():
            raise ValueError("Enter the reviewed prompt.")
        if (
            body.packet_digest
            and hashlib.sha256(body.prompt.encode()).hexdigest() != body.packet_digest
        ):
            raise ValueError("The reviewed packet changed. Review the edited text before sending.")
        service.person_is_here()
        async with service.operation_lock:
            service.require_idle()
            service.require_no_background_jobs()
            session = service.owned(body.session_id)
            if body.engine == "smok":
                prompt = body.prompt
                checks = []
                if body.task_id:
                    prompt += "\n\n" + service.workbench.continuation(body.task_id)
                    if len(prompt) > 100_000:
                        raise ValueError("Shorten the prompt to leave room for saved task context.")
                    checks = service.workbench.task_checks(body.task_id)
                    if checks and session.agent.tools.read_only:
                        raise ValueError("Required checks need Build mode.")
                previous = session.agent.model, session.team.primary, session.team.active_config
                if body.model:
                    config = service.config.resolve(body.model)
                    session.agent.model = service.factory(config)
                    session.team.primary = session.team.active_config = config
                try:
                    session.start(
                        "prompt",
                        {
                            "prompt": prompt,
                            **({"task_id": body.task_id} if body.task_id else {}),
                            **({"required_checks": checks} if checks else {}),
                        },
                    )
                except BaseException:
                    # A refused message must not leave this chat on another model.
                    session.agent.model, session.team.primary, session.team.active_config = previous
                    raise
                return {
                    "session_id": session.id,
                    "task_id": session.workbench_task_id,
                    "status": "running",
                    "engine": "smok",
                }
            if body.engine in {"codex", "claude-code"}:
                if session.agent.tools.mode == "plan" and body.permission == "workspace-write":
                    raise ValueError("Plan mode permits only read-only native handoffs.")
                if session.root != service.root:
                    raise ValueError("Native handoffs currently run in the main project only.")
                if len(body.prompt) > 16_000:
                    raise ValueError("Reduce the reviewed native handoff to 16,000 characters.")
                run = runtime.begin(
                    session,
                    "handoff",
                    task_id=body.task_id,
                    title="Continue with "
                    + {"codex": "Codex", "claude-code": "Claude Code"}[body.engine],
                    engine=body.engine,
                )
                try:
                    native = await service.connections.start(
                        body.engine,
                        body.prompt,
                        model=body.model,
                        permission=body.permission,
                        seconds=body.seconds,
                        allow_api_billing=body.allow_api_billing,
                    )
                    run["native_id"] = native["id"]
                    runtime.save(run)
                except BaseException:
                    if run.get("native_id"):
                        await service.connections.cancel(run["native_id"])
                    run.update(
                        status="failed", error="Native handoff could not start.", finished_at=now()
                    )
                    runtime.save(run)
                    service.workbench.finish(run["task_id"], {"completion": "error"})
                    session.verification = empty_report(
                        completion="error", after=session.verification
                    )
                    save_report(session.root, session.id, session.verification)
                    raise

                async def monitor():
                    while True:
                        value = service.connections.snapshot(native["id"])
                        if value["status"] not in ACTIVE:
                            return value
                        await asyncio.sleep(0.25)

                return runtime.launch(session, run, monitor)
            if not body.model:
                raise ValueError("Choose the model that will receive this reviewed consultation.")
            config = replace(service.config.resolve(body.model), max_output_tokens=2048)
            adapter = service.factory(config)
            run = runtime.begin(
                session,
                "consultation",
                task_id=body.task_id,
                title="Get a second opinion",
                model=config.name,
                payload_sha256=hashlib.sha256(body.prompt.encode()).hexdigest(),
            )

            async def consult():
                output, usage, stopped, reason = "", {}, False, None
                async with asyncio.timeout(body.seconds):
                    async with aclosing(
                        adapter.stream(
                            "Answer the supplied consultation. You have no tools or workspace "
                            "access. State uncertainty and propose a bounded check when useful.",
                            [Message("user", [Text(body.prompt)])],
                            [],
                        )
                    ) as stream:
                        async for event in stream:
                            if event.type == "text_delta":
                                output += event.data.get("text", "")
                                run["activity_cursor"] = len(output)
                                if len(output) > 100_000:
                                    raise ValueError("Consultation output exceeded its limit.")
                            elif event.type == "tool_call":
                                raise ValueError(
                                    "Consultation requested a tool. No tool was executed."
                                )
                            elif event.type == "usage":
                                usage = event.data
                            elif event.type == "stop":
                                stopped = True
                                reason = event.data.get("reason")
                if not stopped:
                    raise ValueError("Consultation ended without a completion receipt.")
                return {
                    "status": "completed"
                    if reason in {"stop", "end_turn", "stop_sequence"}
                    else "incomplete",
                    "finish_reason": reason,
                    "output": output,
                    "usage": usage,
                    "model": config.name,
                    "tools_executed": 0,
                    "payload_sha256": run["payload_sha256"],
                    "cost_status": "provider_usage_only",
                }

            return runtime.launch(session, run, consult)
