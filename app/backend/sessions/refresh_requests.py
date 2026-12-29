"""One operator-requested handover, scoped to the original local session."""

import json
import re
import subprocess
import threading
import time
from collections import OrderedDict
from pathlib import Path

from backend.janitor.helpers import executable, open_desktop
from backend.platform.facts import load
from backend.platform.office_config import provider_home
from backend.sessions.providers import alive, codex_archived, codex_writer_busy
from backend.workforce.employees import digest

UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
WINDOW = 2 * 1024 * 1024
LIMIT = 512 * 1024


def request_text(ref):
    return "\n\n".join(load("refresh-request")).replace("{ref}", ref)


def queue_codex(ident, ref):
    binary = executable("codex.exe")
    if not binary:
        return "unavailable"
    try:
        result = subprocess.run(
            [binary, "queue", "--thread", ident, "--message", request_text(ref)],
            shell=False, timeout=12, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unconfirmed"
    if result.returncode:
        return "unconfirmed"
    try:
        open_desktop("codex://threads/wake/" + ident)
    except OSError:
        return "asleep"
    return "queued"


def archive_predecessor(rec, key, ref, provider, ident, path, indexed):
    if not getattr(rec, "workforce", None):
        return "unavailable"
    # Refresh under the same lock as unlink. Never trust the browser's old
    # snapshot, employee name, or a request receipt as proof of succession.
    with rec.workforce.lock:
        feed = rec.refresh()
        source = next((a for a in feed["agents"] if a["provider"] == provider
                       and a["id"] == ident and not a.get("intern")), None)
        if not source or any(w.startswith(provider + " ") for w in feed.get("warnings", [])):
            return "unavailable"
        handoff = source.get("predecessor", {})
        if handoff.get("ref") != ref:
            return "unavailable"
        if provider == "Codex" and handoff.get("status") == "locked":
            return "locked"
        if handoff.get("status") != "ready":
            return "unavailable"
        if provider == "Claude":
            return "opened" if open_claude(ident) == "opened" else "unavailable"
        # The background index can lag behind a resumed turn.
        stat = path.stat()
        if indexed != (stat.st_size, stat.st_mtime_ns):
            return "unavailable"
        if codex_writer_busy(ident):
            return "locked"
        binary = executable("codex.exe")
        if not binary:
            return "unavailable"
        token = rec.workforce.claim_archive(key, ref)
        if not token:
            return "unavailable"
    try:
        subprocess.run(
            [binary, "archive", ident], shell=False, timeout=12,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass
    # The CLI can exit after the provider has already applied the archive.
    # A timeout alone says nothing about whether the original is still live.
    archived = codex_archived(ident)
    if archived is None:
        return "unconfirmed"
    rec.workforce.finish_archive(ref, token, archived)
    if archived:
        return "archived"
    return "locked" if codex_writer_busy(ident) else "failed"


def open_claude(ident):
    # The Desktop host ID and the transcript session UUID are different.
    targets = set()
    for path in (provider_home("Claude", Path.home()) / "sessions").glob("*.json"):
        try:
            if path.is_symlink() or path.stat().st_size > 256 * 1024:
                continue
            entry = json.loads(path.read_text(encoding="utf-8"))
            if (not isinstance(entry, dict) or entry.get("sessionId") != ident
                    or entry.get("entrypoint") != "claude-desktop"
                    or entry.get("isSidechain") or entry.get("agentId")
                    or not alive(entry.get("pid"))):
                continue
            host = entry.get("hostSessionId")
            if isinstance(host, str) and re.fullmatch(r"local_[A-Za-z0-9-]{1,64}", host):
                targets.add(host)
        except (ValueError, OSError, RecursionError):
            continue
    if len(targets) == 1:
        try:
            open_desktop("claude://code/continue?session=" + targets.pop())
            return "opened"
        except OSError:
            pass
    return "copied"


def blocks(content, kind):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "".join(b["text"] for b in content if isinstance(b, dict)
                   and b.get("type") == kind and isinstance(b.get("text"), str))


def message(provider, ident, row):
    if not isinstance(row, dict) or row.get("isSidechain") or row.get("isMeta"):
        return None, ""
    kind = row.get("type")
    if provider == "Claude":
        msg = row.get("message")
        if (not isinstance(msg, dict) or row.get("sessionId") != ident
                or msg.get("role", kind) != kind):
            return None, ""
        content = msg.get("content")
        if kind == "user":
            return kind, blocks(content, "text")
        if (kind == "assistant" and msg.get("stop_reason") in (None, "end_turn", "stop_sequence")
                and not any(isinstance(b, dict) and b.get("type") == "tool_use"
                            for b in (content if isinstance(content, list) else ()))):
            return kind, blocks(content, "text")
    else:
        payload = row.get("payload")
        if not isinstance(payload, dict):
            return None, ""
        if kind == "event_msg":
            if payload.get("type") == "user_message":
                return "user", blocks(payload.get("message"), "input_text")
            if payload.get("type") == "task_complete":
                return "assistant", blocks(payload.get("last_agent_message"), "output_text")
        if kind == "response_item" and payload.get("type") == "message":
            if payload.get("role") == "user":
                return "user", blocks(payload.get("content"), "input_text")
            if payload.get("role") == "assistant" and payload.get("phase") == "final_answer":
                return "assistant", blocks(payload.get("content"), "output_text")
    return None, ""


def handover(text, ref):
    text = text.strip()
    fenced = re.fullmatch(r"\x60{3}(?:json)?\s*(.*?)\s*\x60{3}", text, re.S | re.I)
    try:
        data = json.loads(fenced[1] if fenced else text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("requestId") != ref:
        return None
    doc, tasks = data.get("document"), data.get("remaining")
    if not isinstance(doc, str) or not doc.strip() or not isinstance(tasks, list) or len(tasks) > 50:
        return {"state": "invalid"}
    ratings = ("complexity", "uncertainty", "scopeRisk")
    clean = []
    for task in tasks:
        if (not isinstance(task, dict) or not isinstance(task.get("task"), str)
                or not task["task"].strip()
                or any(task.get(k) not in ("low", "medium", "high") for k in ratings)):
            return {"state": "invalid"}
        clean.append({k: task[k] for k in ("task", *ratings)})
    return {"state": "ready", "handover": {"document": doc, "remaining": clean}}


class Requests:
    def __init__(self, sessions, folder):
        self.sessions = sessions
        self.folder = folder / "refresh-requests"
        self.lock = threading.Lock()
        self.cursors = OrderedDict()

    def handle(self, rec, key, ref, action):
        if (not isinstance(key, str) or not isinstance(ref, str)
                or not re.fullmatch("[0-9a-f]{32}", ref)):
            raise ValueError()
        provider, _, ident = key.partition("|")
        if provider not in ("Codex", "Claude") or not UUID.fullmatch(ident):
            raise ValueError()
        archive = "archive-codex" if provider == "Codex" else "open-claude-archive"
        if (action not in ("watch", "check", "queue", "open", archive)
                or (action == "queue" and provider != "Codex")
                or (action == "open" and provider != "Claude")):
            raise ValueError()
        feed = rec.feed or {}
        if provider not in feed.get("sources", ()):
            return {"state": "unavailable"}
        if action != "check" and (time.time() - feed.get("now", 0) > 30 or not any(
                a["provider"] == provider and a["id"] == ident and not a.get("intern")
                for a in feed.get("agents", []))):
            return {"state": "unavailable"}
        with self.sessions.lock:
            job = self.sessions.jobs.get((provider, ident))
            if not job or job.get("child") or job.get("history_at"):
                return {"state": "unavailable"}
            path = Path(job["path"])
            indexed = job.get("size"), job.get("mtime")
        if path.is_symlink() or not path.is_file():
            return {"state": "unavailable"}
        if action == archive:
            return {"state": archive_predecessor(rec, key, ref, provider, ident, path, indexed)}
        receipt = self.folder / ref
        with self.lock:
            if receipt.exists():
                record = json.loads(receipt.read_text(encoding="utf-8"))
                if record["agent"] != digest(key):
                    raise ValueError()
                if action == "check":
                    return self.check(path, provider, ident, ref, record)
                return {"state": "existing"}
            if action == "check":
                return {"state": "unavailable"}
            # Claim before dispatch. Never retry a possibly delivered message automatically.
            self.folder.mkdir(exist_ok=True, parents=True)
            stat = path.stat()
            with receipt.open("x", encoding="utf-8") as f:
                json.dump({"agent": digest(key), "offset": stat.st_size, "inode": stat.st_ino}, f)
        if action == "queue":
            return {"state": queue_codex(ident, ref)}
        if action == "open":
            return {"state": open_claude(ident)}
        return {"state": "watching"}

    def check(self, path, provider, ident, ref, record):
        # Keep only offsets and correlation state. Replaying after restart starts
        # at the request boundary, never at the beginning of the transcript.
        offset, seen, skip = self.cursors.get(ref, (record["offset"], False, False))
        stat = path.stat()
        if stat.st_ino != record["inode"] or stat.st_size < offset:
            return {"state": "unavailable"}
        with path.open("rb") as f:
            f.seek(offset)
            chunk = f.read(WINDOW)
        token = ref.encode()
        if ref not in self.cursors and len(self.cursors) >= 128:
            self.cursors.popitem(last=False)
        for line in chunk.splitlines(keepends=True):
            if not line.endswith(b"\n"):
                if len(line) > LIMIT or skip:
                    offset += len(line)
                    skip = True
                break
            offset += len(line)
            if skip or len(line) > LIMIT or token not in line:
                skip = False
                continue
            try:
                role, text = message(provider, ident, json.loads(line))
            except (ValueError, RecursionError):
                continue
            if role == "user" and "Incubator requestId = " + ref in text:
                seen = True
            if seen and role == "assistant" and ref in text:
                result = handover(text, ref)
                if result:
                    # Re-read this one record if the browser lost the response.
                    if result["state"] == "ready":
                        offset -= len(line)
                    self.cursors[ref] = (offset, seen, False)
                    return result
        self.cursors[ref] = (offset, seen, skip)
        return {"state": "seen" if seen else "waiting"}
