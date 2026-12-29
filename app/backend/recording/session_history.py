"""Bounded, local-only observation ledger for the Incubator feed.

States come from observed samples. The existing session index can additionally
supply timestamped token use and compactions before the first observation.
"""

from backend.platform.database import migrate
import itertools
import json
import math
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from backend.platform.office_config import DATA

PATH = DATA / "studio_history.sqlite3"
WINDOW = 24 * 3600
RETENTION = 7 * WINDOW
INTERVAL = 60
GAP = 90
MAX_SAMPLES = 90000
MAX_SESSIONS = 512
MAX_SEGMENTS = 240
MAX_DEPARTURES = 30


def number(v):
    if (
        isinstance(v, (float, int))
        and not isinstance(v, bool)
        and math.isfinite(v)
        and 0 <= v < 2**53
    ):
        return int(v)
    return None


def classifier(a):
    state = a.get("state")
    if state in ("recent", "unknown"):
        return "unknown"  # Codex history is not live status.
    signal = (a.get("health") or {}).get("signal")
    states = {
        "user": "owner",
        "possible_reply": "possible_owner",
        "dependency": "dependency",
        "possible_dependency": "possible_dependency",
        "quiet": "quiet",
    }
    return states.get(
        signal, state if state in ("busy", "idle", "waiting") else "unknown"
    )


def counters(a):
    h = a.get("health") or {}
    tok = h.get("tokens") or {}
    # Do not treat indexing historical records as newly consumed tokens.
    # Complete cumulative snapshots and completed indexes only.
    tokens = None if tok.get("partial", True) else number(tok.get("total"))
    comp = number(h.get("compactions")) if h.get("index_complete") else None
    return tokens, comp


def schema_v1(con):
    con.executescript("""
        CREATE TABLE IF NOT EXISTS sessions(
            provider TEXT NOT NULL, id TEXT NOT NULL, project TEXT NOT NULL,
            developer TEXT NOT NULL, look INTEGER, last_seen INTEGER NOT NULL,
            departed_at INTEGER, PRIMARY KEY(provider,id)
        );
        CREATE TABLE IF NOT EXISTS samples(
            provider TEXT NOT NULL, id TEXT NOT NULL, at INTEGER NOT NULL,
            state TEXT NOT NULL, tokens INTEGER, compactions INTEGER,
            PRIMARY KEY(provider,id,at),
            FOREIGN KEY(provider,id) REFERENCES sessions(provider,id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS sample_age ON samples(at);
        CREATE TABLE IF NOT EXISTS departure_summary(
            provider TEXT NOT NULL, id TEXT NOT NULL, departed_at INTEGER NOT NULL,
            history_json TEXT NOT NULL,
            PRIMARY KEY(provider,id),
            FOREIGN KEY(provider,id) REFERENCES sessions(provider,id) ON DELETE CASCADE
        );
    """)


def schema_v2(con):
    con.executescript("""
        CREATE TABLE IF NOT EXISTS session_details(
            provider TEXT, id TEXT, body TEXT NOT NULL, PRIMARY KEY(provider,id),
            FOREIGN KEY(provider,id) REFERENCES sessions(provider,id) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS dated_usage(
            provider TEXT, id TEXT, at INTEGER, tokens INTEGER, compactions INTEGER,
            cached INTEGER, PRIMARY KEY(provider,id,at),
            FOREIGN KEY(provider,id) REFERENCES sessions(provider,id) ON DELETE CASCADE);
        CREATE INDEX IF NOT EXISTS dated_usage_age ON dated_usage(at);
    """)


def connect(path):
    con = sqlite3.connect(path, timeout=0.25)
    con.execute("PRAGMA busy_timeout=250")
    con.execute("PRAGMA journal_mode=DELETE")
    con.execute("PRAGMA max_page_count=8192")
    con.execute("PRAGMA foreign_keys=ON")
    migrate(con, schema_v1, schema_v2)
    return con


def prune(con, now):
    con.execute(
        "DELETE FROM sessions WHERE COALESCE(departed_at,last_seen) < ?",
        (now - RETENTION,),
    )
    con.execute("DELETE FROM samples WHERE at < ?", (now - RETENTION,))
    con.execute("DELETE FROM dated_usage WHERE at < ?", (now - RETENTION,))
    con.execute("DELETE FROM dated_usage WHERE rowid IN (SELECT rowid FROM dated_usage ORDER BY at DESC LIMIT -1 OFFSET ?)",
                (MAX_SAMPLES,))
    con.execute(
        """DELETE FROM sessions WHERE rowid IN (
                 SELECT rowid FROM sessions ORDER BY COALESCE(departed_at,last_seen) DESC LIMIT -1 OFFSET ?
                 )""",
        (MAX_SESSIONS,),
    )
    con.execute(
        """DELETE FROM samples WHERE rowid IN (
                 SELECT rowid FROM samples ORDER BY at DESC LIMIT -1 OFFSET ?
                 )""",
        (MAX_SAMPLES,),
    )


def summary(rows, now, day=None, window=WINDOW):
    start = now - window
    seconds = {}
    segments = []

    def add(a, b, state):
        a, b = max(start, a), min(now, b)
        if b <= a:
            return
        seconds[state] = seconds.get(state, 0) + b - a
        if segments and segments[-1]["state"] == state and segments[-1]["end"] == a:
            segments[-1]["end"] = b
        else:
            segments.append({"start": a, "end": b, "state": state})

    # Include only intervals bracketing observations. Never extrapolate into the future.
    if rows:
        add(start, rows[0][0], "unknown")
        for left, right in itertools.pairwise(rows):
            a, b = left[0], right[0]
            add(a, b, left[1] if 0 <= b - a <= GAP else "unknown")
        add(rows[-1][0], now, "unknown")
    else:
        add(start, now, "unknown")

    def delta(index):
        reliable = [r[index] for r in rows if r[0] >= start and r[index] is not None]
        # A reset or index rebuild invalidates a comparison, rather than inventing usage.
        if len(reliable) < 2 or any(b < a for a, b in itertools.pairwise(reliable)):
            return None
        return reliable[-1] - reliable[0]

    # Compact pathologically noisy timelines without hiding omitted time.
    truncated = len(segments) > MAX_SEGMENTS
    if truncated:
        mid = segments[-MAX_SEGMENTS + 1]["start"]
        segments = [{"start": start, "end": mid, "state": "unknown"}] + segments[
            -MAX_SEGMENTS + 1 :
        ]
    result = {
        "from_": start,
        "to": now,
        "segments": segments,
        "seconds": seconds,
        "tokens_delta": delta(2),
        "compactions_delta": delta(3),
        "sample_count": sum(start <= row[0] <= now for row in rows),
        "segments_truncated": truncated,
    }
    overlay_usage(result, day)
    return result


def overlay_usage(result, day):
    if day:
        hours, compactions, partial = day
        logged = sum(hours)
        # Each measure covers some or all of the same day. Never add them.
        if logged and logged >= (result["tokens_delta"] or 0):
            result.update(tokens_delta=logged, token_hours=hours, tokens_partial=partial)
        if compactions > (result["compactions_delta"] or 0):
            result["compactions_delta"] = compactions


def frozen_summary(con, provider, ident, departed, usage=None):
    """Persist the last observed 24h once; later pruning/live polls cannot slide it."""
    saved = con.execute(
        "SELECT history_json FROM departure_summary WHERE provider=? AND id=? AND departed_at=?",
        (provider, ident, departed),
    ).fetchone()
    if saved:
        return json.loads(saved[0])
    rows = con.execute(
        "SELECT at,state,tokens,compactions FROM samples WHERE provider=? AND id=? AND at>? AND at<=? ORDER BY at",
        (provider, ident, departed - WINDOW - GAP, departed),
    ).fetchall()
    lifetime = next((r[2] for r in reversed(rows) if r[2] is not None), None)
    day = usage(provider, ident, departed, lifetime) if usage else None
    h = summary(rows, departed, day)
    h["from"] = h.pop("from_")
    h["frozen"] = True
    con.execute(
        "INSERT OR REPLACE INTO departure_summary VALUES(?,?,?,?)",
        (provider, ident, departed, json.dumps(h, separators=(",", ":"))),
    )
    return h


class SessionHistory:
    def __init__(self, usage=None, dated_usage=None):
        self.usage = usage
        self.dated_usage = dated_usage
        self.lock = threading.RLock()
        self.last_prune = {}
        self.saved_usage = {}

    def _observe(self, payload, path):
        now = number(payload.get("now")) or int(time.time())
        available = payload.get("agents")
        if not isinstance(available, list):
            raise TypeError("Missing feed")
        warnings = payload.get("warnings") or []
        affected = {
            p
            for p in ("Claude", "Codex")
            if any(isinstance(w, str) and w.startswith(p + " ") for w in warnings)
        }
        agents = {}
        for a in available[:MAX_SESSIONS]:
            p, i = a.get("provider"), a.get("id")
            if (
                p not in ("Claude", "Codex")
                or not isinstance(i, str)
                or not 0 < len(i) <= 128
            ):
                continue
            agents[p, i] = a
        with closing(connect(path)) as con, con:
            saved_usage = {}
            key = str(path)
            if now - self.last_prune.get(key, 0) > 3600:
                prune(con, now)
                self.last_prune[key] = now
            # Mark observed absence only on healthy provider feeds; a missing feed is not closure.
            for p, i, last in con.execute(
                "SELECT provider,id,last_seen FROM sessions WHERE departed_at IS NULL"
            ).fetchall():
                if (p, i) not in agents and now >= last and len(available) <= MAX_SESSIONS:
                    marker = con.execute(
                        "SELECT at,state FROM samples WHERE provider=? AND id=? ORDER BY at DESC LIMIT 1",
                        (p, i),
                    ).fetchone()
                    if marker and marker[0] > now:
                        continue
                    if p not in affected:
                        con.execute(
                            "UPDATE sessions SET departed_at=? WHERE provider=? AND id=?",
                            (now, p, i),
                        )
                        con.execute(
                            "INSERT OR REPLACE INTO samples VALUES (?,?,?,?,?,?)",
                            (p, i, now, "unknown", None, None),
                        )
                        frozen_summary(con, p, i, now, self.usage)
                    elif (
                        not marker or marker[1] != "unknown" or now - marker[0] >= INTERVAL
                    ):
                        # A provider failure interrupts known coverage, not the employment record.
                        con.execute(
                            "INSERT OR REPLACE INTO samples VALUES (?,?,?,?,?,?)",
                            (p, i, now, "unknown", None, None),
                        )
            for (p, i), a in agents.items():
                prior = con.execute(
                    "SELECT last_seen,departed_at FROM sessions WHERE provider=? AND id=?",
                    (p, i),
                ).fetchone()
                # Do not let a delayed concurrent request replace more recent measurements.
                if prior and (now < prior[0] or (prior[1] is not None and now < prior[1])):
                    continue
                state = classifier(a)
                tok, comp = counters(a)
                if p in affected:
                    state, tok, comp = "unknown", None, None
                last = con.execute(
                    "SELECT at,state,tokens,compactions FROM samples WHERE provider=? AND id=? ORDER BY at DESC LIMIT 1",
                    (p, i),
                ).fetchone()
                # A token-only change does not force a disk write every dashboard tick.
                if not prior:
                    con.execute(
                        "INSERT INTO sessions VALUES(?,?,?,?,?,?,NULL)",
                        (
                            p,
                            i,
                            str(a.get("project") or "Unassigned")[:160],
                            str(a.get("developer") or "")[:100],
                            number(a.get("look")),
                            now,
                        ),
                    )
                if (
                    last is None
                    or state != last[1]
                    or now - last[0] >= INTERVAL
                    or (prior and prior[1] is not None)
                ):
                    con.execute(
                        "UPDATE sessions SET last_seen=?,departed_at=NULL,project=?,developer=?,look=? WHERE provider=? AND id=?",
                        (
                            now,
                            str(a.get("project") or "Unassigned")[:160],
                            str(a.get("developer") or "")[:100],
                            number(a.get("look")),
                            p,
                            i,
                        ),
                    )
                    con.execute(
                        "INSERT OR REPLACE INTO samples VALUES (?,?,?,?,?,?)",
                        (p, i, now, state, tok, comp),
                    )
                    if prior and prior[1] is not None:
                        con.execute(
                            "DELETE FROM departure_summary WHERE provider=? AND id=?",
                            (p, i),
                        )
                details = {
                    name: a[name] for name in
                    ("intern", "mentorId", "agent_type", "agent_nickname", "session_name")
                    if name in a
                }
                body = json.dumps(details, separators=(",", ":"))
                con.execute("""INSERT INTO session_details VALUES (?,?,?)
                    ON CONFLICT(provider,id) DO UPDATE SET body=excluded.body
                    WHERE body!=excluded.body""", (p, i, body))
                if self.dated_usage and p not in affected:
                    events = self.dated_usage(p, i)
                    saved_usage[p, i] = events
                    if events and self.saved_usage.get((key, p, i)) is not events:
                        con.executemany("""INSERT INTO dated_usage VALUES (?,?,?,?,?,?)
                            ON CONFLICT(provider,id,at) DO UPDATE SET
                            tokens=excluded.tokens,compactions=excluded.compactions,cached=excluded.cached""",
                            ((p, i, at, *values) for at, values in events))
                rows = con.execute(
                    "SELECT at,state,tokens,compactions FROM samples WHERE provider=? AND id=? AND at>? AND at<=? ORDER BY at",
                    (p, i, now - WINDOW - GAP, now),
                ).fetchall()
                if not rows or rows[-1][0] < now:
                    rows.append((now, state, tok, comp))
                day = self.usage(p, i, now, tok) if self.usage and p not in affected else None
                h = summary(rows, now, day)
                h["from"] = h.pop("from_")
                a["history"] = h
            departed = con.execute(
                "SELECT id,provider,project,developer,look,last_seen,departed_at FROM sessions WHERE departed_at>=? AND departed_at<=? ORDER BY departed_at DESC,id LIMIT ?",
                (now - RETENTION, now, MAX_DEPARTURES),
            ).fetchall()
            payload["departures"] = []
            for r in departed:
                entry = dict(
                    zip(
                        (
                            "id",
                            "provider",
                            "project",
                            "developer",
                            "look",
                            "last_seen",
                            "departed_at",
                        ),
                        r,
                    )
                )
                entry["history"] = frozen_summary(con, r[1], r[0], r[-1])
                payload["departures"].append(entry)
        self.saved_usage = {(key, p, i): events for (p, i), events in saved_usage.items()}
        payload["history_meta"] = {
            "available": True,
            "window_seconds": WINDOW,
            "sample_interval_seconds": INTERVAL,
            "gap_seconds": GAP,
            "scope": "observed states and dated session usage",
            "retention_days": 7,
            "departure_limit": MAX_DEPARTURES,
            "departure_retention_days": 7,
        }
        return payload

    def employee_window(self, end, window, recent=(), path=PATH):
        start = end - window
        sessions = {}
        usage = {}
        available = True
        try:
            with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro",
                                         uri=True, timeout=1)) as con:
                rows = con.execute("""SELECT s.provider,s.id,s.project,s.developer,s.look,
                    s.departed_at,d.body,p.at,p.state,p.tokens,p.compactions
                    FROM samples p JOIN sessions s USING(provider,id)
                    LEFT JOIN session_details d USING(provider,id)
                    WHERE p.at BETWEEN ? AND ? ORDER BY s.provider,s.id,p.at""", (start - GAP, end))
                for key, group in itertools.groupby(rows, key=lambda row: row[:7]):
                    provider, ident, project, developer, look, departed, details = key
                    history = summary([row[7:] for row in group], end, window=window)
                    if not history["sample_count"]:
                        continue
                    history["from"] = history.pop("from_")
                    sessions[provider, ident] = dict(
                        id=ident, provider=provider, project=project, developer=developer,
                        look=look, departed_at=departed, history=history,
                        **json.loads(details or "{}"),
                    )
                for provider, ident, at, tokens, compactions, cached in con.execute(
                    "SELECT * FROM dated_usage WHERE at>? AND at<=?", (start, end)
                ):
                    usage.setdefault((provider, ident), {})[at] = (tokens, compactions, cached)
        except (OSError, sqlite3.Error):
            available = False
        # Recovered children and recent provider reads can add coverage before
        # the next observation. A timestamp replaces the same stored measure.
        for item in recent:
            key = item["provider"], item["id"]
            indexed = self.dated_usage(*key) if self.dated_usage else ()
            if indexed:
                usage.setdefault(key, {}).update((at, values) for at, values in indexed if start < at <= end)
            if key not in sessions:
                sessions[key] = {k: item[k] for k in (
                    "provider", "id", "look", "developer", "project", "departed_at",
                    "intern", "mentorId", "agent_type", "agent_nickname", "session_name",
                ) if k in item}
        for key, item in sessions.items():
            item["usage"] = [(at, *values) for at, values in sorted(usage.get(key, {}).items())]
        return available, list(sessions.values())

    def session_details(self, provider, ident, path=PATH):
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as con:
            row = con.execute("""SELECT d.body,s.departed_at FROM sessions s LEFT JOIN session_details d USING(provider,id)
                WHERE provider=? AND id=? AND departed_at is not null""", (provider, ident)).fetchone()
        return dict(**json.loads(row[0] or "{}"), departed_at=row[1]) if row else None

    def replay(self, path=PATH, now=None):
        """All observed sessions, including departures beyond the handover list."""
        now = int(time.time() if now is None else now)
        start = now - WINDOW
        try:
            with (
                self.lock,
                closing(
                    sqlite3.connect(
                        Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1
                    )
                ) as con,
            ):
                rows = con.execute(
                    """SELECT s.provider,s.id,s.project,s.developer,s.look,p.at,p.state
                    FROM sessions s JOIN samples p USING(provider,id)
                    WHERE p.at BETWEEN ? AND ? ORDER BY s.provider,s.id,p.at""",
                    (start - GAP, now),
                )
                people = []
                for key, group in itertools.groupby(rows, key=lambda r: r[:5]):
                    spans = []
                    previous = None
                    for *_, at, state in group:
                        if previous and at - previous[0] <= GAP and at > start:
                            left = max(start, previous[0])
                            if (
                                spans
                                and spans[-1]["state"] == previous[1]
                                and spans[-1]["end"] == left
                            ):
                                spans[-1]["end"] = at
                            else:
                                spans.append(
                                    {"start": left, "end": at, "state": previous[1]}
                                )
                        previous = (at, state)
                    if previous and previous[0] >= start:
                        people.append(
                            dict(
                                zip(
                                    ("provider", "id", "project", "developer", "look"), key
                                ),
                                segments=spans,
                            )
                        )
                return {"available": True, "people": people}
        except (OSError, sqlite3.Error):
            return {"available": False, "people": []}

    def observe(self, payload, path=PATH):
        """Enrich an existing snapshot; the live office remains available if history fails."""
        try:
            with self.lock:
                return self._observe(payload, path)
        except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError):
            payload["history_meta"] = {
                "available": False,
                "scope": "history unavailable; live feed unchanged",
            }
            payload["departures"] = []
            return payload
