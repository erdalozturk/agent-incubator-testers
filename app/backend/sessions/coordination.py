"""Ephemeral activity history. Never persist or return arguments, paths or messages."""

import hashlib
import json
import ntpath
import posixpath
import re
import secrets
from collections import defaultdict

from backend.sessions.tool_activity import category, fresh

WINDOW = 1800
LIMIT = 128
_SALT = secrets.token_bytes(16)


def opaque(value):
    return hashlib.blake2s(
        value.encode("utf-8", "replace"), key=_SALT, digest_size=10
    ).hexdigest()


def fields(value):
    if isinstance(value, str) and value.lstrip().startswith("{"):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return {}
    return value if isinstance(value, dict) else {}


def file_token(path, cwd):
    if not isinstance(path, str) or not path or len(path) > 4096 or "\x00" in path:
        return None
    # Pure lexical normalization. Never open files or resolve symlinks from a log.
    if (
        path.startswith("/")
        and not path.startswith("//")
        and not ntpath.splitdrive(cwd)[0]
    ) or (
        not ntpath.splitdrive(path)[0]
        and cwd.startswith("/")
        and not cwd.startswith("//")
    ):
        lib = posixpath
    else:
        lib = ntpath
    full = lib.normcase(lib.normpath(lib.join(cwd, path)))
    if not lib.isabs(full):
        return None
    if lib is ntpath:
        full = full.removeprefix("\\\\?\\")
        if not ntpath.splitdrive(full)[0]:
            return None
    suffix = lib.splitext(full)[1].lower()
    return opaque(full) + (suffix if suffix in EXTENSIONS else "")


EXTENSIONS = {
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".cs",
    ".h",
    ".hpp",
    ".cpp",
    ".json",
    ".css",
    ".md",
    ".html",
    ".rs",
    ".go",
    ".sql",
    ".ini",
    ".yaml",
    ".yml",
    ".uasset",
    ".txt",
    ".toml",
    ".vue",
    ".java",
    ".xml",
    ".sh",
    ".ps1",
    ".png",
    ".svg",
    ".gd",
}


def files(args, raw, cwd):
    paths = [args.get(k) for k in ("file_path", "path", "notebook_path")]
    patch = args.get("patch") or args.get("input") or raw
    if isinstance(patch, str) and patch.lstrip().startswith("*** Begin Patch"):
        paths.extend(
            re.findall(
                r"^\*\*\* (?:Update File|Add File|Delete File|Move to): (.+?)\r?$",
                patch,
                re.MULTILINE,
            )
        )
    return sorted({token for p in paths[:64] if (token := file_token(p, cwd))})


def peer(value):
    if isinstance(value, str) and 0 < len(value) <= 256:
        return opaque(value)
    return None


def targets(obj, keys):
    values = []
    for key in keys:
        value = obj.get(key)
        values.extend(value[:16] if isinstance(value, list) else [value])
    return sorted({token for value in values if (token := peer(value))})


class Journal:
    """One row per invocation. A result updates that row even after a rescan."""

    def __init__(self, cwd=""):
        self.cwd = cwd
        self.rows = {}
        self.pending = {}
        self.aliases = set()
        self.last = None
        self.locations = {}

    def start(self, cid, name, raw, at):
        if not isinstance(cid, str) or not cid or at <= 0:
            return
        leaf = name.lower().split("__")[-1].split(".")[-1]
        kind = category(name, raw)
        args = fields(raw)
        # Only salted ancestor identifiers survive the tail scan. Protect work
        # performed outside the session's launch directory too.
        for field in ("workdir", "cwd", "file_path", "path", "notebook_path"):
            value = args.get(field)
            if not isinstance(value, str) or not value or len(value) > 4096:
                continue
            lib = (
                ntpath
                if ntpath.splitdrive(value)[0] or ntpath.splitdrive(self.cwd)[0]
                else posixpath
            )
            point = lib.normpath(lib.join(self.cwd, value))
            for _ in range(64):
                token = file_token(point, "")
                if not token:
                    break
                self.locations[token] = at
                parent = lib.dirname(point)
                if parent == point:
                    break
                point = parent
        # Calls must pair across restarts and a fresh backfill. File and peer
        # codes remain separately salted and never enter the recording.
        key = hashlib.blake2s(
            f"{cid}|{at}".encode("utf8", "replace"), digest_size=12
        ).hexdigest()
        row = {"id": key, "kind": kind, "at": at, "phase": "call"}
        if kind == "edit":
            row["files"] = files(args, raw, self.cwd)
        if kind in ("delegate", "wait"):
            row["relation"] = (
                "wait"
                if kind == "wait"
                else "message"
                if leaf in ("send_message", "sendmessage", "followup_task")
                else "delegate"
            )
            row["targets"] = targets(
                args,
                (
                    "target",
                    "target_agent_id",
                    "agent_id",
                    "recipient",
                    "to",
                    "ids",
                    "targets",
                    "agent_ids",
                    "receiver_thread_id",
                ),
            )
        if kind == "git":
            cmd = args.get("command") or args.get("cmd")
            if isinstance(cmd, str):
                hit = re.match(
                    r"\s*git\s+(status|diff|log|show|commit|branch|checkout|switch|pull|push|add|merge|rebase|fetch)\b",
                    cmd,
                    re.IGNORECASE,
                )
                if hit:
                    row["git"] = hit[1].lower()
        self.rows[key] = row
        self.pending[cid] = row

    def finish(self, cid, at, failed=False, result=None):
        if not isinstance(cid, str):
            return
        row = self.pending.pop(cid, None)
        if not row or at < row["at"]:
            return
        row.update(phase="error" if failed else "returned", end=at)
        self.last = {"kind": row["kind"], "phase": row["phase"], "at": at}
        if not failed and row.get("relation") == "delegate":
            found = targets(
                fields(result),
                (
                    "agent_id",
                    "agentId",
                    "thread_id",
                    "new_thread_id",
                    "receiver_thread_id",
                    "teammate_id",
                ),
            )
            if found:
                row["targets"] = found

    def boundary(self, at):
        self.last = None
        for row in self.pending.values():
            if at >= row["at"]:
                row.update(phase="closed", end=at)
        self.pending.clear()

    def events(self):
        # Keep the fast activity feed free of paths, call IDs and peer metadata.
        ordered = sorted(
            self.pending.values(),
            key=lambda row: (row["kind"] in ("question", "wait"), row["at"]),
            reverse=True,
        )
        return [{k: row[k] for k in ("kind", "phase", "at")} for row in ordered[:8]] + (
            [self.last] if self.last else []
        )

    def observe(self, provider, d, t):
        if t <= 0:
            return
        k = d.get("type")
        if provider == "Claude":
            if d.get("isSidechain"):
                return
            if isinstance(d.get("cwd"), str):
                self.cwd = d["cwd"]
            self.aliases.update(
                targets(d, ("agentId", "agent_id", "agentName", "teammateName"))
            )
            msg = fields(d.get("message"))
            content = msg.get("content")
            blocks = (
                [x for x in content if isinstance(x, dict)]
                if isinstance(content, list)
                else []
            )
            if (
                k == "user"
                and not d.get("isMeta")
                and not any(b.get("type") == "tool_result" for b in blocks)
            ):
                self.boundary(t)
            for b in blocks:
                if k == "assistant" and b.get("type") == "tool_use":
                    self.start(b.get("id"), str(b.get("name", "")), b.get("input"), t)
                elif k == "user" and b.get("type") == "tool_result":
                    self.finish(
                        b.get("tool_use_id"),
                        t,
                        b.get("is_error") is True,
                        d.get("toolUseResult") if len(blocks) == 1 else None,
                    )
            if k == "assistant" and msg.get("stop_reason") == "end_turn":
                self.boundary(t)
            return
        p = fields(d.get("payload"))
        typ = p.get("type")
        if k in ("session_meta", "turn_context") and isinstance(p.get("cwd"), str):
            self.cwd = p["cwd"]
        if k == "event_msg" and typ in (
            "task_started",
            "task_complete",
            "turn_aborted",
        ):
            self.boundary(t)
        if k != "response_item":
            return
        cid = p.get("call_id")
        if typ in ("function_call", "custom_tool_call"):
            name = str(p.get("name", ""))
            namespace = p.get("namespace")
            if namespace and isinstance(namespace, str) and "." not in name:
                name = namespace.rstrip(".") + "." + name
            self.start(cid, name, p.get("arguments", p.get("input")), t)
        elif typ in ("function_call_output", "custom_tool_call_output"):
            self.finish(cid, t, p.get("status") == "failed", p.get("output"))
        elif typ in ("web_search_call", "image_generation_call"):
            cid = p.get("id") or typ
            self.start(cid, typ, None, t)
            if p.get("status") in ("completed", "failed"):
                self.finish(cid, t, p.get("status") == "failed")


def merge(previous, rows, now):
    by_id = {r["id"]: r for r in [*previous, *rows] if 0 <= now - r["at"] <= WINDOW}
    return sorted(by_id.values(), key=lambda row: row["at"])[-LIMIT:]


def overview(jobs, now):
    aliases = defaultdict(set)
    current = {}
    timeline = []
    links = []
    writes = defaultdict(dict)
    for (provider, ident), job in jobs:
        key = provider + "|" + ident
        for alias in [peer(ident), *job["tail"].get("aliases", ())]:
            aliases[provider, alias].add(key)
    for (provider, ident), job in jobs:
        key = provider + "|" + ident
        active = fresh(job["tail"].get("tools", ()), now)
        if active:
            current[key] = active
        for row in job.get("journal", ()):
            age = now - row["at"]
            if age < 0 or age > WINDOW:
                continue
            item = {
                k: row[k]
                for k in ("id", "kind", "at", "phase", "end", "git", "relation")
                if k in row
            }
            item["agent"] = key
            if item["phase"] == "call" and age >= 45:
                item["phase"] = "unconfirmed"
            if row.get("files"):
                item["files"] = [f[:8] + f[20:] for f in row["files"]]
            timeline.append(item)
            if row["phase"] == "error":
                continue
            if age <= 120 and item["phase"] in ("call", "returned"):
                for f in row.get("files", ()):
                    writes[f][key] = item
            for target in row.get("targets", ()):
                candidates = aliases.get((provider, target), ())
                other = next(iter(candidates)) if len(candidates) == 1 else None
                if other == key:
                    continue
                links.append(
                    {
                        "id": row["id"],
                        "from": key,
                        "to": other,
                        "helper": target[:8] if not other else None,
                        "at": row["at"],
                        "kind": row["relation"],
                        "visit": age < 18,
                    }
                )
    conflicts = []
    for f, items in writes.items():
        if len(items) > 1:
            conflicts.append(
                {
                    "file": f[:8] + f[20:],
                    "agents": sorted(items),
                    "at": max(x["at"] for x in items.values()),
                    "pending": sum(x["phase"] == "call" for x in items.values()) >= 2,
                }
            )
    return {
        "current": current,
        "timeline": sorted(timeline, key=lambda r: r["at"], reverse=True)[:600],
        "links": sorted(links, key=lambda r: r["at"], reverse=True)[:200],
        "conflicts": sorted(conflicts, key=lambda r: r["at"], reverse=True)[:100],
    }
