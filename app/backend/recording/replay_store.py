"""Rolling local recording, independent of the seven-day statistics ledger."""

from backend.platform.database import migrate
import json
import re
import sqlite3
import threading
import time
from backend.recording import frames as film
from contextlib import closing, contextmanager

from backend.platform.office_config import DATA
from backend.friendships import scoring as relations

DAY = 86400
PATH = DATA / "office_replay.sqlite3"
FRIEND = re.compile(r"(?:Claude|Codex|Studio)\|[A-Za-z0-9_-]{1,128}")
AFFECTION = relations.RULES["cat"]
DOG_AFFECTION = relations.RULES["dog"]
PAIR_GAMES = tuple(relations.RULES["games"])


def ledger(pet):
    # Keep the original cat tables intact, including existing history cursors.
    if pet == "cat":
        return "bonds", "encounters", AFFECTION
    if pet == "dog":
        return "dog_bonds", "dog_encounters", DOG_AFFECTION
    raise ValueError()


def schema_v1(db):
    db.executescript("""
     CREATE TABLE IF NOT EXISTS motion(at REAL, stop REAL, source TEXT, body BLOB, PRIMARY KEY(at,source));
     CREATE INDEX IF NOT EXISTS frame_end ON motion(stop);
     CREATE TABLE IF NOT EXISTS calls(agent TEXT, id TEXT, at REAL, body TEXT, PRIMARY KEY(agent,id));
     CREATE INDEX IF NOT EXISTS calls_time ON calls(at);
     CREATE TABLE IF NOT EXISTS changes(id TEXT PRIMARY KEY,at REAL,body TEXT);
     CREATE INDEX IF NOT EXISTS changes_time ON changes(at);
     CREATE TABLE IF NOT EXISTS pet_visits(
       id INTEGER PRIMARY KEY, at REAL UNIQUE, kind TEXT, source TEXT);
     CREATE TABLE IF NOT EXISTS watch(remote TEXT PRIMARY KEY,until REAL);
    """)
    for pet in ("cat", "dog"):
        bonds, history, _ = ledger(pet)
        db.executescript(f"""
         CREATE TABLE IF NOT EXISTS {bonds}(agent TEXT PRIMARY KEY, score INTEGER, updated REAL);
         CREATE TABLE IF NOT EXISTS {history}(
           id INTEGER PRIMARY KEY, at REAL, agent TEXT, kind TEXT, source TEXT,
           gain INTEGER, score INTEGER, UNIQUE(at,agent,kind));
         CREATE INDEX IF NOT EXISTS {"by_friend" if pet == "cat" else "by_dog_friend"}
           ON {history}(agent,id);
        """)
    relations.install(db)
    # Legacy watches had a deadline. Only migrate subscriptions that
    # were still running. A NULL deadline means explicitly stop to end.
    db.execute("DELETE FROM watch WHERE until<=?", (time.time(),))
    db.execute("UPDATE watch SET until=NULL WHERE until IS NOT NULL")
    if "projects" not in {c[1] for c in db.execute("PRAGMA table_info(watch)")}:
        db.execute("ALTER TABLE watch ADD COLUMN projects TEXT DEFAULT '[]'")


class Archive:
    def __init__(self, path=PATH):
        self.path = path
        self.lock = threading.RLock()
        self.writer = None
        self.seen = 0
        self.last_prune = 0
        self.background = 0
        self.error = 0
        self.last_tick = None
        self.present = {"cat", "dog"}
        self.returned = {"cat": 0, "dog": 0}
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            migrate(db, schema_v1, relations.upgrade_coworkers)
        self.prune()

    @contextmanager
    def db(self):
        with self.lock, closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            yield db

    def prune(self):
        now = time.time()
        if now - self.last_prune < 60:
            return
        with self.db() as db:
            db.execute("DELETE FROM motion WHERE stop<?", (now - DAY,))
            db.execute("DELETE FROM calls WHERE at<?", (now - DAY,))
            db.execute("DELETE FROM changes WHERE at<?", (now - DAY,))
        self.last_prune = now

    def set_pets(self, profile):
        present = {p for p in ("cat", "dog") if profile[p]}
        with self.lock:
            if present != self.present:
                # Charge time up to this switch to the previous occupants.
                self.heartbeat()
                for pet in present - self.present:
                    self.returned[pet] = time.time()
                self.present = present

    def heartbeat(self):
        # Only the recorder calls this. Never infer uptime from a persisted
        # wall timestamp. Ignore suspended machines and stalled observers.
        with self.lock:
            current = time.monotonic()
            previous, self.last_tick = self.last_tick, current
            if previous is not None and 0 < current - previous <= 30:
                with self.db() as db:
                    relations.advance(db, current - previous, self.present)

    def social(self, employees):
        with self.db() as db:
            return relations.snapshot(db, employees)

    def import_bonds(self, rows):
        # Old browsers only know totals. Import the highest known score once,
        # without fabricating events or adding the same points on each reload.
        if not isinstance(rows, list) or len(rows) > 80:
            raise ValueError()
        with self.db() as db:
            if "cat" not in self.present:
                raise ValueError()
            for i, row in enumerate(rows):
                if not isinstance(row, list) or len(row) != 2:
                    raise ValueError()
                agent, score = row
                if (
                    not isinstance(agent, str)
                    or not FRIEND.fullmatch(agent)
                    or type(score) is not int
                    or not 1 <= score <= relations.MAXIMUM
                ):
                    raise ValueError()
                db.execute(
                    """INSERT INTO bonds VALUES(?,?,?,?) ON CONFLICT(agent)
                       DO UPDATE SET score=MAX(score,excluded.score)""",
                    (agent, score, i, relations.elapsed(db, "cat")),
                )

    def scores(self, pet="cat"):
        bonds, _, _ = ledger(pet)
        with self.db() as db:
            now = relations.elapsed(db, pet)
            return [(key, value) for key, score, active in db.execute(
                f"SELECT agent,score,active FROM {bonds} ORDER BY updated,rowid"
            ) if (value := relations.remaining(score, active, now))]

    def pet_bond(self):
        # Like employee friendships, this history outlives replay pruning.
        with self.db() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                "SELECT * FROM pet_visits ORDER BY id DESC LIMIT 5"
            ).fetchall()
            return {"count": rows[0]["id"] if rows else 0,
                    "score": relations.companion_score(db),
                    "recent": [dict(row) for row in rows]}

    def friendships(self, agent=None, before=None, pet="cat"):
        _, history, _ = ledger(pet)
        if agent is not None and not FRIEND.fullmatch(agent):
            raise ValueError()
        with self.db() as db:
            db.row_factory = sqlite3.Row
            query = f"SELECT * FROM {history} WHERE id < ?"
            args = [before if before is not None else 2**63 - 1]
            if agent is not None:
                query += " AND agent=?"
                args.append(agent)
            rows = db.execute(query + " ORDER BY id DESC LIMIT 21", args).fetchall()
            result = {
                "history": [dict(row) for row in rows[:20]],
                "more": len(rows) > 20,
            }
            if before is None and agent is None:
                result["scores"] = self.scores(pet)
                if pet == "dog":
                    result["pair"] = self.pet_bond()
            return result

    @staticmethod
    def encounter(db, at, agent, kind, pet, source):
        bonds, history, gains = ledger(pet)
        previous = db.execute(
            f"SELECT score,active FROM {bonds} WHERE agent=?", (agent,)
        ).fetchone()
        now = relations.elapsed(db, pet)
        old = relations.remaining(*previous, now) if previous else 0
        score = min(relations.MAXIMUM, old + gains[kind])
        added = db.execute(
            f"""INSERT OR IGNORE INTO {history}(at,agent,kind,source,gain,score)
               VALUES(?,?,?,?,?,?)""",
            (at, agent, kind, source, score - old, score),
        )
        if added.rowcount and score:
            db.execute(f"INSERT OR REPLACE INTO {bonds} VALUES(?,?,?,?)", (agent, score, at, now))

    def save(self, raw, writer=None, release=False):
        now = time.time()
        frames, messages = film.unpack(raw)
        first = frames[0]
        if not isinstance(first, dict) or not all(
            isinstance(first.get(k), list) for k in ("zones", "cast")
        ):
            raise ValueError()
        slots = json.loads(first["signature"])
        if not isinstance(slots, dict) or not first["zones"]:
            raise ValueError()
        previous = now - 60
        events = []
        visits = []
        groups = []
        for index, f in enumerate(frames):
            message = messages.get(index, {})
            if (
                not isinstance(f, dict)
                or not previous <= f["at"] <= now + 2
                or not isinstance(f.get("poses"), list)
                or "kitten" not in f
                or not isinstance(f["kitten"], (dict, type(None)))
                or not isinstance(f.get("clock"), (float, int))
            ):
                raise ValueError()
            previous = f["at"]
            if "cast" in f:
                cast = f["cast"]
            if "gathering" in message:
                groups.append((previous, *relations.validate(message["gathering"], cast)))
            if "petVisit" in message:
                if (
                    message["petVisit"] not in PAIR_GAMES
                    or not isinstance(f.get("dog"), dict)
                    or f["kitten"] is None
                ):
                    raise ValueError()
                visits.append((previous, message["petVisit"], "floor" if writer else "worker"))
            for field, pet in (("interaction", "cat"), ("dogInteraction", "dog")):
                if field not in message:
                    continue
                _, _, gains = ledger(pet)
                if not isinstance(message[field], list) or not isinstance(cast, list):
                    raise ValueError()
                agent, kind = message[field]
                if (
                    not isinstance(agent, str)
                    or not FRIEND.fullmatch(agent)
                    or not isinstance(kind, str)
                    or kind not in gains
                ):
                    raise ValueError()
                identity = tuple(agent.split("|"))
                if not any(
                    isinstance(p, dict)
                    and (
                        (p.get("provider"), p.get("id")) == identity
                        or ("Studio", p.get("employee")) == identity
                    )
                    for p in cast
                ):
                    raise ValueError()
                events.append((previous, agent, kind, pet))
        if previous - first["at"] > 10:
            raise ValueError()
        packed = film.encode(frames)
        with self.lock:
            if writer:
                # Only one foreground tab owns a given interval.
                if self.writer != writer and self.seen > now - 7:
                    return
                self.writer, self.seen = (None, 0) if release else (writer, now)
            else:
                self.background = now
            with self.db() as db:
                # Floor and background clocks run simultaneously. Only the
                # active writer contributes to the shared relationship ledger.
                if writer or self.seen <= now - 7:
                    # A stale tab may still have animations for an absent pet.
                    if len(self.present) == 2:
                        for visit in visits:
                            if visit[0] >= max(self.returned.values()):
                                relations.visit(db, *visit)
                    for group in groups:
                        relations.gather(db, *group, "floor" if writer else "worker")
                    for event in events:
                        if event[3] in self.present and event[0] >= self.returned[event[3]]:
                            self.encounter(db, *event, "floor" if writer else "worker")
                db.execute(
                    "INSERT OR REPLACE INTO motion VALUES(?,?,?,?)",
                    (
                        first["at"],
                        previous,
                        "floor" if writer else "worker",
                        packed,
                    ),
                )

    def motion(self, minute):
        now = time.time()
        start = minute * 60
        if start > now + 1 or start + 60 < now - DAY:
            return []
        with self.db() as db:
            rows = db.execute(
                "SELECT source,body FROM motion WHERE stop>=? AND at<? ORDER BY at",
                (max(now - DAY, start - 0.5), start + 60),
            ).fetchall()
        return [
            {"source": source, "frames": film.decode(body)}
            for source, body in rows
        ]

    def calls(self, key, items):
        now = time.time()
        values = []
        for r in items:
            if not now - DAY <= r["at"] <= now + 2:
                continue
            item = {
                k: r[k]
                for k in ("id", "kind", "phase", "at", "end", "git", "relation")
                if k in r
            }
            item["agent"] = "|".join(key)
            values.append(
                (
                    item["agent"],
                    item["id"],
                    item["at"],
                    json.dumps(item, separators=(",", ":")),
                )
            )
        if not values:
            return
        with self.db() as db:
            db.executemany(
                """INSERT INTO calls VALUES(?,?,?,?) ON CONFLICT(agent,id) DO UPDATE SET body=
             CASE WHEN json_extract(calls.body,'$.phase')='call'
                       OR json_extract(excluded.body,'$.phase') IN ('returned','error')
                  THEN excluded.body
                  ELSE json_set(calls.body,'$.kind',json_extract(excluded.body,'$.kind')) END
             WHERE calls.body!=excluded.body AND (
                  json_extract(calls.body,'$.phase')='call'
                  OR json_extract(excluded.body,'$.phase') IN ('returned','error')
                  OR (json_extract(calls.body,'$.kind')='tool'
                      AND json_extract(excluded.body,'$.kind')!='tool'))""",
                values,
            )

    def changes(self, items):
        now = time.time()
        with self.db() as db:
            db.executemany(
                "INSERT OR REPLACE INTO changes VALUES(?,?,?)",
                [
                    (r["id"], r["at"], json.dumps(r))
                    for r in items
                    if now - DAY <= r["at"] <= now
                ],
            )

    def index(self):
        now = time.time()
        with self.db() as db:
            spans = []
            for start, stop in db.execute(
                "SELECT at,stop FROM motion WHERE stop>=? ORDER BY at", (now - DAY,)
            ):
                if spans and start < spans[-1][1] + 0.4:
                    spans[-1][1] = max(stop, spans[-1][1])
                else:
                    spans.append([start, stop])
            tools = [
                json.loads(row[0])
                for row in db.execute(
                    "SELECT body FROM calls WHERE at BETWEEN ? AND ? ORDER BY at DESC",
                    (now - DAY, now),
                )
            ]
            changes = [
                json.loads(row[0])
                for row in db.execute(
                    "SELECT body FROM changes WHERE at BETWEEN ? AND ? ORDER BY at DESC",
                    (now - DAY, now),
                )
            ]
        return {
            "spans": spans,
            "tools": tools,
            "changes": changes,
            "background": now - self.background < 12,
            "error": now - self.error < 90,
        }

    def watch(self, remotes, enabled, projects=None):
        with self.db() as db:
            if enabled:
                db.executemany(
                    "INSERT OR REPLACE INTO watch(remote,until,projects) VALUES(?,NULL,?)",
                    [
                        (r, json.dumps(sorted((projects or {}).get(r, ()))))
                        for r in remotes
                    ],
                )
            else:
                db.executemany(
                    "DELETE FROM watch WHERE remote=?", [(r,) for r in remotes]
                )

    def watching(self):
        with self.db() as db:
            return {
                r: True
                for (r,) in db.execute("SELECT remote FROM watch WHERE until IS NULL")
            }

    def subscriptions(self):
        with self.db() as db:
            return {
                r: json.loads(names or "[]")
                for r, names in db.execute(
                    "SELECT remote,projects FROM watch WHERE until IS NULL"
                )
            }

    def merged_heads(self):
        with self.db() as db:
            return tuple(
                (r["repo"], r["branch"], r["head"], r["ref"])
                for (body,) in db.execute(
                    "SELECT body FROM changes WHERE at>=? AND id LIKE 'pr:%'",
                    (time.time() - DAY,),
                )
                if (r := json.loads(body)).get("action") == "Merged"
                and r.get("branch")
                and r.get("head")
            )
