"""Read only the session sources chosen for this office."""

import ctypes
import json
import os
import pathlib
import re
import sqlite3
import time
from contextlib import closing
from itertools import islice

from backend.sessions import claude_children, session_health
from backend.sessions.metadata import project_name, timestamp
from backend.sessions.discovery import CHILD_LIMIT, CHILD_WINDOW
from backend.sessions.titles import session_name, task_match
from backend.workforce.identity import developer_identity
from backend.platform.office_config import SOURCES, provider_home

HOME = pathlib.Path.home()


def detected():
    # Presence hints only. No directory enumeration or log access before consent.
    return {
        "Codex": (provider_home("Codex", HOME) / "state_5.sqlite").is_file(),
        "Claude": (provider_home("Claude", HOME) / "sessions").is_dir(),
    }


def alive(pid):
    if type(pid) is not int or not 1 <= pid <= 0xFFFFFFFF:
        return None
    if not hasattr(ctypes, "windll"):
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except (OSError, OverflowError):
            return None
    k = ctypes.windll.kernel32
    k.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    k.OpenProcess.restype = ctypes.c_void_p
    k.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
    k.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = k.OpenProcess(0x1000, False, pid)
    if not handle:
        return None if k.GetLastError() == 5 else False
    try:
        result = ctypes.c_uint32()
        return (
            result.value == 259
            if k.GetExitCodeProcess(handle, ctypes.byref(result))
            else None
        )
    finally:
        k.CloseHandle(handle)


def intern_details(provider, ident, parent):
    """Only mark children with an explicit parent."""
    if (
        not isinstance(parent, str)
        or parent == ident
        or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", parent)
    ):
        return {}
    return {
        "intern": True,
        "mentor": developer_identity(provider, parent)[0],
        "_parent": parent,
    }


def assignment_label(path):
    # Only show the leaf of a structured Codex task path.
    if not isinstance(path, str) or not re.fullmatch(r"/root(?:/[\w-]+)+", path):
        return ""
    leaf = path.rsplit("/", 1)[-1]
    leaf = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[^\d])(?=\d)", " ", leaf)
    leaf = re.sub(r"(?<=[a-z])ui\b", " UI", leaf)
    words = re.split(r"[-_\s]+", leaf.strip("-_ "))
    label = " ".join(
        w.upper() if w.lower() in {"ui", "ux", "api", "qa"} else w for w in words
    )
    if label.casefold() == "untitled task":
        return ""
    return (label[:1].upper() + label[1:])[:170]


def codex_intern(ident, source, agent_path=None, nickname=None):
    if not isinstance(source, str) or not source.lstrip().startswith("{"):
        return {}
    try:
        child = json.loads(source)["subagent"]["thread_spawn"]
        details = intern_details("Codex", ident, child["parent_thread_id"])
    except (ValueError, KeyError, TypeError, RecursionError):
        return {}
    if details:
        label = assignment_label(child.get("agent_path")) or assignment_label(agent_path)
        if label:
            details["task"] = label
        alias = session_name(nickname) or session_name(child.get("agent_nickname"))
        if alias:
            details["agent_nickname"] = alias[:80]
    return details


def read_claude(now, sessions, *, archived=None):
    home = provider_home("Claude", HOME)
    result, parents, explicit = [], {}, {}
    for p in (home / "sessions").glob("*.json"):
        try:
            if p.stat().st_size > 256 * 1024:
                continue
            d = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                continue
            active = alive(d.get("pid"))
            if active is False:
                continue
            stamp = (
                timestamp(d.get("statusUpdatedAt") or d.get("updatedAt"))
                or p.stat().st_mtime
            )
            state = str(d.get("status") or "").lower()
            state = {
                "busy": "busy",
                "idle": "idle",
                "waiting": "waiting",
                "blocked": "waiting",
            }.get(state, "unknown")
            if active is None:
                state = "unknown"
            if not d.get("sessionId"):
                continue
            ident = str(d["sessionId"])
            parent = d.get("parentSessionId") if d.get("isSidechain") or d.get("agentId") else None
            if parent == ident:
                # A sidechain may share its parent's ID. Only the nested log
                # can distinguish it from the real parent.
                continue
            details = intern_details("Claude", ident, parent)
            if details and (kind := session_name(d.get("agentType"))):
                details["agent_type"] = kind[:80]
            path = sessions.resolve_claude(ident)
            token = d.get("agentId") or ident
            if details and isinstance(token, str):
                if (parent, token) in explicit:
                    continue
                ident = sessions.child_identity((parent, token), ident)
                if ident != str(d["sessionId"]):
                    details["derivedTask"] = True
            health = sessions.metrics(
                "Claude",
                ident,
                path,
                now,
                state,
                stamp,
                timestamp(d.get("startedAt")),
                timestamp(d.get("promptedAt")),
                cwd=d.get("cwd"),
            )
            name = d.get("name")
            display = session_name(name)
            if display:
                match = task_match(name)
            else:
                display, match = sessions.claude_title(ident)
            result.append(
                {
                    "health": health,
                    "id": ident,
                    "provider": "Claude",
                    **details,
                    "project": project_name(d.get("cwd")),
                    "_cwd": d.get("cwd"),
                    **({"session_name": display} if display else {}),
                    "task": display or "Unnamed session",
                    "task_match": match,
                    "state": state,
                    "updated": stamp,
                    "evidence": "Local session status"
                    if active
                    else "Process not verified",
                }
            )
            if details:
                if isinstance(token, str):
                    explicit[parent, token] = result[-1]
            else:
                parents[ident] = path
        except (OSError, ValueError, TypeError, RecursionError):
            pass
    hosts = {a["id"]: a for a in result if not a.get("intern")}
    # Match verified child files even when this office never saw the parent.
    # A resumed conversation can have child logs in several project folders.
    candidates = {(ident, path) for ident, path in parents.items()}
    if archived is not None:
        candidates.update((ident, p) for ident, paths in sessions.claude_paths().items() for p in paths)
    for key, path, stamp, cwd, description, kind in claude_children.discover(
        home / "projects", candidates, now
    ):
        parent, token = key
        existing = explicit.get(key)
        if existing:
            if kind:
                existing.setdefault("agent_type", kind)
            if description and not existing.get("session_name"):
                existing.update(session_name=description, task=description, task_match=None)
            if not existing["health"]["index_available"]:
                existing["health"] = sessions.metrics(
                    "Claude", existing["id"], path, now, existing["state"],
                    existing["updated"], cwd=existing["_cwd"], child=key,
                )
            continue
        host = hosts.get(parent)
        ident = sessions.child_identity(key, claude_children.child_id(parent, token))
        label = child_label(token, description, kind)
        if host is None:
            if archived is not None:
                archived.append(child_history(
                    sessions, "Claude", ident, parent, path, min(stamp, now), now,
                    project_name(cwd), label, child=key, agent_type=kind,
                ))
            continue
        health = sessions.metrics(
            "Claude", ident, path, now, "recent", stamp, cwd=host["_cwd"], child=key,
        )
        active = health.pop("working_at", 0)
        working = bool(active and 0 <= now - active < session_health.CHILD_ACTIVE_SECONDS)
        if working:
            health["state_since"] = health["turn_start"] or active
        else:
            health["signal"] = None
        result.append({
            "id": ident,
            "provider": "Claude",
            **intern_details("Claude", ident, parent),
            **({"agent_type": kind} if kind else {}),
            "project": host["project"],
            "_cwd": host["_cwd"],
            "session_name": label,
            "task": label,
            "task_match": None,
            "derivedTask": True,
            "health": health,
            "state": "busy" if working else "recent",
            "updated": health["log_activity"] or stamp,
            "evidence": "Nested Claude session activity" if working else "Nested Claude session history",
        })
    sessions.remember_claude_tasks(result)
    return result


def child_label(token, description, kind):
    return description or f"{kind or 'Delegated task'} · {token[-6:]}"


def child_history(sessions, provider, ident, parent, path, recorded, now,
                  project, label, *, child=None, agent_type=None, nickname=None):
    """Read dated usage and activity without a new live observation or assignment."""
    health = sessions.metrics(provider, ident, path, now, "recent", recorded,
                              child=child, history_at=recorded)
    end = min(now, health["log_activity"] or recorded)
    name, look = developer_identity(provider, ident)
    return {
        "id": ident, "provider": provider, "intern": True, "_parent": parent,
        "developer": name, "look": look, "project": project,
        "departed_at": end, "last_seen": end, "session_name": label,
        **({"agent_type": agent_type} if agent_type else {}),
        **({"agent_nickname": nickname} if nickname else {}),
        "indexing": bool(path and not health["index_complete"] and not health["index_error"]),
    }


def indexed_names(folder, ids):
    """Older Codex databases have no name column. Read only recent index metadata."""
    names = {}
    try:
        with (folder / "session_index.jsonl").open("rb") as f:
            start = max(0, f.seek(0, 2) - 2 * 1024 * 1024)
            f.seek(start)
            lines = f.read(2 * 1024 * 1024).splitlines()
    except OSError:
        return names
    for line in reversed(lines):
        if len(line) > 64 * 1024:
            continue
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        ident = row.get("id") if isinstance(row, dict) else None
        if isinstance(ident, str) and ident in ids and ident not in names and "thread_name" in row:
            names[ident] = session_name(row["thread_name"])
            if len(names) == len(ids):
                break
    return names


def departure_names(feed, sessions):
    """Resolve only IDs already in this office's bounded, observed history."""
    sources = feed["sources"]
    codex = {}
    for d in feed.get("departures", []):
        if d["provider"] not in sources:
            continue
        if d["provider"] == "Claude":
            found = sessions.past_claude_title(d["id"])
            if found:
                d["session_name"], d["_title_time"] = found
        elif d["provider"] == "Codex":
            codex[d["id"]] = d
    if not codex:
        return
    db = provider_home("Codex", HOME) / "state_5.sqlite"
    try:
        if not db.is_file():
            return
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True, timeout=0.15)) as con:
            columns = {col[1] for col in con.execute("PRAGMA table_info(threads)")}
            marks = ",".join("?" for _ in codex)
            fields = ",".join(c if c in columns else "NULL" for c in ("name", "source", "agent_path"))
            legacy = indexed_names(db.parent, set(codex)) if "name" not in columns else {}
            for ident, name, source, path in con.execute(
                f"select id,{fields} from threads where id in ({marks})", tuple(codex)
            ):
                intern = codex_intern(ident, source, path)
                label = session_name(name) or legacy.get(ident) or intern.get("task")
                if label or ("name" in columns and not intern):
                    codex[ident]["session_name"] = label or ""
    except (OSError, sqlite3.Error):
        # A temporarily unavailable provider must not erase known names.
        pass


def codex_path(rollout, home, allow_archive):
    if not rollout:
        return None
    try:
        path = pathlib.Path(str(rollout).removeprefix(chr(92) * 2 + "?" + chr(92))).resolve()
        if path.is_relative_to((home / "sessions").resolve()):
            return path
        if allow_archive and path.is_relative_to((home / "archived_sessions").resolve()):
            return path
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def codex_writer_busy(ident):
    # On Windows Codex locks the first byte even when the file is empty.
    # An unlocked file can persist. Probe read-only, never take or break a lock.
    if not re.fullmatch(r"[a-fA-F0-9-]{36}", ident):
        return False
    path = provider_home("Codex", HOME) / "thread-writer-locks" / (ident + ".lock")
    try:
        if path.is_symlink():
            return True
        with path.open("rb", buffering=0) as handle:
            handle.read(1)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def codex_archived(ident):
    db = provider_home("Codex", HOME) / "state_5.sqlite"
    try:
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.35)) as con:
            row = con.execute("select archived from threads where id=?", (ident,)).fetchone()
            if row and row[0] in (0, 1):
                return bool(row[0])
    except (sqlite3.Error, OSError, ValueError):
        pass
    return None


def codex_presence(health, now, updated, intern):
    """Derive presence from the log, even on the first scan of an existing turn."""
    active = health.pop("working_at", 0)
    if active and 0 <= now - active < session_health.CODEX_ACTIVE_SECONDS:
        health["state_since"] = health["turn_start"] or active
        return "busy", active, "Working inferred from recent Codex turn activity"

    # An explicit end clears working_at. Otherwise the turn went quiet at
    # the working timeout. Neither a rename nor a token update renews a desk.
    last = active or health.get("completed_at") or health["turn_end"]
    if (not intern and not health["index_error"] and last
            and 0 <= now - last < session_health.CODEX_DESK_SECONDS):
        health["state_since"] = last + session_health.CODEX_ACTIVE_SECONDS if active else last
        return "idle", last, "Idle inferred from recent Codex turn activity"
    if health["index_error"] or not health["index_available"]:
        return "recent", updated, "Codex history · local session log unavailable"
    return "recent", updated, "Codex history · no active turn detected"


def desktop_threads(home):
    # Lock files are hints for finding older open threads, never proof of work.
    try:
        with os.scandir(home / "thread-writer-locks") as entries:
            return {entry.name[:-5] for entry in islice(entries, 256)
                    if re.fullmatch(r"[a-fA-F0-9-]{36}\.lock", entry.name)
                    and entry.is_file(follow_symlinks=False)}
    except OSError:
        return set()


def primary_threads(con, fields, spawn, name_column, home, now, sessions):
    cutoff = int(now - CHILD_WINDOW)
    writers = desktop_threads(home)
    eligible = f"archived=0 AND NOT ({spawn}) AND (title IS NULL OR title!='Guardian review')"
    base = con.execute(
        f"""SELECT {fields} FROM threads WHERE {eligible} AND updated_at>? AND (
            title NOT IN ('Guardian review','New chat')
            OR ((title IS NULL OR title = 'New chat') AND
                TRIM({name_column}) NOT IN ('', 'Guardian review', 'New chat'))
        ) ORDER BY updated_at DESC,id LIMIT 12""", (cutoff,)
    ).fetchall()
    # The database can lag a resumed desktop rollout. Check open writers
    # and a bounded set of recent rows before applying the 12-thread cap.
    candidates = {}
    if writers:
        marks = ",".join("?" for _ in writers)
        for row in con.execute(
            f"SELECT {fields} FROM threads WHERE {eligible} AND id IN ({marks}) ORDER BY updated_at DESC LIMIT 32",
            tuple(writers),
        ):
            candidates[row[0]] = row
    for row in con.execute(
        f"SELECT {fields} FROM threads WHERE {eligible} AND updated_at>? ORDER BY updated_at DESC,id LIMIT 64",
        (cutoff,),
    ):
        candidates[row[0]] = row
    probes = []
    for ident, row in candidates.items():
        path = codex_path(row[5], home, False)
        if not path or not path.is_file():
            continue
        try:
            stat = path.stat()
        except (OSError, ValueError):
            continue
        if ident in writers or stat.st_mtime > now - session_health.CODEX_DESK_SECONDS:
            probes.append((ident, path, stat))
    probes.sort(key=lambda x: (x[0] in writers, x[2].st_mtime_ns), reverse=True)
    turns, ranked = {}, []
    for ident, path, stat in probes[:24]:
        turn = sessions.codex_turn(ident, path, stat)
        work = turn.get("working_at")
        last = work or turn.get("completed_at") or turn.get("turn_end")
        if last and 0 <= now - last < session_health.CODEX_DESK_SECONDS:
            turns[ident] = turn
            ranked.append((bool(work and now - work < session_health.CODEX_ACTIVE_SECONDS), last, ident))
    # A placeholder or an old database row needs a real turn to qualify.
    promoted = [candidates[ident] for _, _, ident in sorted(ranked, reverse=True)]
    return (promoted + [r for r in base if r[0] not in turns])[:12], turns


def read_codex(now, sessions, *, archived=None):
    result = []
    db = provider_home("Codex", HOME) / "state_5.sqlite"
    if not db.is_file():
        return result
    con = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.35)
    try:
        columns = {col[1] for col in con.execute("PRAGMA table_info(threads)")}
        source_column = "source" if "source" in columns else "NULL"
        path_column = "agent_path" if "agent_path" in columns else "NULL"
        name_column = "name" if "name" in columns else "NULL"
        nickname_column = "agent_nickname" if "agent_nickname" in columns else "NULL"
        fields = (f"id,title,cwd,updated_at,created_at,rollout_path,tokens_used,{source_column},"
                  f"{path_column},{name_column},{nickname_column},archived")
        # The primary thread limit must neither discard children nor let a
        # team of children displace its parent. Validate every spawn in Python.
        spawn = f"""coalesce({source_column},'') LIKE '%"thread_spawn"%'"""
        cutoff = int(now - CHILD_WINDOW)
        main, turns = primary_threads(con, fields, spawn, name_column, db.parent, now, sessions)
        children = con.execute(
            f"""SELECT {fields} FROM threads WHERE updated_at>? AND ({spawn})
                AND (title IS NULL OR title!='Guardian review')
                ORDER BY updated_at DESC,id LIMIT ?""", (cutoff, CHILD_LIMIT)
        ).fetchall()
        details = {r[0]: codex_intern(r[0], r[7], r[8], r[10]) for r in children}
        children = [r for r in children if details[r[0]] and (archived is not None or not r[-1])]
        rows = main + children
        # Find reachable descendants even when a grandchild was updated first.
        hosted = {r[0] for r in main}
        parents = {r[0]: details[r[0]]["_parent"] for r in children if not r[-1]}
        while found := {key for key, parent in parents.items() if parent in hosted} - hosted:
            hosted.update(found)
        legacy = (
            indexed_names(db.parent, {r[0] for r in rows})
            if rows and "name" not in columns else {}
        )
        for ident, title, cwd, updated, created, rollout, reported, _, _, name, _, is_archived in rows:
            display = session_name(name) or legacy.get(ident)
            intern = details.get(ident, {})
            if title in (None, "New chat") and not intern and not display and ident not in turns:
                continue
            task = str(title or "")
            if intern and not session_name(task):
                task = intern.get("task") or f"Delegated task · {str(ident)[-6:]}"
                intern["derivedTask"] = True
            if intern:
                # Never copy a prompt-derived title to the persisted name table.
                display = display or intern.get("task") or (task if intern.get("derivedTask") else "")
            path = codex_path(rollout, db.parent, bool(is_archived and intern))
            if archived is not None and intern and ident not in hosted:
                archived.append(child_history(
                    sessions, "Codex", str(ident), intern["_parent"], path,
                    min(now, timestamp(updated)), now, project_name(cwd),
                    display or f"Delegated task · {str(ident)[-6:]}",
                    nickname=intern.get("agent_nickname"),
                ))
                continue
            health = sessions.metrics(
                "Codex",
                str(ident),
                path,
                now,
                "recent",
                timestamp(updated),
                timestamp(created),
                reported_tokens=reported,
                cwd=cwd,
            )
            if ident in turns and not health["index_error"] and not health["log_activity"]:
                turn = turns[ident]
                for key in ("working_at", "completed_at", "turn_start", "turn_end"):
                    health[key] = turn.get(key, 0)
                health["log_activity"] = turn.get("last_event", 0)
            state, observed, evidence = codex_presence(health, now, timestamp(updated), intern)
            result.append(
                {
                    "health": health,
                    "id": str(ident),
                    "provider": "Codex",
                    **intern,
                    "project": project_name(cwd),
                    "_cwd": cwd,
                    **({"session_name": display} if display else {}),
                    "task": (task or "Untitled task")[:170],
                    "task_match": task_match(task),
                    "state": state,
                    "updated": observed,
                    "evidence": evidence,
                }
            )
    finally:
        con.close()
    return result
