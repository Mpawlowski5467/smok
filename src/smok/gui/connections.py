"""Authenticated connection setup and bounded native-agent runs for the local GUI."""

import hashlib
import json
import os
from dataclasses import asdict
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from smok.connections.errors import NativeConnectionError
from smok.gui.authorization import OpenRouterAuthorization, SaveDeferred, open_browser
from smok.models.profiles import resolve_model
from smok.models.providers import discover_models, provider_catalog


class ConnectionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProviderProbe(ConnectionBody):
    api_key: SecretStr | None = None
    base_url: str | None = Field(default=None, max_length=2000)


class ProviderConnect(ProviderProbe):
    revision: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=200)
    make_default: bool = False


class ProviderAuthorize(ConnectionBody):
    method: Literal["account", "api_key"] = "account"


class NativeRun(ConnectionBody):
    provider: Literal["codex", "claude-code"]
    prompt: str = Field(min_length=1, max_length=16_000)
    model: str | None = Field(default=None, max_length=200)
    permission: Literal["read-only", "workspace-write"] = "read-only"
    seconds: int = Field(default=300, ge=10, le=900)
    allow_api_billing: bool = False


class NativeApproval(ConnectionBody):
    approval_id: str = Field(min_length=1, max_length=200)
    decision: Literal["accept", "decline"]


def attach_connections(app: FastAPI, service):
    run_ids = []
    opened_logins = {}
    oauth_revision = None
    oauth_credentials = None  # credential_state() belonging to oauth_revision.
    oauth_waited = False  # A created key is being held until Smok is idle.

    def busy():
        try:
            service.require_idle()
        except ValueError:
            return True
        return False

    def credential_state():
        # What the settings revision covers, minus project settings: a running chat
        # turn may itself change those (for example by remembering an approval).
        config = service.config
        values = [config.read(config.path), config.saved_keys(), config.credentials.manifest()]
        return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()

    async def save_oauth_key(key):
        nonlocal oauth_revision, oauth_credentials, oauth_waited
        if oauth_waited and busy():
            raise SaveDeferred  # Retried every second: read nothing while Smok is busy.
        # A settings change while the browser was open needs a fresh authorization.
        # Do not overwrite a key/settings edit made in another window.
        current = service.config.revision()
        if current != oauth_revision:
            # The one exception: a chat action that keeps, or kept, this key waiting
            # may have changed project settings. Credential and connection edits
            # still need a fresh authorization.
            if not (oauth_waited or busy()) or credential_state() != oauth_credentials:
                raise ValueError("Settings changed during authorization. Try again.")
            oauth_revision = current
        try:
            service.require_idle()
            settings = await service.migrate_credentials(oauth_revision)
            oauth_revision, oauth_credentials = settings["revision"], credential_state()
            await service.update_settings(
                {
                    "revision": oauth_revision,
                    "secrets": {"OPENROUTER_API_KEY": key},
                }
            )
        except ValueError as exc:
            # A chat action started while the browser was open, or while this waited
            # its turn. The key already exists at the provider, so losing it would
            # orphan it: the authorization keeps it in memory and retries when idle.
            if not busy() or service.config.revision() != oauth_revision:
                raise
            oauth_waited = True
            raise SaveDeferred from exc

    oauth = OpenRouterAuthorization(save_oauth_key)
    app.state.provider_authorization = oauth

    def login_snapshots():
        snapshots = getattr(service.connections, "login_snapshots", None)
        return [
            marked_login(view) for view in (snapshots() if snapshots else [])
        ] + oauth.snapshots()

    def marked_login(view):
        return {**view, "opened": view.get("opened", False) or view.get("id") in opened_logins}

    def remember_opened(identifier):
        opened_logins[identifier] = True
        while len(opened_logins) > 20:
            opened_logins.pop(next(iter(opened_logins)))

    async def begin_native(provider):
        if oauth.busy:
            raise ValueError("Finish or cancel the current sign-in first.")
        result = await native_request(service.connections.login(provider))
        identifier = result.get("id")
        if (
            result.get("url")
            and result.get("status") == "waiting"
            and identifier not in opened_logins
        ):
            result["opened"] = await open_browser(result["url"])
            if result["opened"]:
                remember_opened(identifier)
            # Sign-in can finish while the OS is opening the page.
            result = service.connections.login_status(identifier)
        return marked_login(result)

    async def native_request(request):
        try:
            return await request
        except (OSError, TimeoutError) as exc:
            raise NativeConnectionError(
                "The native connection could not finish. Check the official CLI and try again."
            ) from exc

    def selected_provider(identifier):
        return (
            next((row for row in provider_catalog() if row["id"] == identifier), None)
            or _unknown_provider()
        )

    def provider_config(identifier, body, model="_discovery"):
        row = selected_provider(identifier)
        endpoint = body.base_url.strip() if body.base_url else None
        if endpoint and identifier not in {"custom", "local", "ollama"}:
            raise ValueError("Use the Custom provider for an alternative API endpoint.")
        if identifier == "custom" and not endpoint:
            raise ValueError("Enter the endpoint for your custom provider.")
        if not model.strip() or any(ord(char) < 32 for char in model):
            raise ValueError("Enter a valid model identifier.")
        options = (
            {
                "config_path": service.config.config_path,
                "overrides": {"models": service.config.data.get("profiles", {})},
                "tuned": True,
            }
            if model != "_discovery"
            else {}
        )
        config = resolve_model(f"{identifier}/{model.strip()}", base_url=endpoint, **options)
        if service.config.base_url and config.base_url != service.config.base_url.rstrip("/"):
            raise ValueError(
                "The launch --base-url option overrides this connection's endpoint. "
                "Restart Smok without that override, or use Custom with the same endpoint."
            )
        if config.api_key_env != row["api_key_env"] or (
            identifier not in {"custom", "local", "ollama"}
            and config.base_url != row["base_url"].rstrip("/")
        ):
            raise ValueError(
                "An environment or model setting overrides this provider's displayed connection. "
                "Use Custom for another endpoint, or review the overrides "
                "in Settings and your shell."
            )
        key = body.api_key.get_secret_value() if body.api_key is not None else None
        if key is not None:
            service.config.validate_keys({config.api_key_env: key})
        else:
            key = service.config.saved_keys().get(config.api_key_env, os.getenv(config.api_key_env))
        return row, config, key

    @app.get("/api/connections")
    async def connections():
        settings = service.config.view()
        configured = {item["name"]: item["configured"] for item in settings["secrets"]}
        providers = []
        for row in provider_catalog():
            if row["id"] in {"local", "ollama"}:
                try:
                    row["base_url"] = resolve_model(f"{row['id']}/_discovery").base_url
                except ValueError:
                    row["note"] += " The shell's endpoint override is invalid; review it first."
            providers.append({**row, "configured": configured.get(row["api_key_env"], False)})
        return {
            "providers": providers,
            "settings": settings,
            "runs": [service.connections.snapshot(identifier) for identifier in run_ids],
            "logins": login_snapshots(),
        }

    @app.post("/api/connections/providers/{provider}/authorize")
    async def authorize_provider(provider: str, body: ProviderAuthorize):
        nonlocal oauth_revision, oauth_credentials, oauth_waited
        row = selected_provider(provider)
        async with service.operation_lock:
            service.require_idle()
            if body.method == "account" and row["native_provider"]:
                result = await begin_native(row["native_provider"])
                return {
                    "kind": "native",
                    "provider": provider,
                    "native_provider": row["native_provider"],
                    "login": result,
                    "url": result.get("url"),
                    "opened": result.get("opened", False),
                    "message": result["message"],
                }
            if body.method == "account" and provider == "openrouter":
                if getattr(service.connections, "login_busy", False):
                    raise ValueError("Finish or cancel the current sign-in first.")
                provider_config(provider, ProviderProbe())
                if not oauth.busy:
                    status = service.config.credentials.status()
                    if not status["available"]:
                        raise ValueError(
                            "OpenRouter sign-in needs an available OS credential store. "
                            "Enable secure credentials in Settings or use an API key."
                        )
                    oauth_revision = service.config.revision()
                    oauth_credentials, oauth_waited = credential_state(), False
                result = await oauth.start()
                return {
                    "kind": "oauth",
                    "provider": provider,
                    "login": result,
                    "url": result.get("url"),
                    "opened": result["opened"],
                    "message": result["message"],
                }
            url = row["console_url"]
            if not url:
                return {
                    "kind": "local",
                    "provider": provider,
                    "url": None,
                    "opened": False,
                    "message": "Configure your server endpoint and model below.",
                }
            opened = await open_browser(url)
            return {
                "kind": "api_key",
                "provider": provider,
                "url": url,
                "opened": opened,
                "message": "Sign in to the provider console, create an API key, "
                "then paste it below. "
                "Opening the console does not connect Smok automatically.",
            }

    @app.get("/api/connections/logins/{identifier}")
    async def login_status(identifier: str):
        if identifier.startswith("oauth-"):
            return oauth.snapshot(identifier)
        return marked_login(service.connections.login_status(identifier))

    @app.post("/api/connections/logins/{identifier}/cancel")
    async def cancel_login(identifier: str):
        if identifier.startswith("oauth-"):
            return await oauth.cancel(identifier)
        return await native_request(service.connections.cancel_login(identifier))

    @app.post("/api/connections/logins/{identifier}/open")
    async def reopen_login(identifier: str):
        if identifier.startswith("oauth-"):
            return await oauth.reopen(identifier)
        view = service.connections.login_status(identifier)
        if view["status"] != "waiting" or not view.get("url"):
            raise ValueError("Start a new sign-in attempt in the official CLI first.")
        opened = await open_browser(view["url"])
        if opened:
            remember_opened(identifier)
        return {**service.connections.login_status(identifier), "opened": opened}

    @app.post("/api/connections/providers/{provider}/models")
    async def provider_models(provider: str, body: ProviderProbe):
        _, config, key = provider_config(provider, body)
        return await discover_models(config, key)

    @app.post("/api/connections/providers/{provider}/connect")
    async def connect_provider(provider: str, body: ProviderConnect):
        _, config, key = provider_config(provider, body, body.model)
        if config.key_required and not key:
            raise ValueError(f"Add {config.api_key_env} before connecting this provider.")
        current = service.config.view()
        # Discovery facts and connection identity are runtime state, not user
        # profile settings. Persist the chosen auto/manual policy only.
        profile = {
            name: value
            for name, value in asdict(config).items()
            if name not in {"name", "model", "context_limits", "context_identity"}
        }
        profiles = {**current["profiles"], config.name: profile}
        saved = resolve_model(
            config.name,
            config_path=service.config.config_path,
            overrides={"models": profiles},
            base_url=service.config.base_url,
        )
        if saved.base_url != config.base_url:
            raise ValueError(
                "An environment variable would override the endpoint you entered. "
                "Remove that override or connect through Custom."
            )
        changes = {
            "revision": body.revision,
            "profiles": profiles,
            "hidden_models": [name for name in current["hidden_models"] if name != config.name],
        }
        if body.api_key is not None:
            changes["secrets"] = {config.api_key_env: key}
        if body.make_default:
            changes["default_model"] = config.name
        return {
            "settings": await service.update_settings(changes),
            "model": config.name,
            "verified": False,
            "message": "Connection saved. Model availability and tool use require a live check.",
        }

    @app.post("/api/connections/native/status")
    async def native_status():
        result = await service.connections.status()
        return {
            **result,
            "logins": [marked_login(view) for view in result.get("logins", [])] + oauth.snapshots(),
        }

    @app.post("/api/connections/native/{provider}/models")
    async def native_models(provider: str):
        return await native_request(service.connections.models(provider))

    @app.post("/api/connections/native/{provider}/login")
    async def native_login(provider: str):
        async with service.operation_lock:
            service.require_idle()
            return await begin_native(provider)

    @app.post("/api/connections/runs", status_code=202)
    async def start_native(body: NativeRun):
        async with service.operation_lock:
            service.require_idle()
            service.require_no_background_jobs()
            result = await native_request(service.connections.start(**body.model_dump()))
            run_ids.append(result["id"])
            del run_ids[:-20]
            return result

    @app.get("/api/connections/runs/{identifier}")
    async def native_run(identifier: str):
        return service.connections.snapshot(identifier)

    @app.post("/api/connections/runs/{identifier}/cancel")
    async def cancel_native(identifier: str):
        return await native_request(service.connections.cancel(identifier))

    @app.post("/api/connections/runs/{identifier}/approvals")
    async def approve_native(identifier: str, body: NativeApproval):
        return await native_request(
            service.connections.approve(identifier, body.approval_id, body.decision)
        )


def _unknown_provider():
    raise ValueError("Choose a supported provider or Custom.")
