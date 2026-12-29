"""Persistent employees. Provider sessions are work, never employee identifiers."""

from backend.platform.database import migrate
import hashlib
from collections import Counter
from math import prod
from backend.platform.facts import load
import json
import re
import secrets
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path

from backend.workforce import decor
from backend.workforce.decor.rooms import ROLES
from backend.workforce.identity import developer_identity, session_key
from backend.platform.office_config import DATA
from backend.sessions.titles import task_match

ROOT = Path(__file__).resolve().parents[2]
DB = DATA / "workforce.sqlite3"
RANGES = load("appearance")
WARDROBE_LOOK = RANGES["wardrobe"]
WARDROBE_COUNT = prod(RANGES["wardrobeSizes"])
EXPANDED_LOOK = RANGES["expanded"]
LOOK_COUNT = prod(RANGES["classicSizes"])
CORE = Counter(role for studio in load("studios") for role in studio["roles"] if role)
COVER = dict(art=4, design=4, animation=1, manager=1, game=1, writer=1)


STAFF = ("staff:hr", "staff:accounting", "staff:janitor")


def valid_look(look):
    return type(look) is int and (
        0 <= look < RANGES["custom"] + RANGES["customCount"]
        or EXPANDED_LOOK <= look < EXPANDED_LOOK + LOOK_COUNT
        or WARDROBE_LOOK <= look < WARDROBE_LOOK + WARDROBE_COUNT
    )


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:20]


def session(a):
    return session_key(a["provider"], a["id"])


def display_name(c, sid):
    row = c.execute("select value from metadata where key=?", ("session-name:" + sid,)).fetchone()
    return row[0] if row else None


def named_card(c, sid, card):
    # The snapshot's task is also its career identity. Overlay the latest
    # display label only on the way out, including on frozen idle cards.
    if card and (name := display_name(c, sid)):
        return {**card, "session_name": name}
    return card


def observe_names(c, feed):
    """Store only provider display names, never a fallback prompt or raw ID."""
    active = {session(a): a.get("session_name") for a in feed["agents"]}
    for d in feed.get("departures", []):
        sid = session(d)
        stamp = d.pop("_title_time", None)
        if stamp is not None and stamp <= d.get("departed_at", 0) and display_name(c, sid):
            # A stale log footer cannot replace a newer status name.
            continue
        if "session_name" in d:
            active.setdefault(sid, d["session_name"])
    previous = c.total_changes
    for sid, name in active.items():
        key = "session-name:" + sid
        if name:
            c.execute(
                """insert into metadata(key,value) values(?,?)
                on conflict(key) do update set value=excluded.value where value!=excluded.value""",
                (key, name[:170]),
            )
        else:
            c.execute("delete from metadata where key=?", (key,))
    if c.total_changes != previous:
        c.execute("""insert into metadata values('name-revision',1)
            on conflict(key) do update set value=value+1""")
    revision = c.execute("select value from metadata where key='name-revision'").fetchone()
    if revision:
        for person in feed["employees"]:
            person["name_revision"] = int(revision[0])

    recent = set(active)
    for d in feed.get("departures", []):
        sid = session(d)
        recent.add(sid)
        if name := display_name(c, sid):
            d["session_name"] = name
    # Keep names for saved careers and the history window. Never prune on
    # an incomplete feed, or rescan all careers on an unchanged poll.
    if not feed.get("history_meta", {}).get("available") or feed.get("warnings"):
        return
    scope = digest("|".join(sorted(recent)))
    if c.execute("select 1 from metadata where key='name-scope' and value=?", (scope,)).fetchone():
        return
    c.execute("insert or replace into metadata values('name-scope',?)", (scope,))
    extra = c.execute("""select key from metadata where key glob 'session-name:*'
        and key not in (select 'session-name:'||sid from careers)""").fetchall()
    c.executemany("delete from metadata where key=?",
                  [(k,) for k, in extra if k.removeprefix("session-name:") not in recent])


def card_snapshot(agent, now):
    """Only the fields rendered by the read-only employee card."""
    health = agent.get("health") or {}
    stats = {
        k: health[k]
        for k in (
            "started",
            "log_activity",
            "turn_start",
            "turn_end",
            "compactions",
            "index_complete",
            "index_percent",
            "index_available",
            "index_error",
            "compaction_items",
            "recorded_work_seconds",
            "context_percent",
        )
        if k in health
    }
    tokens = health.get("tokens")
    if tokens:
        stats["tokens"] = {
            k: tokens[k]
            for k in (
                "total",
                "partial",
                "cached",
                "output",
                "input_uncached",
                "cache_write",
                "source",
            )
            if k in tokens
        }
    card = {
        "provider": agent["provider"],
        "project": agent["project"],
        "task": agent["task"][:170],
        "observed": now,
        "health": stats,
    }
    # studio_history already bounds and condenses the 24-hour timeline.
    history = agent.get("history")
    if history:
        card["history"] = {
            k: history[k]
            for k in (
                "from",
                "to",
                "segments",
                "seconds",
                "tokens_delta",
                "token_hours",
                "tokens_partial",
                "compactions_delta",
                "sample_count",
                "segments_truncated",
            )
            if k in history
        }
    return card


def refresh_card(agent, now, previous, released):
    """Use the final observation, then freeze the card while the desk is idle."""
    sid, last = previous
    same = last and sid == session(agent) and last["task"] == agent["task"]
    late = last and not agent["scheduled"] and not (same and sid in released)
    if late and not same:
        return None
    card = card_snapshot(agent, now)
    if not same:
        return card

    old, new = last["health"], card["health"]
    before, after = old.get("tokens"), new.get("tokens")
    if late:
        # The provider index can finish after the employee has left. Fill
        # missing counters without shifting the assignment's 24-hour window.
        if not (
            (new.get("index_complete") and not old.get("index_complete"))
            or (after and not before)
            or (card.get("history") and not last.get("history"))
        ):
            return None
        card["observed"] = last["observed"]
    if last.get("history") and (late or not card.get("history")):
        card["history"] = last["history"]
    if old.get("index_complete") and not new.get("index_complete"):
        for field in (
            "compactions",
            "compaction_items",
            "context_percent",
            "recorded_work_seconds",
            "index_available",
            "index_complete",
            "index_percent",
            "index_error",
        ):
            if field in old:
                new[field] = old[field]
    if before and (
        not after
        or (after.get("partial") and after["total"] < before["total"])
        or (
            after["total"] == before["total"]
            and after.get("output") is None
            and before.get("output") is not None
        )
    ):
        new["tokens"] = before
    return card


def infer(titles):
    """Use the same classifier as the renderer, including on a headless server."""
    js = """import {inferRole} from './src/roles.js';
    import fs from 'node:fs';
    console.log(JSON.stringify(JSON.parse(fs.readFileSync(0,'utf8')).map(s=>inferRole(s).role)))"""
    try:
        result = subprocess.check_output(
            ["node", "--input-type=module", "-e", js],
            cwd=ROOT,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            input=json.dumps(titles).encode(),
            stderr=subprocess.DEVNULL,
        )
        roles = json.loads(result)
        if isinstance(roles, list) and len(roles) == len(titles) and all(r in ROLES for r in roles):
            return roles
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    # No result is distinct from a successful unclassified prediction.
    return []


def hire(c, role, number, reserve=True):
    key = f"{role}-{number}"
    seed = c.execute("select value from metadata where key='seed'").fetchone()[0]
    names = {r[0].casefold() for r in c.execute("select name from employees")}
    for salt in range(1000):
        name, look = developer_identity("Studio", f"{seed}-{key}-{salt}")
        if name.casefold() not in names and (
            salt >= 80 or all(n.split()[0] != name.split()[0].casefold() for n in names)
        ):
            c.execute(
                "insert into employees values(?,?,?,?,?,?,?,?)",
                (key, role, number, reserve, name, look, name, look),
            )
            return dict(
                c.execute("select * from employees where key=?", (key,)).fetchone()
            )
    raise ValueError("No unique employee name")


def entry_id(employee, sid, task):
    return digest(f"{employee}|{sid}|{task}")


def initialize_job_cards(c):
    c.execute("""create table if not exists job_cards(
        employee text, sid text, task text, body text not null,
        primary key(employee,sid,task),
        foreign key(employee,sid,task) references careers(employee,sid,task)
    )""")
    # Upgrade the most recent snapshots only when the full job key matches.
    for key, sid, body in c.execute("select employee,sid,body from employee_cards"):
        card = json.loads(body)
        task = "" if card.get("archive") else digest(card["task"])
        c.execute(
            """insert or ignore into job_cards
            select employee,sid,task,? from careers where employee=? and sid=? and task=?
            and method!='Possible only' and (task!='' or end=?)""",
            (body, key, sid, task, card["observed"]),
        )


def initialize(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS employees(
      key TEXT PRIMARY KEY, role TEXT, number INTEGER, reserve INTEGER, name TEXT,
      look INTEGER, original TEXT, originalLook INTEGER, UNIQUE(role,number));
    CREATE TABLE IF NOT EXISTS desk_styles(
      employee TEXT PRIMARY KEY REFERENCES employees(key), style TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS careers(
      employee TEXT REFERENCES employees(key), sid TEXT, task TEXT, provider TEXT,
      project TEXT, start REAL, end REAL, seconds REAL, method TEXT, interns INTEGER,
      PRIMARY KEY(employee,sid,task));
    CREATE TABLE IF NOT EXISTS sessions(
      sid TEXT PRIMARY KEY, employee TEXT, task TEXT, role TEXT, override TEXT,
      seen REAL, active INTEGER, busy INTEGER);
    CREATE TABLE IF NOT EXISTS children(sid TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS employee_cards(
      employee TEXT PRIMARY KEY REFERENCES employees(key), sid TEXT NOT NULL,
      body TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT);
    """)
    with c:
        initialize_job_cards(c)
    if c.execute("select 1 from metadata where key='seed'").fetchone():
        return
    with c:
        c.execute("insert into metadata values('seed',?)", (secrets.token_hex(16),))
        for role, n in sorted(CORE.items()):
            for i in range(1, n + COVER.get(role, 0) + 1):
                hire(c, role, i, i > n)


def initialize_history(c):
    c.executescript("""
        CREATE TABLE IF NOT EXISTS history_shifts(
            employee TEXT, sid TEXT, task TEXT, start REAL, end REAL,
            PRIMARY KEY(employee,sid,task,start),
            FOREIGN KEY(employee,sid,task) REFERENCES careers(employee,sid,task));
        CREATE INDEX IF NOT EXISTS history_shifts_end ON history_shifts(end);
        CREATE INDEX IF NOT EXISTS history_career_end ON careers(end);
        CREATE TABLE IF NOT EXISTS historical_assignments(
            sid TEXT PRIMARY KEY, employee TEXT NOT NULL REFERENCES employees(key), through REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS employee_handoffs(
            ref TEXT PRIMARY KEY, provider TEXT NOT NULL, predecessor TEXT NOT NULL,
            employee TEXT NOT NULL REFERENCES employees(key), copied REAL NOT NULL,
            successor TEXT UNIQUE);
    """)


def matches_project(c, row, a):
    original = c.execute("""select project from careers where employee=? and sid=?
        order by end desc limit 1""", (row["employee"], row["predecessor"])).fetchone()
    return bool(original and original[0] and original[0].casefold() == a["project"].casefold())


def archive_safe(a):
    health = a.get("health", {})
    if a.get("scheduled") or health.get("signal") or health.get("index_error"):
        return False
    if a["provider"] == "Claude":
        return a["state"] == "idle"
    # Quiet turns can also be idle or historical. Require an actual finish.
    completed = health.get("completed_at") or 0
    return (a["state"] in ("idle", "recent") and completed > 0
            and completed >= max(health.get("turn_start") or 0, health.get("last_prompt") or 0))


def mark_predecessors(c, agents, now):
    # A verified marker retires the reminder. Only actual work unlocks archival.
    # Keep that evidence through idle periods, provider gaps and restarts.
    primary = {session(a): a for a in agents if not a.get("intern")}
    for row in c.execute("""select h.*, m.value as status from employee_handoffs h
            left join metadata m on m.key='handoff-state:'||h.ref
            where h.successor is not null order by h.copied"""):
        before = primary.get(row["predecessor"])
        after = primary.get(row["successor"])
        if not before and not after:
            continue
        status = row["status"]
        if not status:
            if after and not matches_project(c, row, after):
                continue
            health = after.get("health", {}) if after else {}
            finish = "turn_end" if row["provider"] == "Claude" else "completed_at"
            worked = after and (after["state"] == "busy" or (health.get(finish) or 0) >= row["copied"])
            if worked or c.execute("""select 1 from careers where employee=? and sid=?
                    and end>=? and seconds>0""",
                    (row["employee"], row["successor"], row["copied"])).fetchone():
                status = "ready"
                c.execute("insert into metadata values(?,?)", ("handoff-state:" + row["ref"], status))
        if before:
            # Only unarchived Codex primaries enter this feed. Recover old
            # one-way claims and interrupted requests after the CLI timeout.
            # A new click and confirmation are still required for another try.
            if status == "requested" or (status and status.startswith("pending:")):
                if status == "requested" or now >= float(status.split(":")[1]) + 60:
                    c.execute("update metadata set value='ready' where key=?",
                              ("handoff-state:" + row["ref"],))
                    status = "ready"
                else:
                    status = "requested"
            if status == "archived":
                # A user may have deliberately restored this chat in Codex.
                status = "requested"
            if status == "ready" and not archive_safe(before):
                status = "protected"
            before["predecessor"] = {"ref": row["ref"], "status": status or "linked"}
            before["health"] = {**before.get("health", {}), "refresh_suggested": False}


def handoff_choices(c, primary, prev, now):
    c.execute("delete from employee_handoffs where successor is null and copied<?", (now - 7 * 86400,))
    wanted = {}
    for sid, a in primary.items():
        if ref := a.get("health", {}).get("brief_ref"):
            wanted.setdefault(ref, []).append((sid, a))
    choices = {}
    for ref, options in wanted.items():
        row = c.execute("select * from employee_handoffs where ref=?", (ref,)).fetchone()
        if not row:
            continue
        options = [(sid, a) for sid, a in options if a["provider"] == row["provider"]]
        if len(options) != 1:
            continue
        sid, a = options[0]
        if (row["predecessor"] == sid
                or row["successor"] not in (None, sid) or prev.get(sid, {}).get("override")):
            continue
        if row["successor"] is None:
            started = a.get("health", {}).get("started")
            if (started and started < row["copied"] - 1) or not matches_project(c, row, a):
                continue
            if not c.execute("update or ignore employee_handoffs set successor=? where ref=?",
                             (sid, ref)).rowcount:
                continue
        choices[sid] = row["employee"]
    # Once verified, the link survives log indexing gaps and server restarts.
    predecessors = set()
    for sid, employee, old in c.execute(
        "select successor,employee,predecessor from employee_handoffs where successor is not null"
    ):
        predecessors.add(old)
        if sid in primary and not prev.get(sid, {}).get("override"):
            choices[sid] = employee
    return choices, predecessors


def schedule(agents, primary, team, prev, predictions, now, handoffs, predecessors):
    # A parent must remain available for its intern's closing trip.
    mentors = {
        (a["provider"], a.get("mentorId"))
        for a in agents
        if a.get("intern")
        and (
            a["state"] == "busy"
            or (a.get("health", {}).get("completed_at") or 0) > now - 80
        )
    }
    choices, occupied = {}, set()
    for sid, a in primary.items():
        old = prev.get(sid, {})
        task = digest(a["task"])
        explicit = old.get("override")
        inferred = predictions.get(task, "flex")
        previous = old.get("role")
        role = explicit or (
            previous
            if previous and previous != "flex" and (old.get("task") == task or inferred == "flex")
            else inferred
        )
        active = (
            a["state"] in ("busy", "waiting")
            or (a["provider"], a["id"]) in mentors
            or (
                a["state"] == "idle"
                and (
                    a.get("health", {}).get("signal") in ("user", "possible_reply")
                    # A verified handoff gives the employee to the successor.
                    or (a["provider"] == "Codex" and sid not in predecessors)
                )
            )
        )
        linked = team.get(handoffs.get(sid))
        if linked:
            role = linked["role"]
        employee = linked or team.get(old.get("employee"))
        if active and employee and (linked or (old.get("active") and employee["role"] == role)):
            occupied.add(employee["key"])
            choices[sid] = employee
        a.update(
            role=role,
            assignedRole=explicit or "",
            scheduled=active,
            roleReason="Assigned by you" if explicit else "Studio assignment",
        )
    return choices, occupied


def available_employee(team, occupied, role, old):
    pool = [
        p
        for p in team.values()
        if p["role"] == role and p["key"] not in occupied
    ]
    if pool:
        return min(
            pool,
            key=lambda p: (
                p["reserve"],
                p["key"] != old.get("employee"),
                p["number"],
            ),
        )


def observed_seconds(now, old, a, key, task):
    # Count only two consecutive working observations; never bridge downtime.
    delta = now - (old.get("seen") or 0)
    return (
        delta
        if (
            0 < delta <= 24
            and old.get("busy")
            and old.get("active")
            and a["state"] == "busy"
            and old.get("employee") == key
            and old.get("task") == task
        )
        else 0
    )


def record_assignment(c, sid, key, task, role, a, old, now):
    seconds = observed_seconds(now, old, a, key, task)
    c.execute(
        """insert into careers values(?,?,?,?,?,?,?,?,?,0)
        on conflict(employee,sid,task) do update set
        end=max(end,excluded.end), seconds=seconds+excluded.seconds""",
        (
            key,
            sid,
            task,
            a["provider"],
            a["project"],
            now,
            now,
            seconds,
            "Observed",
        ),
    )
    continued = (old.get("active") and old.get("employee") == key
                 and old.get("task") == task and 0 <= now - old["seen"] <= 24)
    if not continued or not c.execute("""update history_shifts set end=?
        where employee=? and sid=? and task=? and end=?""",
        (now, key, sid, task, old["seen"])).rowcount:
        c.execute("insert or ignore into history_shifts values(?,?,?,?,?)", (key, sid, task, now, now))
    c.execute(
        """insert into sessions values(?,?,?,?,?,?,1,?)
        on conflict(sid) do update set employee=excluded.employee,task=excluded.task,
        role=excluded.role,seen=excluded.seen,active=1,busy=excluded.busy""",
        (
            sid,
            key,
            task,
            role,
            old.get("override"),
            now,
            a["state"] == "busy",
        ),
    )


def assign(c, primary, prev, team, choices, occupied, now):
    # Preserve returning assignments before allocating brand-new sessions.
    for sid, a in sorted(
        primary.items(), key=lambda pair: not prev.get(pair[0], {}).get("employee")
    ):
        old = prev.get(sid, {})
        role = a["role"]
        task = digest(a["task"])
        person = team.get(old.get("employee"))
        if a["scheduled"]:
            if sid in choices:
                person = choices[sid]
            else:
                person = available_employee(team, occupied, role, old)
                if not person:
                    n = 1 + max(
                        (p["number"] for p in team.values() if p["role"] == role),
                        default=0,
                    )
                    person = hire(c, role, n)
                    team[person["key"]] = person
                occupied.add(person["key"])
            key = person["key"]
            a["desk"] = person["number"]
            record_assignment(c, sid, key, task, role, a, old, now)
        if person:
            a.update(
                employee=person["key"],
                developer=person["name"],
                look=person["look"],
                role=person["role"],
            )


class DuplicateEmployeeName(ValueError):
    """Another employee already uses this display name."""


class Workforce:
    def __init__(self, path=DB):
        self.path = path
        self.lock = threading.RLock()
        self.cache = {}
        with self.connect() as c:
            migrate(c, initialize, initialize_history)

    def connect(self):
        c = sqlite3.connect(self.path, timeout=4)
        c.row_factory = sqlite3.Row
        c.execute("pragma foreign_keys=on")
        return closing(c)

    def accounting_owners(self, refs, start, end):
        """Resolve opaque session hashes only via confirmed workforce assignments.

        No prompt, task title, or transcript is queried. Ambiguous overlaps remain unassigned.
        A unique confirmed owner may aggregate distinct refreshed sessions without adding counters.
        """
        if not refs:
            return lambda sid, at: None
        refs = json.dumps(sorted(refs))
        with self.connect() as c:
            people = {key: (key, name, look) for key, name, look in c.execute("select key,name,look from employees")}
            ranges = {}
            for sid, employee, left, right in c.execute("""select sid,employee,start,end from careers
                    where method!='Possible only' and sid in (select value from json_each(?))""", (refs,)):
                ranges.setdefault(sid, []).append((employee, left, right))
            mapped = dict((sid, (employee, through)) for sid, employee, through in c.execute(
                "select sid,employee,through from historical_assignments where sid in (select value from json_each(?))", (refs,)))
        def owner(sid, at):
            if sid in mapped and at <= mapped[sid][1]:
                return people.get(mapped[sid][0])
            rows = ranges.get(sid, ())
            exact = {employee for employee, left, right in rows if left <= at <= right}
            possible = exact or {employee for employee, _, _ in rows}
            return people.get(next(iter(possible))) if len(possible) == 1 else None
        return owner

    def career(self, key):
        with self.connect() as c:
            jobs = []
            for r in c.execute(
                """
                select sid,task,provider,project,start,end,seconds,method,interns,
                       m.value as session_name
                from careers left join metadata m on m.key='session-name:'||careers.sid
                where employee=? order by end desc,start desc,sid,task""",
                (key,),
            ):
                job = dict(r)
                job["entry"] = entry_id(key, job.pop("sid"), job.pop("task"))
                if not job["session_name"]:
                    del job["session_name"]
                jobs.append(job)
            return jobs

    def assignment(self, key, entry):
        with self.connect() as c:
            # Keep raw session and task keys out of client URLs and lists.
            for sid, task in c.execute(
                "select sid,task from careers where employee=?", (key,)
            ):
                if entry_id(key, sid, task) == entry:
                    row = c.execute(
                        "select body from job_cards where employee=? and sid=? and task=?",
                        (key, sid, task),
                    ).fetchone()
                    return named_card(c, sid, json.loads(row[0])) if row else None
        raise KeyError(entry)

    def history(self, start, end, session_ids=()):
        with self.connect() as c, c:
            c.execute("begin")
            jobs = []
            rows = c.execute("""select j.*, s.active and s.employee=j.employee and s.task=j.task as current,
                m.value as session_name, card.body,
                (select min(h.start) from history_shifts h where h.employee=j.employee and h.sid=j.sid and h.task=j.task) as tracked
                from careers j left join sessions s using(sid)
                left join metadata m on m.key='session-name:'||j.sid
                left join job_cards card on card.employee=j.employee and card.sid=j.sid and card.task=j.task
                where j.start<=? and j.end>=? and j.method!='Possible only'
                order by j.start,j.sid,j.task""", (end, start))
            for row in rows:
                job = {k: row[k] for k in ("employee", "sid", "provider", "project", "start", "end", "method", "interns")}
                job["entry"] = entry_id(row["employee"], row["sid"], row["task"])
                card = json.loads(row["body"]) if row["body"] else {}
                job["title"] = card.get("task") or row["session_name"]
                job["session_name"] = row["session_name"]
                job["current"] = bool(row["current"] and start <= row["end"] <= end and end - row["end"] <= 24)
                job["history"] = card.get("history")
                job["ranges"] = []
                if row["method"] == "Observed":
                    tracked = row["tracked"]
                    legacy_end = min(row["end"], tracked) if tracked is not None else row["end"]
                    if row["start"] < legacy_end:
                        job["ranges"].append((row["start"], legacy_end))
                    shifts = c.execute("""select start,end from history_shifts
                        where employee=? and sid=? and task=? and end>=? and start<=? order by start""",
                        (row["employee"], row["sid"], row["task"], start, end))
                    job["ranges"].extend((shift_start, shift_end) for shift_start, shift_end in shifts)
                jobs.append(job)
            mappings = {sid: {"employee": employee, "through": through} for sid, employee, through
                        in c.execute("select sid,employee,through from historical_assignments")}
            handoffs = dict(c.execute("select successor,predecessor from employee_handoffs where successor is not null"))
            owners = {}
            refs = set(session_ids)
            if refs:
                for sid, employee in c.execute("""select distinct sid,employee from careers
                    where method!='Possible only' and sid in (select value from json_each(?))""",
                    (json.dumps(sorted(refs)),)):
                    owners.setdefault(sid, []).append(employee)
            return dict(jobs=jobs, mappings=mappings, handoffs=handoffs, owners=owners)

    def map_history(self, sid, employee, through):
        with self.lock, self.connect() as c, c:
            if employee is None:
                c.execute("delete from historical_assignments where sid=?", (sid,))
                return
            prior = c.execute("select through from historical_assignments where sid=?", (sid,)).fetchone()
            through = prior[0] if prior else through
            if (not c.execute("select 1 from employees where key=? and reserve=0", (employee,)).fetchone()
                    or c.execute("""select 1 from careers where sid=? and start<=?
                        and method!='Possible only'""", (sid, through)).fetchone()):
                raise ValueError("Only unassigned history may be mapped")
            c.execute("""insert into historical_assignments values(?,?,?)
                on conflict(sid) do update set employee=excluded.employee""", (sid, employee, through))

    def claim_archive(self, key, ref):
        # Serialize requests across tabs, even if the response is lost.
        token = "pending:" + str(time.time())
        with self.lock, self.connect() as c, c:
            changed = c.execute("""update metadata set value=?
                where key=? and value='ready' and exists (
                    select 1 from employee_handoffs where ref=? and provider='Codex'
                    and predecessor=? and successor is not null)""",
                (token, "handoff-state:" + ref, ref, digest(key))).rowcount
            return token if changed else None

    def finish_archive(self, ref, token, archived):
        with self.lock, self.connect() as c, c:
            c.execute("update metadata set value=? where key=? and value=?",
                      ("archived" if archived else "ready", "handoff-state:" + ref, token))

    def edit(self, request, feed):
        if not isinstance(request, dict):
            raise ValueError()
        with self.lock, self.connect() as c, c:
            if set(request) == {"staff", "look"}:
                key, look = request["staff"], request["look"]
                if key not in STAFF or not valid_look(look):
                    raise ValueError()
                c.execute("insert or replace into metadata values(?,?)", (key, look))
                return
            if decor.edit(c, request):
                return
            if set(request) == {"agent", "handoff"}:
                ref = request["handoff"]
                a = next((a for a in feed["agents"] if not a.get("intern")
                          and a.get("employee") and a["provider"] + "|" + a["id"] == request["agent"]), None)
                if not a or not isinstance(ref, str) or not re.fullmatch(r"[a-f0-9]{32}", ref):
                    raise ValueError()
                c.execute("insert or ignore into employee_handoffs values(?,?,?,?,?,null)",
                          (ref, a["provider"], session(a), a["employee"], feed["now"]))
                return
            if set(request) == {"unlink", "successor"}:
                pair = (digest(request["unlink"]), digest(request["successor"]))
                c.execute("""delete from metadata where key in (
                    select 'handoff-state:'||ref from employee_handoffs
                    where predecessor=? and successor=?)""", pair)
                c.execute("delete from employee_handoffs where predecessor=? and successor=?", pair)
                return
            if set(request) == {"agent", "role"}:
                role = request["role"]
                a = next(
                    (
                        a
                        for a in feed["agents"]
                        if a["provider"] + "|" + a["id"] == request["agent"]
                        and not a.get("intern")
                    ),
                    None,
                )
                if not a or role not in ROLES + [""]:
                    raise ValueError()
                c.execute(
                    """insert into sessions(sid,override) values(?,?)
                   on conflict(sid) do update set override=excluded.override, role=NULL""",
                    (session(a), role or None),
                )
                return
            if set(request) != {"key", "name", "look"}:
                raise ValueError()
            name, look, key = request["name"], request["look"], request["key"]
            if (
                not isinstance(key, str)
                or not isinstance(name, str)
                or not 1 <= len(name.strip()) <= 40
                or not name.isprintable()
                or not valid_look(look)
            ):
                raise ValueError()
            name = name.strip()
            if any(
                r["name"].casefold() == name.casefold()
                for r in c.execute("select name from employees where key<>?", (key,))
            ):
                raise DuplicateEmployeeName()
            if not c.execute(
                "update employees set name=?, look=? where key=?", (name, look, key)
            ).rowcount:
                raise ValueError()

    def observe(self, feed, enrich=None):
        with self.lock, self.connect() as c, c:
            data, released = self._observe(c, feed)
            if enrich:
                data = enrich(data)
            observe_names(c, data)
            self._cards(c, data, released)
            mark_predecessors(c, data["agents"], data["now"])
            # A handoff may overlap. The career keeps both assignments, while
            # the floor still needs a single occupant for each employee desk.
            seen = set()
            for agent in data["agents"]:
                if agent.get("scheduled") and (employee := agent.get("employee")):
                    if employee in seen:
                        agent["scheduled"] = False
                    seen.add(employee)
            return data

    def _cards(self, c, feed, released):
        saved = {
            r["employee"]: (r["sid"], json.loads(r["body"]))
            for r in c.execute("select employee,sid,body from employee_cards")
        }

        def priority(agent):
            return (
                agent["scheduled"],
                session(agent) in released,
                agent.get("updated", 0),
            )

        latest = {}
        for a in feed["agents"]:
            key = a.get("employee")
            if not key or a.get("intern"):
                continue
            if key not in latest or priority(a) > priority(latest[key]):
                latest[key] = a

        for p in feed["employees"]:
            key = p["key"]
            a = latest.get(key)
            previous = saved.get(key, (None, None))
            last_sid, last = previous
            if a:
                card = refresh_card(a, feed["now"], previous, released)
                if card:
                    body = json.dumps(card, allow_nan=False, separators=(",", ":"))
                    # Closing observations and late index updates belong only
                    # to an actual job, never to an unrelated idle session.
                    c.execute(
                        """insert into job_cards
                        select employee,sid,task,? from careers
                        where employee=? and sid=? and task=? and method='Observed'
                        on conflict(employee,sid,task) do update set body=excluded.body""",
                        (body, key, session(a), digest(a["task"])),
                    )
                    c.execute(
                        """insert into employee_cards(employee,sid,body) values(?,?,?)
                        on conflict(employee) do update set sid=excluded.sid,body=excluded.body""",
                        (key, session(a), body),
                    )
                    last_sid, last = session(a), card
            if last and not (a and a["scheduled"]):
                p["last"] = named_card(c, last_sid, last)

    def _observe(self, c, feed):
        now = feed["now"]
        team = {
            r["key"]: dict(r)
            for r in c.execute("select * from employees order by number,key")
        }
        agents = [dict(a) for a in feed["agents"]]
        primary = {session(a): a for a in agents if not a.get("intern")}
        prev = {
            r["sid"]: dict(r)
            for r in c.execute(
                "select * from sessions where active=1 or sid in ("
                + ",".join("?" for _ in primary)
                + ")",
                tuple(primary),
            )
        }
        # After a restart Claude can supply only its new display name. Reuse
        # the observed assignment, so the rename cannot split a career or move a desk.
        for sid, a in primary.items():
            old = prev.get(sid)
            if (a["provider"] != "Claude" or not a.get("session_name") or not old
                    or not old["task"] or old["task"] == digest(a["task"])
                    or old["task"] == digest("Unnamed session")):
                continue
            row = c.execute(
                "select body from job_cards where employee=? and sid=? and task=?",
                (old["employee"], sid, old["task"]),
            ).fetchone()
            if row:
                title = json.loads(row[0])["task"]
                a["task"] = title
                # The stored card may be truncated. Never match on a prefix.
                a["task_match"] = task_match(title) if len(title) < 170 else None
        titles = {digest(a["task"]): a["task"] for a in primary.values()}
        missing = [k for k in titles if k not in self.cache]
        if missing:
            self.cache.update(zip(missing, infer([titles[k] for k in missing])))
        if len(self.cache) > 1024:
            self.cache = {k: self.cache[k] for k in titles if k in self.cache}
        handoffs, predecessors = handoff_choices(c, primary, prev, now)
        choices, occupied = schedule(agents, primary, team, prev, self.cache, now, handoffs, predecessors)
        assign(c, primary, prev, team, choices, occupied, now)
        released = set()
        for sid, old in prev.items():
            if old["active"] and not primary.get(sid, {}).get("scheduled"):
                released.add(sid)
                c.execute("update sessions set active=0,busy=0 where sid=?", (sid,))
        for child in agents:
            if not child.get("intern") or not child.get("mentorId"):
                continue
            parent = session_key(child["provider"], child["mentorId"])
            host = primary.get(parent)
            if host and host.get("employee"):
                child["mentor"] = host["developer"]
                if (
                    host["scheduled"]
                    and c.execute(
                        "insert or ignore into children values(?)", (session(child),)
                    ).rowcount
                ):
                    c.execute(
                        "update careers set interns=interns+1 where employee=? and sid=? and task=?",
                        (host["employee"], parent, digest(host["task"])),
                    )
        totals = c.execute("""select employee,count(distinct sid) jobs,sum(seconds) seconds,
                              sum(interns) interns,min(start) since from careers
                              where method!='Possible only' group by employee""")
        for r in totals:
            team[r["employee"]].update(
                jobs=r["jobs"],
                seconds=r["seconds"],
                interns=r["interns"],
                since=r["since"],
            )
        return {
            **feed,
            "agents": agents,
            "employees": list(team.values()),
            "staffLooks": {
                key: int(value) for key, value in
                c.execute("select key,value from metadata where key glob 'staff:*'")
                if key in STAFF
            },
            **decor.decorate(c, team),
        }, released
