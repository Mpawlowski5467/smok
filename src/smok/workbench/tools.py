"""Model proposals can add local records, never answer decisions or approve checks."""

import json

from smok.types import ToolSpec


def _schema(properties, required):
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


TEXT = {"type": "string", "minLength": 1, "maxLength": 4000}
SPECS = [
    ToolSpec(
        "ask_project_decision",
        "Record a consequential unresolved choice for the user in the project workbench. "
        "Give concrete options and a reason. This does not answer it or grant permissions. "
        "Do independent work or explain the blocker while awaiting a recorded resolution.",
        _schema(
            {
                "title": TEXT,
                "reason": TEXT,
                "options": {
                    "type": "array",
                    "minItems": 2,
                    "maxItems": 12,
                    "uniqueItems": True,
                    "items": {"type": "string", "minLength": 1, "maxLength": 2000},
                },
            },
            ["title", "options", "reason"],
        ),
    ),
    ToolSpec(
        "record_outcome",
        "Propose a behavior outcome group linking a user-visible result to relative files "
        "and explicit checks. These links are model proposals, not proof that checks passed.",
        _schema(
            {
                "title": TEXT,
                "paths": {
                    "type": "array",
                    "maxItems": 100,
                    "items": {"type": "string", "minLength": 1, "maxLength": 1000},
                },
                "checks": {"type": "array", "maxItems": 30, "items": TEXT},
            },
            ["title", "paths", "checks"],
        ),
    ),
]


def execute(workbench, task_id, name, arguments):
    operation, collection = {
        "ask_project_decision": ("add_decision", "decisions"),
        "record_outcome": ("add_outcome", "outcomes"),
    }[name]
    data = {**arguments, "source": "model"}
    if task_id:
        data["task_id"] = task_id
    state = workbench.mutate(operation, data)
    return json.dumps(
        {
            "record": state[collection][-1],
            "revision": state["revision"],
            "notice": "Recorded a proposal. No decision was resolved, no check was "
            "executed, and no approval was granted.",
        }
    )
