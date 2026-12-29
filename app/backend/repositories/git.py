"""Read-only worktree discovery. Only provider metadata can nominate a directory."""

import json
import os
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from backend.platform import diskusage

ORIGIN = re.compile(
    r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([a-z0-9][a-z0-9-]*/[a-z0-9_.-]+?)(?:\.git)?/?",
    re.IGNORECASE,
)


def command(*args, input_bytes=None, binary=False, timeout=12):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_LAZY_FETCH="1",
        GH_PROMPT_DISABLED="1",
        GH_NO_UPDATE_NOTIFIER="1",
    )
    output = subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        input=input_bytes,
        stdin=subprocess.DEVNULL if input_bytes is None else None,
        env=env,
        timeout=timeout,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout
    return output if binary else output.decode("utf8", "replace")


def git(folder, *args, **options):
    return command(
        "git",
        "--no-optional-locks",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.hooksPath=" + os.devnull,
        "-C",
        str(folder),
        *args,
        **options,
    )


def discover(folder):
    try:
        return Path(git(folder, "rev-parse", "--show-toplevel").strip())
    except (OSError, subprocess.SubprocessError):
        return None


def status(raw):
    result = {
        "branch": "",
        "head": "",
        "upstream": "",
        "ahead": 0,
        "behind": 0,
        "staged": 0,
        "modified": 0,
        "untracked": 0,
        "conflicts": 0,
        "changes": [],
    }
    entries = iter(raw.split("\0"))
    for line in entries:
        if not line:
            continue
        if line.startswith("# "):
            field, _, value = line[2:].partition(" ")
            if field == "branch.head":
                result["branch"] = value[:160]
            if field == "branch.oid":
                result["head"] = value[:8] if not value.startswith("(") else ""
            if field == "branch.upstream":
                result["upstream"] = value[:160]
            if field == "branch.ab":
                plus, minus = value.split()
                result.update(ahead=int(plus), behind=abs(int(minus)))
            continue
        code = line[0]
        if code not in "12u?":
            continue
        if code == "2":
            next(entries, None)
        xy = "??" if code == "?" else line[2:4]
        if code == "?":
            result["untracked"] += 1
        elif code == "u":
            result["conflicts"] += 1
        else:
            result["staged"] += xy[0] != "."
            result["modified"] += xy[1] != "."
        if len(result["changes"]) < 24:
            name = line.split(" ", {"1": 8, "2": 9, "u": 10, "?": 1}[code])[-1]
            result["changes"].append({"code": xy, "name": Path(name).name[:120]})
    return result


def local(folder):
    result = status(
        git(
            folder,
            "status",
            "--porcelain=v2",
            "--branch",
            "-z",
            "--untracked-files=normal",
            "--ignore-submodules=all",
        )
    )
    result.update(name=folder.name, remote=None, commits=[])
    if result["head"]:
        rows = git(
            folder, "log", "-5", "--no-show-signature", "--format=%h%x00%ct%x00%s"
        ).splitlines()
        for row in rows:
            parts = row.split("\0", 2)
            if len(parts) == 3 and parts[1].isdigit():
                result["commits"].append(
                    {"sha": parts[0], "at": int(parts[1]), "subject": parts[2][:140]}
                )
    result["remote"] = origin(folder)
    return result


def origin(folder):
    try:
        match = ORIGIN.fullmatch(git(folder, "remote", "get-url", "origin").strip())
        if match and match[1].split("/")[-1] not in (".", ".."):
            return match[1]
    except subprocess.CalledProcessError:
        pass
    return None


def checks(rows):
    if not rows:
        return "No checks"
    states = [r.get("conclusion") or r.get("state") or r.get("status") for r in rows]
    if any(
        s
        in (
            "FAILURE",
            "ERROR",
            "CANCELLED",
            "TIMED_OUT",
            "ACTION_REQUIRED",
            "STARTUP_FAILURE",
        )
        for s in states
    ):
        return "Failed"
    if all(s in ("SUCCESS", "NEUTRAL", "SKIPPED") for s in states):
        return "Passed"
    return "Pending"


def pulls(remote):
    fields = "number,title,headRefName,headRefOid,baseRefName,isDraft,reviewDecision,statusCheckRollup,author,updatedAt,additions,deletions,changedFiles"
    rows = json.loads(
        command(
            "gh",
            "pr",
            "list",
            "--repo",
            "github.com/" + remote,
            "--state",
            "open",
            "--limit",
            "50",
            "--json",
            fields,
        )
    )
    return {
        "pulls": [
            {
                "number": int(p["number"]),
                "title": p["title"][:180],
                "head": p["headRefName"],
                "sha": p["headRefOid"][:8],
                "base": p["baseRefName"],
                "author": (p.get("author") or {}).get("login", "unknown"),
                "review": "DRAFT"
                if p["isDraft"]
                else p.get("reviewDecision") or "OPEN",
                "checks": checks(p.get("statusCheckRollup")),
                "added": p["additions"],
                "deleted": p["deletions"],
                "files": p["changedFiles"],
                "updated": p["updatedAt"],
            }
            for p in rows
        ]
    }


class Repositories:
    def __init__(self):
        self.lock = threading.Lock()
        self.roots = {}
        self.cache = {}
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="worktree")
        self.storage = ThreadPoolExecutor(max_workers=2, thread_name_prefix="worktree-size")

    def register(self, agents):
        roots = {}
        for a in agents:
            raw = str(a.pop("_cwd", "") or "").removeprefix("\\\\?\\")
            if (
                not raw.startswith(("\\", "//"))
                and "\0" not in raw
                and Path(raw).is_absolute()
            ):
                roots.setdefault(Path(raw), []).append(a["provider"] + "|" + a["id"])
        with self.lock:
            self.roots.clear()
            self.roots.update(roots)

    def submit_cached(self, fn, key, ttl):
        # Coalesce repeated polls across tabs. The activity and agent feeds never wait on Git.
        with self.lock:
            now = time.monotonic()
            if len(self.cache) > 256:
                for item, (stamp, job) in list(self.cache.items()):
                    if job.done() and now - stamp > 90:
                        self.cache.pop(item)
            stamp, job = self.cache.get((fn, key), (0, None))
            if job is None or (job.done() and now - stamp >= ttl):
                pool = self.storage if fn is diskusage.measure else self.pool
                job = pool.submit(fn, key)
                self.cache[fn, key] = (now, job)
        return job

    def cached(self, fn, key, ttl):
        job = self.submit_cached(fn, key, ttl)
        if not job.done():
            return {"pending": True}
        try:
            return job.result()
        except (
            OSError,
            subprocess.SubprocessError,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
        ):
            return {"error": True}

    def snapshot(self, github=()):
        with self.lock:
            roots = self.roots.copy()
        groups = {}
        result = {"trees": [], "unavailable": [], "pending": False}
        for folder, agents in roots.items():
            root = self.cached(discover, folder, 60)
            if isinstance(root, Path):
                groups.setdefault(root, []).extend(agents)
            elif root and root.get("pending"):
                result["pending"] = True
            else:
                result["unavailable"].extend(agents)
        for folder, agents in groups.items():
            tree = {**self.cached(local, folder, 20), "agents": agents}
            tree["usage"] = self.cached(diskusage.measure, folder, 300)
            if tree.get("pending"):
                result["pending"] = True
            elif tree.get("remote") and tree["remote"] in github:
                tree["github"] = self.cached(pulls, tree["remote"], 75)
                if tree["github"].get("pending"):
                    result["pending"] = True
            result["trees"].append(tree)
        return result

    def known(self):
        with self.lock:
            return self.roots.copy()

    def close(self):
        self.pool.shutdown(cancel_futures=True)
        self.storage.shutdown(cancel_futures=True)
