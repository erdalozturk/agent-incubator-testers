"""Office time and friendships between fictional employees."""
import bisect
import itertools
import json
import random
import re

from backend.workforce.decor.rooms import ROOM_ROLES

from backend.platform.facts import load

RULES = load("friendships")
STEP = RULES["step"]
MAXIMUM = RULES["maximum"]
PAIR_GAIN = RULES["pairGain"]
ACTIVITIES = tuple(RULES["tasteOrder"])
DEPARTMENT = {role: room for room, roles in ROOM_ROLES.items() for role in roles}
EMPLOYEE = re.compile(r"[A-Za-z0-9_-]{1,128}")

# Cost of each successive point in ordinary, well-spaced group breaks.
BREAK_COST = (1, 1, 2, 2, 3, 3, 4, 4, 5, 6, 8, 10)
THRESHOLDS = tuple(itertools.accumulate(BREAK_COST, initial=0))
SPACING = 30 * 60


def install(db):
    db.executescript(f"""
        CREATE TABLE IF NOT EXISTS office_clock(id INTEGER PRIMARY KEY, seconds REAL);
        INSERT OR IGNORE INTO office_clock VALUES(1,0);
        CREATE TABLE IF NOT EXISTS pet_absence(bond TEXT PRIMARY KEY, seconds REAL NOT NULL);
        INSERT OR IGNORE INTO pet_absence VALUES('cat',0),('dog',0),('pair',0);
        CREATE TABLE IF NOT EXISTS companions(id INTEGER PRIMARY KEY, score INTEGER, active REAL);
        INSERT OR IGNORE INTO companions SELECT 1, MIN({MAXIMUM}, COUNT(*)*{PAIR_GAIN}), 0 FROM pet_visits;
        CREATE TABLE IF NOT EXISTS gatherings(
          at REAL PRIMARY KEY, kind TEXT, members TEXT, source TEXT);
        CREATE TABLE IF NOT EXISTS colleagues(
          a TEXT, b TEXT, score INTEGER, active REAL, visits INTEGER,
          kind TEXT, at REAL, PRIMARY KEY(a,b));
    """)
    for table in ("bonds", "dog_bonds"):
        if "active" not in {r[1] for r in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN active REAL NOT NULL DEFAULT 0")


def advance(db, seconds, present):
    db.execute("UPDATE office_clock SET seconds=seconds+? WHERE id=1", (seconds,))
    if len(present) < 2:
        db.executemany("UPDATE pet_absence SET seconds=seconds+? WHERE bond=?",
                       [(seconds, k) for k in ("cat", "dog", "pair") if k not in present])


def elapsed(db, bond=None):
    # Cumulative absence preserves partial decay intervals across toggles
    # and restarts. Pre-upgrade bonds start with zero recorded absence.
    if bond:
        return db.execute("""SELECT c.seconds-a.seconds FROM office_clock c, pet_absence a
                             WHERE c.id=1 AND a.bond=?""", (bond,)).fetchone()[0]
    return db.execute("SELECT seconds FROM office_clock WHERE id=1").fetchone()[0]


def remaining(score, active, now):
    return max(0, score - int(max(0, now - active) // STEP))


def companion_score(db):
    score, active = db.execute("SELECT score,active FROM companions WHERE id=1").fetchone()
    return remaining(score, active, elapsed(db, "pair"))


def visit(db, at, kind, source):
    added = db.execute(
        "INSERT OR IGNORE INTO pet_visits(at,kind,source) VALUES(?,?,?)",
        (at, kind, source),
    )
    if added.rowcount:
        db.execute("UPDATE companions SET score=?,active=? WHERE id=1",
                   (min(MAXIMUM, companion_score(db) + PAIR_GAIN), elapsed(db, "pair")))


def profile(key, role):
    # Fictional tastes stay stable through renames, new looks and assignments.
    likes = random.Random("incubator-social-v1/" + key).sample(ACTIVITIES, 2)
    return {"department": DEPARTMENT.get(role, role), "likes": likes}


def validate(event, cast):
    if not isinstance(event, dict) or event.get("kind") not in ACTIVITIES:
        raise ValueError()
    keys = event.get("members")
    if not isinstance(keys, list) or not 2 <= len(keys) <= 3 or not isinstance(cast, list):
        raise ValueError()
    group = {}
    for key in keys:
        if not isinstance(key, str) or not EMPLOYEE.fullmatch(key) or key in group:
            raise ValueError()
        person = next((p for p in cast if isinstance(p, dict)
                       and p.get("employee") == key and p.get("state") == "idle"
                       and not p.get("intern") and not p.get("handoff")
                       and p.get("scheduled") is not False), None)
        if not person or not isinstance(person.get("role"), str):
            raise ValueError()
        group[key] = profile(key, person["role"])
    return event["kind"], group


def progress(previous, gap, shared, pair):
    """Fractional points, with the same upkeep even across frequent meetings."""
    if previous is None:
        return 1.0
    gap = max(0, gap)
    level = max(0.0, previous - gap / STEP)
    index = min(int(level), MAXIMUM - 1)
    effort = THRESHOLDS[index] + (level - index) * BREAK_COST[index]
    effort += min(1, gap / SPACING) * (1 + .25 * shared + .25 * pair)
    if effort >= THRESHOLDS[-1]:
        return float(MAXIMUM)
    index = bisect.bisect_right(THRESHOLDS, effort) - 1
    return max(1.0, index + (effort - THRESHOLDS[index]) / BREAK_COST[index])


def upgrade_coworkers(db):
    """Recalculate existing pairs from completed meetings, preserving all visits."""
    if "fraction" in {row[1] for row in db.execute("PRAGMA table_info(colleagues)")}:
        return
    # Include ALTER in the migration transaction so a failed replay can retry.
    if not db.in_transaction:
        db.execute("BEGIN")
    db.execute("ALTER TABLE colleagues ADD COLUMN fraction REAL NOT NULL DEFAULT 0")
    likes, history = {}, {}
    for at, kind, members in db.execute("SELECT at,kind,members FROM gatherings ORDER BY at"):
        group = sorted(json.loads(members))
        for key in group:
            if key not in likes:
                likes[key] = profile(key, "")["likes"]
        for a, b in itertools.combinations(group, 2):
            value, last = history.get((a, b), (None, at))
            # Old events only have wall times. Use these for spacing, never
            # charge hours of potential downtime as additional time apart.
            gap = min(SPACING, at - last)
            shared = kind in likes[a] and kind in likes[b]
            history[a, b] = progress(value, gap, shared, len(group) == 2), at
    db.executemany("""UPDATE colleagues SET score=min(score,?),fraction=?
                      WHERE a=? AND b=?""",
                   [(int(value), value % 1, a, b) for (a, b), (value, _) in history.items()])


def gather(db, at, kind, group, source):
    added = db.execute("INSERT OR IGNORE INTO gatherings VALUES(?,?,?,?)",
                       (at, kind, json.dumps(list(group)), source))
    if not added.rowcount:
        return
    now = elapsed(db)
    for a, b in itertools.combinations(sorted(group), 2):
        previous = db.execute("SELECT score+fraction,active FROM colleagues WHERE a=? AND b=?",
                              (a, b)).fetchone()
        old, active = previous or (None, now)
        shared = kind in group[a]["likes"] and kind in group[b]["likes"]
        value = progress(old, now - active, shared, len(group) == 2)
        db.execute("""INSERT INTO colleagues(a,b,score,active,visits,kind,at,fraction)
                   VALUES(?,?,?,?,1,?,?,?)
                   ON CONFLICT(a,b) DO UPDATE SET score=excluded.score, active=excluded.active,
                   visits=visits+1, kind=excluded.kind, at=excluded.at, fraction=excluded.fraction""",
                   (a, b, int(value), now, kind, at, value % 1))


def snapshot(db, employees):
    people = {p["key"]: profile(p["key"], p["role"]) for p in employees}
    now = elapsed(db)
    links = []
    for a, b, score, active, visits, kind, at in db.execute(
            "SELECT a,b,score,active,visits,kind,at FROM colleagues ORDER BY at DESC"):
        if a in people and b in people:
            links.append(dict(a=a, b=b, score=remaining(score, active, now),
                              visits=visits, kind=kind, at=at))
    recent = [dict(at=at, kind=kind, members=json.loads(members), source=source)
              for at, kind, members, source in db.execute(
                  "SELECT at,kind,members,source FROM gatherings ORDER BY at DESC LIMIT 5")]
    return {"people": people, "links": links, "recent": recent}
