"""Local session health: bounded, read-only event indexing; no transcript text returned."""

import json
import pathlib
import re
import sqlite3
import threading
import time
from collections import OrderedDict

from backend.sessions.claude_children import belongs
from backend.sessions.coordination import Journal, merge, overview
from backend.platform.office_config import provider_home
from backend.sessions.tool_activity import fresh
from backend.sessions.metadata import timestamp as ts
from backend.sessions.usage import USAGE_FIELDS, UsageLog, summarize
from backend.sessions.accounting_capture import claude_record, codex_record, model_id
from backend.sessions.titles import claude_custom_title

HOME = pathlib.Path.home()
RATE = 4 * 1024 * 1024
TAIL = 384 * 1024
CODEX_ACTIVE_SECONDS = 300
CODEX_DESK_SECONDS = 30 * 60
CHILD_ACTIVE_SECONDS = 300
PREFIX = 8192
MAX_RECORD = 256 * 1024


def new_job(provider, path, history_at=None):
    return {
        "provider": provider,
        "path": path,
        "offset": 0,
        "prefix": b"",
        "compactions": 0,
        "alternate_compactions": 0,
        "total_ms": 0,
        "completed": 0,
        "read_error": False,
        "tail": {},
        "size": 0,
        "mtime": 0,
        "last_seen": time.monotonic(),
        "queued_at": time.monotonic(),
        "history_at": history_at,
        "usage_log": UsageLog(history_at or time.time()),
        "dated_usage": (),
        "usage_partial": False,
        "usage_seen": {},
        "usage_sum": (0, 0, 0, 0),
        "usage_skipped": 0,
        "usage_snapshot": None,
        "accounting_rows": [],
        "accounting_previous": None,
        "accounting_model": "unknown",
        "accounting_session_seen": False,
        "accounting_fork": False,
        "accounting_fork_at": 0,
        "brief_ref": None,
        "custom_title": ("", None),
    }


def brief_reference(provider, item):
    """Only a standalone reference in a user message can identify a copied brief."""
    if not isinstance(item, dict):
        return None
    if provider == "Claude":
        if item.get("type") != "user" or item.get("isSidechain") or item.get("isMeta"):
            return None
        msg = item.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        block_type = "text"
    else:
        payload = item.get("payload")
        if not isinstance(payload, dict):
            return None
        if item.get("type") == "event_msg" and payload.get("type") == "user_message":
            content = payload.get("message")
        elif (item.get("type") == "response_item" and payload.get("type") == "message"
              and payload.get("role") == "user"):
            content = payload.get("content")
        else:
            return None
        block_type = "input_text"
    texts = (block.get("text") for block in content
             if isinstance(block, dict) and block.get("type") == block_type
             ) if isinstance(content, list) else (content,)
    for text in texts:
        if isinstance(text, str):
            match = re.search(r"(?m)^\[Incubator handoff ([0-9a-f]{32})\]\r?$", text)
            if match:
                return match[1]
    return None


def classify_text(text):
    # Only explicit language in the final answer; uncertain, never report text itself.
    if not isinstance(text, str):
        return None
    s = text[-1200:].lower()
    if re.search(
        r"\b(?:waiting for|awaiting|need|needs|requires)\s+(?:your|the user's|user)\s+(?:approval|confirmation|answer|decision|input|response|review|go[- ]ahead)",
        s,
    ):
        return "possible_reply"
    if re.search(
        r"\b(?:blocked (?:on|by)|waiting (?:on|for)|awaiting)\s+(?:the\s+)?(?:coordinator|orchestrator|another agent|other agent|shared (?:slot|build)|unreal (?:slot|validation)|dependency|build to finish|test(?:s)? to finish)",
        s,
    ):
        return "possible_dependency"
    if re.search(
        r"(?:would you like|do you want|which (?:option|one)|should i|can you confirm|please confirm)\b[^?\n]{0,180}\?\s*$",
        s,
    ):
        return "possible_reply"
    return None


def make_usage(uncached, cached, written, output, source, partial=False):
    return {
        "total": uncached + cached + written + output,
        "input_uncached": uncached,
        "cached": cached,
        "cache_write": written,
        "output": output,
        "source": source,
        "partial": partial,
    }


def countnum(value):
    return value if type(value) is int and value >= 0 else 0


def claude_snapshot(d, path):
    if d.get("type") != "cost-state" or d.get("sessionId") != path.stem:
        return None
    m = d.get("modelUsage")
    if not isinstance(m, dict) or not m:
        return None
    vals = [0, 0, 0, 0]
    for u in m.values():
        if not isinstance(u, dict):
            continue
        for i, k in enumerate(
            (
                "inputTokens",
                "cacheReadInputTokens",
                "cacheCreationInputTokens",
                "outputTokens",
            )
        ):
            vals[i] += countnum(u.get(k))
    return make_usage(*vals, "Claude cumulative report")


def codex_snapshot(d):
    p = d.get("payload") or {}
    if not isinstance(p, dict) or p.get("type") != "token_count":
        return None
    info = p.get("info")
    if not isinstance(info, dict):
        return None
    u = info.get("total_token_usage")
    if (not isinstance(u, dict) or type(u.get("total_tokens")) is not int
            or not 0 <= u["total_tokens"] < 2**53):
        return None
    inp = countnum(u.get("input_tokens"))
    cached = min(inp, countnum(u.get("cached_input_tokens")))
    written = min(max(0, inp - cached), countnum(u.get("cache_write_input_tokens")))
    out = countnum(u.get("output_tokens"))
    info = make_usage(
        max(0, inp - cached - written), cached, written, out, "Codex cumulative report"
    )
    info["total"] = countnum(u.get("total_tokens"))
    return info


def tail_info(path, provider, size, cwd="", child=None):
    out = {"last_event": 0, "turn_start": 0, "turn_end": 0, "signal": None}
    journal = Journal(cwd)
    final = None
    with path.open("rb") as f:
        f.seek(max(0, size - TAIL))
        if size > TAIL:
            f.readline()
        raw = f.read(TAIL)
    for line in raw.splitlines():
        try:
            d = json.loads(line)
        except (ValueError, UnicodeError, RecursionError):
            continue
        if not isinstance(d, dict):
            continue
        kind = d.get("type")
        t = ts(d.get("timestamp"))
        if child:
            if not belongs(d, child):
                continue
            # Only this job owns these events. Parent and sibling readers
            # continue to reject sidechains, including copied context.
            d["isSidechain"] = False
            message = d.get("message")
            if not isinstance(message, dict):
                continue
            finished = kind == "assistant" and message.get("stop_reason") in ("end_turn", "stop_sequence")
            out["working_at"] = 0 if finished else t
            out["completed_at"] = t if finished else 0
        journal.observe(provider, d, t)
        if provider == "Claude":
            if d.get("isSidechain"):
                continue
            if kind == "custom-title":
                title = claude_custom_title(d, path)
                if title is not None:
                    out["custom_title"] = title
                continue
            if kind == "cost-state":
                snap = claude_snapshot(d, path)
                if snap:
                    out["usage_snapshot"] = snap
                continue
            if kind not in ("assistant", "user", "system"):
                continue
            msg = d.get("message") or {}
            if not isinstance(msg, dict):
                continue
            contents = msg.get("content") or []
            if kind == "assistant":
                out["last_event"] = max(out["last_event"], t)
                if msg.get("stop_reason") == "end_turn":
                    out["turn_end"] = t
                    final = (
                        " ".join(
                            c.get("text", "")
                            for c in contents
                            if isinstance(c, dict) and c.get("type") == "text"
                        )
                        if isinstance(contents, list)
                        else str(contents)
                    )
            if kind == "user":
                out["last_event"] = max(out["last_event"], t)
                results = (
                    [
                        c
                        for c in contents
                        if isinstance(c, dict) and c.get("type") == "tool_result"
                    ]
                    if isinstance(contents, list)
                    else []
                )
                if not results and not d.get("isMeta"):
                    final = None
                    out["turn_start"] = t
        else:
            p = d.get("payload") or {}
            if not isinstance(p, dict):
                continue
            k = p.get("type")
            # Long turns can push task_started out of the bounded tail.
            # Only structured agent work renews the activity window.
            item = p.get("item") if kind == "event_msg" and k == "item_completed" else None
            if isinstance(item, dict):
                # Desktop can finish an item after the start has left the tail.
                # Only inspect its structured category and phase, never its text.
                category = item.get("type")
                if category == "AgentMessage" and item.get("phase") == "final_answer":
                    out["working_at"] = 0
                    out["completed_at"] = t
                elif (category in ("Reasoning", "CommandExecution", "McpToolCall", "FileChange", "WebSearch")
                      or (category == "AgentMessage" and item.get("phase") == "commentary")):
                    out["working_at"] = t
                    out["completed_at"] = 0
            if kind == "response_item" or (kind == "event_msg" and k == "agent_message"):
                assistant = kind == "event_msg" or (k == "message" and p.get("role") == "assistant")
                if assistant and p.get("phase") == "final_answer":
                    out["working_at"] = 0
                    out["completed_at"] = t
                elif (
                    k
                    in (
                        "function_call",
                        "custom_tool_call",
                        "web_search_call",
                        "image_generation_call",
                        "reasoning",
                    )
                    or (assistant and p.get("phase") == "commentary")
                    or (
                        out.get("working_at")
                        and k in ("function_call_output", "custom_tool_call_output")
                    )
                ):
                    out["working_at"] = t
                    out["completed_at"] = 0
            if kind == "event_msg" and k == "token_count":
                info = p.get("info")
                if isinstance(info, dict):
                    usage = info.get("last_token_usage")
                    size = countnum(info.get("model_context_window"))
                    used = (
                        countnum(usage.get("input_tokens"))
                        if isinstance(usage, dict)
                        else 0
                    )
                    out["context_percent"] = (
                        min(100, 100 * used // size) if size and used else None
                    )
                snap = codex_snapshot(d)
                if snap:
                    out["usage_snapshot"] = snap
            if kind == "event_msg" and k == "task_started":
                out["turn_start"] = t or ts(p.get("started_at"))
                out["working_at"] = out["turn_start"]
                out["completed_at"] = 0
                out["turn_end"] = 0

                final = None
            if kind == "event_msg" and k in (
                "task_complete",
                "turn_aborted",
                "turn_complete",
                "task_failed",
            ):
                out["working_at"] = 0
                out["turn_end"] = t or ts(p.get("completed_at"))
                out["completed_at"] = (
                    out["turn_end"] if k in ("task_complete", "turn_complete") else 0
                )

                if k == "task_complete":
                    final = p.get("last_agent_message")
            if kind in ("event_msg", "response_item", "compacted"):
                out["last_event"] = max(t, out["last_event"])
    out["tools"] = journal.events()
    out["locations"] = journal.locations
    waiting = {row["kind"] for row in journal.pending.values()}
    out["rows"] = list(journal.rows.values())
    out["aliases"] = tuple(journal.aliases)
    out["signal"] = (
        "user"
        if "question" in waiting
        else "dependency"
        if "wait" in waiting
        else None if child else classify_text(final)
    )
    return out


class SessionIndex:
    def __init__(self, archive=None, *, background=True, accounting=None):
        self.lock = threading.Lock()
        self.jobs = OrderedDict()
        self.archive = archive
        self.accounting = accounting
        self.paths = {}
        self.claude_tasks = {}
        self.child_ids = OrderedDict()
        self.past_titles = OrderedDict()
        self.turn_probes = OrderedDict()
        self.path_time = 0
        self.stop = threading.Event()
        self.thread = None
        self.background = background

    def child_identity(self, key, ident):
        # A child may gain or lose its own status file while the log remains.
        with self.lock:
            current = self.child_ids.setdefault(key, ident)
            self.child_ids.move_to_end(key)
            if len(self.child_ids) > 256:
                self.child_ids.popitem(last=False)
            return current

    def claude_paths(self):
        if time.monotonic() - self.path_time > 60 or not self.path_time:
            try:
                paths = {}
                for folder in (provider_home("Claude", HOME) / "projects").iterdir():
                    if folder.is_dir() and not folder.is_symlink():
                        for path in folder.glob("*.jsonl"):
                            if not path.is_symlink():
                                paths.setdefault(path.stem, []).append(path)
                self.paths = paths
            except OSError:
                self.paths = {}
            self.path_time = time.monotonic()
        return self.paths

    def resolve_claude(self, ident):
        paths = self.claude_paths().get(ident)
        return paths[-1] if paths else None

    def claude_title(self, ident):
        with self.lock:
            job = self.jobs.get(("Claude", ident))
            if not job or job["read_error"]:
                return "", None
            return job["tail"].get("custom_title", job["custom_title"])

    def past_claude_title(self, ident):
        # Departures need title metadata only. Never restart their usage
        # index, monitor their tools or bring them back into the office.
        path = self.resolve_claude(ident)
        if not path or path.stem != ident:
            return None
        try:
            stat = path.stat()
            stamp = (path, stat.st_size, stat.st_mtime_ns)
            with self.lock:
                if stamp in self.past_titles:
                    self.past_titles.move_to_end(stamp)
                    return self.past_titles[stamp]
            with path.open("rb") as f:
                start = max(0, stat.st_size - 128 * 1024)
                f.seek(start)
                lines = f.read(128 * 1024).splitlines()
                if start:
                    lines = lines[1:]
            result = None
            for line in reversed(lines):
                if b'"custom-title"' not in line or len(line) > 64 * 1024:
                    continue
                try:
                    title = claude_custom_title(json.loads(line), path)
                except (ValueError, RecursionError):
                    continue
                if title is not None:
                    result = (title[0], stat.st_mtime)
                    break
            with self.lock:
                self.past_titles[stamp] = result
                while len(self.past_titles) > 64:
                    self.past_titles.popitem(last=False)
            return result
        except OSError:
            return None

    def remember_claude_tasks(self, agents):
        # Claude exposes one mutable name, with no separate starting prompt.
        # Keep only live assignments, including status-only sessions without a log.
        with self.lock:
            current = {}
            for a in agents:
                original = self.claude_tasks.get(a["id"])
                if original:
                    a["task"], a["task_match"] = original
                if a["task"] != "Unnamed session":
                    current[a["id"]] = (a["task"], a["task_match"])
            self.claude_tasks = current

    def record(self, j, line):
        # Bound failures to a single line, preserving later usage in this block.
        try:
            self._record(j, line)
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, RecursionError):
            j["usage_skipped"] += 1

    def _record(self, j, line):
        child = j.get("child")
        if child:
            event = json.loads(line)
            if not belongs(event, child):
                return
            event["isSidechain"] = False
        # Reuse the bounded sequential self.scan for backfill and pairing results
        # across blocks, even after the call has left the live tail.
        if self.archive is not None and any(
            token in line
            for token in (
                b"tool_use",
                b"tool_result",
                b"function_call",
                b"custom_tool",
                b"web_search_call",
                b"image_generation_call",
                b"task_started",
                b"task_complete",
                b"turn_aborted",
                b"end_turn",
                b'"type":"user"',
                b'"type": "user"',
            )
        ):
            try:
                item = event if child else json.loads(line)
                if (
                    isinstance(item, dict)
                    and (stamp := ts(item.get("timestamp"))) >= time.time() - 86400
                ):
                    if "archive_journal" not in j:
                        j["archive_journal"] = Journal(j.get("cwd", ""))
                    j["archive_journal"].observe(j["provider"], item, stamp)
            except (ValueError, TypeError, RecursionError, OverflowError):
                pass
        if not child and not j["brief_ref"] and b"[Incubator handoff " in line:
            j["brief_ref"] = brief_reference(j["provider"], json.loads(line))
        # Parse only candidate usage rows. Never store message content.
        head = line[:PREFIX]
        m = re.search(rb'"type"\s*:\s*"([^"]+)"', head)
        typ = m.group(1) if m else b""
        if j["provider"] == "Claude":
            if child:
                typ = event["type"].encode()
            if typ == b"system" and re.search(rb'"subtype"\s*:\s*"compact_boundary"', head):
                item = json.loads(line)
                if (item.get("type") == "system" and not item.get("isSidechain")
                        and item.get("sessionId", j["path"].stem) == j["path"].stem):
                    j["compactions"] += 1
                    j["usage_log"].add(ts(item.get("timestamp")), compactions=1)
            if typ == b"custom-title":
                title = claude_custom_title(json.loads(line), j["path"])
                if title is not None:
                    j["custom_title"] = title
                return
            if typ == b"cost-state":
                try:
                    snap = claude_snapshot(json.loads(line), j["path"])
                except (ValueError, UnicodeError, TypeError):
                    snap = None
                if snap:
                    j["usage_snapshot"] = snap
            elif re.search(rb'"role"\s*:\s*"assistant"', head) and (
                b'"usage"' in line or len(line) >= MAX_RECORD
            ):
                try:
                    d = event if child else json.loads(line)
                except (ValueError, UnicodeError):
                    j["usage_skipped"] += 1
                    return
                if (
                    d.get("type") != "assistant"
                    or (not child and d.get("sessionId") != j["path"].stem)
                    or d.get("isSidechain")
                ):
                    return
                msg = d.get("message")
                if not isinstance(msg, dict):
                    return
                u = msg.get("usage") or {}
                ident = msg.get("id")
                if (
                    not isinstance(ident, str) or not ident
                    or not isinstance(u, dict)
                    or not any(k in u for k in USAGE_FIELDS)
                ):
                    return
                vals = tuple(countnum(u.get(k)) for k in USAGE_FIELDS)
                old, stamp = j["usage_seen"].get(
                    ident, ((0, 0, 0, 0), ts(d.get("timestamp")))
                )
                new = tuple(max(a, b) for a, b in zip(old, vals))
                j["usage_seen"][ident] = (new, stamp)
                if self.accounting and (cost_row := claude_record(msg, stamp, new)):
                    j["accounting_rows"].append(cost_row)
                reads = new[1] - old[1] if type(u.get(USAGE_FIELDS[1])) is int else None
                j["usage_log"].add(stamp, tokens=sum(new) - sum(old), cached=reads)
                j["usage_sum"] = tuple(
                    a + n - o for a, n, o in zip(j["usage_sum"], new, old)
                )
        else:
            if self.accounting and typ == b"session_meta" and not j["accounting_session_seen"]:
                header = json.loads(line)
                meta = header.get("payload") or {}
                if isinstance(meta, dict):
                    meta = meta.get("meta", meta)
                    if isinstance(meta, dict):
                        j["accounting_session_seen"] = True
                        j["accounting_fork"] = bool(meta.get("forked_from_id"))
                        j["accounting_fork_at"] = ts(meta.get("timestamp") or header.get("timestamp"))
            if self.accounting and typ == b"turn_context":
                context = json.loads(line).get("payload") or {}
                if isinstance(context, dict):
                    j["accounting_model"] = model_id(context.get("model"))
            if typ == b"compacted":
                j["compactions"] += 1
                j["usage_log"].add(ts(json.loads(line).get("timestamp")), compactions=1)
            elif typ == b"event_msg" and re.search(
                rb'"type"\s*:\s*"token_count"', head
            ):
                item = json.loads(line)
                if item.get("type") == "event_msg" and (snap := codex_snapshot(item)):
                    stamp = ts(item.get("timestamp"))
                    if self.accounting:
                        before_fork = (j["accounting_fork"] and
                            (j["accounting_previous"] is None or
                             (j["accounting_fork_at"] and stamp < j["accounting_fork_at"])))
                        j["accounting_previous"], cost_row = codex_record(
                            item, j["accounting_previous"], j["accounting_model"],
                            baseline_only=before_fork, at=stamp,
                        )
                        if cost_row:
                            j["accounting_rows"].append(cost_row)
                    info = item["payload"]["info"]
                    last = info.get("last_token_usage") or {}
                    if not isinstance(last, dict):
                        last = {}
                    total = info["total_token_usage"]
                    j["usage_log"].codex(
                        stamp, snap["total"],
                        last.get("total_tokens"),
                        snap["cached"] if type(total.get("cached_input_tokens")) is int else None,
                        last.get("cached_input_tokens") if type(last.get("cached_input_tokens")) is int else None,
                    )
            elif typ == b"response_item" and re.search(
                rb'"payload"\s*:\s*\{\s*"type"\s*:\s*"compaction"', head
            ):
                j["alternate_compactions"] += 1
            elif typ == b"event_msg" and re.search(
                rb'"payload"\s*:\s*\{\s*"type"\s*:\s*"task_complete"', head
            ):
                m = re.search(rb'"duration_ms"\s*:\s*(\d+)', head)
                if m:
                    j["total_ms"] += int(m.group(1))
                    j["completed"] += 1

    def scan(self, j, budget):
        path = j["path"]
        try:
            st = path.stat()
            size = st.st_size
            if size < j["offset"] or st.st_mtime_ns < j["mtime"]:
                j.pop("archive_journal", None)
                seen = j["last_seen"]
                cwd = j.get("cwd", "")
                j.update(new_job(j["provider"], path, j.get("history_at")))
                j["cwd"] = cwd
                j["journal"] = []
                j["last_seen"] = seen
            if st.st_mtime_ns != j["mtime"] or size != j["size"]:
                j["tail"] = tail_info(path, j["provider"], size, j.get("cwd", ""), j.get("child"))
                j["journal"] = merge(
                    j.get("journal", ()), j["tail"].pop("rows"), time.time()
                )
                j["size"] = size
                j["mtime"] = st.st_mtime_ns
            if j["offset"] < size:
                with path.open("rb") as f:
                    f.seek(j["offset"])
                    raw = f.read(min(budget, size - j["offset"]))
                j["offset"] += len(raw)
                parts = raw.split(b"\n")
                if len(parts) > 1:
                    self.record(j, (j["prefix"] + parts[0])[:MAX_RECORD])
                    for line in parts[1:-1]:
                        self.record(j, line[:MAX_RECORD])
                    j["prefix"] = parts[-1][:MAX_RECORD]
                else:
                    j["prefix"] = (j["prefix"] + raw)[:MAX_RECORD]
                j["usage_log"].publish(j, j.get("history_at") or time.time())
                j["read_error"] = False
                return len(raw)
            j["usage_log"].publish(j, j.get("history_at") or time.time())
            j["read_error"] = False
        except (OSError, ValueError, TypeError):
            j["read_error"] = True
        return 0

    def publish_calls(self, key, local):
        journal = local.get("archive_journal")
        rows = list(journal.rows.values()) if journal else []
        if journal:
            journal.pending = {
                k: r for k, r in journal.pending.items() if r["at"] >= time.time() - 86400
            }
            journal.rows = {r["id"]: r for r in journal.pending.values()}
        if self.archive is not None:
            self.archive.calls(key, [*local.get("journal", ()), *rows])

    def worker(self):
        # Round-robin; aggregate IO budget 4 MiB/s.
        while not self.stop.is_set():
            with self.lock:
                now = time.monotonic()
                for key in list(self.jobs):
                    if now - self.jobs[key]["last_seen"] > 90:
                        del self.jobs[key]
                live, past = [], []
                for pair in self.jobs.items():
                    job = pair[1]
                    if not job.get("history_at"):
                        live.append(pair)
                    elif not job["mtime"] or job["offset"] < job["size"] or job["read_error"]:
                        past.append(pair)
                # Rotate both queues. Active sessions get the first reads, and
                # one historical log can progress even during sustained work.
                candidates = live[:6] + past[:1] + live[6:] + past[1:]
            used = 0
            for key, j in candidates:
                if used >= RATE:
                    break
                # Only publish complete updates. Work on a private shallow copy.
                local = dict(j)
                local["accounting_rows"] = []
                try:
                    used += self.scan(local, min(512 * 1024, RATE - used))
                except (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, RecursionError):
                    local["read_error"] = True
                with self.lock:
                    if self.jobs.get(key) is not j:
                        continue
                    local["last_seen"] = j["last_seen"]
                    pending = local["read_error"] or not local["mtime"] or local["offset"] < local["size"]
                    local["queued_at"] = (j.get("queued_at") or time.monotonic()) if pending else None
                    self.jobs[key] = local
                    self.jobs.move_to_end(key)
                if self.accounting and local.get("accounting_rows"):
                    self.accounting.ingest(*key, local.get("cwd", ""), local["accounting_rows"])
                if self.archive is not None and (
                    j["mtime"] != local["mtime"] or j["offset"] != local["offset"]
                ):
                    try:
                        self.publish_calls(key, local)
                    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError, RecursionError):
                        self.archive.error = time.time()
            self.stop.wait(1)

    def backlog(self):
        with self.lock:
            now = time.monotonic()
            pending = [j for j in self.jobs.values() if j.get("queued_at") is not None]
            return dict(indexed=len(self.jobs) - len(pending), pending=len(pending),
                        errors=sum(bool(j["read_error"]) for j in pending),
                        remaining_bytes=sum(max(0, j["size"] - j["offset"]) for j in pending),
                        oldest_seconds=int(max((now - j["queued_at"] for j in pending), default=0)))

    def usage_window(self, provider, ident, now, lifetime):
        with self.lock:
            job = self.jobs.get((provider, ident))
        return summarize(job, now, lifetime)

    def dated_usage(self, provider, ident):
        with self.lock:
            job = self.jobs.get((provider, ident))
        if job and not job["read_error"]:
            return job["dated_usage"]
        return ()

    def activity_snapshot(self):
        """Read published snapshots only. No filesystem scans or history writes."""
        now = time.time()
        seen = time.monotonic()
        with self.lock:
            jobs = list(self.jobs.items())
        events = {}
        for (provider, ident), job in jobs:
            if job.get("history_at") or job["read_error"] or seen - job["last_seen"] > 20:
                continue
            event = fresh(job["tail"].get("tools", ()), now)
            if event:
                events[provider + "|" + ident] = event
        return events

    def studio_snapshot(self):
        seen = time.monotonic()
        with self.lock:
            jobs = [
                (key, j)
                for key, j in self.jobs.items()
                if not j.get("history_at") and not j["read_error"] and seen - j["last_seen"] <= 20
            ]
        return overview(jobs, time.time())

    def codex_turn(self, ident, path, stat):
        """Prime the first feed without waiting behind the historical usage scan."""
        signature = (path, stat.st_mtime_ns, stat.st_size)
        with self.lock:
            job = self.jobs.get(("Codex", ident))
            if job and job["path"] == path and job["mtime"] == stat.st_mtime_ns and job["size"] == stat.st_size:
                return {} if job["read_error"] else job["tail"]
            if signature in self.turn_probes:
                return self.turn_probes[signature]
        try:
            tail = tail_info(path, "Codex", stat.st_size)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, RecursionError):
            return {}
        turn = {key: tail.get(key, 0) for key in (
            "working_at", "completed_at", "turn_start", "turn_end", "last_event"
        )}
        with self.lock:
            self.turn_probes[signature] = turn
            while len(self.turn_probes) > 64:
                self.turn_probes.popitem(last=False)
        return turn

    def metrics(
        self,
        provider,
        ident,
        path,
        now,
        state,
        updated,
        started=0,
        prompted=0,
        reported_tokens=None,
        cwd="",
        child=None,
        history_at=None,
    ):
        if path is not None:
            key = (provider, ident)
            with self.lock:
                if (key not in self.jobs or self.jobs[key]["path"] != path
                        or self.jobs[key].get("child") != child
                        or self.jobs[key].get("history_at") != history_at):
                    self.jobs[key] = new_job(provider, path, history_at)
                    self.jobs[key]["child"] = child
                self.jobs[key]["last_seen"] = time.monotonic()
                self.jobs[key]["cwd"] = cwd if isinstance(cwd, str) else ""
                j = dict(self.jobs[key])
                if self.background and not self.thread and not self.stop.is_set():
                    self.thread = threading.Thread(
                        target=self.worker, daemon=True, name="session-health-index"
                    )
                    self.thread.start()
        else:
            j = None
        tail = j["tail"] if j else {}
        last = tail.get("last_event") or 0
        signal = tail.get("signal")
        # Pending structured request confirmed in logs, not inferred from general idle.
        if state == "busy" and signal and signal.startswith("possible_"):
            signal = None
        if state == "idle" and signal in ("user", "dependency"):
            signal = "possible_" + ("reply" if signal == "user" else "dependency")
        if provider == "Codex" and signal in ("user", "dependency"):
            signal = "possible_" + ("reply" if signal == "user" else "dependency")
        last_signal = max(last, updated or 0)
        if not signal and state == "busy" and last_signal and now - last_signal >= 600:
            signal = "quiet"
        if not signal and state == "waiting":
            signal = "waiting"
        comp = j["compactions"] if j else None
        scanned = bool(
            j and j["mtime"] and j["offset"] >= j["size"] and not j["read_error"]
        )
        fraction = (
            min(100, int(100 * j["offset"] / max(1, j["size"]))) if j and j["mtime"] else 0
        )
        tokens = None
        if provider == "Codex" and isinstance(reported_tokens, int):
            snap = tail.get("usage_snapshot")
            tokens = (
                snap
                if snap and snap["total"] == reported_tokens
                else {
                    "total": reported_tokens,
                    "input_uncached": None,
                    "cached": None,
                    "cache_write": None,
                    "output": None,
                    "source": "Codex cumulative database counter",
                    "partial": False,
                }
            )
        elif provider == "Claude" and j:
            snap = tail.get("usage_snapshot") or j.get("usage_snapshot")
            summed = (
                make_usage(
                    *j["usage_sum"],
                    "Claude indexed model responses",
                    not scanned or bool(j["usage_skipped"]),
                )
                if j["usage_seen"]
                else None
            )
            if snap and (not summed or snap["total"] >= summed["total"]):
                tokens = snap
            elif summed:
                tokens = summed
        return {
            **(
                {
                    "working_at": tail.get("working_at", 0),
                    "completed_at": tail.get("completed_at", 0),
                }
                if (provider == "Codex" or child) and j and not j["read_error"]
                else {}
            ),
            **({"brief_ref": j["brief_ref"]} if j and j["brief_ref"] and not j["read_error"] else {}),
            "tokens": tokens,
            "started": started or 0,
            "state_since": updated if state not in ("recent", "unknown") else 0,
            "log_activity": last,
            "turn_start": tail.get("turn_start", 0),
            "turn_end": tail.get("turn_end", 0),
            "last_prompt": prompted or 0,
            "signal": signal,
            "compactions": comp,
            "index_complete": scanned,
            "index_percent": fraction,
            "index_available": bool(j),
            "index_error": bool(j and j["read_error"]),
            "compaction_items": j["alternate_compactions"] if j else 0,
            "recorded_work_seconds": round(j["total_ms"] / 1000)
            if j and j["completed"]
            else None,
            "context_percent": tail.get("context_percent"),
            "refresh_suggested": (comp or 0) >= 3
            or (tail.get("context_percent") or 0) >= 80,
        }

    def retain(self, sources):
        with self.lock:
            if "Codex" not in sources:
                self.turn_probes.clear()
            if "Claude" not in sources:
                self.claude_tasks.clear()
                self.child_ids.clear()
                self.past_titles.clear()
            for key in list(self.jobs):
                if key[0] not in sources:
                    del self.jobs[key]

    def recent(self):
        with self.lock:
            return [(key, job["tail"]) for key, job in self.jobs.items()
                    if not job.get("history_at") and time.monotonic() - job["last_seen"] < 35]

    def close(self):
        self.stop.set()
        with self.lock:
            thread = self.thread
        if thread:
            thread.join()
