"""What waits for the person's approval, in every task of this server.

A page that nobody looks at stops asking for news, so the server tells it. The desktop app
is told the same, because its pages cannot send notifications.
"""

import asyncio
import json
import time

from pydantic import BaseModel, ConfigDict, Field

from smok.state import write_json

APPROVAL_SECONDS = 600
# Said once more when this much is left, since Smok then goes on without what it asked for.
LAST_CALL_SECONDS = 120
LAST_CALL = (
    " Without an answer in two minutes, Smok goes on without it, and asks nothing more until "
    "you are back."
)
MAX_REQUESTS = 20
# The desktop app reads lines of at most 16 KB.
MAX_LINE = 15_000
AGENTS = {"codex": "Codex", "claude-code": "Claude Code"}


class Choice(BaseModel):
    """Whether this person wants notifications, in every project. None: not asked yet."""

    model_config = ConfigDict(extra="forbid")
    on: bool | None = Field(default=None, strict=True)


def choice_path(app):
    return app.state.projects.registry.path.with_name("notifications.json")


def choice(path):
    try:
        return Choice.model_validate(json.loads(path.read_text(encoding="utf-8"))).on
    except (OSError, ValueError):
        return None


def short(text, limit=90):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def question(data):
    """The request in a few words. Never the command, which could show on a locked screen."""
    arguments = data.get("arguments") or {}
    if data.get("name") == "oracle":
        return "Ask another model for a second opinion?"
    if data.get("diff"):
        verb = "Create" if str(data["diff"]).startswith("--- /dev/null") else "Change"
        return f"{verb} {short(data.get('path') or 'a file')}?"
    if isinstance(arguments.get("command"), str):
        if data.get("name") == "start_process":
            return "Start a command in the background?"
        return "Run a command?"
    return f"Allow {short(data.get('name') or 'an action')}?"


def other_app_requests(service):
    """Codex and Claude Code ask through their own runs, not through the task."""
    runtime = getattr(service, "workbench_runtime", None)
    for identifier in tuple(runtime.tasks) if runtime else ():
        run = runtime.runs.get(identifier) or {}
        native = service.connections.runs.get(run.get("native_id"))
        for approval in tuple(native.approvals.values()) if native else ():
            yield run.get("session_id"), run.get("engine"), approval


def waiting(service):
    """Each open request, in the words of a notification."""
    now, rows = time.monotonic(), []

    def add(identifier, session, asked, soon):
        task = short(session.title) if session.title != "New session" else "New task"
        rows.append(
            {
                "id": identifier,
                "session_id": session.id,
                "title": "Smok needs your answer soon" if soon else "Smok needs your answer",
                "body": asked + (LAST_CALL if soon else "") + f"\n{task} · {service.root.name}",
                "soon": soon,
            }
        )

    for session in tuple(service.sessions.values()):
        for key, (_, data) in tuple(session.pending.items()):
            left = session.deadlines.get(key, now + APPROVAL_SECONDS) - now
            add(key, session, question(data), left <= LAST_CALL_SECONDS)
    for owner, engine, approval in other_app_requests(service):
        if session := service.sessions.get(owner):
            name = AGENTS.get(engine, "another app")
            what = "run a command" if approval.get("command") else "do something"
            add(approval["id"], session, f"Let {name} {what}?", False)
    return rows[:MAX_REQUESTS]


def for_page(service):
    """What every open page of the project hears, whichever task it shows."""
    return {
        "requests": waiting(service),
        # Smok has stopped waiting for answers. A page says when it sees a person again.
        "unattended": any(session.unattended for session in tuple(service.sessions.values())),
    }


async def tell_desktop(service, host, path, interval=1):
    """Pass every change on to the desktop app, for as long as the server runs."""
    known = []
    while True:
        rows = waiting(service)
        if rows and choice(path) is False:
            rows = []
        while len(json.dumps(rows)) > MAX_LINE:
            rows.pop()
        if rows != known:
            known = rows
            host.tell("attention", requests=rows)
        await asyncio.sleep(interval)


def attach_attention(app):
    @app.post("/api/here")
    async def here():
        app.state.service.person_is_here()
        return {"here": True}

    @app.put("/api/notifications")
    async def choose(body: Choice):
        write_json(choice_path(app), {"on": body.on})
        return {"on": body.on}
