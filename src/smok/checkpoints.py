"""Shadow Git snapshots, independent of the user's repository and index."""

import contextlib
import difflib
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import time
import zlib
from pathlib import Path, PurePosixPath

from smok.secrets import child_environment
from smok.state import state_path, write_json
from smok.tools.files import ToolError, bounded

EXCLUDED = {".git", ".smok", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache"}
MAX_FILES = 50_000
MAX_FILE = 16 * 1024 * 1024
MAX_TOTAL = 1024 * 1024 * 1024
# A file edited this recently may change again within the same timestamp; hash it again.
RACY_NS = 2_000_000_000


class CheckpointLimit(ToolError):
    """The workspace is too large to snapshot; the turn continues without undo."""


class Snapshot(dict):
    """A saved boundary whose file map is read from disk only when first needed.

    History used to hold every boundary's full file map inline, so each turn re-read
    and re-wrote all of them. Listing checkpoints now touches none.
    """

    def __init__(self, data, loader):
        super().__init__(data)
        self._loader = loader

    def __missing__(self, key):
        if key != "entries" or not dict.__contains__(self, "entries_ref"):
            raise KeyError(key)
        value = self._loader(dict.__getitem__(self, "entries_ref"))
        dict.__setitem__(self, "entries", value)
        return value


def git_environment(root: Path | None = None):
    # Git runs programs a repository configures (filters, hooks, diff drivers), so it
    # starts without provider credentials, like any other project command.
    env = {k: v for k, v in child_environment().items() if not k.startswith("GIT_")}
    if root is not None:
        # A GUI branch is an exported workspace under the project's usually
        # ignored .smok directory. Never let discovery select the parent index.
        for parent in root.parents:
            if parent.name == "branches" and parent.parent.name == ".smok":
                env["GIT_CEILING_DIRECTORIES"] = str(parent)
                break
    env.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Smok checkpoint",
            "GIT_AUTHOR_EMAIL": "smok@localhost",
            "GIT_COMMITTER_NAME": "Smok checkpoint",
            "GIT_COMMITTER_EMAIL": "smok@localhost",
            "GIT_OPTIONAL_LOCKS": "0",
        }
    )
    return env


class Checkpoints:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.directory = state_path(root, "checkpoints")
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.repo = state_path(root, "checkpoints", "objects.git")
        self.path = state_path(root, "checkpoints", "history.json")
        self.lock = None
        self.pending = None
        self.history = []
        self.unavailable = None
        self._maps = {}
        self._stats = {}
        self._known = set()
        self._packed = None

    def _acquire(self):
        if self.lock is not None:
            raise ToolError("A checkpoint operation is already running.")
        descriptor = os.open(
            state_path(self.root, "checkpoints", "lock"),
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
            0o600,
        )
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(descriptor)
            raise ToolError(
                "Another Smok turn is using this workspace. Wait for it to finish."
            ) from exc
        self.lock = descriptor
        try:
            self._load()
            if not self.repo.exists():
                self._command(
                    ["git", "init", "--bare", "--quiet", "--object-format=sha1", str(self.repo)]
                )
        except BaseException:
            self._release()
            raise

    def _release(self):
        if self.lock is not None:
            os.close(self.lock)
            self.lock = None

    def _load(self):
        data = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.history = data.get("history", [])
        self.pending = data.get("pending")
        for record in [*self.history, *([self.pending] if self.pending else [])]:
            for side in ("before", "after"):
                boundary = record.get(side)
                if isinstance(boundary, dict) and "entries" not in boundary:
                    record[side] = Snapshot(boundary, self._map)

    def _map(self, reference):
        if not isinstance(reference, str) or not re.fullmatch(r"[0-9a-f]{64}", reference):
            raise ToolError("Invalid checkpoint file-map reference.")
        if reference not in self._maps:
            try:
                raw = zlib.decompress((self.directory / "maps" / reference).read_bytes())
            except (OSError, zlib.error) as exc:
                raise ToolError(
                    "A checkpoint's file map is missing or damaged; it cannot be restored."
                ) from exc
            if len(self._maps) >= 8:  # consecutive boundaries share maps; keep a few
                self._maps.pop(next(iter(self._maps)))
            self._maps[reference] = json.loads(raw)
        return self._maps[reference]

    def _reference(self, boundary):
        """Store a boundary's file map once, by content, and return its reference."""
        reference = dict.get(boundary, "entries_ref")
        if reference is None:
            raw = json.dumps(boundary["entries"], sort_keys=True, separators=(",", ":")).encode()
            reference = hashlib.sha256(raw).hexdigest()
            target = self.directory / "maps" / reference
            if not target.exists():
                target.parent.mkdir(exist_ok=True, mode=0o700)
                descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix=".pending-")
                try:
                    with os.fdopen(descriptor, "wb") as stream:
                        stream.write(zlib.compress(raw))
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(temporary, target)
                finally:
                    if os.path.lexists(temporary):
                        os.unlink(temporary)
            boundary["entries_ref"] = reference
        return reference

    def _save(self):
        def stored(record):
            if record is None:
                return None
            result = dict(record)
            for side in ("before", "after"):
                if isinstance(record.get(side), dict):
                    boundary = record[side]
                    result[side] = {
                        "commit": boundary.get("commit"),
                        "entries_ref": self._reference(boundary),
                    }
            return result

        write_json(
            self.path,
            {
                "version": 2,
                "history": [stored(record) for record in self.history],
                "pending": stored(self.pending),
            },
        )

    def _command(self, argv, data=None, *, check=True):
        try:
            result = subprocess.run(
                argv,
                input=data,
                capture_output=True,
                cwd=self.root,
                env=git_environment(self.root),
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ToolError(
                "Checkpoint Git operation failed. Check Git installation and disk access."
            ) from exc
        if check and result.returncode:
            raise ToolError(
                "Checkpoint Git operation failed: " + result.stderr.decode(errors="replace")[:500]
            )
        return result

    def _git(self, args, data=None, *, check=True):
        return self._command(
            [
                "git",
                "--git-dir=" + str(self.repo),
                "--work-tree=" + str(self.root),
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.hooksPath=" + os.devnull,
                *args,
            ],
            data,
            check=check,
        )

    def _files(self):
        result = self._command(
            [
                "git",
                "-c",
                "core.fsmonitor=false",
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
                "--",
                ".",
            ],
            check=False,
        )
        gitlinks = set()
        if result.returncode:
            result = self._git(["ls-files", "-z", "--cached", "--others", "--exclude-standard"])
        else:
            gitlinks = self._gitlinks(["git", "-c", "core.fsmonitor=false"])
        paths = set(os.fsdecode(p) for p in result.stdout.split(b"\0") if p)
        pending = sorted(paths, reverse=True)
        selected = set()
        while pending:
            name = PurePosixPath(pending.pop()).as_posix()
            if name in selected or set(PurePosixPath(name).parts) & EXCLUDED:
                continue
            selected.add(name)
            if len(selected) > MAX_FILES:
                raise CheckpointLimit(
                    f"This workspace has more than {MAX_FILES:,} files outside ignore rules."
                )
            path = self._path(name, allow_blocked=True)
            # Git lists gitlinks and embedded repositories as directories rather
            # than listing their files. Expand each initialized repository using
            # its own index/ignore rules, without following directory symlinks.
            if path is not None and path.is_dir() and not path.is_symlink():
                children, nested = self._repository_files(path, gitlink=name in gitlinks)
                gitlinks.update(f"{name}/{child}" for child in nested)
                pending.extend(sorted((f"{name}/{child}" for child in children), reverse=True))
        return sorted(selected)

    def _gitlinks(self, command):
        result = self._command([*command, "ls-files", "--stage", "-z", "--", "."])
        return {
            os.fsdecode(record.partition(b"\t")[2])
            for record in result.stdout.split(b"\0")
            if record.startswith(b"160000 ")
        }

    def _repository_files(self, directory, *, gitlink):
        command = ["git", "-c", "core.fsmonitor=false", "-C", str(directory)]
        owner = self._command([*command, "rev-parse", "--show-toplevel"], check=False)
        if owner.returncode or Path(os.fsdecode(owner.stdout).strip()).resolve() != directory:
            # An uninitialized or missing submodule can have no content to save.
            # If files exist, fail before claiming a complete snapshot: a parent
            # repository's relative listing cannot describe this directory safely.
            if gitlink:
                with os.scandir(directory) as entries:
                    if any(entry.name not in EXCLUDED for entry in entries):
                        raise ToolError(
                            "Checkpoint cannot capture repository directory "
                            f"{directory.relative_to(self.root)}. Initialize or repair the "
                            "submodule before continuing."
                        )
            return [], set()
        result = self._command(
            [*command, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "."]
        )
        return (
            [os.fsdecode(path) for path in result.stdout.split(b"\0") if path],
            self._gitlinks(command),
        )

    def _path(self, name, *, allow_blocked=False):
        relative = PurePosixPath(name)
        if (
            not relative.parts
            or relative.is_absolute()
            or ".." in relative.parts
            or set(relative.parts) & EXCLUDED
        ):
            raise ToolError("Unsafe checkpoint path.")
        path = self.root / name
        # A parent symlink can redirect an otherwise relative restore to unrelated data.
        # For snapshots, a former child below a new file/symlink is simply absent.
        # Inspect parents from the root down so no check follows that new symlink.
        for parent in reversed(path.parents):
            if parent == self.root or not parent.is_relative_to(self.root):
                continue
            if parent.is_symlink():
                if allow_blocked:
                    return None
                raise ToolError(f"Checkpoint path has a symlink parent: {name}")
            if parent.exists() and not parent.is_dir():
                if allow_blocked:
                    return None
                raise ToolError(f"Checkpoint path has a non-directory parent: {name}")
        return path

    def _entry(self, name, *, store=False, allow_blocked=False):
        path = self._path(name, allow_blocked=allow_blocked)
        if path is None:
            return None
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if stat.S_ISDIR(info.st_mode):
            return {"kind": "directory"}
        if stat.S_ISREG(info.st_mode) and info.st_size > MAX_FILE:
            # Too large to copy on every turn. Its changes are still detected and
            # reported; only its content cannot be restored.
            return {
                "kind": "unsaved",
                "reason": "larger than 16 MiB",
                "size": info.st_size,
                "mtime_ns": info.st_mtime_ns,
            }
        if not (stat.S_ISLNK(info.st_mode) or stat.S_ISREG(info.st_mode)):
            return {"kind": "unsaved", "reason": "special file", "size": 0, "mtime_ns": 0}
        stamp = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode)
        if store:
            # Snapshots run several times per turn; unchanged files need no re-read.
            # Restore and conflict checks never take this shortcut.
            cached = self._stats.get(name)
            if cached and cached[0] == stamp and cached[1]["oid"] in self._known:
                return dict(cached[1])
        if stat.S_ISLNK(info.st_mode):
            raw = os.fsencode(os.readlink(path))
            kind, mode = "symlink", 0o777
        else:
            with path.open("rb") as stream:
                raw = stream.read(MAX_FILE + 1)
            if len(raw) > MAX_FILE:  # grew while being read
                return {
                    "kind": "unsaved",
                    "reason": "larger than 16 MiB",
                    "size": len(raw),
                    "mtime_ns": info.st_mtime_ns,
                }
            kind, mode = "file", stat.S_IMODE(info.st_mode)
        oid = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
        entry = {"oid": oid, "kind": kind, "mode": mode, "size": len(raw)}
        if store:
            self._store(oid, raw)
            if time.time_ns() - info.st_mtime_ns > RACY_NS:
                self._stats[name] = (stamp, dict(entry))
            else:
                self._stats.pop(name, None)
        return entry

    def _store(self, oid, raw):
        """Write a loose blob directly: one process per file made large repos unusable."""
        if oid in self._known:
            return
        directory = self.repo / "objects" / oid[:2]
        target = directory / oid[2:]
        if target.exists() or oid in self._packed_objects():
            self._known.add(oid)
            return
        try:
            directory.mkdir(exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(dir=directory, prefix="tmp_obj_")
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(zlib.compress(f"blob {len(raw)}\0".encode() + raw))
                os.chmod(temporary, 0o444)
                os.replace(temporary, target)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(temporary)
                raise
        except OSError:
            # Packed or unusual object stores still work through Git itself.
            self._git(["hash-object", "-w", "--stdin"], raw)
        self._known.add(oid)

    def _packed_objects(self):
        """Object IDs held in packs (after compaction); listed once per process."""
        if self._packed is None:
            self._packed = set()
            if any((self.repo / "objects" / "pack").glob("*.idx")):
                listing = self._git(["cat-file", "--batch-all-objects", "--batch-check"])
                self._packed = {
                    line.split(b" ", 1)[0].decode() for line in listing.stdout.split(b"\n") if line
                }
        return self._packed

    def _read_object(self, oid):
        try:
            raw = zlib.decompress((self.repo / "objects" / oid[:2] / oid[2:]).read_bytes())
            header, _, body = raw.partition(b"\0")
            if header == f"blob {len(body)}".encode():
                return body
        except (OSError, zlib.error):
            pass
        return self._git(["cat-file", "blob", oid]).stdout

    def compact(self):
        """Pack the object store without losing any undo data. The earlier content of an
        ignored file is in no checkpoint commit, so unreachable objects are kept."""
        self._acquire()
        try:
            if self.pending:
                raise ToolError("Finish or stop the active turn before compacting checkpoints.")
            before = sum(p.stat().st_size for p in self.repo.rglob("*") if p.is_file())
            try:
                subprocess.run(
                    ["git", "--git-dir=" + str(self.repo), "gc", "--quiet", "--no-prune"],
                    cwd=self.root,
                    env=git_environment(),
                    capture_output=True,
                    timeout=900,
                    check=True,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise ToolError("Checkpoint compaction failed; nothing was removed.") from exc
            self._known.clear()
            self._packed = None
            after = sum(p.stat().st_size for p in self.repo.rglob("*") if p.is_file())
            return before, after
        finally:
            self._release()

    def track(self, path):
        """Record a file a tool is about to write, even if Git ignores it.

        Snapshots list only files Git would track or show as untracked, so an edit
        to an ignored file (for example .env) was invisible to undo.
        """
        if not self.pending:
            return
        try:
            name = Path(path).resolve().relative_to(self.root).as_posix()
            before = self.pending["before"]["entries"]
            tracked = self.pending.setdefault("tracked", [])
            if name in before or name in tracked:
                return
            entry = self._entry(name, store=True, allow_blocked=True)
        except (ToolError, OSError, ValueError):
            return  # outside the workspace or in an excluded folder: not checkpointed
        if entry is not None and entry["kind"] != "directory":
            before[name] = entry
            # The start boundary changed after it was stored; store it again on save.
            self.pending["before"].pop("entries_ref", None)
        tracked.append(name)

    def _snapshot(self):
        entries = {}
        total = 0
        names = set(self._files())
        # Git omits empty directories. Keep directories observed at a previous
        # file/directory transition so later boundaries can restore them exactly.
        if self.history and "after" in self.history[-1]:
            names.update(
                name
                for name, entry in self.history[-1]["after"]["entries"].items()
                if entry["kind"] == "directory"
            )
        if self.pending:
            # A changed ignore rule must not hide a file present in the before snapshot.
            names.update(self.pending["before"]["entries"])
            names.update(self.pending.get("tracked", []))
        if len(names) > MAX_FILES:
            raise CheckpointLimit(
                f"This workspace has more than {MAX_FILES:,} files outside ignore rules."
            )
        for name in sorted(names):
            entry = self._entry(name, store=True, allow_blocked=True)
            if entry is None:
                continue
            entries[name] = entry
            if entry["kind"] in {"directory", "unsaved"}:
                continue
            total += entry["size"]
            if total > MAX_TOTAL:
                raise CheckpointLimit(
                    "This workspace holds more than 1 GiB of files outside ignore rules."
                )
        # Nonempty directories are already represented by their descendants. Only
        # retain an explicit marker when removing it would lose an observed boundary.
        entries = {
            name: entry
            for name, entry in entries.items()
            if entry["kind"] != "directory"
            or not any(other.startswith(name + "/") for other in entries)
        }
        self._git(["read-tree", "--empty"])
        records = bytearray()
        for name, entry in entries.items():
            if entry["kind"] in {"directory", "unsaved"}:
                continue
            mode = (
                "120000"
                if entry["kind"] == "symlink"
                else "100755"
                if entry["mode"] & 0o111
                else "100644"
            )
            records.extend(f"{mode} {entry['oid']}\t".encode() + os.fsencode(name) + b"\0")
        self._git(["update-index", "-z", "--index-info"], bytes(records))
        tree = self._git(["write-tree"]).stdout.decode().strip()
        parent = self._git(["rev-parse", "--verify", "refs/heads/checkpoints"], check=False)
        args = ["commit-tree", tree]
        if parent.returncode == 0:
            args += ["-p", parent.stdout.decode().strip()]
        commit = self._git(args, b"Smok workspace checkpoint\n").stdout.decode().strip()
        self._git(["update-ref", "refs/heads/checkpoints", commit])
        return {"commit": commit, "entries": entries}

    @staticmethod
    def changed(before, after):
        return sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))

    def _abandon_pending(self):
        # Without a reliable end boundary, keep the backup but never attribute
        # subsequent user changes to this turn or offer an automatic undo.
        if self.pending:
            self.history.append({**self.pending, "abandoned": True, "changes": []})
            self.pending = None

    def _turn_snapshot(self):
        """A turn can outgrow the limits at any boundary. Keep the lock until finish."""
        try:
            return self._snapshot()
        except CheckpointLimit as exc:
            self._abandon_pending()
            self.unavailable = (
                f"{exc} Undo and full workspace review are unavailable for this turn. "
                "Edits still apply. Ignore large generated folders to restore checkpoints."
            )
            self._save()
            return None

    def begin(self):
        self._acquire()
        try:
            self.unavailable = None
            self._abandon_pending()  # A previous process exited before finishing.
            before = self._turn_snapshot()
            if before is None:
                return None
            self.pending = {"id": len(self.history) + 1, "before": before}
            self._save()
            return self.pending["id"]
        except BaseException:
            self._release()
            raise

    @staticmethod
    def _restorable(paths, first, second):
        """Split changed paths into those with saved content on both sides and the rest."""
        skipped = [
            name
            for name in paths
            if "unsaved"
            in {(first.get(name) or {}).get("kind"), (second.get(name) or {}).get("kind")}
        ]
        return [name for name in paths if name not in skipped], skipped

    def finish(self):
        if self.lock is None:
            return None
        try:
            if not self.pending:
                return None
            after = self._turn_snapshot()
            if after is None:
                return None
            before = self.pending["before"]["entries"]
            changes = self.changed(before, after["entries"])
            record = {
                **self.pending,
                "after": after,
                "undone": False,
                "changes": changes,
                "at": int(time.time()),
            }
            record.pop("tracked", None)
            skipped = self._restorable(changes, before, after["entries"])[1]
            if skipped:
                record["unrestorable"] = skipped
            self.history.append(record)
            self.pending = None
            self._save()
            return record
        finally:
            self._release()

    def _blob(self, entry):
        oid = entry["oid"]
        if not isinstance(oid, str) or not re.fullmatch(r"[0-9a-f]{40}", oid):
            raise ToolError("Invalid checkpoint object ID.")
        return self._read_object(oid)

    def review(self):
        if self.lock is None or not self.pending:
            return "", "", []
        current = self._turn_snapshot()
        if current is None:
            return "", "", []
        before, after = self.pending["before"]["entries"], current["entries"]
        changes = self.changed(before, after)
        signature = (
            hashlib.sha256(json.dumps(after, sort_keys=True).encode()).hexdigest()
            if changes
            else ""
        )
        pieces = ["Changed files: " + bounded(", ".join(changes), 2000) + "\n"] if changes else []
        for name in changes[:20]:
            if self._restorable([name], before, after)[1]:
                pieces.append(f"Large or special file changed (content not captured): {name}\n")
                continue
            old = (
                self._blob(before[name])
                if name in before and before[name]["kind"] != "directory"
                else b""
            )
            new = (
                self._blob(after[name])
                if name in after and after[name]["kind"] != "directory"
                else b""
            )
            if (
                name in before
                and name in after
                and "mode" in before[name]
                and "mode" in after[name]
                and before[name]["mode"] != after[name]["mode"]
            ):
                pieces.append(
                    f"Mode changed: {name}: {before[name]['mode']:o} -> {after[name]['mode']:o}\n"
                )
            if b"\0" in old or b"\0" in new:
                pieces.append(f"Binary file changed: {name}\n")
            else:
                pieces.extend(
                    difflib.unified_diff(
                        old.decode(errors="replace").splitlines(True),
                        new.decode(errors="replace").splitlines(True),
                        fromfile=f"before/{name}",
                        tofile=f"after/{name}",
                    )
                )
            if sum(map(len, pieces)) > 12000:
                break
        return signature, bounded("".join(pieces), 12000), changes

    def _restore(self, name, entry):
        path = self._path(name)
        if entry is None:
            path.unlink(missing_ok=True)
            return
        if entry["kind"] == "directory":
            path.mkdir(parents=True, exist_ok=True)
            return
        raw = self._blob(entry)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".smok-restore-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                if entry["kind"] == "file":
                    stream.write(raw)
            if entry["kind"] == "symlink":
                os.unlink(temporary)
                os.symlink(os.fsdecode(raw), temporary)
            else:
                os.chmod(temporary, entry["mode"])
            os.replace(temporary, path)
        finally:
            if os.path.lexists(temporary):
                os.unlink(temporary)

    def _conflicts(self, paths, expected, desired):
        """Compare leaves and implicit directories before changing any bytes."""
        directories = {
            str(parent)
            for name in expected
            for parent in PurePosixPath(name).parents
            if str(parent) != "."
        }
        conflicts = set()
        for name in paths:
            actual = self._entry(name, allow_blocked=name not in expected)
            wanted = expected.get(name)
            if wanted is None and name in directories:
                wanted = {"kind": "directory"}
            if actual != wanted:
                conflicts.add(name)
            # Replacing a directory would also destroy ignored or newly added children.
            # Check all descendants, including empty directories, without following links.
            if (
                actual == {"kind": "directory"}
                and name in desired
                and desired[name]["kind"] != "directory"
            ):
                for root, folders, files in os.walk(self.root / name, followlinks=False):
                    for child in folders + files:
                        path = Path(root) / child
                        relative = path.relative_to(self.root).as_posix()
                        if path.is_symlink() or not path.is_dir():
                            if relative not in expected or relative not in paths:
                                conflicts.add(relative)
                        elif relative not in directories:
                            conflicts.add(relative)
        return sorted(conflicts)

    def _apply(self, paths, desired):
        # Remove old leaves before creating descendants, and descendants before their
        # replacement parent. Empty directories are removed only to restore a leaf.
        for name in sorted(paths, key=lambda p: (-len(PurePosixPath(p).parts), p)):
            if name not in desired or desired[name]["kind"] == "directory":
                entry = self._entry(name, allow_blocked=True)
                if entry is not None and entry["kind"] != "directory":
                    self._restore(name, None)
        for name in sorted(paths, key=lambda p: (len(PurePosixPath(p).parts), p)):
            if name not in desired:
                continue
            path = self._path(name)
            if desired[name]["kind"] != "directory" and path.is_dir() and not path.is_symlink():
                for root, _, _ in os.walk(path, topdown=False, followlinks=False):
                    Path(root).rmdir()  # Never recursively delete an unexpected file.
            self._restore(name, desired[name])

    def undo(self):
        self._acquire()
        try:
            if self.pending:
                raise ToolError(
                    "An interrupted checkpoint has no end snapshot; review its backup manually."
                )
            record = next(
                (r for r in reversed(self.history) if r.get("changes") and not r.get("undone")),
                None,
            )
            if record is None:
                raise ToolError("No completed changes to undo.")
            before, after = record["before"]["entries"], record["after"]["entries"]
            # Files too large to save are reported, never guessed at or deleted.
            paths, skipped = self._restorable(record["changes"], before, after)
            if skipped:
                record["unrestorable"] = skipped
            conflicts = self._conflicts(paths, after, before)
            if conflicts:
                raise ToolError(
                    "Undo refused: files changed since Smok's turn: " + ", ".join(conflicts)
                )
            try:
                self._apply(paths, before)
            except BaseException:
                with contextlib.suppress(OSError, ToolError):
                    self._apply(paths, after)
                raise
            record["undone"] = True
            record["undone_after"] = self.history[-1]["id"]
            self._save()
            return record
        finally:
            self._release()

    def list(self):
        self._load()
        return [
            {
                "id": r["id"],
                "changes": r.get("changes", []),
                "undone": r.get("undone", False),
                "abandoned": r.get("abandoned", False),
                # When it was finished, which older and interrupted ones don't say, and the
                # one it went back to.
                **{key: r[key] for key in ("at", "restored_from") if key in r},
            }
            for r in self.history
        ]

    def restore_changes(self, identifier):
        """The files that restoring a completed boundary would change, without doing it."""
        self._load()
        target = next((r for r in self.history if r["id"] == identifier), None)
        if not target or "after" not in target:
            raise ToolError("Choose a completed checkpoint.")
        if any("after" not in r for r in self.history if r["id"] > identifier):
            raise ToolError("An interrupted checkpoint prevents an automatic restore.")
        now, then = self._left_by_smok(), target["after"]["entries"]
        paths, skipped = self._restorable(self.changed(now, then), now, then)
        return {"id": identifier, "changes": paths, "unrestorable": skipped}

    def _left_by_smok(self):
        """The files as Smok last left them: the newest boundary, less any undo made since.

        An undo makes no boundary of its own, so the newest one can still hold its change.
        """
        newest = self.history[-1]
        entries = dict(newest["after"]["entries"])
        for record in reversed(self.history):  # The order they were undone in.
            if record.get("undone_after", 0) < newest["id"]:
                continue
            before, after = record["before"]["entries"], record["after"]["entries"]
            for path in self._restorable(record["changes"], before, after)[0]:
                entries.pop(path, None)
                if path in before:
                    entries[path] = before[path]
        return entries

    def restore_to(self, identifier):
        """Restore a completed boundary as a new, undoable checkpoint."""
        self._acquire()
        try:
            if self.pending:
                raise ToolError("Finish or stop the active turn before restoring.")
            target = next((r for r in self.history if r["id"] == identifier), None)
            if not target or "after" not in target:
                raise ToolError("Choose a completed checkpoint.")
            if any("after" not in r for r in self.history if r["id"] > identifier):
                raise ToolError("An interrupted checkpoint prevents an automatic restore.")
            expected = self._left_by_smok()
            desired = target["after"]["entries"]
            paths, skipped = self._restorable(self.changed(expected, desired), expected, desired)
            conflicts = self._conflicts(paths, expected, desired)
            if conflicts:
                raise ToolError(
                    "Restore refused: files changed outside Smok: " + ", ".join(conflicts)
                )
            before = self._snapshot()
            try:
                self._apply(paths, desired)
                after = self._snapshot()
            except BaseException:
                with contextlib.suppress(OSError, ToolError):
                    self._apply(paths, before["entries"])
                raise
            record = {
                "id": len(self.history) + 1,
                "before": before,
                "after": after,
                "changes": paths,
                "undone": False,
                "at": int(time.time()),
                "restored_from": identifier,
                **({"unrestorable": skipped} if skipped else {}),
            }
            self.history.append(record)
            self._save()
            return record
        finally:
            self._release()

    def branch_to(self, identifier, destination):
        """Export a checkpoint into a new directory without changing the source workspace."""
        self._acquire()
        try:
            target = next((r for r in self.history if r["id"] == identifier), None)
            if self.pending or not target or "after" not in target:
                raise ToolError("Choose a completed checkpoint after the active turn ends.")
            if destination.exists():
                raise ToolError("Branch destination already exists.")
            destination.mkdir(parents=True, mode=0o700)
            # Restore regular files first: a saved symlink must never redirect a later write.
            entries = target["after"]["entries"]
            branch = Checkpoints(destination)
            for name, entry in sorted(
                entries.items(), key=lambda item: item[1]["kind"] == "symlink"
            ):
                path = branch._path(name)
                path.parent.mkdir(parents=True, exist_ok=True)
                if entry["kind"] == "directory":
                    path.mkdir(exist_ok=True)
                    continue
                if entry["kind"] == "unsaved":
                    continue  # content was never copied; the branch starts without it
                raw = self._blob(entry)
                if entry["kind"] == "symlink":
                    os.symlink(os.fsdecode(raw), path)
                else:
                    path.write_bytes(raw)
                    path.chmod(entry["mode"])
            return destination
        finally:
            self._release()
