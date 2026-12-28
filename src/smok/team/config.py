"""Opt-in model routes and bounded teamwork configuration."""

from dataclasses import dataclass, field

ROLES = {"explore", "plan", "edit", "review", "oracle"}
READ_TOOLS = frozenset({"read_file", "list_dir", "grep", "glob", "repo_map", "read_output"})
EDIT_TOOLS = READ_TOOLS | {"write_file", "edit_file", "run_shell", "write_todos"}
# Settings of features that Smok no longer has. A project file may still hold them, and
# they must not stop Smok from starting, so they are left out and named once instead.
REMOVED = ("shadow_model", "ladder", "stall_threshold", "remote_runners")


def removed_settings(data):
    """The removed settings that a project file still sets to something."""
    return [key for key in REMOVED if data.get(key)] if isinstance(data, dict) else []


@dataclass(frozen=True)
class TeamConfig:
    routes: dict = field(default_factory=dict)
    max_workers: int = 3
    worker_iterations: int = 8
    max_requests: int = 48
    timeout_seconds: int = 600

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict):
            raise ValueError("Invalid team settings.")
        values = {key: value for key, value in data.items() if key not in REMOVED}
        if set(values) - cls.__dataclass_fields__.keys():
            raise ValueError("Invalid team settings.")
        routes = values.get("routes", {})
        if (
            not isinstance(routes, dict)
            or set(routes) - ROLES
            or any(not isinstance(v, str) or not v for v in routes.values())
        ):
            raise ValueError("Team routes map explore, plan, edit, review, or oracle to models.")
        for key, maximum in {
            "max_workers": 3,
            "worker_iterations": 40,
            "max_requests": 500,
            "timeout_seconds": 1800,
        }.items():
            value = values.get(key, getattr(cls(), key))
            if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= maximum:
                raise ValueError(f"team.{key} must be an integer from 1 to {maximum}.")
        return cls(**values)
