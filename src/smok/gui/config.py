"""Form-backed configuration; secret values are never returned to the browser."""

import hashlib
import json
import os
import re
from copy import copy
from dataclasses import asdict, fields, replace

import yaml

from smok.extensions.mcp import configurations
from smok.extensions.web import Web
from smok.gui.context_observations import ContextObservations
from smok.gui.credentials import CredentialStore
from smok.models.context_limits import apply_context_limits
from smok.models.profiles import (
    ModelConfig,
    bundled_profiles,
    has_tuned_settings,
    resolve_model,
)
from smok.models.providers import provider_catalog
from smok.secrets import injected
from smok.settings import ProjectSettings
from smok.state import state_path, write_json


class Configuration:
    def __init__(self, root, *, model=None, config_path=None, base_url=None, load_keys=True):
        self.root, self.initial_model = root, model
        self.config_path, self.base_url = config_path, base_url
        self.path = state_path(root, "gui.json")
        self.key_path = state_path(root, "gui-keys.json")
        self.credentials = CredentialStore(root)
        self.data = self.read(self.path)
        self.auto_model = None
        self.discovered_capabilities = {}
        self.observed_contexts = {}
        self.context_identities = {}
        self.context_observations = ContextObservations(root)
        self.original_keys = {}
        if load_keys:
            self.apply_keys(self.saved_keys())

    def saved_keys(self):
        stored = self.credentials.read()
        return self.read(self.key_path) if stored is None else stored

    @staticmethod
    def read(path):
        if not path.exists():
            return {}
        if path.stat().st_size > 128_000:
            raise ValueError("GUI configuration exceeds 128 KB.")
        value = yaml.safe_load(path.read_text())
        if not isinstance(value, dict):
            raise ValueError("GUI configuration must be an object.")
        return value

    def resolve(self, name=None, *, base_url=None):
        selected = resolve_model(
            name
            or self.initial_model
            or self.data.get("default_model")
            or (self.auto_model if not self.has_explicit_default() else None),
            config_path=self.config_path,
            base_url=base_url,
            overrides={"models": self.data.get("profiles", {})},
            tuned=True,
        )
        # A launch-time HTTP endpoint belongs to the HTTP transport. Account
        # models always use their CLI, even when switching from a local endpoint.
        if self.base_url and not base_url and selected.adapter != "native_cli":
            selected = resolve_model(
                selected.name,
                config_path=self.config_path,
                base_url=self.base_url,
                overrides={"models": self.data.get("profiles", {})},
                tuned=True,
            )
        discovered = self.discovered_capabilities.get(selected.name, {})
        if (
            discovered.get("base_url") == selected.base_url
            and discovered.get("api_key_env") == selected.api_key_env
            and isinstance(discovered.get("vision"), bool)
            and not self.has_explicit_capability(selected.name, "vision")
        ):
            selected = replace(selected, vision=discovered["vision"])
        metadata = (
            discovered.get("context_limits", {})
            if (
                discovered.get("base_url") == selected.base_url
                and discovered.get("api_key_env") == selected.api_key_env
            )
            else {}
        )
        selected = replace(selected, context_identity=self.context_identity(selected))
        context_key = self.context_key(selected)
        observed = self.observed_contexts.get(context_key)
        if observed is None:
            observed = (
                self.context_observations.load(context_key)
                if self.context_identity(selected)
                else {}
            )
        metadata = {**metadata, **{k: v for k, v in observed.items() if v is not None}}
        if self.has_tested_context(selected):
            selected = replace(selected, context_limits={"tested": True})
        return apply_context_limits(selected, metadata)

    def has_tested_context(self, config):
        """The limit is part of Smok's tested settings, and nobody here has set one."""
        if config.context_mode != "manual" or not has_tuned_settings(config.name):
            return False
        custom = self.read(self.config_path) if self.config_path else {}
        own = (custom.get("models", {}), self.data.get("profiles", {}))
        return not any(
            {"context_window", "context_mode"} & models.get(config.name, {}).keys()
            for models in own
        )

    def context_identity(self, config):
        if config.context_identity:
            return config.context_identity
        if config.adapter == "native_cli":
            return self.context_identities.get(config.name.split(":", 2)[1])
        return None

    def context_key(self, config):
        return hashlib.sha256(
            json.dumps(
                [
                    config.name,
                    config.adapter,
                    config.base_url,
                    config.api_key_env,
                    self.context_identity(config),
                ]
            ).encode()
        ).hexdigest()

    def set_context_identity(self, provider, identity, version):
        if (
            isinstance(identity, str)
            and re.fullmatch(r"[a-f0-9]{64}", identity)
            and isinstance(version, str)
            and 0 < len(version.strip()) <= 200
            and version.strip().casefold() != "unknown"
        ):
            self.context_identities[provider] = hashlib.sha256(
                json.dumps([identity, version.strip()]).encode()
            ).hexdigest()
        else:
            self.context_identities.pop(provider, None)

    def observe_context(self, config, metadata):
        # Runtime observations are transient and scoped to this exact connection.
        # They never become durable manual overrides or inferred model maximums.
        if isinstance(metadata, dict):
            observed = apply_context_limits(config, metadata).context_limits
            self.observed_contexts[self.context_key(config)] = observed
            if self.context_identity(config):
                self.context_observations.record(self.context_key(config), observed)

    def has_explicit_default(self):
        custom = self.read(self.config_path) if self.config_path else {}
        return bool(
            self.initial_model
            or self.data.get("default_model")
            or os.getenv("SMOK_MODEL")
            or custom.get("default_model")
        )

    def has_explicit_capability(self, name, capability):
        custom = self.read(self.config_path) if self.config_path else {}
        provider = name.partition("/")[0]
        return any(
            capability in profile
            for profile in (
                custom.get("providers", {}).get(provider, {}),
                custom.get("models", {}).get(name, {}),
                self.data.get("profiles", {}).get(name, {}),
            )
        )

    def apply_discovered_capabilities(self, capabilities):
        """Transient metadata only: never rewrite a user's profile or endpoint."""
        self.discovered_capabilities = capabilities

    def profiles(self, *, include_hidden=False):
        base = bundled_profiles()
        custom = self.read(self.config_path) if self.config_path else {}
        names = set(base.get("models", {})) | set(custom.get("models", {}))
        names |= set(self.data.get("profiles", {})) | {self.resolve().name}
        hidden = set(self.data.get("hidden_models", [])) if not include_hidden else set()
        hidden.discard(self.resolve().name)
        return [self.resolve(n) for n in sorted(names - hidden)]

    def model_rows(self, models):
        custom = self.read(self.config_path) if self.config_path else {}
        return [
            {
                **{k: v for k, v in asdict(model).items() if k != "context_identity"},
                "profile_source": "saved"
                if model.name in self.data.get("profiles", {})
                else "config"
                if model.name in custom.get("models", {})
                else "bundled",
                "has_override": model.name in self.data.get("profiles", {}),
            }
            for model in models
        ]

    @staticmethod
    def validate_keys(keys):
        if len(keys) > 30 or not all(
            isinstance(k, str)
            and re.fullmatch(r"[A-Z][A-Z0-9_]{1,70}_(KEY|TOKEN)", k)
            and isinstance(v, str)
            and 0 < len(v) <= 4096
            and "\0" not in v
            for k, v in keys.items()
        ):
            raise ValueError(
                "Secret names must end in _KEY or _TOKEN; values allow at most 4096 characters."
            )

    def apply_keys(self, keys):
        self.validate_keys(keys)
        for key in self.original_keys.keys() | keys.keys():
            if key not in self.original_keys:
                self.original_keys[key] = os.environ.get(key)
                injected(key)
            value = keys.get(key, self.original_keys[key])
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def revision(self):
        values = [
            self.read(self.path),
            self.saved_keys(),
            self.credentials.manifest(),
            ProjectSettings(self.root).data,
        ]
        return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()

    def view(self):
        self.data = self.read(self.path)
        settings = ProjectSettings(self.root)
        stored = self.saved_keys()
        self.apply_keys(stored)
        models = self.profiles()
        names = set(stored) | {m.api_key_env for m in models if m.api_key_env}
        names |= {provider["api_key_env"] for provider in provider_catalog()}
        return {
            "revision": self.revision(),
            "permissions": settings.permission_mode,
            "allow_rules": settings.rules,
            "sandbox": asdict(settings.sandbox),
            "mcp_servers": configurations(settings.data),
            "models": self.model_rows(models),
            "all_models": self.model_rows(self.profiles(include_hidden=True)),
            "hidden_models": self.data.get("hidden_models", []),
            "profiles": self.data.get("profiles", {}),
            "credential_storage": self.credentials.status(),
            "default_model": self.resolve().name,
            "secrets": [
                {"name": n, "configured": bool(os.getenv(n)), "saved": n in stored}
                for n in sorted(names)
            ],
            "web_search": self.web_search(settings, stored),
        }

    @staticmethod
    def web_search(settings, stored):
        web = Web(settings.data)
        if web.config.get("search_provider") == "searxng":
            return {"provider": "searxng", "key": None, "ready": True, "saved": False}
        key = web.config.get("api_key_env", "BRAVE_SEARCH_API_KEY")
        return {
            "provider": "brave",
            "key": key,
            "ready": bool(os.getenv(key)),
            "saved": key in stored,
        }

    def model_settings(self, name):
        """One model's effective settings, also for models found by discovery."""
        return self.model_rows([self.resolve(name)])[0]

    def prepare_update(self, value):
        if value.get("revision") is not None and value["revision"] != self.revision():
            raise ValueError(
                "Settings changed in another client. Close and reopen Settings, then retry."
            )
        if set(value) - {
            "revision",
            "permissions",
            "allow_rules",
            "sandbox",
            "mcp_servers",
            "profiles",
            "default_model",
            "hidden_models",
            "secrets",
        }:
            raise ValueError("Unknown settings field.")
        self.data = self.read(self.path)
        settings = ProjectSettings(self.root)
        candidate = {
            **settings.data,
            **{
                k: value[k]
                for k in ("permissions", "allow_rules", "sandbox", "mcp_servers")
                if k in value
            },
        }
        ProjectSettings(self.root, data=candidate)
        configurations(candidate)
        new = {
            **self.data,
            **{k: value[k] for k in ("profiles", "default_model", "hidden_models") if k in value},
        }
        profiles = new.get("profiles", {})
        allowed = {f.name for f in fields(ModelConfig)} - {
            "name",
            "model",
            "context_limits",
            "context_identity",
        }
        if not isinstance(profiles, dict) or len(profiles) > 50:
            raise ValueError("Use at most 50 model profiles.")
        for name, profile in profiles.items():
            if not isinstance(profile, dict) or set(profile) - allowed:
                raise ValueError("Invalid model profile fields.")
            resolve_model(name, config_path=self.config_path, overrides={"models": profiles})
        resolve_model(
            new.get("default_model") or self.initial_model,
            config_path=self.config_path,
            overrides={"models": profiles},
        )
        hidden = new.get("hidden_models", [])
        if (
            not isinstance(hidden, list)
            or len(hidden) > 200
            or any(not isinstance(name, str) or len(name) > 200 for name in hidden)
            or len(set(hidden)) != len(hidden)
        ):
            raise ValueError("hidden_models must contain up to 200 distinct model names.")
        for name in hidden:
            resolve_model(name, config_path=self.config_path, overrides={"models": profiles})
        keys = self.saved_keys()
        edits = value.get("secrets", {})
        if not isinstance(edits, dict):
            raise ValueError("Invalid secret changes.")
        for name, secret in edits.items():
            if secret is None:
                keys.pop(name, None)
            else:
                keys[name] = secret
        # Validate all sections before the first write or environment change.
        if len(str(new)) + len(str(candidate)) > 100_000:
            raise ValueError("Settings exceed 100 KB.")
        self.validate_keys(keys)
        staged = copy(self)
        staged.data = new
        staged.initial_model = None if "default_model" in value else self.initial_model
        # Validate all profiles the UI will render before touching durable settings.
        staged.profiles(include_hidden=True)
        return {"configuration": staged, "settings": candidate, "keys": keys}

    def commit_update(self, plan):
        staged = plan["configuration"]
        writes = {
            self.path: staged.data,
            state_path(self.root, "settings.json"): plan["settings"],
        }
        secure = self.credentials.manifest() is not None
        if not secure:
            writes = {self.key_path: plan["keys"], **writes}
        previous = {path: path.read_bytes() if path.exists() else None for path in writes}
        written = []
        credential_snapshot = self.credentials.replace(plan["keys"]) if secure else None
        try:
            for path, value in writes.items():
                write_json(path, value)
                written.append(path)
        except OSError:
            # Each write is atomic. Restore earlier files if a later write fails.
            rollback_failed = False
            for path in reversed(written):
                try:
                    if previous[path] is None:
                        path.unlink(missing_ok=True)
                    else:
                        write_json(path, yaml.safe_load(previous[path]))
                except OSError:
                    rollback_failed = True
            if credential_snapshot is not None:
                try:
                    self.credentials.restore(credential_snapshot)
                except Exception:
                    rollback_failed = True
            if rollback_failed:
                raise ValueError(
                    "Settings could not be fully restored after a save failure. "
                    "Inspect the saved settings and credential store before retrying."
                ) from None
            raise
        self.apply_keys(plan["keys"])
        self.data, self.initial_model = staged.data, staged.initial_model

    def update(self, value):
        self.commit_update(self.prepare_update(value))
        return self.view()

    def migrate_credentials(self):
        keys = self.saved_keys() | self.read(self.key_path)
        self.validate_keys(keys)
        # The original file remains intact until every OS entry passes readback.
        snapshot = self.credentials.replace(keys)
        try:
            write_json(self.key_path, {})
        except OSError:
            try:
                self.credentials.restore(snapshot)
            except Exception as exc:
                raise ValueError(
                    "Migration failed; file credentials remain, but OS copies could not be "
                    "fully restored. Inspect the OS credential store before retrying."
                ) from exc
            raise
        self.apply_keys(keys)
        return self.view()
