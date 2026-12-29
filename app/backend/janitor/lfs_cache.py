"""Conservative, local-only Git LFS image audit. Never run broad LFS prune."""

import hashlib
import os
import re
import stat
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from backend.platform import diskusage
from backend.janitor import scan as janitor
from backend.repositories import git as repo

try:
    from PIL import Image
except ImportError:
    Image = None


class Unsafe(Exception):
    pass


class Changes(ExitStack):
    """On Windows, stop a batch if a checkout or the Git database changes
    during the approval scan. Exclude the cache where our own unlinks happen."""

    def __init__(self):
        super().__init__()
        self.handles = []

    def watch(self, paths, common, bin_dir):
        if os.name != "nt":
            return
        from ctypes import wintypes as wt

        kernel = diskusage.kernel
        subscribe = kernel.FindFirstChangeNotificationW
        subscribe.argtypes = [wt.LPCWSTR, wt.BOOL, wt.DWORD]
        subscribe.restype = wt.HANDLE
        release = kernel.FindCloseChangeNotification
        release.argtypes = [wt.HANDLE]
        self.wait = kernel.WaitForSingleObject
        self.wait.argtypes = [wt.HANDLE, wt.DWORD]
        self.wait.restype = wt.DWORD

        def add(path, recursive):
            # File names, directory names, size and last write.
            handle = subscribe(str(path), recursive, 0x1B)
            ensure(
                handle and handle != wt.HANDLE(-1).value,
                "Cannot monitor checkout changes",
            )
            self.callback(release, handle)
            self.handles.append(handle)

        for path in paths[1:]:
            add(path, True)
        if os.path.lexists(bin_dir):
            add(local(bin_dir), True)
        for parent, skip in ((paths[0], ".git"), (common, "lfs")):
            add(parent, False)
            with os.scandir(parent) as entries:
                for entry in entries:
                    if (
                        entry.name.lower() != skip
                        and entry.is_dir(follow_symlinks=False)
                        and not janitor.reparse(entry)
                    ):
                        add(entry.path, True)

    def stable(self):
        return all(self.wait(handle, 0) == 258 for handle in self.handles)


def ensure(ok, reason="Incomplete scan. Nothing from this repository was approved."):
    if not ok:
        raise Unsafe(reason)


def local(path):
    ensure(
        path.is_absolute()
        and not str(path).startswith(("\\\\", "//"))
        and path.resolve(strict=True) == path
        and not janitor.reparse(path),
        "Linked or unavailable storage",
    )
    return path


def configured(root):
    try:
        repo.git(root, "config", "--get-all", "lfs.storage")
    except subprocess.CalledProcessError as exc:
        ensure(exc.returncode == 1)
    else:
        raise Unsafe("Custom or shared LFS storage")
    config = root / ".lfsconfig"
    if os.path.lexists(config):
        ensure(
            local(config).stat().st_size < 65536
            and b"storage" not in config.read_bytes().lower(),
            "Custom LFS settings",
        )


def check_shared(source, known):
    """Another discovered repository may have opted into this cache."""
    cache = source[1] / "lfs" / "objects"
    for folder, common, _ in known:
        if source[1] == common:
            continue
        try:
            settings = repo.git(
                folder, "config", "--path", "--get-all", "lfs.storage"
            ).splitlines()
        except subprocess.CalledProcessError as exc:
            ensure(exc.returncode == 1)
            settings = []
        for name in ["lfs", *settings]:
            path = common / name / "objects"
            ensure(
                not str(path).startswith(("//", "\\\\")) and path.resolve() != cache,
                "Shared LFS cache",
            )


def checkouts(root, common):
    ensure(local(root).is_dir() and root not in (Path.home(), root.parent))
    ensure(
        local(common) == root / ".git" and common.is_dir(), "Nonstandard Git directory"
    )
    ensure(
        not any(
            os.path.lexists(common / name)
            for name in (
                "shallow",
                "objects/info/alternates",
                "index.lock",
                "packed-refs.lock",
                "gc.pid",
            )
        ),
        "Shared, shallow or busy repository",
    )
    entries = list(janitor.trees(root))
    ensure(entries and Path(entries[0]["worktree"]) == root)
    paths = []
    for entry in entries:
        path = local(Path(entry["worktree"]))
        ensure(
            "prunable" not in entry
            and "bare" not in entry
            and path not in (path.parent, Path.home())
            and path.is_dir(),
            "Worktree unavailable",
        )
        actual = repo.git(
            path,
            "rev-parse",
            "--path-format=absolute",
            "--show-toplevel",
            "--git-common-dir",
            "--absolute-git-dir",
        ).splitlines()
        ensure(
            len(actual) == 3 and Path(actual[0]) == path and Path(actual[1]) == common
        )
        private = local(Path(actual[2]))
        ensure(
            private.is_relative_to(common) and not (private / "index.lock").exists(),
            "Checkout busy",
        )
        paths.append(path)
    return paths


def git_pointers(root):
    # All local blobs, even reflog-only, staged, stashed, detached and dangling
    # objects. Refuse incomplete history instead of assuming it is unused.
    def git(*args, **kw):
        return repo.git(
            root, "--no-replace-objects", *args, timeout=90, binary=True, **kw
        )

    git(
        "rev-list",
        "--objects",
        "--all",
        "--reflog",
        "--indexed-objects",
        "--no-object-names",
        "--missing=error",
    )
    objects = git(
        "cat-file",
        "--batch-check=%(objectname) %(objecttype) %(objectsize)",
        "--batch-all-objects",
        "--unordered",
    )
    small = []
    for line in objects.splitlines():
        oid, kind, size = line.split()
        if kind == b"blob" and 80 <= int(size) <= 1024:
            small.append((oid, int(size)))
    protected = set()
    for start in range(0, len(small), 4096):
        group = small[start : start + 4096]
        data = git(
            "cat-file", "--batch", input_bytes=b"".join(oid + b"\n" for oid, _ in group)
        )
        offset = 0
        for oid, size in group:
            header = oid + b" blob " + str(size).encode() + b"\n"
            ensure(data.startswith(header, offset))
            offset += len(header)
            protected.update(pointers(data[offset : offset + size]))
            offset += size + 1
        ensure(offset == len(data))
    return protected


def pointers(data):
    return {
        match.decode().lower()
        for match in re.findall(rb"sha256:([a-fA-F0-9]{64})", data)
    }


@dataclass(frozen=True)
class Object:
    source: tuple
    oid: str
    format: str
    stamp: tuple
    size: int
    allocated: int

    @property
    def path(self):
        return (
            self.source[1] / "lfs" / "objects" / self.oid[:2] / self.oid[2:4] / self.oid
        )

    @property
    def ident(self):
        return janitor.key(str(self.source[1]), self.oid, self.stamp)

    def row(self):
        return {
            "id": self.ident,
            "name": self.format + " · " + self.oid[:16],
            "repo": self.source[2],
            "bytes": self.allocated,
            "action": "Delete unused cached image",
            "preview": self.ident,
        }


def identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink)


def verify(path, source):
    info = local(path).stat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or not 0 < info.st_size <= 64 * 1024**2
    ):
        return None
    try:
        with Image.open(
            path, formats=["PNG", "JPEG", "GIF", "WEBP", "BMP", "TIFF"]
        ) as image:
            if image.width * image.height > 40_000_000:
                return None
            kind = image.format
            image.verify()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != path.name:
            return None
        allocated = diskusage.allocation(f)
        ensure(identity(os.fstat(f.fileno())) == identity(info))
    return Object(source, path.name, kind, identity(info), info.st_size, allocated)


def loose_files(root, candidates):
    # Includes ignored, modified, untracked and recovered files. Exclude the
    # Git administration directories containing the cache itself.
    stack = [root]
    sizes = {obj.size for obj in candidates.values()}
    protected = set()
    while stack:
        directory = stack.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name.lower() == ".git":
                    continue
                info = entry.stat(follow_symlinks=False)
                if (
                    stat.S_ISLNK(info.st_mode)
                    or getattr(info, "st_file_attributes", 0)
                    & stat.FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    if stat.S_ISLNK(info.st_mode):
                        # A direct symlink to a cache object is also a use.
                        protected.add(Path(os.readlink(entry.path)).name.lower())
                    continue
                if stat.S_ISDIR(info.st_mode):
                    stack.append(entry.path)
                elif stat.S_ISREG(info.st_mode):
                    size = info.st_size
                    if size not in sizes and not 80 <= size <= 1024:
                        continue
                    with open(entry.path, "rb") as f:
                        if size <= 1024:
                            data = f.read(1025)
                            protected.update(pointers(data))
                            if size in sizes:
                                protected.add(hashlib.sha256(data).hexdigest())
                        else:
                            protected.add(hashlib.file_digest(f, "sha256").hexdigest())
    return protected


def known_names(root):
    """One relative name per Git LFS object for display only, never a deletion path."""
    try:
        listing = repo.git(root, "lfs", "ls-files", "--all", "--long", timeout=45)
    except janitor.GIT_ERRORS:
        return {}
    names = {}
    for line in listing.splitlines():
        match = re.fullmatch(r"([a-f0-9]{64}) [*-] (.{1,512})", line)
        if match and not Path(match[2]).is_absolute():
            names.setdefault(match[1], match[2])
    return names


def audit(source, bin_dir, only=None, progress=None, changes=None, *, inventory=False):
    root, common, _ = source
    ensure(Image is not None, "Install Pillow to verify image formats")
    cache = common / "lfs" / "objects"
    local(common)
    if not os.path.lexists(cache):
        configured(root)
        return {}
    local(cache)
    if progress:
        progress("inventory")
    paths = checkouts(root, common)
    if changes is not None:
        changes.watch(paths, common, bin_dir)
    configured(root)
    if (common / "config.worktree").exists() or (common / "worktrees").exists():
        for path in paths[1:]:
            if (path / ".lfsconfig").exists():
                configured(path)
        for path in (common / "worktrees").glob("*/config.worktree"):
            ensure(
                b"storage" not in local(path).read_bytes().lower(),
                "Custom worktree storage",
            )
    if progress and not inventory:
        progress("history")
    protected = set() if inventory else git_pointers(root)
    candidates = {}
    prefixes = [p for p in cache.iterdir() if re.fullmatch("[0-9a-f]{2}", p.name)]
    for index, first in enumerate(prefixes):
        if progress:
            progress("images", index, len(prefixes))
        for second in local(first).iterdir():
            if not re.fullmatch("[0-9a-f]{2}", second.name):
                continue
            for file in local(second).iterdir():
                oid = file.name
                if (
                    not re.fullmatch(first.name + second.name + "[0-9a-f]{60}", oid)
                    or oid in protected
                    or (only is not None and oid not in only)
                ):
                    continue
                if obj := verify(file, source):
                    candidates[oid] = obj
    if inventory:
        # This report does not assess local use and must never issue a cleanup plan.
        return candidates
    if candidates:
        # Each worker touches one checkout. Leave cached image validation and
        # the actual, approved unlinks serialized on the Janitor thread.
        used = set()
        if progress:
            progress("worktrees", 0, len(paths))
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="lfs-scan") as pool:
            jobs = [pool.submit(loose_files, path, candidates) for path in paths]
            try:
                for index, job in enumerate(as_completed(jobs), 1):
                    used.update(job.result())
                    if progress:
                        progress("worktrees", index, len(paths))
            finally:
                for job in jobs:
                    job.cancel()
        if progress:
            progress("recovery")
        if os.path.lexists(bin_dir):
            used.update(loose_files(local(bin_dir), candidates))
        for oid in used:
            candidates.pop(oid, None)
    if candidates:
        if progress:
            progress("recheck")
        ensure(paths == checkouts(root, common), "Worktree list changed")
        configured(root)
        for oid in git_pointers(root):
            candidates.pop(oid, None)
    return candidates
