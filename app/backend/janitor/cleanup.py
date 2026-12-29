"""Approval-bound, local Janitor operations. All paths originate in a server scan."""

from backend.platform.database import migrate
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import stat
import subprocess
import threading
import time
from collections import Counter
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from backend.platform import diskusage
from backend.janitor import scan as janitor
from backend.janitor import lfs_cache
from backend.janitor import lfs_remote
from backend.repositories import git as repo

try:
    from PIL import Image, ImageOps
except ImportError:
    Image = None


class Blocked(Exception):
    pass


def require(condition, reason="Item changed. Rescan before cleaning."):
    if not condition:
        raise Blocked(reason)


def plain(path):
    require(path.is_absolute() and not str(path).startswith(("//", "\\\\")))
    require(
        path.resolve(strict=True) == path and not janitor.reparse(path),
        "Linked or moved location",
    )


def file_path(t):
    require(t.kind in {"generation", "screen", "decision"} and not t.guard)
    plain(t.root)
    path = t.root / t.rel
    require(
        path.is_relative_to(t.root)
        and ".." not in Path(t.rel).parts
        and ":" not in t.rel
    )
    plain(path)
    for parent in path.parents:
        if parent == t.root:
            break
        require(
            not janitor.reparse(parent) and not (parent / ".git").exists(),
            "Nested checkout or linked folder",
        )
    info = path.stat()
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_size == t.size
        and str(info.st_mtime_ns) == t.version
    )
    return path


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def lfs_bytes(t, pointer):
    oid, size = pointer
    path = t.common / "lfs" / "objects" / oid[:2] / oid[2:4] / oid
    plain(path)
    require(
        size <= 64 * 1024**2 and path.is_file() and path.stat().st_size == size,
        "LFS preview unavailable",
    )
    with path.open("rb") as f:
        content = f.read(size + 1)
    require(
        len(content) == size and hashlib.sha256(content).hexdigest() == oid,
        "LFS content mismatch",
    )
    return content


def preview(t, large):
    cached = isinstance(t, lfs_cache.Object)
    require(t and (cached or t.image) and t.size <= 64 * 1024**2)
    if cached:
        path = t.path
        plain(path)
        require(identity(path.stat()) == t.stamp)
        pointer = None
    else:
        path = file_path(t)
        pointer = janitor.lfs_pointer(path, t.size)
    content = lfs_bytes(t, pointer) if pointer else None
    if Image is None:
        mime = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".avif": "image/avif",
            ".bmp": "image/bmp",
        }.get(path.suffix.lower())
        require(mime and (pointer[1] if pointer else t.size) <= 8 * 1024**2)
        return content if pointer else path.read_bytes(), mime
    bound = 1800 if large else 384
    with Image.open(
        io.BytesIO(content) if pointer else path,
        formats=["PNG", "JPEG", "WEBP", "BMP", "TIFF", "GIF", "AVIF"]
        if "AVIF" in Image.registered_extensions().values()
        else ["PNG", "JPEG", "WEBP", "BMP", "TIFF", "GIF"],
    ) as source:
        require(source.width * source.height <= 40_000_000)
        source.thumbnail((bound, bound))
        copy = ImageOps.exif_transpose(source).convert("RGBA")
        copy.info.clear()
        data = io.BytesIO()
        copy.save(data, format="PNG", compress_level=2)
        return data.getvalue(), "image/png"


def common(root):
    return Path(
        repo.git(
            root, "rev-parse", "--path-format=absolute", "--git-common-dir"
        ).strip()
    )


def registered(t):
    plain(t.common)
    plain(t.root)
    require(common(t.root) == t.common and repo.discover(t.root) == t.root)
    entries = list(janitor.trees(t.root))
    row = next((e for e in entries if Path(e["worktree"]) == t.root), None)
    require(
        row and not any(k in row for k in ("locked", "prunable", "bare")),
        "Checkout locked or unavailable",
    )
    return entries, row


def git_ready(t, rec, entries, row):
    branch = t.rel
    require(
        branch
        and branch.lower() not in janitor.PROTECTED
        and not branch.lower().startswith(("release/", "hotfix/", "-"))
        and not t.guard
    )
    ref = "refs/heads/" + branch
    require(repo.git(t.root, "rev-parse", "--verify", ref).strip() == t.version)
    # Re-check default branch and merge evidence at both plan and execution.
    try:
        base = repo.git(t.root, "symbolic-ref", "refs/remotes/origin/HEAD").strip()
        require(
            base.startswith("refs/remotes/origin/")
            and branch != base.removeprefix("refs/remotes/origin/")
        )
    except subprocess.CalledProcessError:
        names = repo.git(
            t.root, "for-each-ref", "--format=%(refname)", "refs/heads"
        ).splitlines()
        base = next(
            (
                "refs/heads/" + b
                for b in ("main", "master", "trunk", "develop")
                if "refs/heads/" + b in names
            ),
            None,
        )
    if t.reason.startswith("Merged in #"):
        proof = (repo.origin(t.root), branch, t.version)
        require(
            any(m[:3] == proof for m in rec.archive.merged_heads()),
            "PR evidence has expired",
        )
    else:
        require(base and base != ref, "Default branch unavailable")
        require(
            t.reason
            == "Merged into "
            + base.removeprefix("refs/remotes/").removeprefix("refs/heads/"),
            "Default branch changed",
        )
        repo.git(
            t.root,
            "--no-replace-objects",
            "merge-base",
            "--is-ancestor",
            t.version,
            base,
        )
    if t.kind == "branch":
        require(
            not any(x.get("branch") == ref for x in entries), "Branch is checked out"
        )
        return "Remove local branch · keep recovery ref", t.version
    require(
        t.kind == "worktree"
        and row != entries[0]
        and row.get("branch") == ref
        and row.get("HEAD") == t.version
    )
    require(
        t.root != Path.home()
        and t.root.parent != t.root
        and not Path.cwd().is_relative_to(t.root)
    )
    require(
        rec.feed
        and not rec.feed.get("warnings")
        and abs(time.time() - rec.feed["now"]) < 35,
        "Session status unavailable",
    )
    roots = rec.repositories.known()
    require(roots and not any(p.is_relative_to(t.root) for p in roots), "Session attached")
    require(t.reason.startswith("Merged into "), "Default branch ancestry unverified")
    clean, issue = janitor.checkout_status(t.root)
    require(clean is True, issue or "Checkout status unavailable")
    return "Remove clean checkout · keep branch", t.version


def file_states(root, paths):
    # Resolve literal pathspecs together during review. At approval the same
    # checks run individually just before each move.
    args = ("--literal-pathspecs",)
    files = repo.git(root, *args, "ls-files", "-v", "-z", "--", *paths)
    tracked = {}
    for row in files.split("\0"):
        if row:
            name = os.path.normcase(row[2:])
            tracked[name] = row.startswith("H ") and tracked.get(name, True)
    if tracked:
        status = repo.git(
            root,
            *args,
            "status",
            "--porcelain=v1",
            "-z",
            "--no-renames",
            "--untracked-files=no",
            "--",
            *paths,
        )
        for row in status.split("\0"):
            if row:
                tracked[os.path.normcase(row[3:])] = False
    return {p: tracked.get(os.path.normcase(p)) for p in paths}


def check(t, rec, verified, review=None, recovery=None):
    if t.kind in ("branch", "worktree"):
        entries, row = registered(t)
        return git_ready(t, rec, entries, row)
    path = file_path(t)
    # Scope checkout discovery to one step of one batch. The apply pass starts
    # fresh and each individual file still gets a status and content check.
    if (t.root, t.common) not in verified:
        registered(t)
        verified.add((t.root, t.common))
    if t.image:
        require(
            not janitor.APPROVED.search(janitor.UNAPPROVED.sub("", t.rel)),
            "Approved art",
        )
        require(
            not path.with_suffix(".approved").exists()
            and not Path(str(path) + ".approved").exists(),
            "Approval marker found",
        )
        side = path.with_suffix(".json")
        if side.exists():
            plain(side)
            require(side.stat().st_size < 65536, "Approval record too large")
            meta = json.loads(side.read_text(encoding="utf-8-sig"))
            require(
                isinstance(meta, dict)
                and meta.get("approved") is not True
                and str(meta.get("status", "")).lower() not in ("accepted", "approved"),
                "Approved or unclear art record",
            )
        if t.kind == "generation":
            require(
                janitor.art_reason(
                    path, t.rel, {side.name.lower()} if side.exists() else set()
                )
                == t.reason,
                "Review status changed",
            )
    else:
        require(
            t.kind == "decision"
            and "· line " not in t.reason
            and "log" not in path.stem.lower()
            and janitor.decision(path, t.rel) == t.reason,
            "Shared decision record",
        )
    if review is None:
        tracked = file_states(t.root, [t.rel])[t.rel]
    else:
        paths, states = review[t.root]
        if t.rel not in states:
            chunk = [t.rel]
            length = len(t.rel)
            while paths and len(chunk) < 64 and length + len(paths[-1]) < 12000:
                rel = paths.pop()
                if rel != t.rel and rel not in states:
                    chunk.append(rel)
                    length += len(rel)
            states.update(file_states(t.root, chunk))
        tracked = states[t.rel]
    require(tracked is not False, "Tracked file has local changes")
    require(
        path.stat().st_dev == (recovery or Path(__file__)).stat().st_dev,
        "Different drive from recovery folder",
    )
    action = "Move to recovery"
    if t.image and (pointer := janitor.lfs_pointer(path, t.size)):
        lfs_bytes(t, pointer)
        action = "Move Git LFS pointer to recovery · keep cached image"
    return action + (" · tracked deletion" if tracked else ""), digest(path)


def move(source, dest):
    # Never overwrite an existing destination or fall back to a recursive copy.
    if os.name == "nt":
        source.rename(dest)
    else:
        os.link(source, dest, follow_symlinks=False)
        source.unlink()


def execute(t, version, bin_dir, handle):
    if t.kind == "branch":
        repo.git(
            t.root,
            "update-ref",
            "refs/incubator-trash/" + handle,
            version,
            "0" * len(version),
        )
        # Native safe delete refuses a checked-out or unmerged branch.
        try:
            require(
                repo.git(t.root, "rev-parse", "--verify", "refs/heads/" + t.rel).strip()
                == version
            )
            repo.git(t.root, "branch", "--delete", "--", t.rel)
        except (Blocked, subprocess.CalledProcessError):
            repo.git(
                t.root, "update-ref", "-d", "refs/incubator-trash/" + handle, version
            )
            raise
    elif t.kind == "worktree":
        entries = list(janitor.trees(t.root))
        require(
            entries
            and any(
                Path(row["worktree"]) == t.root
                and row.get("branch") == "refs/heads/" + t.rel
                and row.get("HEAD") == version
                and "locked" not in row
                for row in entries[1:]
            )
        )
        root = Path(entries[0]["worktree"])
        require(root != t.root and common(root) == t.common)
        repo.git(root, "worktree", "remove", "--", str(t.root), timeout=None)
    else:
        move(file_path(t), bin_dir / handle)


def restore(t, version, bin_dir, handle):
    plain(t.common)
    if t.kind == "branch":
        backup = "refs/incubator-trash/" + handle
        require(repo.git(t.common, "rev-parse", "--verify", backup).strip() == version)
        repo.git(
            t.common, "update-ref", "refs/heads/" + t.rel, version, "0" * len(version)
        )
        repo.git(t.common, "update-ref", "-d", backup, version)
    elif t.kind == "worktree":
        plain(t.root.parent)
        require(not os.path.lexists(t.root), "Destination already exists")
        require(
            repo.git(t.common, "rev-parse", "--verify", "refs/heads/" + t.rel).strip()
            == version
        )
        repo.git(t.common, "worktree", "add", "--", str(t.root), t.rel, timeout=None)
    else:
        dest = t.root / t.rel
        plain(dest.parent)
        require(
            common(t.root) == t.common and not os.path.lexists(dest),
            "Destination exists or checkout changed",
        )
        backup = bin_dir / handle
        plain(backup)
        require(digest(backup) == version, "Recovery file changed")
        move(backup, dest)


ERRORS = (*janitor.GIT_ERRORS, KeyError, sqlite3.Error, RecursionError)


def message(error):
    return (
        str(error)
        if isinstance(error, Blocked)
        else "Unavailable or changed. Check the repository and rescan."
    )


def identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink


def bin_entry(folder, handle, item, version, links, approved=None):
    """Only server-issued backup handles can name files or refs. Never use the original destination."""
    require(re.fullmatch("[0-9a-f]{32}", handle), "Invalid recovery handle")
    kind = item["kind"]
    if kind == "worktree":
        return "Forget worktree restore record", 0, ()
    if kind == "branch":
        location = Path(item["common"])
        plain(location)
        require(location.is_dir() and common(location) == location)
        ref = "refs/incubator-trash/" + handle
        require(
            re.fullmatch("(?:[0-9a-f]{40}|[0-9a-f]{64})", version)
            and repo.git(location, "rev-parse", "--verify", ref).strip() == version,
            "Branch backup changed",
        )
        if approved is not None:
            repo.git(location, "update-ref", "--no-deref", "-d", ref, version)
        return "Remove branch backup", 0, ()
    require(kind in {"screen", "decision", "generation"}, "Unknown recovery item")
    path = folder / handle
    plain(folder)
    plain(path)
    info = path.stat()
    require(
        stat.S_ISREG(info.st_mode) and info.st_size == item["size"],
        "Recovery file changed",
    )
    stamp = identity(info)
    with path.open("rb") as f:
        require(identity(os.fstat(f.fileno())) == stamp)
        size = diskusage.allocation(f)
        require(
            hashlib.file_digest(f, "sha256").hexdigest() == version,
            "Recovery file changed",
        )
    action = (
        "Delete Git LFS pointer only"
        if janitor.lfs_pointer(path, info.st_size)
        else "Delete file permanently"
    )
    plain(path)
    require(identity(path.stat()) == stamp, "Recovery file changed")
    # Count each allocation only when this batch covers the final hard link.
    key = stamp[:2]
    count = links[key]
    if approved is not None:
        original = (*stamp[:-1], info.st_nlink + count)
        require(approved == (original, size), "Recovery file changed since preview")
        path.unlink()
    links[key] += 1
    last_link = info.st_nlink == (links[key] if approved is None else 1)
    return action, size if last_link else 0, (stamp, size)


def cache_progress(callback, source, index, total):
    def report(stage, done=0, count=0):
        if callback:
            callback(
                done,
                count,
                stage=stage,
                repository=source[2],
                repositoryIndex=index + 1,
                repositoryCount=total,
            )

    return report


def schema_v1(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS records(batch TEXT, at REAL, handle TEXT PRIMARY KEY, item TEXT, version TEXT, state TEXT)"
    )


class Service:
    def __init__(self, folder, session_guard=None):
        self.folder = folder
        self.session_guard = session_guard
        self.cache_roots = {}
        self.targets = {}
        self.lock = threading.Lock()
        self.stopping = False
        self.pending = {}
        self.bin_pending = {}
        self.cache_pending = {}
        self.cache_previews = {}
        self.images = threading.BoundedSemaphore(2)

    def begin_stop(self):
        # Serialize admission with request(), including clients that already
        # passed HTTP validation but are still waiting for the cleanup lock.
        if not self.lock.acquire(blocking=False):
            return False
        try:
            self.stopping = True
            return True
        finally:
            self.lock.release()

    def publish(self, targets, cache_roots=None):
        self.targets = targets
        self.cache_roots = cache_roots or {}

    def check_session(self, t, rec):
        if (
            t.kind == "worktree"
            and self.session_guard
            and (issue := self.session_guard(rec.feed)(t.root))
        ):
            raise Blocked(issue)

    def image(self, ident, large):
        with self.images:
            try:
                target = self.targets.get(ident)
                if not target:
                    for expires, objects in self.cache_previews.copy().values():
                        if expires > time.monotonic() and ident in objects:
                            target = objects[ident]
                            break
                return preview(target, large)
            except Exception as exc:
                if Image and isinstance(exc, Image.DecompressionBombError):
                    raise Blocked("Image too large") from exc
                raise

    def database(self):
        self.folder.mkdir(exist_ok=True)
        plain(self.folder)
        db = sqlite3.connect(self.folder / "history.sqlite3", isolation_level=None)
        migrate(db, schema_v1)
        self.reconcile(db)
        return db

    def reconcile(self, db):
        # A crash can split the filesystem operation and its receipt. Never
        # retry a destructive action. Promote only provable, restorable moves.
        for handle, raw, version in db.execute(
            "SELECT handle,item,version FROM records WHERE state='pending'"
        ).fetchall():
            try:
                item = json.loads(raw)
                bin_entry(self.folder, handle, item, version, Counter())
                if item["kind"] in ("worktree", "branch"):
                    location = Path(item["common"])
                    plain(location)
                    require(common(location) == location)
                    ref = "refs/heads/" + item["rel"]
                    if item["kind"] == "worktree":
                        require(not os.path.lexists(item["root"]))
                        require(repo.git(location, "rev-parse", "--verify", ref).strip() == version)
                    else:
                        require(not repo.git(location, "branch", "--list", "--", item["rel"]).strip())
                db.execute("UPDATE records SET state='saved' WHERE handle=? AND state='pending'", (handle,))
            except (Blocked, TypeError, *ERRORS):
                # A missing drive may become available at the next startup.
                continue

    def history(self):
        path = self.folder / "history.sqlite3"
        if not path.exists():
            return []
        plain(self.folder)
        with self.lock, closing(self.database()) as db:
            groups = {}
            for batch, at, raw in db.execute(
                "SELECT batch,at,item FROM records WHERE state='saved' ORDER BY at DESC"
            ):
                item = json.loads(raw)
                group = groups.setdefault(
                    batch, {"batch": batch, "at": at, "count": 0, "items": []}
                )
                group["items"].append({"name": item["name"], "repo": item["repo"]})
                group["count"] += 1
            return list(groups.values())

    def request(self, rec, data, progress=None):
        if not isinstance(data, dict):
            raise TypeError
        with self.lock:
            if self.stopping:
                raise ValueError("Office stopping")
            now = time.monotonic()
            self.pending = {k: v for k, v in self.pending.items() if v[0] > now}
            self.bin_pending = {k: v for k, v in self.bin_pending.items() if v[0] > now}
            self.cache_pending = {
                k: v for k, v in self.cache_pending.items() if v[0] > now
            }
            if set(data) in ({"previewLfs"}, {"inventoryLfs"}):
                inventory = "inventoryLfs" in data
                ids = data["inventoryLfs" if inventory else "previewLfs"]
                roots = self.cache_roots
                if (
                    not isinstance(ids, list)
                    or not ids
                    or len(ids) > len(roots)
                    or len(set(ids)) != len(ids)
                ):
                    raise ValueError
                return self.cache_review([roots[i] for i in ids], progress, inventory)
            if set(data) == {"previewBin"} and data["previewBin"] is True:
                return self.empty_bin(progress)
            if set(data) == {"ids"}:
                ids = data["ids"]
                if (
                    not isinstance(ids, list)
                    or not 1 <= len(ids) <= max(100, len(self.targets))
                    or not all(isinstance(i, str) and len(i) == 24 for i in ids)
                    or len(set(ids)) != len(ids)
                ):
                    raise ValueError
                return self.plan(rec, ids, progress)
            if data.get("confirm") is not True:
                raise ValueError
            if set(data) == {"purgeLfs", "ids", "confirm"}:
                _, objects = self.cache_pending.pop(data["purgeLfs"])
                ids = data["ids"]
                if (
                    not isinstance(ids, list)
                    or not ids
                    or not all(isinstance(i, str) and i in objects for i in ids)
                    or len(set(ids)) != len(ids)
                ):
                    raise ValueError
                return self.cache_delete([objects[i] for i in ids], progress)
            if set(data) == {"purge", "confirm"} and isinstance(data["purge"], str):
                _, approved = self.bin_pending.pop(data["purge"])
                return self.empty_bin(progress, approved)
            if set(data) == {"plan", "confirm"}:
                _, items = self.pending.pop(data["plan"])
                return self.apply(rec, items, progress)
            if set(data) == {"undo", "confirm"} and isinstance(data["undo"], str):
                return self.undo(data["undo"], progress)
            raise ValueError

    def cache_review(self, sources, progress, inventory):
        objects = {}
        names = {}
        states = {}
        rows = []
        for index, source in enumerate(sources):
            report = cache_progress(progress, source, index, len(sources))
            report("inventory")
            try:
                lfs_cache.check_shared(source, self.cache_roots.values())
                results = lfs_cache.audit(
                    source, self.folder, progress=report, inventory=inventory
                )
                if inventory and results:
                    report("names")
                    paths = lfs_cache.known_names(source[0])
                    names.update(
                        (o.ident, paths[o.oid])
                        for o in results.values()
                        if o.oid in paths
                    )
                status = lfs_remote.verify(
                    source,
                    results.values(),
                    lambda done, total, report=report: report("remote", done, total),
                )
                states.update(
                    (o.ident, status.get(o.oid, "unknown")) for o in results.values()
                )
                objects.update((o.ident, o) for o in results.values())
            except (lfs_cache.Unsafe, *ERRORS) as e:
                rows.append(
                    {
                        "repo": source[2],
                        "name": "LFS cache",
                        "error": str(e)
                        if isinstance(e, lfs_cache.Unsafe)
                        else "Unable to verify all Git objects or checkouts",
                    }
                )
        eligible = (
            set()
            if inventory
            else {ident for ident, status in states.items() if status == "verified"}
        )
        token = None
        if objects:
            # A long read-only report can outlive the five-minute deletion plan.
            now = time.monotonic()
            self.cache_previews = {
                k: v for k, v in self.cache_previews.items() if v[0] > now
            }
            if len(self.cache_previews) >= 4:
                self.cache_previews.pop(next(iter(self.cache_previews)))
            self.cache_previews[secrets.token_hex(12)] = (now + 1800, objects)
        if eligible:
            token = secrets.token_hex(24)
            if len(self.cache_pending) >= 4:
                self.cache_pending.pop(next(iter(self.cache_pending)))
            self.cache_pending[token] = (
                time.monotonic() + 300,
                {i: objects[i] for i in eligible},
            )
        for obj in sorted(objects.values(), key=lambda o: -o.allocated):
            row = obj.row()
            if obj.ident in names:
                row["name"] = names[obj.ident]
            row["oid"] = obj.oid
            row["backup"] = states[obj.ident]
            if obj.ident not in eligible:
                row["action"] = "Read-only" if inventory else "Protected"
            rows.append(row)
        return {
            "cachePlan": token,
            "rows": rows,
            "reclaim": sum(objects[i].allocated for i in eligible),
        }

    def cache_delete(self, objects, progress):
        rows = []
        changed = reclaim = 0
        groups = {}
        for obj in objects:
            groups.setdefault(obj.source, []).append(obj)
        for index, (source, selected) in enumerate(groups.items()):
            report = cache_progress(progress, source, index, len(groups))
            with lfs_cache.Changes() as changes:
                group = self.cache_group(source, selected, changes, report)
                rows.extend(group)
                for result in group:
                    if not result.get("error"):
                        changed += 1
                        reclaim += result["bytes"]
        return {"changed": changed, "reclaim": reclaim, "rows": rows}

    def cache_group(self, source, selected, changes, progress):
        rows = []
        progress("inventory")
        try:
            require(source in self.cache_roots.values(), "Repository changed")
            lfs_cache.check_shared(source, self.cache_roots.values())
            current = lfs_cache.audit(
                source, self.folder, {o.oid for o in selected}, progress, changes
            )
        except (Blocked, lfs_cache.Unsafe, *ERRORS):
            current = {}
        valid = [obj for obj in selected if current.get(obj.oid) == obj]
        status = lfs_remote.verify(
            source, valid, lambda done, total: progress("remote", done, total)
        )
        for obj in selected:
            progress("delete", len(rows), len(selected))
            row = obj.row()
            row.pop("preview")
            try:
                require(
                    current.get(obj.oid) == obj,
                    "In use, changed or could not be verified",
                )
                require(
                    status.get(obj.oid) == "verified",
                    "Local only · protected"
                    if status.get(obj.oid) == "local"
                    else "Remote backup could not be verified · protected",
                )
                path = obj.path
                plain(path)
                require(
                    identity(path.stat()) == obj.stamp and digest(path) == obj.oid,
                    "Cached image changed",
                )
                plain(path)
                require(identity(path.stat()) == obj.stamp)
                require(
                    changes.stable(), "Repository changed during approval. Scan again."
                )
                path.unlink()
                row["action"] = "Deleted cached image"
            except (Blocked, *ERRORS) as e:
                row["error"] = message(e)
            rows.append(row)
        return rows

    def empty_bin(self, progress, approved=None):
        preview = approved is None
        result = {"rows": [], "changed": 0, "reclaim": 0, "purge": None}
        if not self.folder.exists() and preview:
            return result
        allowed = {}
        links = Counter()
        with closing(self.database()) as db:
            saved = db.execute(
                "SELECT handle,item,version FROM records WHERE state='saved' ORDER BY handle"
            ).fetchall()
            current = set(saved)
            records = saved if preview else list(approved)
            for index, record in enumerate(records):
                if progress:
                    progress(index, len(records))
                handle, raw, version = record
                row = {}
                try:
                    item = json.loads(raw)
                    require(
                        isinstance(item, dict)
                        and all(
                            isinstance(item.get(k), str)
                            for k in ("name", "repo", "kind")
                        ),
                        "Invalid recovery record",
                    )
                    row.update(name=item["name"], repo=item["repo"], kind=item["kind"])
                    require(record in current, "No longer in recovery")
                    action, size, stamp = bin_entry(
                        self.folder,
                        handle,
                        item,
                        version,
                        links,
                        None if preview else approved[record],
                    )
                    if preview:
                        allowed[record] = stamp
                    else:
                        db.execute(
                            "DELETE FROM records WHERE state='saved' AND handle=?",
                            (handle,),
                        )
                        result["changed"] += 1
                    row.update(action=action, bytes=size)
                    result["reclaim"] += size
                except (Blocked, TypeError, *ERRORS) as e:
                    row["error"] = message(e)
                result["rows"].append(row)
        if allowed:
            token = secrets.token_hex(24)
            if len(self.bin_pending) >= 8:
                self.bin_pending.pop(next(iter(self.bin_pending)))
            self.bin_pending[token] = (time.monotonic() + 300, allowed)
            result["purge"] = token
        return result

    def plan(self, rec, ids, progress=None):
        catalog = self.targets
        rows = []
        allowed = []
        verified = set()
        review = {}
        for ident in reversed(ids):
            t = catalog.get(ident)
            if t and t.kind not in ("worktree", "branch"):
                review.setdefault(t.root, ([], {}))[0].append(t.rel)
        for index, ident in enumerate(ids):
            if progress:
                progress(index, len(ids))
            t = catalog.get(ident)
            row = {"id": ident}
            try:
                require(t)
                require(
                    t.kind != "worktree" or t.root not in review,
                    "Review checkout removal separately from its files",
                )
                action, version = check(t, rec, verified, review, self.folder.parent)
                self.check_session(t, rec)
                row["action"] = action
                if t.kind in ("branch", "worktree"):
                    row["head"] = version[:10]
                allowed.append((ident, t, action, version))
            except (Blocked, *ERRORS) as e:
                row["error"] = message(e)
            rows.append(row)
        token = None
        if allowed:
            token = secrets.token_hex(24)
            if len(self.pending) >= 16:
                self.pending.pop(next(iter(self.pending)))
            self.pending[token] = (time.monotonic() + 300, allowed)
        return {"plan": token, "rows": rows}

    def apply(self, rec, items, progress=None):
        batch = secrets.token_hex(16)
        rows = []
        changed = 0
        verified = set()
        with closing(self.database()) as db:
            for index, (ident, t, action, version) in enumerate(items):
                if progress:
                    progress(index, len(items))
                row = {"id": ident}
                try:
                    require(self.targets.get(ident) == t)
                    require(
                        check(t, rec, verified, recovery=self.folder.parent)
                        == (action, version)
                    )
                    self.check_session(t, rec)
                    handle = secrets.token_hex(16)
                    db.execute(
                        "INSERT INTO records VALUES(?,?,?,?,?,?)",
                        (
                            batch,
                            time.time(),
                            handle,
                            json.dumps(asdict(t), default=str),
                            version,
                            "pending",
                        ),
                    )
                    execute(t, version, self.folder, handle)
                    db.execute(
                        "UPDATE records SET state='saved' WHERE handle=?", (handle,)
                    )
                    changed += 1
                except (Blocked, *ERRORS) as e:
                    row["error"] = message(e)
                rows.append(row)
        return {"batch": batch, "changed": changed, "rows": rows}

    def undo(self, batch, progress=None):
        changed = 0
        rows = []
        with closing(self.database()) as db:
            saved = db.execute(
                "SELECT handle,item,version FROM records WHERE batch=? AND state='saved'",
                (batch,),
            ).fetchall()
            if not saved:
                raise ValueError
            for index, (handle, raw, version) in enumerate(saved):
                if progress:
                    progress(index, len(saved))
                fields = json.loads(raw)
                for field in ("root", "common"):
                    fields[field] = Path(fields[field])
                t = janitor.Target(**fields)
                row = {"name": t.name, "repo": t.repo, "kind": t.kind}
                try:
                    restore(t, version, self.folder, handle)
                    db.execute(
                        "UPDATE records SET state='restored' WHERE handle=?", (handle,)
                    )
                    changed += 1
                except (Blocked, *ERRORS) as e:
                    row["error"] = message(e)
                rows.append(row)
        return {"changed": changed, "rows": rows}
