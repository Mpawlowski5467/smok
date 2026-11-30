"""Bounded, inspectable packets. Preparing one never contacts another service."""

import hashlib
import os
import re
import stat
from pathlib import Path

PROTECTED = {
    ".git",
    ".smok",
    ".ssh",
    ".aws",
    ".azure",
    ".config",
    ".gnupg",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
}
PRIVATE_NAMES = {
    ".netrc",
    ".npmrc",
    ".pypirc",
    "credentials",
    "credentials.json",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
}
SECRET = re.compile(
    r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----|"
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{16,}|AKIA[A-Z0-9]{16})\b|"
    r"(?i:bearer\s+[A-Za-z0-9._~+/-]{12,})|"
    r"(?i:(?:api[_-]?key|[a-z0-9_]*token|password|[a-z0-9_]*secret)"
    r"\s*[=:]\s*[\"']?[^\s\"'<>]{8,})"
)


def redact(text):
    text = str(text)
    for value in _configured_secrets():
        text = text.replace(value, "[REDACTED: configured credential]")
    return SECRET.sub("[REDACTED: possible credential]", text)


def _configured_secrets():
    # Values are used only for comparison/redaction and are never returned or persisted.
    return sorted(
        {
            value
            for key, value in os.environ.items()
            if re.search(r"(?:API_?KEY|TOKEN|SECRET|PASSWORD)", key, re.I) and len(value) >= 8
        },
        key=len,
        reverse=True,
    )


def _read_selected(root, raw):
    """Open each component relative to a directory FD; symlink swaps cannot redirect it."""
    parts = Path(raw).parts
    if not parts:
        raise ValueError("Only regular text files can be included.")
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        descriptor = os.open(
            parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
        with os.fdopen(descriptor, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("Only regular text files can be included.")
            content = stream.read(32_001)
            after = os.fstat(stream.fileno())
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("File changed while preparing the packet. Review it again.")
            return content
    finally:
        os.close(directory)


def allowed_path(root, raw, *, directory=False):
    """Require an explicit relative path, with no symlink or protected component."""
    if (
        not isinstance(raw, str)
        or not raw
        or len(raw) > 1000
        or "\\" in raw
        or any(ord(char) < 32 for char in raw)
    ):
        raise ValueError("Choose a workspace-relative path.")
    relative = Path(raw)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Choose a path inside the workspace without '..'.")
    current = Path(root).resolve(strict=True)
    for part in relative.parts:
        lower = part.casefold()
        if (
            lower in PROTECTED
            or lower in PRIVATE_NAMES
            or lower.startswith(".env")
            or lower.endswith((".pem", ".key", ".p12", ".pfx", ".keystore"))
        ):
            raise ValueError("Protected metadata or credential paths cannot be included.")
        current = current / part
        if current.is_symlink():
            raise ValueError("Symlink paths cannot be included.")
    if not current.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError("Path is outside the workspace.")
    if directory and not current.is_dir():
        raise ValueError("Consumer path must name an existing workspace directory.")
    return current


def packet(root, context, view, paths=None, purpose="handoff", example=""):
    if not isinstance(purpose, str) or purpose not in {"handoff", "consultation", "capsule"}:
        raise ValueError("Choose handoff, consultation, or capsule.")
    paths = [] if paths is None else paths
    if not isinstance(paths, list) or len(paths) > 12:
        raise ValueError("Choose at most twelve explicit files.")
    if not isinstance(example, str) or len(example) > 20_000:
        raise ValueError("The synthetic example must be at most 20,000 characters.")
    if not isinstance(view, dict):
        raise ValueError("A session view is required.")
    files, excluded, used, seen = [], [], 0, set()
    for raw in paths:
        try:
            path = allowed_path(root, raw)
            if raw in seen:
                continue
            seen.add(raw)
            if not path.is_file():
                raise ValueError("Only regular text files can be included.")
            content = _read_selected(root, raw)
            if len(content) > 32_000 or used + len(content) > 96_000:
                raise ValueError("File exceeds the packet's bounded text budget.")
            if b"\0" in content:
                raise ValueError("Binary files cannot be included.")
            text = content.decode("utf-8")
            if SECRET.search(text) or any(value in text for value in _configured_secrets()):
                raise ValueError("Possible credential content; file excluded for review.")
            used += len(content)
            files.append({"path": raw, "text": text, "sha256": hashlib.sha256(content).hexdigest()})
        except (ValueError, OSError, UnicodeError) as exc:
            reason = (
                str(exc) if isinstance(exc, ValueError) else "File is unavailable or not UTF-8."
            )
            excluded.append({"path": redact(str(raw))[:1000], "reason": reason})
    header = (
        f"Smok {purpose} packet\n"
        "Review this payload before sharing. No external service has been contacted.\n"
        "Credential filtering is conservative and cannot prove that text is secret-free.\n"
        f"Session: {redact(view.get('id', 'unspecified'))[:200]}\n"
        f"Title: {redact(view.get('title', ''))[:500]}\n\n"
    )
    text = header + redact(context)
    if example:
        text += "\n\nUser-provided synthetic example (review for sensitive data):\n" + redact(
            example
        )
    for item in files:
        text += f"\n\n--- File: {item['path']} (sha256 {item['sha256']}) ---\n{item['text']}"
    return {
        "purpose": purpose,
        "text": text,
        "files": files,
        "excluded": excluded,
        "example": redact(example),
        "review_required": True,
        "external_calls": False,
        "limitations": "Selected text and task records only; secrets may evade detection. "
        "No credentials, runtime state, installed tools, or full environment are exported.",
    }
