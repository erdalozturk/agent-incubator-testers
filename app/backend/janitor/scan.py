"""Read-only housekeeping for Git roots discovered from the session feed."""

import hashlib
import json
import os
import re
import stat
import subprocess
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import islice
from functools import partial
from typing import TypedDict
from pathlib import Path

from backend.platform import diskusage
from backend.repositories import git as repo

GIT_ERRORS = (OSError, subprocess.SubprocessError, ValueError)
PROTECTED = {
    "main",
    "master",
    "trunk",
    "develop",
    "development",
    "release",
    "production",
    "staging",
}
IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".avif", ".exr"}
EXCLUDE = {
    ".janitor-bin",
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "thirdparty",
    "third_party",
    "vendor",
    "dependencies",
    "deriveddatacache",
    "intermediate",
    "obj",
    "binaries",
    "library",
    ".cache",
    ".vs",
    ".idea",
    ".gradle",
    "packages",
    "logs",
    "crashes",
    "temp",
    "build",
    "dist",
    "target",
}
SCREEN = re.compile(
    r"(?:^|[/_. -])(?:screenshots?|captures?|screen[-_ ]?captures?|highresscreenshot|shot[-_]?\d+|playwright-report|test-results)(?:[\d/_. -]|$)",
    re.IGNORECASE,
)
GEN = re.compile(
    r"(?:^|[/_. -])(?:imagegen|image_gen|generated(?:[-_ ]?(?:images?|art|concepts?))?|generations?|gen[-_ ]?art|ai[-_ ]?(?:images?|art)|unapproved|rejected|pending[-_ ]?review)(?:[\d/_. -]|$)",
    re.IGNORECASE,
)
ART = re.compile(
    r"(?:^|[/_. -])(?:art|artwork|concepts?|designs?|visuals?|sprites?|illustration|characters?|textures?|models?|portraits?|style|palette|asset[s]?)(?:[/_. -]|$)",
    re.IGNORECASE,
)
OLD = re.compile(
    r"(?:^|[/_. -])(?:superseded|replaced|deprecated|obsolete)(?:[/_. -]|$)",
    re.IGNORECASE,
)
APPROVED = re.compile(
    r"(?:^|[/_. -])(?:approved|accepted|signed[-_ ]off)(?:[/_. -]|$)", re.IGNORECASE
)
UNAPPROVED = re.compile(
    r"(?:^|[/_. -])(?:unapproved|rejected|pending[-_ ]?review|not[-_ ]approved)(?:[/_. -]|$)",
    re.IGNORECASE,
)


def key(*parts):
    return hashlib.blake2s(
        json.dumps(parts, sort_keys=True).encode(), digest_size=12
    ).hexdigest()


def trees(folder):
    groups = repo.git(folder, "worktree", "list", "--porcelain", "-z").split("\0\0")
    for block in groups:
        values = {}
        for line in block.split("\0"):
            field, _, value = line.partition(" ")
            if field:
                values[field] = value
        if "worktree" in values:
            yield values


@dataclass(frozen=True)
class Target:
    common: Path
    root: Path
    repo: str
    name: str
    kind: str
    rel: str
    version: str
    size: int | None
    reason: str
    guard: str

    @property
    def image(self):
        return (
            self.kind not in ("branch", "worktree")
            and Path(self.rel).suffix.lower() in IMAGES
        )


def checkout_status(path):
    """Report clean, changed or unknown separately from the cleanup guard."""
    gitdir = Path(repo.git(path, "rev-parse", "--absolute-git-dir").strip())
    if any(
        os.path.lexists(gitdir / name)
        for name in (
            "index.lock",
            "HEAD.lock",
            "MERGE_HEAD",
            "CHERRY_PICK_HEAD",
            "REVERT_HEAD",
            "rebase-apply",
            "rebase-merge",
            "sequencer",
            "BISECT_START",
        )
    ):
        return None, "Git operation in progress"
    changes = repo.git(
        path,
        "status",
        "--porcelain=v1",
        "--ignored",
        "--untracked-files=all",
        "--ignore-submodules=none",
    )
    if changes:
        return False, "Local changes, ignored or untracked files"
    flags = repo.git(path, "ls-files", "--stage", "-v", "-z").split("\0")
    if any(
        flag and (not flag.startswith("H ") or flag.startswith("H 160000 "))
        for flag in flags
    ):
        return None, "Hidden index changes, submodule or sparse checkout"
    return True, ""


def merge_proof(folder, merged_pr, warnings):
    refs = repo.git(
        folder,
        "for-each-ref",
        "--format=%(refname:strip=2)%00%(objectname)",
        "refs/heads",
    ).splitlines()
    heads = dict(r.split("\0", 1) for r in refs if "\0" in r)
    base = None
    try:
        main = repo.git(folder, "symbolic-ref", "refs/remotes/origin/HEAD").strip()
        if main.startswith("refs/remotes/origin/"):
            base = main
    except subprocess.CalledProcessError:
        pass
    if not base:
        base = next(
            (
                "refs/heads/" + b
                for b in ("main", "master", "trunk", "develop")
                if b in heads
            ),
            None,
        )
    integrated = set()
    if base:
        integrated = set(
            repo.git(
                folder,
                "--no-replace-objects",
                "for-each-ref",
                "--merged=" + base,
                "--format=%(refname:strip=2)",
                "refs/heads",
            ).splitlines()
        )
    else:
        warnings.add("No default branch found. Merge checks are incomplete.")

    base_name = (base or "").removeprefix("refs/remotes/").removeprefix("refs/heads/")

    def proof(branch, head):
        if branch in integrated:
            return "Merged into " + base_name
        number = merged_pr.get((branch, head))
        if number:
            return "Merged in " + number + " at the same commit"
        return ""
    return heads, base_name, integrated, proof


def inspect_checkout(integrated, session_guard, candidate):
    path, label, reason, head, guard, branch, attached = candidate
    try:
        clean, changes = checkout_status(path)
        if changes:
            guard.append(changes)
    except GIT_ERRORS:
        clean = None
        guard.append("Status unavailable")
    # The review ledger keys on the reason. Keep the existing wording
    # when the scan actually ruled out a session.
    if not reason and attached is False:
        reason = "No associated session in the feed. Completion unknown."
    sessions = (
        session_guard.sessions(path)
        if attached and hasattr(session_guard, "sessions")
        else []
    )
    return {
        "name": label,
        "reason": reason or "Merge into the default branch not confirmed.",
        "version": head,
        "guard": " · ".join(guard),
        "root": path,
        "rel": branch,
        "worktree_status": {
            "merged": branch in integrated,
            "clean": clean,
            "attached": attached,
            "sessions": sessions,
        },
    }


def git_findings(folder, active, merged_pr, add, warnings, measure, session_guard):
    entries = list(trees(folder))
    heads, base_name, integrated, proof = merge_proof(folder, merged_pr, warnings)
    checked = set()
    roots = []
    candidates = []
    for i, t in enumerate(entries):
        path = Path(t["worktree"])
        branch = t.get("branch", "").removeprefix("refs/heads/")
        if branch:
            checked.add(branch)
        head = t.get("HEAD", "")
        label = path.name + " · " + (branch or "detached " + head[:8])
        if "bare" in t:
            continue
        if str(path).startswith(("\\\\", "//")) or not path.is_absolute():
            continue
        if "prunable" in t or not path.is_dir():
            if i:
                add(
                    "worktree",
                    label,
                    "Missing checkout or stale Git registration",
                    head,
                    guard="Locked"
                    if "locked" in t
                    else "Missing directory · review manually",
                )
            continue
        if reparse(path):
            warnings.add("Skipped a linked worktree directory.")
            continue
        roots.append(path)
        measure(path, label, i == 0)
        if not i:
            continue
        guard = []
        protection = (
            "Session attached"
            if path in active
            else session_guard(path)
            if session_guard
            else ""
        )
        if protection:
            guard.append(protection)
        attached = {
            "": False,
            "Session attached": True,
            "Recent tool activity": True,
        }.get(protection)
        if "locked" in t:
            guard.append("Locked")
        if branch.lower() in PROTECTED or branch == base_name.removeprefix("origin/"):
            guard.append("Protected branch")
        reason = proof(branch, head)
        if reason and branch not in integrated:
            guard.append("Default branch ancestry unverified")
        if (
            not branch
            or not reason
            or branch.lower().startswith(("release/", "hotfix/"))
        ):
            guard.append("No eligible merged branch")
        candidates.append((path, label, reason, head, guard, branch, attached))

    with ThreadPoolExecutor(max_workers=2) as pool:
        for finding in pool.map(partial(inspect_checkout, integrated, session_guard), candidates):
            add("worktree", **finding)
    for name, head in heads.items():
        if (
            name.lower() in PROTECTED
            or name == base_name.removeprefix("origin/")
            or name.lower().startswith(("release/", "hotfix/"))
        ):
            continue
        reason = proof(name, head)
        if reason:
            add(
                "branch",
                name,
                reason,
                head,
                guard="Checked out" if name in checked else "",
                root=folder,
                rel=name,
            )
    return sorted(roots, key=lambda p: p not in active)


def reparse(entry):
    return entry.is_symlink() or bool(
        getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
        & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def decision(path, name):
    if ART.search(name) and OLD.search(name):
        return "Marked superseded in the art record path"
    if path.stat().st_size > 512 * 1024:
        return ""
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    section = ""
    found = []
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith("#"):
            section = line[:100]
        if not line.lstrip().startswith("|"):
            continue
        if not ART.search(f"{section} {line} {name}"):
            continue
        if re.search(
            r"\b(?:superseded|replaced by|obsolete)\b", line, re.IGNORECASE
        ) and not re.search(
            r"\bnot (?:superseded|obsolete|replaced)\b", line, re.IGNORECASE
        ):
            found.append(str(n))
    if found:
        return "Art decision marked as replaced · line " + ", ".join(found[:12])
    if not ART.search(name):
        return ""
    if path.suffix.lower() == ".json":
        try:
            meta = json.loads(text)
        except (ValueError, RecursionError):
            return ""
        if isinstance(meta, dict) and (
            str(meta.get("status", "")).lower()
            in ("superseded", "obsolete", "replaced")
            or meta.get("superseded_by")
            or meta.get("supersededBy")
        ):
            return "Art record declares a replacement"
    flags = re.MULTILINE | re.IGNORECASE
    if re.search(
        r"^[ \t>*_#-]*(?:status|decision status)[ \t*_]*:[ \t*_]*(?:superseded|obsolete|replaced)\b|^[ \t>*_#-]*superseded by[ \t*_]*:[ \t]*\S",
        text,
        flags,
    ):
        return "Explicit superseded status in art notes"
    return ""


REVIEW_FOLDER = re.compile(
    r"(^|/)(?:review|concepts?|explorations?|drafts?|candidates?)/", re.IGNORECASE
)
EXPLICIT = "Explicit pending or rejected marker"


def art_reason(path, name, files):
    generated = GEN.search(name)
    explicit = UNAPPROVED.search(name)
    concept = ART.search(name) and REVIEW_FOLDER.search(name)
    side = path.with_suffix(".json")
    has_side = side.name.lower() in files
    if not (generated or explicit or concept or (ART.search(name) and has_side)):
        return ""
    meta = {}
    if (
        has_side
        and not reparse(side)
        and side.is_file()
        and side.stat().st_size < 65536
    ):
        try:
            meta = json.loads(side.read_text(encoding="utf-8-sig"))
        except (ValueError, RecursionError):
            pass
    if not isinstance(meta, dict):
        meta = {}
    status = str(meta.get("status", "")).lower()
    if (
        explicit
        or status in ("rejected", "pending", "unapproved", "draft")
        or meta.get("approved") is False
    ):
        return EXPLICIT
    if (
        APPROVED.search(name)
        or status in ("accepted", "approved")
        or meta.get("approved") is True
        or path.with_suffix(".approved").name.lower() in files
        or path.name.lower() + ".approved" in files
    ):
        return ""
    if generated:
        return "Generated image · approval unverified"
    if concept:
        return "Concept or review image · source and approval unverified"
    return ""


def images(root, add, warnings, budget):
    stack = [root]
    while stack:
        parent = stack.pop()
        try:
            with os.scandir(parent) as scan:
                # Index sidecars once per directory instead of probing the disk for every image.
                entries = list(islice(scan, min(50001, budget[0] + 1)))
                if len(entries) > 50000:
                    warnings.add("Large directory truncated at 50,000 entries.")
                    entries.pop()
                files = {entry.name.lower() for entry in entries}
                if parent != root and ".git" in files:
                    budget[0] -= len(entries)
                    continue
                for entry in entries:
                    budget[0] -= 1
                    if budget[0] < 0:
                        warnings.add(
                            "File limit reached. Some art folders were skipped."
                        )
                        return
                    if entry.name.lower() in EXCLUDE:
                        continue
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if not reparse(entry):
                                stack.append(Path(entry.path))
                            continue
                        suffix = os.path.splitext(entry.name)[1].lower()
                        if suffix not in IMAGES and suffix not in (
                            ".md",
                            ".json",
                            ".txt",
                            ".yaml",
                            ".yml",
                        ):
                            continue
                        if not entry.is_file(follow_symlinks=False) or reparse(entry):
                            continue
                        p = Path(entry.path)
                        rel = p.relative_to(root).as_posix()
                        kind = reason = ""
                        if suffix in IMAGES:
                            if SCREEN.search(rel):
                                kind, reason = (
                                    "screen",
                                    "Screenshot name or capture folder",
                                )
                            elif ART.search(rel) and OLD.search(rel):
                                kind, reason = (
                                    "decision",
                                    "Superseded art folder or filename",
                                )
                            else:
                                reason = art_reason(p, rel, files)
                                if reason:
                                    kind = "generation"
                        elif re.search(r"decision[-_ ]?log", rel, re.IGNORECASE) or (
                            ART.search(rel)
                            and (
                                OLD.search(rel)
                                or re.search(
                                    r"decision|art[-_ ]?direction|approval|concept|adr|art[-_ ]?log",
                                    rel,
                                    re.IGNORECASE,
                                )
                            )
                        ):
                            reason = decision(p, rel)
                            if reason:
                                kind = "decision"
                        if kind:
                            meta = entry.stat(follow_symlinks=False)
                            add(
                                kind,
                                rel,
                                reason,
                                str(meta.st_mtime_ns),
                                size=meta.st_size,
                                at=int(meta.st_mtime),
                            )
                    except OSError:
                        warnings.add("Some files were inaccessible.")
        except OSError:
            warnings.add("Some folders were inaccessible.")


class Finding(TypedDict):
    id: str
    name: str
    reason: str
    kind: str
    repo: str
    guard: str
    marked: bool


def collectors(common, label, projects, warnings, results: list[Finding], targets,
               inventory, cache_roots, pool):
    counts = Counter()

    def add(
        kind,
        name,
        reason,
        version,
        guard="",
        size=None,
        at=None,
        *,
        root=None,
        rel="",
        worktree_status=None,
        _repo=common,
        _label=label,
        _projects=projects,
        _counts=counts,
    ):
        marked = kind == "generation" and reason == EXPLICIT
        _counts[kind, marked] += 1
        if _counts[kind, marked] > 2500:
            warnings.add("Report limit reached in one or more categories.")
            return
        entry = {
            "id": key(_repo, kind, name, version, guard, reason),
            "repo": _label,
            "projects": _projects,
            "kind": kind,
            "name": name,
            "reason": reason,
            "guard": guard,
            "marked": marked,
            "size": size,
            "at": at,
        }
        if root:
            if worktree_status is not None:
                entry["worktreeId"] = key(str(root))
                entry.update(worktree_status)
                # Preserve the existing, stricter cleanup shortcut.
                entry["finished"] = not guard and worktree_status["merged"]
            target = Target(
                Path(_repo),
                root,
                _label,
                name,
                kind,
                rel,
                version,
                size,
                reason,
                guard,
            )
            if (
                kind == "decision"
                and not target.image
                and (
                    "· line " in reason
                    or "log" in root.joinpath(rel).stem.lower()
                )
            ):
                entry["guard"] = "Shared decision log · review manually"
            entry["image"] = target.image
            if targets is not None and (not entry["guard"] or target.image):
                entry["target"] = register(target, targets)
        results.append(entry)
        return entry

    def measure(
        path, name, primary, _label=label, _projects=projects, _common=common
    ):
        tree = {
            "id": key(str(path)),
            "name": name,
            "repo": _label,
            "projects": _projects,
            "primary": primary,
        }
        inventory.append((tree, pool.submit(diskusage.measure, path)))
        if primary and cache_roots is not None:
            cache_roots[tree["id"]] = (path, Path(_common), _label)
    return add, measure


def scan_files(worktrees, common, label, warnings, targets, add):
    budget = [1000000]
    grouped = {}
    for root in worktrees:
        if budget[0] <= 0:
            break
        if (
            root.parent == root
            or root == Path.home()
            or root.is_symlink()
            or (
                getattr(root.stat(), "st_file_attributes", 0)
                & stat.FILE_ATTRIBUTE_REPARSE_POINT
            )
        ):
            warnings.add("Skipped a system root or linked folder.")
            continue

        def file_issue(
            kind,
            name,
            reason,
            version,
            *,
            size,
            at,
            _root=root,
            _add=add,
            _grouped=grouped,
            _common=common,
            _label=label,
        ):
            # Group matching evidence, without claiming the files are identical.
            match = (kind, name, size, reason)
            if match in _grouped:
                existing = _grouped[match]
                existing.setdefault("also", []).append(_root.name + "/" + name)
                if targets is not None and existing.get("target"):
                    other = Target(
                        Path(_common),
                        _root,
                        _label,
                        _root.name + "/" + name,
                        kind,
                        name,
                        version,
                        size,
                        reason,
                        "",
                    )
                    existing.setdefault("copies", []).append(
                        register(other, targets)
                    )
                existing["id"] = key(existing["id"], _root.name, version)
                return
            entry = _add(
                kind,
                _root.name + "/" + name,
                reason,
                version,
                size=size,
                at=at,
                root=_root,
                rel=name,
            )
            if entry:
                _grouped[match] = entry
                if entry["image"] and (
                    pointer := lfs_pointer(_root / name, size)
                ):
                    entry["lfsSize"] = pointer[1]

        images(root, file_issue, warnings, budget)


def report(roots, merges=(), targets=None, *, session_guard=None, cache_roots=None):
    """One bounded scan per repository. Return labels and relative evidence only."""
    warnings = set()
    repos = {}
    for path, projects in roots:
        folder = repo.discover(path)
        if not folder:
            continue
        try:
            common = repo.git(
                folder, "rev-parse", "--path-format=absolute", "--git-common-dir"
            ).strip()
            item = repos.setdefault(
                common, {"folder": folder, "active": set(), "projects": set()}
            )
            item["active"].add(folder)
            item["projects"].update(projects)
        except GIT_ERRORS:
            warnings.add("A repository could not be inspected.")
    results = []
    inventory = []
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="janitor-size") as pool:
        for common, item in repos.items():
            folder = item["folder"]
            try:
                remote = repo.origin(folder)
                label = remote or folder.name
                pr = {
                    (name, sha): number
                    for origin, name, sha, number in merges
                    if origin == remote
                }
                projects = sorted(item["projects"])
                add, measure = collectors(common, label, projects, warnings, results, targets,
                                          inventory, cache_roots, pool)
                worktrees = git_findings(
                    folder, item["active"], pr, add, warnings, measure, session_guard
                )
                scan_files(worktrees, common, label, warnings, targets, add)
            except GIT_ERRORS:
                warnings.add("A worktree scan was incomplete.")
    for tree, job in inventory:
        try:
            tree.update(job.result())
        except (OSError, RuntimeError, ValueError):
            tree.update(bytes=0, files=0, partial=True)
    return {
        "worktrees": sorted(
            (tree for tree, _ in inventory), key=lambda tree: -tree["bytes"]
        ),
        "items": sorted(results, key=lambda i: not i["marked"]),
        "repos": len(repos),
        "warnings": sorted(warnings),
        "at": int(time.time()),
    }


def lfs_pointer(path, size):
    if not 100 <= size <= 1024:
        return None
    with path.open("rb") as f:
        raw = f.read(1025)
    match = re.fullmatch(
        rb"version https://git-lfs.github.com/spec/v1\r?\noid sha256:([0-9a-f]{64})\r?\nsize ([0-9]{1,16})\r?\n?",
        raw,
    )
    if match:
        return match[1].decode("ascii"), int(match[2])
    return None


def register(target, targets):
    ident = key(
        str(target.common),
        str(target.root),
        target.rel,
        target.kind,
        target.version,
        target.size,
        target.reason,
    )
    targets[ident] = target
    return ident
