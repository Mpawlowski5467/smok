"""A bounded, generation-free catalog for the main model picker.

Discovery is transient: selecting a model uses the same effective provider route
as Configuration.resolve. Models from a saved, different endpoint stay saved
profiles; their siblings are not assigned a misleading default endpoint.
"""

import asyncio
import copy
import hashlib
import ipaddress
import json
import os
import re
import time
from datetime import UTC, datetime
from urllib.parse import urlsplit, urlunsplit

import httpx

from smok.models.context_limits import ollama_context_limits
from smok.models.profiles import bundled_profiles, has_tuned_settings
from smok.models.providers import DiscoveryError, discover_models, provider_catalog
from smok.state import state_path, write_json

CACHE_SECONDS = 60
NATIVE_SECONDS = 15
LOCAL_SECONDS = 5
MAX_MODELS = 5000
MAX_OLLAMA_DETAILS = 32
MAX_LOCAL_BYTES = 8_000_000


def _loopback(url):
    hostname = urlsplit(url).hostname
    if hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname or "").is_loopback
    except ValueError:
        return False


def _identifier(value):
    return (
        isinstance(value, str)
        and bool(value.strip())
        and len(value) <= 512
        and not any(ord(char) < 32 for char in value)
    )


async def _ollama_request(client, config, path, *, model=None):
    parsed = urlsplit(config.base_url)
    prefix = parsed.path.rstrip("/").removesuffix("/v1")
    endpoint = urlunsplit((parsed.scheme, parsed.netloc, prefix + path, parsed.query, ""))
    options = {"json": {"model": model, "verbose": False}} if model is not None else {}
    async with client.stream("POST" if model is not None else "GET", endpoint, **options) as r:
        if r.status_code != 200:
            raise DiscoveryError("http", "Ollama could not report installed model metadata.")
        raw = bytearray()
        async for chunk in r.aiter_bytes():
            raw.extend(chunk)
            if len(raw) > MAX_LOCAL_BYTES:
                raise DiscoveryError("invalid", "Ollama metadata exceeded the size limit.")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Invalid Ollama metadata")
        return data


async def discover_ollama(config, key, *, transport=None):
    """List installed tags, then inspect capabilities without loading/generating.

    The /api/show request is a metadata read. Only a bounded set gets detailed
    inspection; all tags remain present, with unknown capabilities where necessary.
    """
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with httpx.AsyncClient(
        timeout=LOCAL_SECONDS,
        follow_redirects=False,
        trust_env=False,
        transport=transport,
        headers=headers,
    ) as client:
        try:
            async with asyncio.timeout(LOCAL_SECONDS):
                data = await _ollama_request(client, config, "/api/tags")
            entries = data.get("models")
            if not isinstance(entries, list):
                raise ValueError("Invalid installed model list")
            models = []
            seen = set()
            for entry in entries:
                identifier = entry.get("name") if isinstance(entry, dict) else None
                if not _identifier(identifier):
                    raise ValueError("Invalid installed model identifier")
                if identifier in seen:
                    continue
                seen.add(identifier)
                if len(models) >= 2000:
                    break
                cloud = bool(entry.get("remote_host") or entry.get("remote_model"))
                # Older Ollama versions omit remote metadata in /api/tags.
                cloud |= identifier.endswith(":cloud")
                models.append(
                    {"id": identifier, "cloud": cloud, "kind": "unknown", "selectable": True}
                )
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError) as exc:
            raise DiscoveryError(
                "connection", "Ollama is not reachable at its configured URL."
            ) from exc
        except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
            if isinstance(exc, DiscoveryError):
                raise
            raise DiscoveryError("invalid", "Ollama returned invalid model metadata.") from exc

        semaphore = asyncio.Semaphore(8)
        loaded = {}
        try:
            async with asyncio.timeout(2):
                running = await _ollama_request(client, config, "/api/ps")
            for row in running.get("models", [])[:2000]:
                if isinstance(row, dict):
                    for name in (row.get("name"), row.get("model")):
                        if _identifier(name):
                            loaded[name] = row
        except (
            httpx.HTTPError,
            TimeoutError,
            ValueError,
            TypeError,
            AttributeError,
            RecursionError,
        ):
            pass  # Installed tags and trained limits remain useful if /ps is unavailable.
        for row in models:
            row["context_limits"] = ollama_context_limits({}, loaded.get(row["id"]))

        async def details(row):
            async with semaphore:
                try:
                    async with asyncio.timeout(2):
                        detail = await _ollama_request(client, config, "/api/show", model=row["id"])
                    capabilities = detail.get("capabilities")
                    if isinstance(capabilities, list) and all(
                        isinstance(capability, str) for capability in capabilities
                    ):
                        row["vision"] = "vision" in capabilities
                        row["tools"] = "tools" in capabilities
                        if "completion" in capabilities:
                            row["kind"] = "chat"
                        elif "embedding" in capabilities:
                            row.update(kind="embedding", selectable=False)
                    if detail.get("remote_host") or detail.get("remote_model"):
                        row["cloud"] = True
                    row["context_limits"] = ollama_context_limits(detail, loaded.get(row["id"]))
                except (
                    httpx.HTTPError,
                    httpx.InvalidURL,
                    TimeoutError,
                    ValueError,
                    TypeError,
                    RecursionError,
                ):
                    # An unavailable metadata method must not hide an installed tag.
                    pass

        # The selected tag gets metadata even when a server has a large inventory.
        priority = sorted(models, key=lambda row: row["id"] != config.model)
        await asyncio.gather(*(details(row) for row in priority[:MAX_OLLAMA_DETAILS]))
        return {"models": models, "truncated": len(seen) > len(models)}


def load_readiness(path):
    try:
        if path.stat().st_size > 256_000:
            return {}
        value = json.loads(path.read_text())
        if not isinstance(value, dict) or value.get("version") != 1:
            return {}
        return {
            key: row
            for key, row in value.get("models", {}).items()
            if isinstance(key, str)
            and isinstance(row, dict)
            and row.get("status")
            in {"responded", "tools_tested", "failed", "unavailable", "unsupported"}
        }
    except (OSError, ValueError, AttributeError):
        return {}


def rank_defaults(rows):
    """Order the installed models a new project may start with, best first.

    The app and the CLI share this, so both start a project with the same model.
    """
    bundled = bundled_profiles()["default_model"]
    return sorted(
        (
            row
            for row in rows
            if row["source"] == "local"
            and row.get("available")
            and row.get("selectable", True)
            and row.get("kind") == "chat"
            and row.get("tools") is True
            and row.get("runtime", {}).get("status") not in {"unavailable", "unsupported"}
        ),
        key=lambda row: (
            row.get("runtime", {}).get("status") != "tools_tested",
            not has_tuned_settings(row["selector"]),
            row["selector"] != bundled,
            row["selector"].casefold(),
        ),
    )


async def choose_installed_model(config, *, base_url=None, transport=None):
    """Point an unconfigured project at an installed Ollama model.

    Returns None when the user already chose a default. Reads model metadata only:
    nothing is downloaded, generated, or saved, and hosted models are never chosen.
    """
    if config.has_explicit_default():
        return None
    effective = config.resolve("ollama/_discovery", base_url=base_url)
    key = config.saved_keys().get(effective.api_key_env, os.getenv(effective.api_key_env))
    choose = "choose a model with --model provider/model or SMOK_MODEL."
    try:
        discovered = await discover_ollama(effective, key, transport=transport)
    except DiscoveryError as exc:
        return {
            "selector": None,
            "reason": f"No model is selected. {exc} Start Ollama, or {choose}",
        }
    hidden = set(config.data.get("hidden_models", []))
    readiness = load_readiness(state_path(config.root, "model-readiness.json"))
    rows = []
    for item in discovered["models"]:
        selector = f"ollama/{item['id']}"
        if selector in hidden or len(selector) > 200:
            continue
        rows.append(
            {
                **item,
                "selector": selector,
                "source": "api" if item["cloud"] else "local",
                "available": True,
                "runtime": readiness.get(
                    ModelCatalog._runtime_key(config.resolve(selector, base_url=base_url)), {}
                ),
            }
        )
    ranked = rank_defaults(rows)
    if not ranked:
        return {
            "selector": None,
            "reason": "No model is selected, and Ollama has no installed model that supports "
            f"tools. Install one with `ollama pull`, or {choose}",
        }
    config.auto_model = ranked[0]["selector"]
    return {
        "selector": config.auto_model,
        "reason": "installed in Ollama"
        + (", with Smok's tested settings" if has_tuned_settings(config.auto_model) else ""),
    }


class ModelCatalog:
    def __init__(self, service):
        self.service = service
        self.lock = asyncio.Lock()
        self.cached = None
        self.cache_key = None
        self.expires = 0
        self.readiness_path = state_path(service.config.root, "model-readiness.json")
        self.readiness = load_readiness(self.readiness_path)
        self.turns = {}

    @staticmethod
    def _runtime_key(config):
        # Changing a route or tool profile must not inherit another route's check.
        return hashlib.sha256(
            json.dumps(
                [
                    config.name,
                    config.adapter,
                    config.base_url,
                    config.api_key_env,
                    config.tool_set,
                    config.prompt_style,
                    config.edit_format,
                ]
            ).encode()
        ).hexdigest()

    def record_event(self, config, event, *, session_id, source="chat"):
        """Record observed requests, without prompts, tool contents, or error secrets.

        Called for live main-chat events only. A successful tool result proves the
        transport exercised a Smok tool; it does not certify task correctness.
        """
        if event.data.get("worker"):
            return
        key = self._runtime_key(config)
        turn_key = (session_id, key)
        if event.type == "turn_started":
            self.turns[turn_key] = {"response": False, "tools": False}
            return
        if event.type not in {"text_delta", "tool_call", "tool_result", "error", "turn_finished"}:
            return
        turn = self.turns.setdefault(turn_key, {"response": False, "tools": False})
        if event.type in {"text_delta", "tool_call"}:
            turn["response"] = True
            return
        if event.type == "tool_result":
            turn["tools"] |= not event.data.get("is_error", False)
            return
        if event.type == "error":
            message = str(event.data.get("message", "")).lower()
            if any(
                part in message
                for part in (
                    "does not support tools",
                    "unsupported tool",
                    "unsupported native tool",
                )
            ):
                turn["failure"] = "unsupported"
            elif any(
                part in message
                for part in (
                    "404",
                    "not found",
                    "not available",
                    "not supported when using",
                    "do not have access",
                    "does not exist",
                )
            ):
                turn["failure"] = "unavailable"
            else:
                turn["failure"] = "failed"
            return
        reason = event.data.get("reason")
        self.turns.pop(turn_key, None)
        # A user stopping or exhausting their budget is not a model failure.
        if reason in {"cancelled", "budget_limit", "interrupted"}:
            return
        status = turn.get("failure")
        if not status:
            if reason != "complete":
                status = "failed"
            elif turn["tools"]:
                status = "tools_tested"
            elif turn["response"]:
                status = "responded"
            else:
                return
        now = datetime.now(UTC).isoformat()
        previous = self.readiness.get(key, {})
        row = {
            "status": status,
            "checked_at": now,
            "tools_tested_at": now if turn["tools"] else previous.get("tools_tested_at"),
            "source": source,
        }
        self.readiness[key] = row
        # Bound state and write only at the end of an actual turn.
        self.readiness = dict(list(self.readiness.items())[-500:])
        try:
            write_json(self.readiness_path, {"version": 1, "models": self.readiness})
        except (OSError, ValueError):
            pass  # Optional diagnostics must never interrupt the user's chat.

    def _render(self, result):
        result = copy.deepcopy(result)
        for row in result["models"]:
            try:
                config = self.service.config.resolve(row["selector"])
            except ValueError:
                continue  # Catalog entries beyond selector limits stay visible but disabled.
            row["runtime"] = copy.deepcopy(
                self.readiness.get(self._runtime_key(config), {"status": "untested"})
            )
            row["vision"] = config.vision
            row["context_limits"] = config.context_limits
        selection = self._default_selection(result["models"])
        if not self.service.config.has_explicit_default():
            self.service.config.auto_model = selection["selector"]
        result["default_selection"] = selection
        return result

    def _default_selection(self, rows):
        config = self.service.config
        if config.has_explicit_default():
            name = config.resolve().name
            row = next((row for row in rows if row["selector"] == name), {})
            return {
                "selector": name,
                "automatic": False,
                "available": row.get("available", False) and row.get("selectable", True),
                "reason": "Using your selected default model.",
            }
        candidates = rank_defaults(rows)
        return {
            "selector": candidates[0]["selector"] if candidates else None,
            "automatic": True,
            "available": bool(candidates),
            "reason": (
                "Selected an installed local model with advertised tool support. "
                "Previously exercised tools take priority, then models with settings "
                "tested by Smok, then model names alphabetically."
                if candidates
                else "Choose a model from the picker or connect an account to start chatting. "
                "No installed local model with confirmed tool support was found."
            ),
        }

    async def default_selection(self):
        result = await self.view()
        return result.get("default_selection") or self._default_selection(result["models"])

    def _key(self):
        config = self.service.config
        snapshots = getattr(self.service.connections, "login_snapshots", lambda: [])()
        variables = {
            name: os.getenv(name)
            for name in {
                *(row["api_key_env"] for row in provider_catalog()),
                "OLLAMA_BASE_URL",
                "SMOK_BASE_URL",
                "OPENAI_BASE_URL",
                "ANTHROPIC_BASE_URL",
            }
        }
        # Hash authentication state for invalidation; never return secret values.
        return hashlib.sha256(
            json.dumps(
                [config.revision(), variables, [(r.get("id"), r.get("status")) for r in snapshots]],
                sort_keys=True,
            ).encode()
        ).hexdigest()

    async def view(self, *, refresh=False):
        previous = self.cached
        async with self.lock:
            key = self._key()
            if (
                self.cached is not None
                and key == self.cache_key
                and time.monotonic() < self.expires
            ):
                if not refresh or self.cached is not previous:
                    return self._render(self.cached)
            result = await self._discover()
            self.cached = result
            # A settings/sign-in change while discovery was awaiting must trigger
            # another refresh, rather than certifying this older snapshot.
            self.cache_key = key
            self.expires = time.monotonic() + CACHE_SECONDS
            return self._render(result)

    async def _discover(self):
        config = self.service.config
        # Reload saved configuration and keys using the same boundary as Settings.
        settings = config.view()
        providers = {row["id"]: row for row in provider_catalog()}
        hidden = set(settings["hidden_models"])
        hidden.discard(settings["default_model"])
        saved = {row["name"]: row for row in settings["models"]}
        configured = {row["name"]: row for row in settings["all_models"]}
        rows = {}
        for model in saved.values():
            is_native = model["adapter"] == "native_cli"
            provider = (
                model["name"].split(":", 2)[1] if is_native else model["name"].partition("/")[0]
            )
            rows[model["name"]] = {
                "selector": model["name"],
                "name": model["name"],
                "model": model["model"],
                "label": model["model"],
                "provider": provider,
                "provider_label": ("OpenAI account" if provider == "codex" else "Anthropic account")
                if is_native
                else providers.get(provider, {}).get("label", provider),
                "engine": provider if is_native else "smok",
                "source": "native" if is_native else "saved",
                "available": False,
                "local": model["local"],
                "selectable": not is_native,
                "kind": "unknown",
                "availability": "unverified",
                "note": "Connect this subscription account in Connections."
                if is_native
                else "Saved profile; availability has not been confirmed.",
            }

        keys = config.saved_keys()
        capabilities = {}

        async def provider_source(provider, preset):
            source = {
                "id": provider,
                "label": preset["label"],
                "status": "disconnected",
                "count": 0,
            }
            source_rows = []
            try:
                effective = config.resolve(f"{provider}/_discovery")
                key = keys.get(effective.api_key_env, os.getenv(effective.api_key_env))
                if provider == "custom":
                    # There is no single durable default endpoint for saved custom profiles.
                    return source, source_rows
                if effective.key_required and not key:
                    return source, source_rows
                if effective.api_key_env != preset["api_key_env"] or (
                    provider not in {"local", "ollama"}
                    and effective.base_url != preset["base_url"].rstrip("/")
                ):
                    raise DiscoveryError(
                        "configuration",
                        "A provider endpoint or credential override needs review in Connections.",
                    )
                if provider in {"local", "ollama"} and not _loopback(effective.base_url):
                    raise DiscoveryError(
                        "configuration", "Automatic local discovery requires a loopback server URL."
                    )
                if provider == "ollama":
                    try:
                        from dataclasses import replace

                        current = config.resolve()
                        preferred = (
                            current.model if current.name.startswith("ollama/") else effective.model
                        )
                        discovered = await discover_ollama(replace(effective, model=preferred), key)
                    except DiscoveryError:
                        discovered = await discover_models(effective, key)
                else:
                    discovered = await discover_models(effective, key)
                for item in discovered["models"]:
                    identifier = item["id"]
                    selector = f"{provider}/{identifier}"
                    if selector in hidden:
                        continue
                    # Saved per-model endpoint overrides must never be replaced by
                    # availability from the default endpoint, nor selected incorrectly.
                    selected = configured.get(selector)
                    if selected and (
                        selected["base_url"] != effective.base_url
                        or selected["api_key_env"] != effective.api_key_env
                    ):
                        continue
                    cloud = item.get("cloud", False)
                    capabilities[selector] = {
                        "base_url": effective.base_url,
                        "api_key_env": effective.api_key_env,
                        "vision": item.get("vision"),
                        "tools": item.get("tools"),
                        "context_limits": item.get("context_limits", {}),
                    }
                    unsupported = item.get("kind") == "chat" and item.get("tools") is False
                    source_rows.append(
                        {
                            "selector": selector,
                            "name": selector,
                            "model": identifier,
                            "label": identifier,
                            "provider": provider,
                            "provider_label": "Ollama Cloud" if cloud else preset["label"],
                            "engine": "smok",
                            "source": "local" if effective.local and not cloud else "api",
                            "available": True,
                            "availability": "installed"
                            if effective.local and not cloud
                            else "listed",
                            "local": effective.local and not cloud,
                            "kind": item.get("kind", "unknown"),
                            "tools": item.get("tools"),
                            "selectable": item.get("selectable", True)
                            and not unsupported
                            and len(selector) <= 200,
                            "note": (
                                "Embedding model; unavailable for chat."
                                if item.get("kind") == "embedding"
                                else "This model does not advertise tool support, "
                                "which Smok coding chat requires."
                                if unsupported
                                else "Model identifier exceeds the chat selector limit."
                                if len(selector) > 200
                                else "Ollama cloud model; account access and cost depend on Ollama."
                                if cloud
                                else "Listed model; generation and tool support are untested."
                            ),
                        }
                    )
                source.update(
                    status="ready",
                    count=len(source_rows),
                    truncated=discovered.get("truncated", False),
                )
            except DiscoveryError as exc:
                source.update(
                    status="unavailable" if exc.kind == "connection" else "error", error=str(exc)
                )
            except (ValueError, OSError, TimeoutError):
                source.update(
                    status="error",
                    error="Model discovery could not inspect this connection. Review its settings.",
                )
            return source, source_rows

        async def native_sources():
            sources = []
            native_rows = []
            verified_providers = set()
            try:
                async with asyncio.timeout(NATIVE_SECONDS):
                    status = await self.service.connections.status()

                    async def one(account):
                        provider = account.get("id")
                        if provider not in {"codex", "claude-code"}:
                            return None
                        verified_providers.add(provider)
                        config.set_context_identity(
                            provider, account.get("context_identity"), account.get("version")
                        )
                        label = "OpenAI account" if provider == "codex" else "Anthropic account"
                        source = {
                            "id": f"native:{provider}",
                            "label": label,
                            "status": "disconnected",
                            "count": 0,
                        }
                        items = []
                        if not account.get("authenticated"):
                            if account.get("installed") and account.get("error"):
                                source["error"] = (
                                    "Native account not signed in. Open Connections to check it."
                                )
                            return source, items
                        try:
                            catalog = await self.service.connections.models(provider)
                            for rank, item in enumerate(catalog["models"]):
                                identifier = item.get("id")
                                if not isinstance(identifier, str) or not re.fullmatch(
                                    r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,199}", identifier
                                ):
                                    continue
                                selector = f"native:{provider}:{identifier}"
                                if selector in hidden:
                                    continue
                                subscription = account.get("auth_kind") == "subscription"
                                if len(selector) <= 200:
                                    effective = config.resolve(selector)
                                    capabilities[selector] = {
                                        "base_url": effective.base_url,
                                        "api_key_env": effective.api_key_env,
                                        "context_limits": item.get("context_limits", {}),
                                    }
                                items.append(
                                    {
                                        "selector": selector,
                                        "name": selector,
                                        "model": identifier,
                                        "label": str(item.get("label") or identifier)[:200],
                                        "provider": provider,
                                        "provider_label": label,
                                        "engine": provider,
                                        "source": "native",
                                        "available": True,
                                        "availability": "listed",
                                        "local": False,
                                        "selectable": subscription and len(selector) <= 200,
                                        "kind": "chat",
                                        "priority": 0
                                        if item.get("default") is True
                                        else item["priority"]
                                        if type(item.get("priority")) is int
                                        and 0 <= item["priority"] <= 10000
                                        else rank + 1,
                                        "auth_kind": account.get("auth_kind", "unknown"),
                                        "requires_api_billing": account.get("auth_kind")
                                        != "subscription",
                                        "note": (
                                            "Sign in with a subscription account, or use an "
                                            "API key connection for API billing."
                                        )
                                        if not subscription
                                        else "Model identifier exceeds the chat selector limit."
                                        if len(selector) > 200
                                        else catalog.get(
                                            "note",
                                            "Native account model; generation has not been tested.",
                                        ),
                                    }
                                )
                            source.update(
                                status="ready",
                                count=len(items),
                                note=catalog.get("note"),
                                catalog_source=catalog.get("source"),
                            )
                        except Exception:
                            source.update(
                                status="error",
                                error="The native account could not list models. "
                                "Refresh or check Connections.",
                            )
                        return source, items

                    for result in await asyncio.gather(
                        *(one(account) for account in status.get("connections", []))
                    ):
                        if result is not None:
                            source, items = result
                            sources.append(source)
                            native_rows.extend(items)
            except Exception:
                sources = [
                    {
                        "id": "native",
                        "label": "Account connections",
                        "status": "error",
                        "count": 0,
                        "error": "Account discovery could not finish within its bounded check. "
                        "Refresh or open Connections.",
                    }
                ]
            finally:
                for provider in {"codex", "claude-code"} - verified_providers:
                    config.set_context_identity(provider, None, None)
            return sources, native_rows

        # OpenAI API discovery is shared: the primary Responses route appears once.
        # Explicit saved Chat Completions profiles remain selectable above.
        calls = [
            provider_source(name, row) for name, row in providers.items() if name != "openai-chat"
        ]
        results = await asyncio.gather(*calls, native_sources())
        sources = []
        native_source_rows, native_models = results[-1]
        # Large API gateways must not crowd connected account models out of the
        # bounded picker. Saved profiles and native accounts have priority.
        for item in native_models:
            if len(rows) < MAX_MODELS:
                rows[item["selector"]] = item
        for source, items in results[:-1]:
            sources.append(source)
            for item in items:
                if len(rows) < MAX_MODELS or item["selector"] in rows:
                    rows[item["selector"]] = item
        sources.extend(native_source_rows)
        config.apply_discovered_capabilities(capabilities)
        # An authoritative, complete installed list distinguishes a missing model
        # from a server that is merely offline. Alternate saved routes stay unknown.
        ollama_source = next((source for source in sources if source["id"] == "ollama"), {})
        if ollama_source.get("status") == "ready" and not ollama_source.get("truncated"):
            effective = config.resolve("ollama/_discovery")
            for row in rows.values():
                if row["provider"] == "ollama" and row["source"] == "saved":
                    selected = config.resolve(row["selector"])
                    if (
                        selected.base_url == effective.base_url
                        and selected.api_key_env == effective.api_key_env
                    ):
                        row.update(
                            availability="missing",
                            selectable=False,
                            reason="This model is not installed in Ollama. Choose an installed "
                            "model or install it, then refresh.",
                        )
        return {
            "models": sorted(
                rows.values(),
                key=lambda row: (row["provider_label"], row.get("priority", 10000), row["label"]),
            ),
            "sources": sources,
            "updated_at": datetime.now(UTC).isoformat(),
            "truncated": len(rows) >= MAX_MODELS
            or any(source.get("truncated") for source in sources),
        }


def attach_model_catalog(app, service):
    service.model_catalog = ModelCatalog(service)

    @app.get("/api/model-catalog")
    async def catalog():
        return await service.model_catalog.view()

    @app.post("/api/model-catalog/refresh")
    async def refresh():
        return await service.model_catalog.view(refresh=True)
