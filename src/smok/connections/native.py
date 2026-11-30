"""Supported official-CLI control surfaces, without OAuth token handling.

Protocol references (checked 2026-11-28):
https://learn.chatgpt.com/docs/app-server
https://learn.chatgpt.com/docs/config-file/config-reference
https://code.claude.com/docs/en/cli-reference
https://code.claude.com/docs/en/headless
"""

import asyncio
import hashlib
import json
import os
import re
import stat
import time
from pathlib import Path

from smok.process import capture

from .errors import NativeConnectionError
from .transport import Rpc, native_environment

CODEX_CONFIG = {
    "model_provider": "openai",
    "approvals_reviewer": "user",
    "features.apps": False,
    "features.browser_use": False,
    "features.browser_use_external": False,
    "features.in_app_browser": False,
    "features.computer_use": False,
    "features.plugins": False,
    "features.remote_plugin": False,
    "features.hooks": False,
    "features.codex_hooks": False,
    "features.multi_agent": False,
    "features.goals": False,
    "features.shell_snapshot": False,
    "features.skill_mcp_dependency_install": False,
    "web_search": "disabled",
    "notify": [],
    "sandbox_workspace_write.network_access": False,
}

# A model turn makes many requests. Each one used to repeat the CLI/account
# inspection (three extra processes); a verified success is reused briefly instead.
PREFLIGHT_TTL_SECONDS = 60.0
PREFLIGHT_ENTRIES = 8
_preflights = {}


def preflight_key(program, provider, *, allow_api_billing=False):
    """Fingerprint one installed CLI build plus the options its inspection depends on.

    Uses blocking stat calls: run it in a worker thread. Returns None when the
    executable cannot be fingerprinted; such a CLI is inspected on every request.
    """
    try:
        path = os.path.realpath(program[0])
        info = os.stat(path)
    except (OSError, IndexError, TypeError, ValueError):
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    homes = tuple(
        os.environ.get(name)
        for name in ("HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME")
    )
    settings = None
    if provider == "codex":
        # The remembered MCP overrides come from this file: an edit must be read again.
        home = os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")
        try:
            edited = os.stat(os.path.join(home, "config.toml"))
            settings = (edited.st_mtime_ns, edited.st_size)
        except OSError:
            pass
    return (
        provider,
        bool(allow_api_billing),
        tuple(program),
        path,
        info.st_mtime_ns,
        info.st_size,
        homes,
        settings,
    )


def recent_preflight(key):
    """Facts from a verified inspection of exactly this CLI, while they are fresh."""
    entry = _preflights.get(key) if key is not None else None
    if entry is None:
        return None
    stored, facts = entry
    if not 0 <= time.monotonic() - stored < PREFLIGHT_TTL_SECONDS:
        del _preflights[key]
        return None
    return facts


def remember_preflight(key, facts):
    """Store a fully verified success. Failures are never remembered."""
    if key is None:
        return
    _preflights.pop(key, None)
    _preflights[key] = (time.monotonic(), facts)
    while len(_preflights) > PREFLIGHT_ENTRIES:
        _preflights.pop(next(iter(_preflights)))


def forget_preflight(provider=None):
    """Make the next request inspect the CLI and account again."""
    for key in [key for key in _preflights if provider is None or key[0] == provider]:
        del _preflights[key]


async def ignore_requests(rpc, message):
    if "id" in message:
        await rpc.lines.send(
            {
                "id": message["id"],
                "error": {
                    "code": -32601,
                    "message": "This local client does not support that request.",
                },
            }
        )


async def codex_open(
    program, root, handler=ignore_requests, *, allow_api_billing=False, extra=None
):
    config = {**CODEX_CONFIG, **(extra or {})}
    argv = [*program, "app-server", "--listen", "stdio://"]
    for key, value in config.items():
        argv += ["-c", f"{key}={json.dumps(value)}"]
    return await Rpc.open(argv, root, handler, allow_api_billing=allow_api_billing)


def _context_identity(provider, account):
    """Hash stable, reported account facts without exposing them to the GUI/cache."""
    fields = {}
    for target, names in {
        "email": ("email",),
        "account": ("accountId", "account_id", "accountUuid", "account_uuid"),
        "user": ("userId", "user_id", "userUuid", "user_uuid"),
        "organization": (
            "orgId",
            "org_id",
            "orgUuid",
            "organizationId",
            "organization_id",
            "organizationUuid",
        ),
        "plan": ("planType", "subscriptionType", "plan"),
        "provider": ("apiProvider",),
    }.items():
        for name in names:
            value = account.get(name)
            if (
                isinstance(value, str)
                and value.strip()
                and len(value) <= 1024
                and all(ord(char) >= 32 and ord(char) != 127 for char in value)
            ):
                fields[target] = value.strip().lower() if target == "email" else value.strip()
                break
    if not any(key in fields for key in ("email", "account", "user")):
        return None
    encoded = json.dumps([provider, fields], sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


async def codex_account(rpc):
    data = await rpc.call("account/read", {"refreshToken": False})
    account = data.get("account")
    account = account if isinstance(account, dict) else {}
    kind = account.get("type")
    auth = "subscription" if kind == "chatgpt" else "api" if kind == "apiKey" else "none"
    result = {"authenticated": auth != "none", "auth_kind": auth}
    identity = _context_identity("codex", account) if auth == "subscription" else None
    if identity:
        result["context_identity"] = identity
    return result


async def codex_disabled_mcp(rpc, root, *, require_disabled=False, complete_transports=False):
    data = await rpc.call("config/read", {"includeLayers": False, "cwd": str(root)})
    config = data.get("config")
    if not isinstance(config, dict):
        raise NativeConnectionError(
            "Codex could not report its configuration; no task was started."
        )
    servers = config.get("mcp_servers", {})
    if not isinstance(servers, dict) or len(servers) > 200:
        raise NativeConnectionError(
            "Codex MCP configuration is not supported by this local connection."
        )
    if require_disabled:
        if any(
            not isinstance(row, dict) or row.get("enabled") is not False for row in servers.values()
        ):
            raise NativeConnectionError(
                "Codex could not disable inherited MCP servers; no task was sent."
            )
        for key, expected in CODEX_CONFIG.items():
            value = config
            for part in key.split("."):
                value = value.get(part) if isinstance(value, dict) else None
            if value != expected:
                raise NativeConnectionError(
                    "Codex could not apply the required native task restrictions; no task was sent."
                )
    # The official CLI's dotted override parser does not support quoted key
    # segments. Refuse ambiguous names instead of accidentally enabling a server.
    if any(not re.fullmatch(r"[A-Za-z0-9_-]+", name) for name in servers):
        raise NativeConnectionError(
            "A configured Codex MCP name cannot be safely disabled. "
            "Use names containing only letters, numbers, underscores or hyphens."
        )
    overrides = {f"mcp_servers.{name}.enabled": False for name in servers}
    if complete_transports:
        for name, row in servers.items():
            command = row.get("command") if isinstance(row, dict) else None
            url = row.get("url") if isinstance(row, dict) else None
            if isinstance(command, str) and command and url is None:
                executable = Path("/usr/bin/false")
                if not await asyncio.to_thread(
                    lambda path=executable: path.is_file() and os.access(path, os.X_OK)
                ):
                    raise NativeConnectionError(
                        "Read-only Codex tasks require /usr/bin/false to disable native MCP."
                    )
                overrides[f"mcp_servers.{name}.command"] = str(executable)
            elif isinstance(url, str) and url and command is None:
                overrides[f"mcp_servers.{name}.url"] = "http://127.0.0.1:9"
            else:
                raise NativeConnectionError(
                    "A native MCP transport cannot be safely disabled for a read-only task."
                )
    return overrides


async def codex_models(rpc):
    from smok.models.context_limits import codex_context_limits

    config = (await rpc.call("config/read", {"includeLayers": False})).get("config")
    if not isinstance(config, dict):
        raise NativeConnectionError("Codex could not report its model catalog configuration.")
    customized = bool(config.get("model_catalog_json"))
    rows = []
    cursor = None
    for _ in range(10):
        params = {"limit": 100, "includeHidden": False, "modelProvider": "openai"}
        if cursor:
            params["cursor"] = cursor
        page = await rpc.call("model/list", params)
        data = page.get("data")
        if not isinstance(data, list) or len(data) > 100:
            raise NativeConnectionError("Codex returned an invalid model catalog.")
        for row in data:
            if not isinstance(row, dict):
                raise NativeConnectionError("Codex returned an invalid model entry.")
            identifier = row.get("model") or row.get("id")
            if isinstance(identifier, str) and len(identifier) <= 200:
                limits = codex_context_limits(row, source="Codex model/list")
                rows.append(
                    {
                        "id": identifier,
                        "label": str(row.get("displayName") or identifier)[:200],
                        "available": None,
                        "default": row.get("isDefault") is True and not customized,
                        "context_limits": limits,
                    }
                )
        next_cursor = page.get("nextCursor")
        if not next_cursor:
            return {
                "provider": "codex",
                "models": rows,
                "source": "custom-native" if customized else "native",
                "note": (
                    "Your Codex configuration supplies a custom model catalog. These models "
                    "may not be available through the OpenAI subscription connection. Choose "
                    "an OpenAI model or update the native catalog. Its custom default is not "
                    "used here; account access has not been tested."
                    if customized
                    else "Reported by the native OpenAI provider catalog; account access has "
                    "not been tested with a generation request."
                ),
            }
        if next_cursor == cursor or not isinstance(next_cursor, str):
            break
        cursor = next_cursor
    raise NativeConnectionError("Codex model list exceeded the pagination limit.")


async def codex_bundled_models(program, root):
    """Read the CLI's official catalog when a user's custom catalog shadows it.

    This read-only command neither changes configuration nor accesses native tokens.
    Bundled entries are choices, not proof of current account entitlement.
    """
    from smok.models.context_limits import codex_context_limits

    result = await capture(
        [*program, "debug", "models", "--bundled"],
        root,
        seconds=10,
        limit=4_000_000,
        env=native_environment(),
    )
    try:
        if result.code or result.timed_out or result.truncated:
            raise ValueError
        data = json.loads(result.output)
        entries = data.get("models") if isinstance(data, dict) else None
        if not isinstance(entries, list) or len(entries) > 2000:
            raise ValueError
        models, seen = [], set()
        for row in entries:
            if not isinstance(row, dict):
                raise ValueError
            identifier = row.get("slug")
            if row.get("visibility") != "list":
                continue
            if not isinstance(identifier, str) or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,199}", identifier
            ):
                raise ValueError
            if identifier in seen:
                continue
            seen.add(identifier)
            models.append(
                {
                    "id": identifier,
                    "label": str(row.get("display_name") or identifier)[:200],
                    "available": None,
                    "default": False,
                    "context_limits": codex_context_limits(row),
                    "priority": row.get("priority")
                    if type(row.get("priority")) is int and 0 <= row["priority"] <= 10000
                    else 10000,
                }
            )
        if not models:
            raise ValueError
        return {
            "provider": "codex",
            "models": models,
            "source": "bundled-native",
            "note": "Your custom Codex catalog is preserved. These OpenAI choices come from "
            "the installed official CLI's bundled catalog. Account availability has not been "
            "tested with a generation request; update Codex to refresh this fallback catalog.",
        }
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise NativeConnectionError(
            "Your custom Codex catalog overrides OpenAI model discovery. Update Codex to a "
            "version supporting 'codex debug models --bundled', or review its custom catalog."
        ) from exc


async def require_codex_readonly_exec(program, root):
    result = await capture(
        [*program, "exec", "--help"],
        root,
        seconds=10,
        limit=60_000,
        env=native_environment(),
    )
    required = (
        b"--ignore-rules",
        b"--ignore-user-config",
        b"--sandbox",
        b"--json",
        b"--ephemeral",
    )
    if (
        result.code
        or result.timed_out
        or result.truncated
        or any(flag not in result.output for flag in required)
    ):
        raise NativeConnectionError(
            "Update Codex: read-only tasks require exec with --ignore-rules and "
            "--ignore-user-config support."
        )


def codex_readonly_command(program, model, disabled_mcp):
    argv = [
        *program,
        "exec",
        "--ignore-rules",
        "--ignore-user-config",
        "--sandbox",
        "read-only",
        "--json",
        "--ephemeral",
        "--skip-git-repo-check",
        "--color",
        "never",
        "--model",
        model,
    ]
    for key, value in {**CODEX_CONFIG, **disabled_mcp, "approval_policy": "never"}.items():
        argv += ["-c", f"{key}={json.dumps(value)}"]
    return argv


def claude_base(program):
    # --bare intentionally is NOT used: it disables the user's subscription login.
    return [
        *program,
        "--safe-mode",
        "--restricted",
        "--setting-sources",
        "",
        "--strict-mcp-config",
        "--mcp-config",
        '{"mcpServers":{}}',
        "--settings",
        '{"disableAllHooks":true,"autoMemoryEnabled":false}',
    ]


async def claude_account(program, root, *, allow_api_billing=False):
    result = await capture(
        [*claude_base(program), "auth", "status", "--json"],
        root,
        seconds=15,
        limit=24_000,
        env=native_environment(allow_api_billing, "anthropic"),
    )
    if result.timed_out or result.truncated:
        raise NativeConnectionError(
            "Claude Code authentication status did not finish within its limit."
        )
    try:
        data = json.loads(result.output)
    except (ValueError, UnicodeError) as exc:
        raise NativeConnectionError(
            "Claude Code could not report authentication; update the official CLI."
        ) from exc
    if not isinstance(data, dict):
        raise NativeConnectionError("Claude Code returned invalid authentication status.")
    kind = data.get("authMethod")
    auth = (
        "subscription"
        if kind == "claude.ai"
        else "api"
        if kind in {"api_key", "api_key_helper", "third_party"}
        else "none"
        if kind == "none"
        else "unknown"
    )
    status = {
        "authenticated": (
            result.code == 0
            and auth not in {"none", "unknown"}
            and data.get("loggedIn") is not False
        ),
        "auth_kind": auth,
    }
    identity = (
        _context_identity("claude-code", data)
        if status["authenticated"] and auth == "subscription"
        else None
    )
    if identity:
        status["context_identity"] = identity
    return status


def claude_models():
    return {
        "provider": "claude-code",
        "models": [
            {"id": name, "label": name.title(), "available": None, "default": False}
            for name in ("sonnet", "opus", "haiku")
        ],
        "source": "aliases",
        "note": "CLI aliases; availability depends on your native account. "
        "Leave the model empty to use Claude Code's default.",
    }


def claude_command(program, permission, model):
    tools = "Read,Glob,Grep" + (",Edit,Write" if permission == "workspace-write" else "")
    argv = [
        *claude_base(program),
        "--print",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--no-session-persistence",
        "--no-chrome",
        "--disable-slash-commands",
        "--permission-mode",
        "dontAsk",
        "--permission-prompts",
        "none",
        "--tools",
        tools,
        "--allowedTools",
        tools,
        "--disallowedTools",
        "mcp__*",
    ]
    if model:
        argv += ["--model", model]
    return argv


async def inspect(program, root, *, claude=False):
    result = await capture(
        [*program, "--version"], root, seconds=10, limit=1000, env=native_environment()
    )
    if result.code or result.timed_out or result.truncated:
        raise NativeConnectionError("The native CLI could not report its version.")
    # A version is the only native diagnostic forwarded to connection status.
    version = result.output.decode(errors="replace").strip()
    if not re.fullmatch(r"[A-Za-z0-9 .()_+:/-]{1,100}", version):
        raise NativeConnectionError("The native CLI returned an unsupported version response.")
    if claude:
        help_result = await capture(
            [*program, "--help"], root, seconds=10, limit=60_000, env=native_environment()
        )
        if (
            help_result.code
            or help_result.timed_out
            or any(
                name not in help_result.output
                for name in (
                    b"--restricted",
                    b"--safe-mode",
                    b"--permission-prompts",
                    b"--strict-mcp-config",
                )
            )
        ):
            raise NativeConnectionError(
                "Update Claude Code: restricted/safe native runs are required."
            )
    return version
