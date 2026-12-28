"""Session ownership, background turns, reconnectable event delivery, and approvals."""

import asyncio
import contextlib
import json
import re
import threading
import time
from collections import deque
from contextlib import aclosing
from pathlib import Path
from uuid import uuid4

from smok.checkpoints import Checkpoints
from smok.evidence import file_signature
from smok.extensions.runtime import Extensions
from smok.extensions.workflows import connect_mcp, run_extension, run_review
from smok.gui.attention import APPROVAL_SECONDS, other_app_requests
from smok.gui.config import Configuration
from smok.gui.history import (
    SessionTrash,
    append_event,
    asked,
    inactive_journal,
    journal_view,
    session_projection,
    task_name,
)
from smok.gui.lookup import search_sessions
from smok.gui.task_state import needs_signature, receipt_facts, task_state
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
from smok.permissions import PermissionPolicy, TurnedDown, Unanswered
from smok.required_checks import validate_checks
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

MAX_STEPS = 100  # that the page lets a person set for one message
PREVIEW_FORMAT = 3  # Change it with what a saved preview of a task holds.


def same_services(current, updated):
    """Whether two settings start the same MCP servers, web access and language servers."""
    policy = {"permissions", "allow_rules", "sandbox"}
    return all(
        current.data.get(key) == updated.data.get(key)
        for key in (set(current.data) | set(updated.data)) - policy
    )


class Session:
    def __init__(self, service, root, *, resume=None, state=None, model=None):
        self.service, self.root = service, root
        self.journal = Journal(root, resume=resume)
        self.id = self.journal.id
        self.events = deque(maxlen=400)
        self.last_event = 0
        self.listeners = set()
        self.pending = {}
        # Until when each of them waits for an answer.
        self.deadlines = {}
        # A request ran out of time, and nobody has done anything in a page since.
        self.unattended = False
        self.task = None
        self.title = "New session"
        self.verification = empty_report()
        self.verification_recorder = None
        self.workbench_task_id = None
        self.workbench_active = False
        self.workbench_tracking_error = False
        self._previews = None
        try:
            self.verification = load_report(root, self.id)
            saved = state or self.journal.loaded
            config = service.config.resolve(model or (saved or {}).get("model"))
            settings = service.project_settings(root)
            registry = ToolRegistry(Workspace(root), settings=settings)
            registry.workbench = service.workbench
            registry.workbench_task = lambda: self.workbench_task_id
            registry.background_running = lambda: service.background_running(root)
            self.agent = Agent(
                service.factory(config),
                registry,
                approver=self.approve,
                policy=PermissionPolicy(settings),
                checkpoints=Checkpoints(root),
                journal=self.journal,
                budget=RunBudget(for_task=True),
            )
            if saved:
                self.agent.restore(saved)
                # The terminal has no upper limit, and the page could not save such a number.
                self.agent.max_iterations = min(self.agent.max_iterations, MAX_STEPS)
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
        self.last_event += 1
        if self.title == "New session":
            if event.type == "turn_started":
                self.title = task_name(event.data.get("prompt"))
            elif event.type == "council_started":
                self.title = task_name(asked(event.data.get("task")))
        if event.type == "turn_finished":
            self.verification["completion"] = event.data.get("reason")
        elif event.type == "error":
            self.verification["completion"] = "error"
        # A full view says up to which number it has the events, so that a page does not add
        # those again that were still in its queue when the view was made.
        packet = {**event.to_dict(), "number": self.last_event}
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
        if self.unattended:
            # Every request of a message would wait as long once more for someone who is away.
            return Unanswered(asked=False)
        key = uuid4().hex
        future = asyncio.get_running_loop().create_future()
        data = {
            **prepared.permission_data(),
            "asks_again": self.agent.policy.asks_again(prepared),
            "request_id": key,
            "backend": self.agent.tools.sandbox.backend,
            "image": self.agent.tools.sandbox.image,
        }
        if prepared.write:
            data.update(diff=prepared.write.diff[:100_000], path=prepared.write.path)
            try:
                # Lets the interface offer per-change acceptance; numbered as in the diff.
                data["hunks"] = self.agent.tools.workspace.hunk_count(prepared.write)
            except (ToolError, OSError, UnicodeError):
                data["hunks"] = 0
        self.deadlines[key] = time.monotonic() + APPROVAL_SECONDS
        self.pending[key] = (future, data)
        self.emit(Event("approval_pending", data))
        try:
            # Survives browser disconnects/reconnects; never grants on timeout or disconnect.
            async with asyncio.timeout(APPROVAL_SECONDS):
                return await future
        except TimeoutError:
            self.unattended = True
            return Unanswered()
        finally:
            self.pending.pop(key, None)
            self.deadlines.pop(key, None)
            self.emit(Event("approval_closed", {"request_id": key}))

    def decide(self, key, decision, hunks=None, reason=None):
        entry = self.pending.get(key)
        if not entry or entry[0].done():
            raise ValueError("This approval is no longer pending.")
        reason = (reason or "").strip()
        if reason and decision != "deny":
            raise ValueError("Only a refusal can say what to do instead.")
        if decision == "partial":
            total = entry[1].get("hunks", 0)
            if (
                not hunks
                or len(set(hunks)) != len(hunks)
                or any(type(i) is not int or not 0 <= i < total for i in hunks)
            ):
                raise ValueError("Choose one or more of the listed changes.")
            entry[0].set_result({"hunks": sorted(hunks)})
            return
        if decision == "deny":
            entry[0].set_result(TurnedDown(reason))
            return
        entry[0].set_result({"allow": True, "always": "always"}[decision])

    def invalidate_previews(self):
        """Settings, pins, or an action changed what the next request would cost."""
        self._previews = None

    def previews(self):
        """Context and per-model cost previews for the status panel.

        Each open socket asks about three times a second. Re-estimating the whole
        conversation for every profile on each of those stalled streaming, so the
        result is reused while the conversation is unchanged, for at most two seconds.
        """
        agent = self.agent
        key = (len(agent.messages), agent.turn_requests, agent.model.name, agent.tools.mode)
        now = time.monotonic()
        if self._previews and self._previews[0] == key and now - self._previews[1] < 2:
            return self._previews[2]
        value = (
            agent.context_report(),
            [agent.cost_preview(m) for m in self.service.config.profiles()],
        )
        self._previews = (key, now, value)
        return value

    def view(self, *, metadata=False):
        """Full snapshot, or (metadata=True) the same without events and messages."""
        agent = self.agent
        self.service.view_sequence += 1
        context, estimates = self.previews()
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
            "state": agent.state(messages=not metadata),
            **({} if metadata else {"events": list(self.events), "last_event": self.last_event}),
            "pending": [p[1] for p in self.pending.values()],
            "context": agent.last_context if self.busy and agent.last_context else context,
            "checkpoints": self.service.checkpoint_rows(self.root),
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
            "estimates": estimates,
        }

    async def consume(self, stream):
        async with aclosing(stream) as events:
            async for event in events:
                self.emit(event)

    def validate_prompt(self, data):
        prompt = data.get("prompt")
        if not isinstance(prompt, str) or not 0 < len(prompt.strip()) <= 100_000:
            raise ValueError("Enter a prompt of at most 100,000 characters.")
        if set(data) - {"prompt", "images", "required_checks"}:
            raise ValueError("Unknown prompt field.")
        if validate_checks(data.get("required_checks", [])) and self.agent.tools.read_only:
            raise ValueError("Required checks need Build mode.")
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
            await self.consume(
                agent.run(
                    data["prompt"], images=images, required_checks=data.get("required_checks")
                )
            )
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
            # As in the terminal: what a person asks helpers for is a user turn of its own.
            agent.budget.start_turn()
            model = None
            if action == "oracle":
                # Only a person chooses this. The tool the model calls has no such field.
                data = dict(data)
                model = data.pop("model", None)
            if model:
                self.team.chosen["oracle"] = self.team.resolve(model).name
            try:
                result = await self.team.action(agent, action, data)
            finally:
                self.team.chosen.pop("oracle", None)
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
                    Event(
                        "checkpoint_restored",
                        {
                            "id": record["id"],
                            "restored": record["restored_from"],
                            "paths": record["changes"],
                            **(
                                {"unrestorable": record["unrestorable"]}
                                if record.get("unrestorable")
                                else {}
                            ),
                        },
                    )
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
        before = self.verification
        recorder = VerificationRecorder(
            self.root, action, after=before, writes=self.agent.tools.mode == "build"
        )
        task_id = self.service.workbench.start(self.id, action, data)
        try:
            # Replace the previous receipt before accepting another action. A
            # crash or final write failure must not present old checks as latest.
            save_report(
                self.root,
                self.id,
                empty_report(completion="interrupted_or_running", after=before),
            )
        except (OSError, ValueError) as exc:
            self.service.workbench.finish(task_id, {"completion": "error"})
            raise ValueError(
                "Could not record the new action. Check disk access before retrying."
            ) from exc
        self.verification_recorder = recorder
        self.verification = empty_report(completion="running", after=before)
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
                            # A missing or mistyped field would otherwise show as a bare
                            # name such as 'task'.
                            else "The action's fields were incomplete or invalid. "
                            "Check its inputs and try again."
                            if isinstance(exc, (KeyError, TypeError))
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
                background_running = self.service.background_running(self.root)
                try:
                    receipt_task = asyncio.create_task(
                        asyncio.to_thread(
                            recorder.finish,
                            self.agent.tools.shell_evidence[check_start:],
                            completion,
                            background_running=background_running,
                            settings=self.agent.tools.execution_settings(),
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
                    self.verification = empty_report(completion=completion, after=before)
                    self.verification["detail"] = (
                        "The result could not be completed or saved. Look at the files, and make "
                        "sure the disk can be written to, before you rely on it."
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
                    # The files may have changed, so the list has to compare them again.
                    self.service.signatures = {}
                    self.invalidate_previews()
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
                self.verification = empty_report(completion="cancelled", after=self.verification)
                try:
                    save_report(self.root, self.id, self.verification)
                    if self.workbench_active:
                        self.service.workbench.finish(self.workbench_task_id, self.verification)
                finally:
                    self.workbench_active = False
                    self.verification_recorder = None
                    self.task = None
                    self.invalidate_previews()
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
        self.sessions = {}
        self.workbench = Workbench(
            self.root, background_running=lambda: self.background_running(self.root)
        )
        self.workbench.recover()
        from smok.connections import ExternalConnections

        self.connections = ExternalConnections(self.root)
        self.config = Configuration(self.root, **config)
        self.operation_lock = asyncio.Lock()
        self.updating = False
        self.closed = False
        self.view_sequence = 0
        self.branch_path = state_path(self.root, "gui-branches.json")
        self.branches = Configuration.read(self.branch_path)
        self.trash = SessionTrash(self.root)
        self.history_cache = {}
        self.receipt_cache = {}
        self.signatures = {}
        # Folders whose files a commit is being made of right now.
        self.committing = set()
        # Listings run in worker threads; this guards the cache they share.
        self.listing_lock = threading.Lock()
        self.checkpoint_cache = {}

    def checkpoint_rows(self, root):
        """Checkpoint list, re-read only when its history file changes."""
        try:
            info = state_path(root, "checkpoints", "history.json").stat()
            stamp = (info.st_ino, info.st_size, info.st_mtime_ns)
        except OSError:
            stamp = None
        cached = self.checkpoint_cache.get(root)
        if cached and cached[0] == stamp:
            return cached[1]
        rows = Checkpoints(root).list()
        self.checkpoint_cache[root] = (stamp, rows)
        return rows

    def root_for(self, identifier, branches=None):
        branch = (self.branches if branches is None else branches).get(identifier)
        if branch:
            if (
                not isinstance(branch, str)
                or len(branch) != 32
                or any(c not in "0123456789abcdef" for c in branch)
            ):
                raise ValueError("Invalid branch mapping.")
            return state_path(self.root, "branches", branch)
        return self.root

    def person_is_here(self):
        """Someone did something in a page, so their answers are worth waiting for again."""
        for session in self.sessions.values():
            session.unattended = False

    def require_idle(self, root=None):
        self.require_available()
        if any(s.busy and (root is None or s.root == root) for s in self.sessions.values()):
            raise ValueError("Wait for the active action or stop it first.")
        if self.committing if root is None else root in self.committing:
            raise ValueError("Git is making a commit of these files. Try again in a moment.")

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
        session.invalidate_previews()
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
            raise ValueError("Wait for the connected agent run or stop it in Settings first.")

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
                    tools = session.agent.tools
                    if "secrets" not in value and same_services(tools.settings, settings):
                        # Connected servers stay connected when an unrelated setting changes.
                        extensions, languages = tools.extensions, tools.languages
                    else:
                        extensions = Extensions(tools.workspace, settings)
                        languages = LanguageServers(tools.workspace, settings.lsp_servers)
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
                for session, _, extensions, *_ in replacements:
                    if extensions is not session.agent.tools.extensions:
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
                    if extensions is not agent.tools.extensions:
                        extensions.generation = agent.tools.extensions.generation + 1
                    agent.tools.settings, agent.tools.sandbox = settings, settings.sandbox
                    agent.tools.extensions, agent.tools.languages = extensions, languages
                    agent.policy = PermissionPolicy(settings, mode=permission)
                    agent.model = adapter
                    session.team.primary, session.team.active_config = primary, model
                for session in self.sessions.values():
                    session.invalidate_previews()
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

    def background_running(self, root):
        return any(
            not job["task"].done()
            for session in self.sessions.values()
            if session.root == root
            for job in session.agent.tools.jobs.jobs.values()
        )

    def verification(self, identifier):
        return self._verification_plan(identifier)()

    async def verification_async(self, identifier):
        """Read live state on the event loop; hash and read files in a worker thread."""
        return await asyncio.to_thread(self._verification_plan(identifier))

    def _verification_plan(self, identifier):
        if identifier in self.sessions:
            session = self.sessions[identifier]
            running = self.background_running(session.root)
            root, report, busy = session.root, session.verification, session.busy

            def owned():
                return {
                    **refresh_attribution(
                        root,
                        report,
                        background_running=running or busy,
                        settings=self.project_settings(root),
                    ),
                    "busy": busy,
                }

            return owned
        root = self.root_for(identifier)
        running = self.background_running(root)

        def watched():
            # Validate ownership/existence before loading the persisted action receipt.
            self.unowned_view(root, identifier)
            return {
                **refresh_attribution(
                    root,
                    load_report(root, identifier),
                    settings=self.project_settings(root),
                    background_running=running,
                ),
                "busy": False,
            }

        return watched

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
        return self.unowned_view(self.root_for(identifier), identifier)

    @staticmethod
    def unowned_view(root, identifier):
        """A watch-only session read from disk; touches no live state, so it may run
        in a worker thread."""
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
        return self._listing(self._listing_state(), trashed)

    async def listing_async(self, *, trashed=False):
        """Snapshot live state on the event loop, then scan journals in a worker thread.

        The scan used to read the session and branch tables directly from the thread
        while the loop changed them, which could fail mid-iteration.
        """
        return await asyncio.to_thread(self._listing, self._listing_state(), trashed)

    def _listing_state(self):
        waiting = {key for key, session in self.sessions.items() if session.pending}
        waiting.update(session for session, _, _ in other_app_requests(self))
        return (
            dict(self.branches),
            {key: s.busy for key, s in self.sessions.items()},
            waiting,
        )

    def _listing(self, state, trashed):
        with self.listing_lock:
            return self._scan_sessions(*state, trashed)

    def _open_questions(self):
        """Sessions in which Smok wrote down a question that has no answer yet."""
        try:
            state = self.workbench.snapshot()
        except (OSError, ValueError):
            return set()
        owners = {task["id"]: task.get("session_id") for task in state["tasks"]}
        return {
            owners.get(item.get("task_id"))
            for item in state["decisions"]
            if item.get("source") == "model" and not item.get("resolution")
        }

    def _receipt_facts(self, root, identifier):
        try:
            info = state_path(root, "gui", "verification", identifier + ".json").stat()
            stamp = (info.st_ino, info.st_size, info.st_mtime_ns)
        except OSError:
            stamp = None
        cached = self.receipt_cache.get(identifier)
        if not cached or cached[0] != stamp:
            cached = self.receipt_cache[identifier] = (stamp, receipt_facts(root, identifier))
        return cached[1]

    def restore_changes(self, identifier, checkpoint):
        """What going back to a checkpoint would change; reads only saved history."""
        return Checkpoints(self.root_for(identifier)).restore_changes(checkpoint)

    def _signature(self, root):
        """The files as they are now, read again at most twice a minute for the list."""
        known = self.signatures
        saved = known.get(root)
        if not saved or time.monotonic() - saved[0] > 30:
            value = file_signature(root, self.project_settings(root)).get("signature")
            # An action that ended meanwhile started a new set; this belongs to the old one.
            saved = known[root] = (time.monotonic(), value)
        return saved[1]

    @staticmethod
    def _saved_projection(path, stamp):
        """A sidebar preview saved by an earlier run, valid only for the same journal
        bytes. Without it, the first listing after every start re-read each journal."""
        try:
            sidecar = path.with_suffix(".preview.json")
            if sidecar.is_symlink() or sidecar.stat().st_size > 64_000:
                return None
            saved = json.loads(sidecar.read_text())
            if saved.get("stamp") != list(stamp) or not isinstance(saved.get("row"), dict):
                return None
            if saved.get("format") != PREVIEW_FORMAT:
                return None  # written by a version that made these rows differently
            return saved["row"] if saved["row"].get("id") == path.stem else None
        except (OSError, ValueError, AttributeError):
            return None

    @staticmethod
    def _save_projection(path, stamp, projection):
        try:
            write_json(
                path.with_suffix(".preview.json"),
                {"format": PREVIEW_FORMAT, "stamp": list(stamp), "row": projection},
            )
        except OSError:
            pass  # a read-only folder still lists; it just re-reads next time

    def _session_paths(self, branches):
        paths = [(self.root, p) for p in state_path(self.root, "sessions").glob("*.jsonl")]
        for identifier in branches:
            try:
                root = self.root_for(identifier, branches)
                paths.append((root, state_path(root, "sessions", identifier + ".jsonl")))
            except (OSError, ValueError):
                continue
        return paths

    async def search(self, query, limit=30):
        """Text search over this project's chats, excluding Trash."""
        branches = dict(self.branches)

        def scan():
            hidden = self.trash.read()
            candidates = [
                item for item in self._session_paths(branches) if item[1].stem not in hidden
            ]
            return search_sessions(candidates, query, limit)

        return await asyncio.to_thread(scan)

    async def history(self, identifier, limit):
        """A longer window of one chat's events than the live snapshot keeps."""
        root = self.sessions[identifier].root if identifier in self.sessions else None
        root = root or self.root_for(identifier)
        limit = max(400, min(int(limit), 6000))
        view = await asyncio.to_thread(journal_view, root, identifier, window=limit)
        return {
            "id": identifier,
            "events": view["events"],
            "limit": limit,
            "more": view["truncated_events"] and len(view["events"]) >= limit,
        }

    def _scan_sessions(self, branches, sessions, waiting, trashed):
        hidden = self.trash.read()
        questions = set() if trashed else self._open_questions()
        paths = [path for _, path in self._session_paths(branches)]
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
                    projection = self._saved_projection(path, stamp)
                    if projection is None:
                        projection = session_projection(
                            self.root_for(identifier, branches), identifier
                        )
                        self._save_projection(path, stamp, projection)
                    self.history_cache[identifier] = (stamp, projection)
                if projection.get("worker") and identifier not in sessions:
                    continue  # kept on disk and reachable by ID, but not listed as a chat
                root = self.root_for(identifier, branches)
                facts = self._receipt_facts(root, identifier)
                rows.append(
                    {
                        **projection,
                        "owned": identifier in sessions,
                        "busy": sessions.get(identifier, False),
                        "state": task_state(
                            projection,
                            facts,
                            self._signature(root) if needs_signature(facts) else None,
                            waiting=identifier in waiting,
                            busy=sessions.get(identifier, False),
                            question=identifier in questions,
                        ),
                        "branch": identifier in branches,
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
            self.receipt_cache = {row["id"]: self.receipt_cache[row["id"]] for row in rows}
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
        session.title = task_name(f"Branch · {source.title}")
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
        """Idempotent, and one failing resource never leaves the others open."""
        if self.closed:
            return
        self.closed = True
        failure = None
        try:
            await self.connections.close()
        except Exception as exc:  # noqa: BLE001 - sessions and jobs must still be closed
            failure = exc
        for session in tuple(self.sessions.values()):
            try:
                await session.close()
            except (OSError, ValueError):
                pass
            except Exception as exc:  # noqa: BLE001 - keep closing the remaining sessions
                failure = failure or exc
        try:
            self.workbench.close()
        except Exception as exc:  # noqa: BLE001
            failure = failure or exc
        if failure is not None:
            raise failure
