"""Explicit OS credential storage, with no insecure backend or plaintext fallback."""

import hashlib
import json
import re

from smok.state import state_path, write_json

SECURE_BACKENDS = {
    "keyring.backends.macOS.Keyring",
    "keyring.backends.Windows.WinVaultKeyring",
    "keyring.backends.SecretService.Keyring",
    "keyring.backends.kwallet.DBusKeyring",
    "keyring.backends.kwallet.DBusKeyringKWallet4",
    "keyring.backends.kwallet.DBusKeyringKWallet5",
    "keyring.backends.libsecret.Keyring",
}


def backend_name(backend):
    return type(backend).__module__ + "." + type(backend).__name__


def secure_backend(expected=None):
    try:
        import keyring

        selected = keyring.get_keyring()
        choices = (
            selected.backends
            if backend_name(selected) == "keyring.backends.chainer.ChainerBackend"
            else [selected]
        )
        for backend in choices:
            name = backend_name(backend)
            if name in SECURE_BACKENDS and (expected is None or name == expected):
                if backend.priority > 0:
                    return backend
    except ImportError as exc:
        raise ValueError(
            "Install Smok's credentials extra to use the OS credential store."
        ) from exc
    except Exception as exc:
        raise ValueError("The OS credential store is unavailable or locked.") from exc
    raise ValueError(
        "No supported OS credential store is available; plaintext fallback is disabled."
    )


class CredentialStore:
    def __init__(self, root):
        self.path = state_path(root, "gui-keyring.json")
        self.service = "smok-harness/" + hashlib.sha256(str(root.resolve()).encode()).hexdigest()

    def manifest(self):
        if not self.path.exists():
            return None
        if self.path.stat().st_size > 16_000:
            raise ValueError("Credential store metadata is oversized.")
        value = json.loads(self.path.read_text())
        if (
            not isinstance(value, dict)
            or set(value) != {"backend", "names"}
            or value["backend"] not in SECURE_BACKENDS
            or not isinstance(value["names"], list)
            or len(value["names"]) > 30
            or any(
                not isinstance(name, str)
                or not re.fullmatch(r"[A-Z][A-Z0-9_]{1,70}_(KEY|TOKEN)", name)
                for name in value["names"]
            )
            or len(set(value["names"])) != len(value["names"])
        ):
            raise ValueError("Invalid credential store metadata.")
        return value

    def status(self):
        manifest = self.manifest()
        try:
            backend = secure_backend(manifest["backend"] if manifest else None)
            available, detail = True, "OS credentials are available; migration is explicit."
            name = backend_name(backend)
        except ValueError as exc:
            available, detail, name = False, str(exc), manifest["backend"] if manifest else None
        return {
            "mode": "keyring" if manifest else "file",
            "available": available,
            "backend": name,
            "detail": detail,
        }

    def read(self):
        manifest = self.manifest()
        if manifest is None:
            return None
        backend = secure_backend(manifest["backend"])
        try:
            result = {name: backend.get_password(self.service, name) for name in manifest["names"]}
            if any(value is None for value in result.values()):
                raise ValueError("A stored credential is missing.")
            return result
        except Exception as exc:
            raise ValueError(
                "Could not read the OS credentials; plaintext fallback is disabled."
            ) from exc

    def replace(self, keys):
        """Replace only this project's referenced entries, restoring them after failure."""
        manifest = self.manifest()
        backend = secure_backend(manifest["backend"] if manifest else None)
        names = set(keys) | set(manifest["names"] if manifest else [])
        previous = {}
        try:
            previous = {name: backend.get_password(self.service, name) for name in names}
            for name, value in keys.items():
                backend.set_password(self.service, name, value)
                if backend.get_password(self.service, name) != value:
                    raise ValueError("Credential readback did not match.")
            for name in names - keys.keys():
                if previous[name] is not None:
                    backend.delete_password(self.service, name)
                    if backend.get_password(self.service, name) is not None:
                        raise ValueError("Credential removal did not complete.")
            write_json(self.path, {"backend": backend_name(backend), "names": sorted(keys)})
        except Exception as exc:
            failed = False
            for name, old in previous.items():
                try:
                    if old is not None:
                        backend.set_password(self.service, name, old)
                    elif backend.get_password(self.service, name) is not None:
                        backend.delete_password(self.service, name)
                except Exception:
                    failed = True
            raise ValueError(
                "Credential update failed. Existing file credentials were retained."
                if not manifest
                else "Credential update failed; inspect the OS store before retrying."
                if failed
                else "Credential update failed; previous OS credentials were restored."
            ) from exc
        return manifest, previous, backend

    def restore(self, snapshot):
        manifest, previous, backend = snapshot
        for name, value in previous.items():
            if value is None:
                if backend.get_password(self.service, name) is not None:
                    backend.delete_password(self.service, name)
            else:
                backend.set_password(self.service, name, value)
        if manifest is None:
            self.path.unlink(missing_ok=True)
        else:
            write_json(self.path, manifest)
