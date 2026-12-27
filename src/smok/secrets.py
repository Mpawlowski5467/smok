"""Provider credentials stay out of processes the model or a project can start."""

import os
from functools import cache
from importlib.resources import files

_protected: set[str] = set()
# First value seen before Smok injected a saved key; None means it was absent.
_originals: dict[str, str | None] = {}


@cache
def _bundled():
    import yaml

    # This runs once per process, on its first command or Git call, which can sit inside
    # a turn's time limit. PyYAML's C parser takes about a hundredth of the time of the
    # pure-Python one; both are safe loaders.
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    text = files("smok.models").joinpath("profiles.yaml").read_text()
    data = yaml.load(text, Loader=loader) or {}
    names = {
        profile.get("api_key_env")
        for group in ("providers", "models")
        for profile in (data.get(group) or {}).values()
        if isinstance(profile, dict)
    }
    return frozenset(name for name in names if isinstance(name, str) and name)


def secret_file(name):
    """Whether one part of a path is the usual name of a file or folder that holds secrets."""
    name = name.casefold()
    return (
        name.startswith(".env")
        or name in {".ssh", ".aws", ".gnupg", "credentials.json"}
        or name.endswith((".pem", ".key", ".p12", ".pfx"))
    )


def protect(*names):
    """Register environment variable names that hold model-provider credentials."""
    _protected.update(name for name in names if isinstance(name, str) and name)


def protected_names():
    return _bundled() | _protected | {"SMOK_API_KEY", "ANTHROPIC_AUTH_TOKEN"}


def injected(name):
    """Record the pre-injection value once, before a saved key replaces it."""
    protect(name)
    _originals.setdefault(name, os.environ.get(name))


def child_environment(base=None):
    """Environment for model-issued commands, hooks, jobs, and language servers."""
    names = protected_names()
    source = os.environ if base is None else base
    return {key: value for key, value in source.items() if key not in names}


def launch_environment():
    """This process's environment as it was before any saved key was injected."""
    environment = dict(os.environ)
    for name, value in _originals.items():
        if value is None:
            environment.pop(name, None)
        else:
            environment[name] = value
    return environment
