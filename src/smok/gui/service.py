"""Session ownership, background turns, reconnectable event delivery, and approvals."""

import asyncio
import contextlib
import json
import re
from collections import deque
from contextlib import aclosing
from pathlib import Path
from uuid import uuid4

from smok.checkpoints import Checkpoints
from smok.extensions.runtime import Extensions
from smok.extensions.workflows import connect_mcp, run_extension, run_review
from smok.gui.config import Configuration
from smok.gui.history import (
    SessionTrash,
    append_event,
    inactive_journal,
    journal_view,
    session_projection,
)
from smok.gui.verification import (
    VerificationRecorder,
    empty_report,
    load_report,
    refresh_attribution,
    save_report,
)
from smok.images import Image, validate_images
from smok.journal import ID_PATTERN, Journal
from smok.loop import Agent, checkpoint_operation
from smok.lsp import LanguageServers
from smok.models import create_adapter
from smok.permissions import PermissionPolicy
from smok.settings import ProjectSettings
from smok.state import state_path, write_json
from smok.team.coordinator import Team
from smok.team.lab import accept, council, replay
from smok.team.worktrees import root_check
from smok.tools.files import ToolError, Workspace
from smok.tools.registry import ToolRegistry
from smok.types import Event, Message, Text, messages_to_data
from smok.usage import RunBudget
from smok.workbench import Workbench


class Session:
    def __init__(self, service, root, *, resume=None, state=None, model=None):
        self.service, self.root = service, root
        self.journal = Journal(root, resume=resume)
        self.id = self.journal.id
        self.events = deque(maxlen=400)
        self.listeners = set()
        self.pending = {}
        self.task = None
        self.title = "New session"
        self.verification = empty_report()
        self.verification_recorder = None
        self.workbench_task_id = None
        self.workbench_active = False
        self.workbench_tracking_error = False
        try:
            self.verification = load_report(root, self.id)
            saved = state or self.journal.loaded
            config = service.config.resolve(model or (saved or {}).get("model"))
            settings = service.project_settings(root)
            registry = ToolRegistry(Workspace(root), settings=settings)
            registry.workbench = service.workbench
            registry.workbench_task = lambda: self.workbench_task_id
            self.agent = Agent(
                service.factory(config),
                registry,
                approver=self.approve,
                policy=PermissionPolicy(settings),
                checkpoints=Checkpoints(root),
                journal=self.journal,
                budget=RunBudget(),
                max_iterations=12,
            )
            if saved:
                self.agent.restore(saved)
                self.agent.context.refresh_pins()
            if resume:
                history = journal_view(root, resume)
                self.title = history["title"]
                for event in history["events"]:
                    append_event(self.events, event)
            self.team = Team(
                self.agent, resolver=service.config.resolve, factory=service.factory, emit=self.emit
            )
            if saved and not model and saved.get("primary_model"):
                self.team.primary = service.config.resolve(saved["primary_model"])
            if state:
                self.emit(
                    Event(
                        "history_restored",
                        {"messages": messages_to_data(self.agent.messages, images=False)},
                    )
                )
            self.agent.save()
        except BaseException:
            self.journal.close()
            raise

    @property
    def busy(self):
        return self.task is not None and not self.task.done()

    def emit(self, event):
        self.journal.write(event)
        self._publish(event)

    def _publish(self, event):
        """Deliver an event already persisted, or a visible persistence failure."""
        catalog = getattr(self.service, "model_catalog", None)
        if (
            catalog is not None
            and event.type == "error"
            and str(event.data.get("message", "")).startswith("Account or CLI changed.")
        ):
            catalog.expires = 0  # Revalidate identity and limits before the next action.
        if (
            event.type == "model_context"
            and not event.data.get("worker")
            and hasattr(self, "agent")
            and event.data.get("model") == self.agent.config.name
        ):
            self.service.config.observe_context(self.agent.config, event.data.get("context_limits"))
        if catalog is not None and hasattr(self, "agent"):
            catalog.record_event(self.agent.config, event, session_id=self.id)
        if self.workbench_active and not self.workbench_tracking_error:
            try:
                suggestions = self.service.workbench.observe(self.workbench_task_id, event)
                for suggestion in suggestions:
                    self._publish(
                        Event(
                            "workbench_suggestion",
                            {
                                "task_id": self.workbench_task_id,
                                **suggestion,
                            },
                        )
                    )
            except (OSError, ValueError):
                self.workbench_tracking_error = True
                self._publish(
                    Event(
                        "workbench_warning",
                        {
                            "message": "Task tracking could not be saved. Inspect local state "
                            "before continuing this task after a restart.",
                        },
                    )
                )
        if self.verification_recorder is not None:
            self.verification_recorder.observe(event)
        append_event(self.events, event)
        if event.type == "turn_started" and self.title == "New session":
            self.title = event.data.get("prompt", "New session")[:90]
        if event.type == "turn_finished":
            self.verification["completion"] = event.data.get("reason")
        elif event.type == "error":
            self.verification["completion"] = "error"
        packet = event.to_dict()
        for queue in tuple(self.listeners):
            if queue.full():
                # A slow client receives a fresh snapshot instead of silently missing grants.
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait({"type": "resync", "data": {}})
            else:
                queue.put_nowait(packet)

    def _finish_event(self, event):
        # Disk failure must not prevent clients observing an error or idle state.
        # Normal action events still require durable writes through emit().
        try:
            self.emit(event)
        except (OSError, ValueError):
            self._publish(event)

    async def approve(self, prepared):
        key = uuid4().hex
        future = asyncio.get_running_loop().create_future()
        data = {
            **prepared.permission_data(),
            "request_id": key,
            "backend": self.agent.tools.sandbox.backend,
            "image": self.agent.tools.sandbox.image,
        }
        if prepared.write:
            data.update(diff=prepared.write.diff[:100_000], path=prepared.write.path)
        self.pending[key] = (future, data)
        self.emit(Event("approval_pending", data))
        try:
            # Survives browser disconnects/reconnects; never grants on timeout or disconnect.
            async with asyncio.timeout(600):
                return await future
        except TimeoutError:
            return False
        finally:
            self.pending.pop(key, None)
            self.emit(Event("approval_closed", {"request_id": key}))

    def decide(self, key, decision):
        entry = self.pending.get(key)
        if not entry or entry[0].done():
            raise ValueError("This approval is no longer pending.")
        entry[0].set_result({"allow": True, "always": "always", "deny": False}[decision])

    def view(self):
        agent = self.agent
        self.service.view_sequence += 1
        workers = {}
        for event in self.events:
            if event["type"] in {"worker_started", "worker_finished"}:
                data = event["data"]
                workers[data["id"]] = {
                    **workers.get(data["id"], {}),
                    **data,
                    "status": data.get("reason", "running"),
                }
        return {
            "id": self.id,
            "revision": self.service.view_sequence,
            "title": self.title,
            "workspace": str(self.root),
            "owned": True,
            "busy": self.busy,
            "state": agent.state(),
            "events": list(self.events),
            "pending": [p[1] for p in self.pending.values()],
            "context": agent.last_context
            if self.busy and agent.last_context
            else agent.context_report(),
            "checkpoints": Checkpoints(self.root).list(),
            "team": self.team.listing(),
            "workers": list(workers.values()),
            "jobs": json.loads(agent.tools.jobs.poll()),
            "extensions": agent.tools.extensions.listing(),
            "permissions": agent.policy.mode,
            "limits": {
                "budget_tokens": agent.budget.tokens,
                "budget_usd": agent.budget.dollars,
                "max_iterations": agent.max_iterations,
                "turn_timeout": agent.turn_timeout,
            },
            "vision": agent.config.vision,
            "verification": {**self.verification, "busy": self.busy},
            "workbench_task_id": self.workbench_task_id,
            "estimates": [agent.cost_preview(m) for m in self.service.config.profiles()],
        }

    async def consume(self, stream):
        async with aclosing(stream) as events:
            async for event in events:
                self.emit(event)

    def validate_prompt(self, data):
        prompt = data.get("prompt")
        if not isinstance(prompt, str) or not 0 < len(prompt.strip()) <= 100_000:
            raise ValueError("Enter a prompt of at most 100,000 characters.")
        if set(data) - {"prompt", "images"}:
            raise ValueError("Unknown prompt field.")
        raw_images = data.get("images", [])
        if not isinstance(raw_images, list) or len(raw_images) > 4:
            raise ValueError("Attach at most four validated images per turn.")
        if any(
            not isinstance(image, dict)
            or not {"media_type", "data"} <= image.keys() <= {"media_type", "data", "type"}
            or image.get("type", "image") != "image"
            or not isinstance(image["media_type"], str)
            for image in raw_images
        ):
            raise ValueError("Each attachment needs a supported image media type and data.")
        images = [Image(**image) for image in raw_images]
        validate_images(self.agent.messages, images)
        role = "plan" if self.agent.tools.mode == "plan" else "edit"
        config = (
            self.team.resolve(self.team.config.ladder[0])
            if self.team.config.ladder and role == "edit"
            else self.team.routed(role)
        )
        has_images = images or any(
            isinstance(block, Image) for message in self.agent.messages for block in message.content
        )
        if has_images and not config.vision:
            raise ValueError(
                "Enable vision on the selected model profile or remove the conversation's "
                "image context before sending this prompt."
            )
        return images

    async def perform(self, action, data):
        agent, tools = self.agent, self.agent.tools
        context = self.service.workbench.prompt_context()
        if action == "prompt":
            images = self.validate_prompt(data)
            await self.consume(agent.run(data["prompt"], images=images))
        elif action == "reload":
            self.emit(Event("extension_report", json.loads(await tools.extensions.reload())))
        elif action == "compact":
            await self.consume(agent.compact())
        elif action == "review":
            await self.consume(run_review(agent, data.get("base") or None))
        elif action == "handoff":
            await self.consume(agent.handoff())
        elif action in {"skill", "recipe", "command"}:
            await self.consume(
                run_extension(
                    agent,
                    {"skill": "skills", "recipe": "recipes", "command": "commands"}[action],
                    data["name"],
                    data.get("values", {}),
                    data.get("arguments", ""),
                )
            )
        elif action == "mcp":
            await self.consume(connect_mcp(agent, data["name"]))
        elif action == "council":
            await self.consume(
                council(
                    self.team,
                    data["task"] + ("\n\n" + context if context else ""),
                    data["models"],
                    check=data.get("check") or None,
                    judge=data.get("judge") or None,
                )
            )
        elif action == "replay":
            await self.consume(
                replay(
                    self.team,
                    data["session"],
                    base=data.get("base") or None,
                    check=data.get("check") or None,
                    system=data.get("system", "") + ("\n\n" + context if context else ""),
                )
            )
        elif action == "accept":
            self.emit(await accept(self.team, data["run"], data["candidate"]))
        elif action in {
            "oracle",
            "delegate",
            "remote_run",
            "remote_batch",
            "start_process",
            "stop_process",
        }:
            if context:
                data = dict(data)
                field = "question" if action == "oracle" else "task"
                if field in data and isinstance(data[field], str):
                    data[field] += "\n\n" + context
                for collection in ("tasks", "jobs"):
                    if collection in data:
                        data[collection] = [
                            {**item, "task": item["task"] + "\n\n" + context}
                            if isinstance(item, dict) and isinstance(item.get("task"), str)
                            else item
                            for item in data[collection]
                        ]
            result = await self.team.action(agent, action, data)
            agent.messages.append(
                Message(
                    "user",
                    [Text("User-requested action result (reference data):\n" + result[:12000])],
                )
            )
            self.emit(Event("action_result", {"action": action, "content": result}))
        elif action in {"undo", "restore"}:
            if tools.mode == "plan":
                raise ToolError("Switch to build mode to restore files.")
            if any(
                job.get("status") == "running"
                for session in self.service.sessions.values()
                if session.root == self.root
                for job in json.loads(session.agent.tools.jobs.poll()).get("jobs", [])
            ):
                raise ToolError("Stop background processes before restoring files.")
            if action == "undo":
                self.emit(await agent.undo())
            else:
                record = await checkpoint_operation(
                    lambda: agent.checkpoints.restore_to(data["checkpoint"])
                )
                tools.workspace.read_hashes.clear()
                await tools.languages.close()
                agent.messages.append(
                    Message(
                        "user",
                        [
                            Text(
                                f"The user restored checkpoint {data['checkpoint']}. "
                                "Re-read files before continuing."
                            )
                        ],
                    )
                )
                self.emit(
                    Event("checkpoint_restored", {"id": record["id"], "paths": record["changes"]})
                )
        else:
            raise ValueError("Unsupported action.")
        agent.save()

    def start(self, action, data):
        self.service.require_idle(self.root)
        if action == "council" or (
            action == "delegate"
            and any(
                isinstance(task, dict) and task.get("role") == "edit"
                for task in data.get("tasks", [])
            )
        ):
            root_check(self.root)
        action_data = {key: value for key, value in data.items() if key != "task_id"}
        if action == "prompt":
            # Reject malformed or incompatible attachments before HTTP 202 lets
            # the client clear its draft, and before changing any session state.
            self.validate_prompt(action_data)
        check_start = len(self.agent.tools.shell_evidence)
        recorder = VerificationRecorder(self.root, action)
        task_id = self.service.workbench.start(self.id, action, data)
        try:
            # Replace the previous receipt before accepting another action. A
            # crash or final write failure must not present old checks as latest.
            save_report(self.root, self.id, empty_report(completion="interrupted_or_running"))
        except (OSError, ValueError) as exc:
            self.service.workbench.finish(task_id, {"completion": "error"})
            raise ValueError(
                "Could not record the new action. Check disk access before retrying."
            ) from exc
        self.verification_recorder = recorder
        self.verification = empty_report(completion="running")
        self.workbench_task_id = task_id
        self.workbench_active = True
        self.workbench_tracking_error = False

        async def run():
            try:
                await self.perform(action, action_data)
            except asyncio.CancelledError:
                self._finish_event(Event("turn_finished", {"reason": "cancelled"}))
            except (ValueError, OSError, ToolError, KeyError, TypeError) as exc:
                self._finish_event(
                    Event(
                        "error",
                        {
                            "message": "The action could not access local files. Check disk access."
                            if isinstance(exc, OSError)
                            else str(exc)
                        },
                    )
                )
            except Exception:
                self._finish_event(
                    Event(
                        "error", {"message": "The action failed. Check the server log for details."}
                    )
                )
                import logging

                logging.getLogger(__name__).exception("GUI action failed")
            finally:
                for future, _ in list(self.pending.values()):
                    if not future.done():
                        future.cancel()
                try:
                    self.agent.save()
                except Exception:
                    self._finish_event(
                        Event(
                            "error",
                            {
                                "message": "Session state could not be saved. Check disk access "
                                "before continuing; this action may not survive a restart."
                            },
                        )
                    )
                completion = self.verification["completion"]
                if completion == "running":
                    completion = "action_finished"
                background_running = any(
                    not job["task"].done()
                    for session in self.service.sessions.values()
                    if session.root == self.root
                    for job in session.agent.tools.jobs.jobs.values()
                )
                try:
                    receipt_task = asyncio.create_task(
                        asyncio.to_thread(
                            recorder.finish,
                            self.agent.tools.shell_evidence[check_start:],
                            completion,
                            background_running=background_running,
                        )
                    )
                    try:
                        self.verification = await asyncio.shield(receipt_task)
                    except asyncio.CancelledError:
                        # A stop arriving during receipt cleanup must still finish
                        # the read-only diff work and persist its result.
                        self.verification = await receipt_task
                    self.verification["task_id"] = task_id
                    save_report(self.root, self.id, self.verification)
                except Exception:
                    self.verification = empty_report(completion=completion)
                    self.verification["detail"] = (
                        "Verification could not be completed or saved. Inspect the current "
                        "files and disk access before relying on this action's checks."
                    )
                    self._finish_event(Event("error", {"message": self.verification["detail"]}))
                    self.verification["completion"] = completion
                finally:
                    try:
                        state = self.service.workbench.finish(task_id, self.verification)
                        self._finish_event(
                            Event(
                                "workbench_updated",
                                {
                                    "task_id": task_id,
                                    "revision": state["revision"],
                                },
                            )
                        )
                    except (OSError, ValueError):
                        self._finish_event(
                            Event(
                                "workbench_warning",
                                {
                                    "message": "Task completion could not be saved. Review its "
                                    "state before resuming; commands never replay automatically.",
                                },
                            )
                        )
                    self.workbench_active = False
                    self.verification_recorder = None
                    self.task = None
                    self._finish_event(Event("idle"))

        self.task = asyncio.create_task(run())

    async def stop(self):
        if self.busy:
            runtime = getattr(self.service, "workbench_runtime", None)
            if runtime:
                identifier = next(
                    (key for key, value in runtime.tasks.items() if value is self.task), None
                )
                if identifier:
                    await runtime.cancel(identifier)
                    return
            task = self.task
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            if self.task is task:
                # A task cancelled before its first coroutine step never enters run()'s
                # finally block. It has executed nothing, but still needs a durable close.
                self.verification = empty_report(completion="cancelled")
                try:
                    save_report(self.root, self.id, self.verification)
                    if self.workbench_active:
                        self.service.workbench.finish(self.workbench_task_id, self.verification)
                finally:
                    self.workbench_active = False
                    self.verification_recorder = None
                    self.task = None
                    self._finish_event(Event("turn_finished", {"reason": "cancelled"}))
                    self._finish_event(Event("idle"))

    async def close(self):
        await self.stop()
        try:
            await self.agent.tools.close()
        finally:
            self.journal.close()


class Service:
    def __init__(self, root, *, factory=create_adapter, **config):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Workspace must be a directory.")
        self.factory = factory
        self.workbench = Workbench(self.root)
        self.workbench.recover()
        from smok.connections import ExternalConnections

        self.connections = ExternalConnections(self.root)
        self.config = Configuration(self.root, **config)
        self.sessions = {}
        self.operation_lock = asyncio.Lock()
        self.updating = False
        self.view_sequence = 0
        self.branch_path = state_path(self.root, "gui-branches.json")
        self.branches = Configuration.read(self.branch_path)
        self.trash = SessionTrash(self.root)
        self.history_cache = {}

    def root_for(self, identifier):
        branch = self.branches.get(identifier)
        if branch:
            if (
                not isinstance(branch, str)
                or len(branch) != 32
                or any(c not in "0123456789abcdef" for c in branch)
            ):
                raise ValueError("Invalid branch mapping.")
            return state_path(self.root, "branches", branch)
        return self.root

    def require_idle(self, root=None):
        self.require_available()
        if any(s.busy and (root is None or s.root == root) for s in self.sessions.values()):
            raise ValueError("Wait for the active action or stop it first.")

    async def refresh_session_context(self, session):
        """Refresh discovery between actions; never replace a model during an active turn."""
        self.require_idle(session.root)
        catalog = getattr(self, "model_catalog", None)
        if catalog is not None:
            await catalog.view()
        current = session.agent.config
        resolved = self.config.resolve(current.name)
        if (current.adapter, current.base_url, current.api_key_env) != (
            resolved.adapter,
            resolved.base_url,
            resolved.api_key_env,
        ):
            return  # Endpoint changes still go through the settings transaction.
        session.agent.model.config = resolved
        if session.team.primary.name == resolved.name:
            session.team.primary = resolved
        if session.team.active_config.name == resolved.name:
            session.team.active_config = resolved

    def is_project_branch(self, root):
        return Path(root).resolve().parent == self.root / ".smok" / "branches"

    def project_settings(self, root):
        settings = ProjectSettings(root)
        if self.is_project_branch(root):
            from smok.python_runtime import inherit_runtime

            inherit_runtime(settings, ProjectSettings(self.root))
        return settings

    def require_no_background_jobs(self):
        # A completed chat action can leave a workspace-writing process running.
        # Keep this separate from require_idle so users can still stop those jobs.
        if any(
            not job["task"].done()
            for session in self.sessions.values()
            for job in session.agent.tools.jobs.jobs.values()
        ):
            raise ValueError("Stop background processes before starting a connected agent run.")

    def require_available(self):
        if self.updating:
            raise ValueError("Wait for the settings update to finish.")
        if self.connections.busy:
            raise ValueError("Wait for the connected agent run or stop it in Connections first.")

    def open(self, *, resume=None, state=None, root=None, model=None):
        self.require_available()
        if resume and self.trash.contains(resume):
            raise ValueError("Restore this chat from Trash before resuming it.")
        if resume in self.sessions:
            return self.sessions[resume]
        if len(self.sessions) >= 12:
            raise ValueError("Close a session before opening more than 12.")
        session = Session(
            self,
            root or (self.root_for(resume) if resume else self.root),
            resume=resume,
            state=state,
            model=model,
        )
        self.sessions[session.id] = session
        return session

    async def update_settings(self, value):
        async with self.operation_lock:
            self.require_idle()
            self.updating = True
            try:
                plan = self.config.prepare_update(value)
                staged = plan["configuration"]
                replacements = []
                # Validate and construct every replacement before writes or live changes.
                for session in tuple(self.sessions.values()):
                    if session.root != self.root:
                        continue
                    settings = ProjectSettings(session.root, data=plan["settings"])
                    extensions = Extensions(session.agent.tools.workspace, settings)
                    languages = LanguageServers(session.agent.tools.workspace, settings.lsp_servers)
                    model = staged.resolve(session.agent.config.name)
                    primary = staged.resolve(session.team.primary.name)
                    adapter = self.factory(model)
                    permission = (
                        settings.permission_mode
                        if "permissions" in value
                        and settings.permission_mode != session.agent.tools.settings.permission_mode
                        else session.agent.policy.mode
                    )
                    replacements.append(
                        (
                            session,
                            settings,
                            extensions,
                            languages,
                            model,
                            primary,
                            adapter,
                            permission,
                        )
                    )
                # Connections can be reopened after a failed update; durable configuration
                # and every session's selected settings remain unchanged until commit.
                for session, *_ in replacements:
                    await session.agent.tools.extensions.close()
                    await session.agent.tools.languages.close()
                self.config.commit_update(plan)
                for (
                    session,
                    settings,
                    extensions,
                    languages,
                    model,
                    primary,
                    adapter,
                    permission,
                ) in replacements:
                    agent = session.agent
                    extensions.generation = agent.tools.extensions.generation + 1
                    agent.tools.settings, agent.tools.sandbox = settings, settings.sandbox
                    agent.tools.extensions, agent.tools.languages = extensions, languages
                    agent.policy = PermissionPolicy(settings, mode=permission)
                    agent.model = adapter
                    session.team.primary, session.team.active_config = primary, model
                return self.config.view()
            finally:
                self.updating = False

    async def update_python_environment(self, enabled):
        from smok.python_runtime import disable, enable, inherit_runtime

        async with self.operation_lock:
            self.require_idle()
            if any(
                not job["task"].done()
                for session in self.sessions.values()
                for job in session.agent.tools.jobs.jobs.values()
            ):
                raise ValueError("Stop background processes before changing project Python.")
            self.updating = True

            async def change():
                result = (
                    await enable(self.root)
                    if enabled
                    else await asyncio.to_thread(disable, self.root)
                )
                updated = ProjectSettings(self.root)
                for session in self.sessions.values():
                    if session.root == self.root or self.is_project_branch(session.root):
                        current = session.agent.tools.settings
                        inherit_runtime(current, updated)
                        current.data["python_environment"] = updated.python_environment
                return result

            # A cancelled request cannot abandon a disk-writing worker and let a second
            # mutation race its late commit. Finish this bounded transaction and live
            # refresh before releasing the project guard.
            task = asyncio.create_task(change())
            cancelled = False
            try:
                while not task.done():
                    try:
                        await asyncio.shield(task)
                    except asyncio.CancelledError:
                        cancelled = True
                result = task.result()
                if cancelled:
                    raise asyncio.CancelledError
                return result
            finally:
                self.updating = False

    def verification(self, identifier):
        if identifier in self.sessions:
            session = self.sessions[identifier]
            running = any(
                not job["task"].done()
                for item in self.sessions.values()
                if item.root == session.root
                for job in item.agent.tools.jobs.jobs.values()
            )
            return {
                **refresh_attribution(
                    session.root,
                    session.verification,
                    background_running=running or session.busy,
                    settings=self.project_settings(session.root),
                ),
                "busy": session.busy,
            }
        # Validate ownership/existence before loading the persisted action receipt.
        self.view(identifier)
        root = self.root_for(identifier)
        return {
            **refresh_attribution(
                root, load_report(root, identifier), settings=self.project_settings(root)
            ),
            "busy": False,
        }

    async def migrate_credentials(self, revision=None):
        async with self.operation_lock:
            self.require_idle()
            if revision is not None and revision != self.config.revision():
                raise ValueError("Settings changed. Reopen Settings before migrating credentials.")
            self.updating = True
            try:
                return await checkpoint_operation(self.config.migrate_credentials)
            finally:
                self.updating = False

    def owned(self, identifier):
        if identifier not in self.sessions:
            raise ValueError("This session is watch-only. Resume it to make changes.")
        return self.sessions[identifier]

    def view(self, identifier):
        if identifier in self.sessions:
            return self.sessions[identifier].view()
        root = self.root_for(identifier)
        history = journal_view(root, identifier)
        context = next(
            (e["data"] for e in reversed(history["events"]) if e["type"] == "context_usage"), {}
        )
        return {
            **history,
            "workspace": str(root),
            "owned": False,
            "busy": False,
            "pending": [],
            "checkpoints": Checkpoints(root).list(),
            "context": context,
            "team": {},
            "jobs": {},
        }

    def listing(self, *, trashed=False):
        hidden = self.trash.read()
        paths = list(state_path(self.root, "sessions").glob("*.jsonl"))
        for identifier in self.branches:
            try:
                paths.append(
                    state_path(self.root_for(identifier), "sessions", identifier + ".jsonl")
                )
            except (OSError, ValueError):
                continue
        candidates = []
        for path in paths:
            if not re.fullmatch(ID_PATTERN, path.stem) or (path.stem in hidden) != trashed:
                continue
            try:
                if not path.is_symlink():
                    candidates.append((path.stat().st_mtime_ns, path))
            except OSError:
                continue
        rows = []
        for _, path in sorted(candidates, key=lambda item: item[0], reverse=True):
            identifier = path.stem
            try:
                info = path.stat()
                stamp = (info.st_ino, info.st_size, info.st_mtime_ns)
                cached = self.history_cache.get(identifier)
                if cached and cached[0] == stamp:
                    projection = cached[1]
                else:
                    projection = session_projection(self.root_for(identifier), identifier)
                    self.history_cache[identifier] = (stamp, projection)
                session = self.sessions.get(identifier)
                rows.append(
                    {
                        **projection,
                        "owned": session is not None,
                        "busy": bool(session and session.busy),
                        "branch": identifier in self.branches,
                        "trashed": trashed,
                        "trashed_at": hidden.get(identifier),
                    }
                )
            except (OSError, ValueError):
                continue
            if len(rows) == 100:
                break
        if len(self.history_cache) > 300:
            self.history_cache = {row["id"]: self.history_cache[row["id"]] for row in rows}
        return rows

    async def trash_session(self, identifier):
        self.require_available()
        root = self.root_for(identifier)
        await asyncio.to_thread(session_projection, root, identifier)
        session = self.sessions.get(identifier)
        if session:
            if session.busy or session.pending:
                raise ValueError("Stop this chat's active turn before moving it to Trash.")
            if any(not job["task"].done() for job in session.agent.tools.jobs.jobs.values()):
                raise ValueError("Stop this chat's background processes before moving it to Trash.")
            # Persist visibility while our journal lock still excludes other writers.
            result = self.trash.set(identifier, True)
            try:
                await session.close()
            finally:
                self.sessions.pop(identifier, None)
            return result
        with inactive_journal(root, identifier):
            return self.trash.set(identifier, True)

    def restore_session(self, identifier):
        self.require_available()
        root = self.root_for(identifier)
        with inactive_journal(root, identifier):
            session_projection(root, identifier)
            return self.trash.set(identifier, False)

    async def branch(self, identifier, checkpoint):
        source = self.owned(identifier)
        self.require_idle(source.root)
        view = await asyncio.to_thread(
            journal_view, source.root, identifier, checkpoint=checkpoint, private=True
        )
        if not view["state"]:
            raise ValueError("This session has no saved state at that checkpoint.")
        key = uuid4().hex
        root = state_path(self.root, "branches", key)
        await checkpoint_operation(lambda: source.agent.checkpoints.branch_to(checkpoint, root))
        write_json(state_path(root, "settings.json"), ProjectSettings(source.root).data)
        state = {**view["state"], "last_checkpoint": None}
        session = self.open(root=root, state=state)
        session.title = f"Branch · {source.title}"
        session.emit(
            Event(
                "branch_created",
                {"source": identifier, "checkpoint": checkpoint, "title": session.title},
            )
        )
        self.branches[session.id] = key
        write_json(self.branch_path, self.branches)
        return session

    async def close(self):
        await self.connections.close()
        for session in self.sessions.values():
            with contextlib.suppress(OSError, ValueError):
                await session.close()
        self.workbench.close()
