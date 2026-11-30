"""Rotating JSONL sessions with durable state, private image blobs, and resume locks."""

import fcntl
import hashlib
import json
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from smok.state import state_path
from smok.types import Event

MAX_RECORD = 16 * 1024 * 1024
MAX_SESSION = 256 * 1024 * 1024
ID_PATTERN = r"\d{8}T\d{6}Z-[a-f0-9]{8}"
MAX_IMAGE_DATA = 4 * ((2 * 1024 * 1024 + 2) // 3)
SCHEMA_VERSION = 3
INDEX_VERSION = 1


def index_path(path):
    """Listing sidecar beside a session's active journal: a rebuildable cache, never a source."""
    return path.with_name(path.stem + ".index.json")


def load_index(path):
    try:
        if path.is_symlink() or path.stat().st_size > 65536:
            return None
        entry = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (
        not isinstance(entry, dict)
        or entry.get("version") != INDEX_VERSION
        or any(type(entry.get(key)) is not int for key in ("inode", "size", "mtime_ns"))
        or any(type(entry.get(key)) is not bool for key in ("state", "internal"))
        or not isinstance(entry.get("head"), str)
        or not isinstance(entry.get("title"), str | None)
    ):
        return None
    return entry


def save_index(path, entry):
    # Atomic but not fsynced: after a crash a missing or damaged sidecar is simply rebuilt.
    descriptor, temporary = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(entry, stream, ensure_ascii=False)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def journal_prefix(path, covered=0):
    """Digest of the header record, and whether `covered` bytes end exactly on a record."""
    with path.open("rb") as stream:
        head = hashlib.sha256(stream.readline(MAX_RECORD + 1)).hexdigest()
        if covered:
            stream.seek(covered - 1)
            return head, stream.read(1) == b"\n"
    return head, False


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_all(stream, raw):
    remaining = memoryview(raw)
    while remaining:
        written = stream.write(remaining)
        if not written:
            raise OSError("Could not finish writing the session record.")
        remaining = remaining[written:]


class Journal:
    def __init__(self, workspace: Path, *, resume: str | None = None):
        self.root = workspace.resolve()
        directory = state_path(self.root, "sessions")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        self.id = resume.removesuffix(".jsonl") if resume else f"{stamp}-{uuid4().hex[:8]}"
        if not re.fullmatch(ID_PATTERN, self.id):
            raise ValueError("Use a session ID from --sessions or /sessions.")
        self.path = state_path(self.root, "sessions", self.id + ".jsonl")
        # The stable lock survives atomic replacement of the active segment. Keep
        # the journal inode locked too, for compatibility with older clients.
        self.lock = os.open(
            state_path(self.root, "sessions", self.id + ".lock"),
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
            0o600,
        )
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(self.lock)
            raise ValueError("This session is already open in another Smok process.") from exc
        flags = os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW
        if not resume:
            flags |= os.O_CREAT | os.O_EXCL
        try:
            descriptor = os.open(self.path, flags, 0o600)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.stream = os.fdopen(descriptor, "r+b", buffering=0)
            except OSError as exc:
                os.close(descriptor)
                raise ValueError("This session is already open in another Smok process.") from exc
        except BaseException:
            os.close(self.lock)
            raise
        self.loaded = None
        self._last_state = None
        self._header = {
            "id": self.id,
            "workspace": str(self.root),
            "schema_version": SCHEMA_VERSION,
        }
        # Listing sidecar state: written only once this journal is known to be valid.
        self._indexed, self._head, self._internal = False, None, False
        try:
            if resume:
                header, state, valid_bytes = self.read(self.path, expand=False)
                if header.get("workspace") != str(self.root):
                    raise ValueError("The saved session belongs to a different workspace.")
                if header.get("schema_version") not in {2, SCHEMA_VERSION} or state is None:
                    raise ValueError("This older event-only log cannot be resumed.")
                self.loaded = self.expand(self.root, state)
                self._header, self._last_state = header, self._store_images(state)
                # A process crash may leave an incomplete last record. Discard only that suffix.
                self.stream.truncate(valid_bytes)
                if "title" not in header:
                    # Only an untitled session can be a worker's; keep that listing flag.
                    try:
                        info = os.fstat(self.stream.fileno())
                        self._internal = self._index(self.path, info)["internal"]
                    except (ValueError, OSError):
                        pass
                self.write(Event("session_resumed", {"id": self.id}))
            else:
                self.write(Event("session_started", self._header))
                sync_directory(self.path.parent)
            self._indexed = True
        except BaseException:
            self.close()
            raise

    @staticmethod
    def records(path, *, strict=False, offset=0):
        if path.is_symlink() or path.stat().st_size > MAX_SESSION:
            raise ValueError("Session path is redirected or exceeds the 256 MiB segment limit.")
        with path.open("rb") as stream:
            stream.seek(offset)
            while raw := stream.readline(MAX_RECORD + 1):
                if len(raw) > MAX_RECORD:
                    raise ValueError("Session record exceeds the 16 MiB limit.")
                if not raw.endswith(b"\n"):
                    if strict:
                        raise ValueError("Archived session contains an incomplete record.")
                    break
                try:
                    record = json.loads(raw)
                except (ValueError, UnicodeError) as exc:
                    raise ValueError("Session contains a damaged complete JSONL record.") from exc
                if not isinstance(record, dict) or not isinstance(record.get("data"), dict):
                    raise ValueError("Invalid session record.")
                yield record, len(raw)

    @classmethod
    def read(cls, path, *, expand=True):
        header, state, valid_bytes = {}, None, 0
        for record, size in cls.records(path):
            if not valid_bytes:
                if record.get("type") != "session_started":
                    raise ValueError("Missing session header.")
                header = record["data"]
            if record.get("type") == "session_state":
                state = record["data"]
            elif record.get("type") == "branch_created":
                header["title"] = record["data"].get("title", "Branched session")[:100]
            elif record.get("type") == "turn_started" and not record["data"].get("internal"):
                header.setdefault("title", record["data"].get("prompt", "New session")[:90])
            valid_bytes += size
        if expand and state is not None:
            state = cls.expand(path.parent.parent.parent, state)
        return header, state, valid_bytes

    @classmethod
    def _index(cls, path, info):
        """Listing entry for a journal: its sidecar when current, else folded from records.

        A journal only grows by appending (rotation replaces the file), so a sidecar that
        covers a verified prefix of the same file is advanced by reading just the records
        after it. Anything else is rebuilt from the start, and the result is saved.
        """
        if info.st_size > MAX_SESSION:
            raise ValueError("Session exceeds the 256 MiB segment limit.")
        sidecar = index_path(path)
        entry = load_index(sidecar)
        saved = dict(entry) if entry else None
        stamp = (info.st_ino, info.st_size, info.st_mtime_ns)
        if entry and (entry["inode"], entry["size"], entry["mtime_ns"]) == stamp:
            return entry
        if entry and entry["inode"] == info.st_ino and 0 < entry["size"] <= info.st_size:
            head, boundary = journal_prefix(path, entry["size"])
            if head != entry["head"] or not boundary:
                entry = None
        else:
            entry = None
        covered = entry["size"] if entry else 0
        for record, size in cls.records(path, offset=covered):
            kind, data = record.get("type"), record["data"]
            if entry is None:
                if kind != "session_started":
                    raise ValueError("Missing session header.")
                title = data.get("title")
                entry = {
                    "version": INDEX_VERSION,
                    "head": journal_prefix(path)[0],
                    "workspace": data.get("workspace"),
                    "schema_version": data.get("schema_version"),
                    "title": title if isinstance(title, str) else None,
                    "state": False,
                    "model": None,
                    "turns": 0,
                    "internal": False,
                }
            if kind == "session_state":
                entry.update(state=True, model=data.get("model"), turns=data.get("turns", 0))
            elif kind == "branch_created":
                entry["title"] = str(data.get("title", "Branched session"))[:100]
            elif kind == "turn_started" and data.get("internal"):
                entry["internal"] = True
            elif kind == "turn_started" and entry["title"] is None:
                entry["title"] = str(data.get("prompt", "New session"))[:90]
            covered += size
        if entry is None:
            raise ValueError("Missing session header.")
        # A size beyond the stat means records arrived mid-scan; leave the stamp unmatched.
        entry.update(
            inode=info.st_ino,
            size=covered,
            mtime_ns=info.st_mtime_ns if covered == info.st_size else 0,
        )
        if entry != saved:
            try:
                save_index(sidecar, entry)
            except (OSError, ValueError):
                pass  # A read-only state directory still lists; it just stays uncached.
        return entry

    def _save_index(self):
        """Record what a listing needs, so it need not parse this journal again."""
        if not self._indexed:
            return
        try:
            info = os.fstat(self.stream.fileno())
            if self._head is None:
                self._head = journal_prefix(self.path)[0]
            state = self._last_state
            save_index(
                index_path(self.path),
                {
                    "version": INDEX_VERSION,
                    "inode": info.st_ino,
                    "size": info.st_size,
                    "mtime_ns": info.st_mtime_ns,
                    "head": self._head,
                    "workspace": self._header.get("workspace"),
                    "schema_version": self._header.get("schema_version"),
                    "title": self._header.get("title"),
                    "state": state is not None,
                    "model": state.get("model") if state else None,
                    "turns": state.get("turns", 0) if state else 0,
                    "internal": self._internal,
                },
            )
        except (OSError, ValueError):
            pass  # The sidecar is only a cache; the journal itself is already durable.

    @staticmethod
    def expand(root, value):
        """Hydrate private journal image references; legacy inline images still work."""
        if isinstance(value, list):
            return [Journal.expand(root, item) for item in value]
        if not isinstance(value, dict):
            return value
        if value.get("type") == "image" and set(value) == {"type", "media_type", "blob"}:
            identifier = value["blob"]
            if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{64}", identifier):
                raise ValueError("Invalid session image reference.")
            path = state_path(root, "session-images", identifier + ".txt")
            with path.open("rb") as stream:
                raw = stream.read(MAX_IMAGE_DATA + 1)
            if len(raw) > MAX_IMAGE_DATA or hashlib.sha256(raw).hexdigest() != identifier:
                raise ValueError("Session image is damaged or exceeds its size limit.")
            return {"type": "image", "media_type": value["media_type"], "data": raw.decode("ascii")}
        return {key: Journal.expand(root, item) for key, item in value.items()}

    def _store_images(self, value):
        if isinstance(value, list):
            return [self._store_images(item) for item in value]
        if not isinstance(value, dict):
            return value
        if value.get("type") == "image" and set(value) == {"type", "media_type", "data"}:
            raw = value["data"].encode("ascii")
            if len(raw) > MAX_IMAGE_DATA:
                raise ValueError("Session image exceeds its size limit.")
            identifier = hashlib.sha256(raw).hexdigest()
            path = state_path(self.root, "session-images", identifier + ".txt")
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if not path.exists():
                descriptor, temporary = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
                try:
                    with os.fdopen(descriptor, "wb") as stream:
                        stream.write(raw)
                        stream.flush()
                        os.fsync(stream.fileno())
                    # A complete immutable blob exists before any record references it.
                    os.replace(temporary, path)
                    sync_directory(path.parent)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
            return {"type": "image", "media_type": value["media_type"], "blob": identifier}
        return {key: self._store_images(item) for key, item in value.items()}

    @staticmethod
    def _encode(event):
        entry = {"timestamp": datetime.now(UTC).isoformat(), **event.to_dict()}
        return (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")

    def _rotate(self, raw, *, state_record):
        segment = self._header.get("segment", 0)
        if not isinstance(segment, int) or isinstance(segment, bool) or segment < 0:
            raise ValueError("Invalid session segment number.")
        header = {**self._header, "segment": segment + 1, "schema_version": SCHEMA_VERSION}
        prefix = self._encode(Event("session_started", header))
        if self._last_state is not None and not state_record:
            prefix += self._encode(Event("session_state", self._last_state))
        if len(prefix) + len(raw) > MAX_SESSION:
            raise ValueError("Session state cannot fit a journal segment; compact its history.")
        archive = state_path(self.root, "sessions", f"{self.id}.part-{segment:012d}.jsonl")
        descriptor, temporary = tempfile.mkstemp(prefix=".pending-", dir=self.path.parent)
        replacement = os.fdopen(descriptor, "r+b", buffering=0)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            write_all(replacement, prefix + raw)
            os.fsync(descriptor)
            try:
                os.link(self.path, archive)
            except FileExistsError:
                # A crash may occur after archiving but before replacing the active file.
                if not os.path.samefile(self.path, archive):
                    raise ValueError("Conflicting archived session segment.") from None
            # Persist the old segment's name before replacing its active name.
            sync_directory(self.path.parent)
            os.replace(temporary, self.path)
        except BaseException:
            replacement.close()
            raise
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        previous, self.stream = self.stream, replacement
        previous.close()
        self._header, self._head = header, None
        sync_directory(self.path.parent)

    @classmethod
    def history_paths(cls, path, *, bounded=True):
        """Newest bounded history window, returned in chronological order."""
        first = next(cls.records(path), (None, 0))[0]
        if not first or first.get("type") != "session_started":
            raise ValueError("Missing session header.")
        segment = first["data"].get("segment", 0)
        if not isinstance(segment, int) or isinstance(segment, bool) or segment < 0:
            raise ValueError("Invalid session segment number.")
        paths, total, indices = [path], path.stat().st_size, []
        for archived in sorted(path.parent.glob(path.stem + ".part-*.jsonl"), reverse=True):
            match = re.fullmatch(re.escape(path.stem) + r"\.part-([0-9]{12})\.jsonl", archived.name)
            if not match or int(match[1]) >= segment:
                continue
            if archived.is_symlink():
                raise ValueError("Session archive must not be a symlink.")
            size = archived.stat().st_size
            if bounded and total + size > MAX_SESSION:
                break
            archived_first = next(cls.records(archived, strict=True), (None, 0))[0]
            if (
                not archived_first
                or archived_first.get("type") != "session_started"
                or archived_first["data"].get("id") != first["data"].get("id")
                or archived_first["data"].get("workspace") != first["data"].get("workspace")
                or archived_first["data"].get("schema_version") not in {2, SCHEMA_VERSION}
                or archived_first["data"].get("segment", 0) != int(match[1])
                or isinstance(archived_first["data"].get("segment", 0), bool)
            ):
                raise ValueError("Session archive header does not match its segment identity.")
            with archived.open("rb") as stream:
                stream.seek(-1, os.SEEK_END)
                if stream.read(1) != b"\n":
                    raise ValueError("Archived session contains an incomplete record.")
            paths.append(archived)
            indices.append(int(match[1]))
            total += size
        if not bounded and (
            len(indices) != segment or any(i != value for i, value in enumerate(reversed(indices)))
        ):
            raise ValueError("Session archive is incomplete; cannot replay only part of its tasks.")
        return list(reversed(paths))

    def write(self, event: Event) -> None:
        stored = Event(event.type, self._store_images(event.data))
        raw = self._encode(stored)
        if len(raw) > MAX_RECORD:
            raise ValueError(
                "Session record exceeds 16 MiB. Use /context to drop an older group "
                "before requesting compaction or a handoff."
            )
        if (
            self.stream.seek(0, os.SEEK_END) + len(raw) > MAX_SESSION
            or self._header["schema_version"] != SCHEMA_VERSION
        ):
            self._rotate(raw, state_record=event.type == "session_state")
        else:
            write_all(self.stream, raw)
        if event.type == "session_state":
            self._last_state = stored.data
        if event.type == "branch_created":
            self._header["title"] = event.data.get("title", "Branched session")[:100]
        elif event.type == "turn_started" and not event.data.get("internal"):
            self._header.setdefault("title", event.data.get("prompt", "New session")[:90])
        elif event.type == "turn_started":
            self._internal = True
        if event.type in {"session_state", "session_started"}:
            os.fsync(self.stream.fileno())

    def save(self, state):
        self.write(Event("session_state", state))
        self._save_index()

    def check_state(self, state, *, reserve=0):
        """Fail before paid generation if its usage boundary cannot be persisted."""
        raw = self._encode(Event("session_state", self._store_images(state)))
        if len(raw) + reserve > MAX_RECORD:
            raise ValueError(
                "Session state is too large to record another model request. "
                "Use /context to drop an older group first; no generation was sent."
            )

    def close(self):
        self._save_index()
        self.stream.close()
        if self.lock is not None:
            os.close(self.lock)
            self.lock = None

    @classmethod
    def list(cls, root):
        """Newest 100 sessions of this workspace, read from sidecars instead of whole journals.

        `worker` marks a team worker's own session: every turn it records is internal, so
        it never received a title. Those live beside the user's chats for read-only roles.
        """
        directory = state_path(root, "sessions")
        if not directory.exists():
            return []
        workspace = str(root.resolve())
        rows = []
        for path in sorted(
            directory.glob("*.jsonl"), key=lambda p: p.lstat().st_mtime, reverse=True
        ):
            if not re.fullmatch(ID_PATTERN, path.stem):
                continue
            if path.is_symlink():
                continue
            try:
                info = path.stat()
                entry = cls._index(path, info)
                if entry.get("workspace") != workspace:
                    continue
                rows.append(
                    {
                        "id": path.stem,
                        "model": entry.get("model"),
                        "resumable": entry.get("schema_version") in (2, SCHEMA_VERSION)
                        and entry["state"],
                        "turns": entry.get("turns", 0),
                        "updated": datetime.fromtimestamp(info.st_mtime, UTC).isoformat(),
                        "title": entry["title"],
                        "worker": entry["internal"] and entry["title"] is None,
                    }
                )
            except (ValueError, OSError):
                continue
            if len(rows) == 100:
                break
        return rows

    @classmethod
    def latest(cls, root):
        # A team worker's own session sits beside the user's chats; --continue must
        # resume the user's latest chat, never a worker's.
        row = next((r for r in cls.list(root) if r["resumable"] and not r["worker"]), None)
        if row is None:
            raise ValueError("No resumable sessions in this workspace.")
        return row["id"]
