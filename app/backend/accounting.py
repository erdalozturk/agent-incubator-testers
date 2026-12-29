"""Local accounting ledger. Standard API equivalence, not subscription billing."""
from calendar import monthrange
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path
import math
import re
import sqlite3
import threading
import time

from backend.platform.database import migrate
from backend.pricing import PublicPrices, SNAPSHOT
from backend.workforce.identity import developer_identity, session_key
from backend.sessions.accounting_capture import FIELDS, model_id
from backend.sessions.metadata import project_name
from backend.sessions.usage import DAY

RETENTION = 35 * DAY

MAX_ROWS = 120000
MAX_EXPENSES = 10000
MAX_RATES = 200
RATE_DATE = SNAPSHOT
RATE_VERSION = "published-" + RATE_DATE

# Keep the comparison identical for streamed updates and equally large rescans.
TOKEN_COLUMNS = (*FIELDS, "unknown")
INCOMING = " + ".join("excluded." + field for field in TOKEN_COLUMNS)
STORED = " + ".join("usage." + field for field in TOKEN_COLUMNS)


def schema(con):
    con.executescript("""
    CREATE TABLE IF NOT EXISTS usage(
      provider TEXT NOT NULL, key TEXT NOT NULL, sid TEXT NOT NULL,
      project TEXT NOT NULL, at INTEGER NOT NULL, model TEXT NOT NULL,
      label TEXT NOT NULL,
      uncached INTEGER NOT NULL, read INTEGER NOT NULL, write5 INTEGER NOT NULL,
      write60 INTEGER NOT NULL, write_unknown INTEGER NOT NULL, output INTEGER NOT NULL,
      unknown INTEGER NOT NULL, partial INTEGER NOT NULL,
      PRIMARY KEY(provider,key)
    );
    CREATE INDEX IF NOT EXISTS usage_at ON usage(at);
    CREATE INDEX IF NOT EXISTS usage_session ON usage(sid);
    CREATE TABLE IF NOT EXISTS expenses(
      id INTEGER PRIMARY KEY, day TEXT NOT NULL, kind TEXT NOT NULL,
      project TEXT NOT NULL, label TEXT NOT NULL, cents INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS rates(
      provider TEXT NOT NULL, model TEXT NOT NULL, effective TEXT NOT NULL,
      uncached REAL, read REAL, write5 REAL, write60 REAL, write_unknown REAL, output REAL,
      PRIMARY KEY(provider,model)
    );
    CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
    """)


def stable_expense_ids(con):
    # A stale tab can still submit a deleted ID. Never recycle it for a new
    # payment. Start the transaction before DDL so an interruption rolls back
    # both the table replacement and the migration version.
    con.execute("BEGIN IMMEDIATE")
    con.execute("ALTER TABLE expenses RENAME TO previous_expenses")
    con.execute("""CREATE TABLE expenses(
        id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, kind TEXT NOT NULL,
        project TEXT NOT NULL, label TEXT NOT NULL, cents INTEGER NOT NULL
    )""")
    con.execute("INSERT INTO expenses SELECT * FROM previous_expenses")
    con.execute("DROP TABLE previous_expenses")


def money(value, maximum=1_000_000):
    try:
        x = Decimal(str(value))
        if not x.is_finite() or x < 0 or x > maximum:
            raise ValueError("invalid money")
        return int((x * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, TypeError):
        raise ValueError("invalid money")


def daystr(value):
    if not isinstance(value, str) or len(value)!=10:
        raise ValueError("invalid date")
    return date.fromisoformat(value).isoformat()


def label(value, maxlen=100):
    if not isinstance(value,str) or len(value)>maxlen or any(ord(c)<32 for c in value):
        raise ValueError("invalid label")
    return value.strip()


def rate(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("invalid rate")
    v = float(value)
    if not math.isfinite(v) or not 0 <= v <= 10000:
        raise ValueError("invalid rate")
    return v


def stats():
    return dict(tokens=0, priced_tokens=0, unpriced_tokens=0, equivalent_micro=0,
                cache_read=0, writes=0, cache_savings_micro=0, cache_savings_tokens=0,
                calls=0, partial_calls=0)


def add(dest, values):
    for k, v in values.items():
        dest[k] += v


def micros(pairs):
    # Round once per event, including fractional per-token rates.
    total = sum((n * price for n, price in pairs), Decimal(0))
    return int(total.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@lru_cache(maxsize=MAX_RATES + 100)
def decimal_rates(values):
    return tuple(Decimal(str(r)) if r is not None else None for r in values)


def cost(metrics, rates):
    """One micro-dollar per token at $1 per million. Blank rates stay unpriced."""
    *counts, unknown, incomplete = metrics
    tokens = sum(counts) + unknown
    priced = charge = savings = cache_tokens = 0
    if rates:
        rates = decimal_rates(tuple(rates))
        billable = [(n, r) for n, r in zip(counts, rates) if n and r is not None]
        priced = sum(n for n, _ in billable)
        charge = micros(billable)
        # A missing cache price makes the net effect of this event unknown.
        cache = [(n, r) for n, r in zip(counts[1:-1], rates[1:-1]) if n]
        if cache and rates[0] is not None and all(r is not None for _, r in cache):
            cache_tokens = sum(n for n, _ in cache)
            savings = micros((n, rates[0] - r) for n, r in cache)
    return dict(tokens=tokens, priced_tokens=priced, unpriced_tokens=tokens - priced,
                equivalent_micro=charge, cache_read=counts[1], writes=sum(counts[2:-1]),
                cache_savings_micro=savings, cache_savings_tokens=cache_tokens,
                calls=1, partial_calls=int(bool(incomplete or tokens != priced)))


def breakdown(group):
    ranked = sorted(group.items(), key=lambda item: (-item[1]["tokens"], item[0]))
    if len(ranked) > 100:
        rest = stats()
        for _, values in ranked[100:]:
            add(rest, values)
        ranked = ranked[:100] + [("Other recorded rows", rest)]
    return [dict(name=name, **values) for name, values in ranked]


def price_table(cards):
    prices = {}
    for key, card in cards.items():
        standard = tuple(card["prices"][field] for field in FIELDS)
        long = tuple(card["long_prices"][field] for field in FIELDS) if "long_prices" in card else None
        prices[key] = (standard, card.get("long_after"), long)
    return prices


def price_event(prices, provider, model, metrics):
    standard, limit, long = prices.get((provider, model), (None, None, None))
    # Input includes reads and writes. Apply the tier to the entire request.
    return long if limit and sum(metrics[:5]) > limit else standard


def summarize_usage(usage, cards, owner_of, *, hourly=False, tz=None):
    prices = price_table(cards)
    groups = {name: defaultdict(stats) for name in ("projects", "models")}
    employees = {}
    days, hours = {}, {}

    def record(bucket, name, model, values):
        if name not in bucket:
            bucket[name] = dict(name=name, models={}, **stats())
        row = bucket[name]
        add(row, values)
        models = row["models"]
        if model not in models:
            models[model] = dict(name=model, tokens=0, equivalent_micro=0)
        models[model]["tokens"] += values["tokens"]
        models[model]["equivalent_micro"] += values["equivalent_micro"]

    overall = stats()
    unpriced_writes = 0
    for sid, project, at, provider, model, name, *metrics in usage:
        person = owner_of(sid, at)
        if person:
            key, label, look = person
        else:
            # Session labels are fictional. Never mix them with confirmed employees.
            label = "Unassigned · " + name
            key = label
            look = int(sid[:8], 16)
        if key not in employees:
            employees[key] = dict(key=key, name=label, look=look, projects=defaultdict(stats), **stats())
        employee = employees[key]
        stamp = datetime.fromtimestamp(at, tz)
        selected = price_event(prices, provider, model, metrics)
        values = cost(metrics, selected)
        if selected and selected[4] is None:
            unpriced_writes += metrics[4]
        model_label = provider + " | " + model
        add(overall, values)
        add(groups["projects"][project], values)
        add(employee, values)
        add(employee["projects"][project], values)
        add(groups["models"][model_label], values)
        record(days, stamp.date().isoformat(), model_label, values)
        if hourly:
            record(hours, f"{stamp.hour:02d}:00", model_label, values)

    people = sorted(employees.values(), key=lambda p: (-p["tokens"], p["name"], p["key"]))
    for employee in people:
        employee["projects"] = breakdown(employee["projects"])
    result = {k: breakdown(v) for k, v in groups.items()}
    # The usage query is chronological. Leave gaps for the client to label.
    for name, buckets in (("days", days), ("hours", hours)):
        result[name] = list(buckets.values())
        for row in result[name]:
            row["models"] = list(row["models"].values())
    return dict(totals=overall, employees=people, unpriced_writes=unpriced_writes, **result)


def project_key(value):
    return re.sub(r"[\s_-]+", "-", value.strip().lower())


class Accounting:
    def __init__(self, path, *, tz=None):
        # None lets the OS resolve local time at each instant, including DST.
        self.tz = tz
        self.path = Path(path)
        self.public = PublicPrices(self.path.with_name("public-prices.json"))
        self.lock = threading.RLock()
        self.prune_at = 0
        self.failed = False
        self.projects = {}

    def connect(self):
        con = sqlite3.connect(self.path, timeout=.5)
        try:
            con.execute("PRAGMA busy_timeout=500")
            con.execute("PRAGMA max_page_count=16384")
            migrate(con, schema, stable_expense_ids)
        except Exception:
            con.close()
            raise
        return closing(con)

    def prune(self, con, now):
        if now - self.prune_at >= 60:
            with con:
                con.execute("DELETE FROM usage WHERE at <= ?", (now - RETENTION,))
            self.prune_at = now

    def remember_projects(self, feed):
        """Attach existing sanitized project labels, including archived subagents."""
        try:
            with self.lock:
                changed=[]
                for item in [*feed.get("agents", []), *feed.get("departures", [])][:1024]:
                    provider, ident, project = item.get("provider"),item.get("id"),item.get("project")
                    if provider not in ("Claude","Codex") or not isinstance(ident,str) or not isinstance(project,str) or not project or project=="Unassigned":
                        continue
                    sid = session_key(provider, ident)
                    project=project[:100]
                    if self.projects.get(sid)==project:
                        continue
                    self.projects[sid]=project
                    changed.append((project,sid))
                if len(self.projects)>2048:
                    self.projects=dict(list(self.projects.items())[-1024:])
                # The recorder still observes an empty feed after disconnection.
                now = int(feed.get("now", time.time()))
                if (changed or now - self.prune_at >= 60) and self.path.exists():
                    with self.connect() as con, con:
                        self.prune(con, now)
                        if changed:
                            con.executemany("UPDATE usage SET project=? WHERE sid=? AND project='Unassigned'",changed)
        except (sqlite3.Error,OSError,ValueError,TypeError):
            self.failed=True

    def ingest(self, provider, ident, cwd, rows, now=None):
        """Called once per existing scan chunk, idempotent across rescans/refreshes."""
        now = int(time.time() if now is None else now)
        if not rows:
            return
        sid = session_key(provider, ident)
        name, _ = developer_identity(provider, ident)
        with self.lock:
            project = self.projects.get(sid) or project_name(cwd)[:100]
        clean = [
            (provider, key, sid, project, at, model, name, *metrics)
            for key, at, model, *metrics in rows
            if now - RETENTION < at <= now + 60
        ]
        if not clean:
            return
        try:
            with self.lock, self.connect() as con, con:
                self.prune(con, now)
                # Prefer the richest cumulative streaming record, never add duplicates.
                # Preserve original session attribution; a copied event belongs to its first
                # observed owner, not all copied sessions.
                con.executemany(f"""INSERT INTO usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                  ON CONFLICT(provider,key) DO UPDATE SET
                    model=CASE WHEN usage.model='unknown' THEN excluded.model ELSE usage.model END,
                    uncached=excluded.uncached,read=excluded.read,write5=excluded.write5,
                    write60=excluded.write60,write_unknown=excluded.write_unknown,
                    output=excluded.output,unknown=excluded.unknown,partial=excluded.partial,
                    project=CASE WHEN usage.project='Unassigned' AND usage.sid=excluded.sid THEN excluded.project ELSE usage.project END
                  WHERE
                    (usage.provider='Claude' AND {INCOMING} > {STORED})
                    OR (usage.provider='Codex' AND excluded.unknown>0 AND usage.unknown>0 AND excluded.unknown<usage.unknown)
                    OR (
                      {INCOMING} = {STORED}
                      AND (excluded.partial<usage.partial OR
                        excluded.unknown+excluded.write_unknown < usage.unknown+usage.write_unknown
                        OR (usage.model='unknown' AND excluded.model!='unknown')
                        OR (usage.project='Unassigned' AND usage.sid=excluded.sid AND excluded.project!='Unassigned'))
                    )
                """,clean)
                # Cap disk even under extremely high loads. Earliest lost records are disclosed.
                total=con.execute("SELECT count(*) FROM usage").fetchone()[0]
                if total>MAX_ROWS:
                    cutoff=con.execute("SELECT max(at) FROM (SELECT at FROM usage ORDER BY at LIMIT ?)",(total-MAX_ROWS,)).fetchone()[0]
                    con.execute("DELETE FROM usage WHERE rowid IN (SELECT rowid FROM usage ORDER BY at LIMIT ?)",(total-MAX_ROWS,))
                    con.execute("INSERT INTO meta VALUES('trimmed_until',?) ON CONFLICT(key) DO UPDATE SET value=max(cast(value as int),cast(excluded.value as int))",(str(cutoff),))
                con.execute("INSERT OR IGNORE INTO meta VALUES('started',?)",(str(now),))
            self.failed=False
        except (OSError,sqlite3.Error,ValueError):
            # Never interrupt the session index because optional accounting is unavailable.
            self.failed=True

    def rates(self, con, active):
        cards, status = self.public.snapshot({provider for provider, _ in active})
        rates = {key: row for key, row in cards.items() if key in active}
        for provider,model,effective,*values in con.execute("SELECT * FROM rates"):
            rates[(provider,model)] = dict(provider=provider,model=model,effective=effective,version="manual-"+effective,
                                          prices=dict(zip(FIELDS,values)),source="Manual rate")
        return rates, status

    def mutate(self, request):
        with self.lock, self.connect() as con, con:
            op = request.get("action")
            if op == "expense":
                if set(request)!={"action","day","kind","project","label","amount"}:
                    raise ValueError("invalid expense")
                day, kind = daystr(request["day"]), request["kind"]
                if kind not in ("subscription","api"):
                    raise ValueError("invalid kind")
                cents=money(request["amount"])
                if not cents or con.execute("SELECT count(*) FROM expenses").fetchone()[0]>=MAX_EXPENSES:
                    raise ValueError("invalid expense or ledger at limit")
                con.execute("INSERT INTO expenses(day,kind,project,label,cents) VALUES(?,?,?,?,?)",
                            (day,kind,label(request["project"]),label(request["label"]),cents))
            elif op=="remove_expense":
                if set(request)!={"action","id"} or type(request["id"]) is not int:
                    raise ValueError("invalid expense")
                con.execute("DELETE FROM expenses WHERE id=?",(request["id"],))
            elif op=="budget":
                if set(request)!={"action","amount"}:
                    raise ValueError("invalid budget")
                con.execute("INSERT INTO meta VALUES('budget',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(str(money(request["amount"])),))
            elif op=="rate":
                if set(request)!={"action","provider","model","effective","prices"}:
                    raise ValueError("invalid rate")
                provider,model=request["provider"],model_id(request["model"])
                prices=request["prices"]
                if provider not in ("Claude","Codex") or model=="unknown" or not isinstance(prices,dict) or set(prices)!=set(FIELDS):
                    raise ValueError("invalid rate")
                if con.execute("SELECT count(*) FROM rates").fetchone()[0]>=MAX_RATES and not con.execute("SELECT 1 FROM rates WHERE provider=? AND model=?",(provider,model)).fetchone():
                    raise ValueError("rate card at limit")
                con.execute("INSERT OR REPLACE INTO rates VALUES(?,?,?,?,?,?,?,?,?)",
                            (provider,model,daystr(request["effective"]),*(rate(prices[k]) for k in FIELDS)))
            elif op=="reset_rate":
                if set(request)!={"action","provider","model"}:
                    raise ValueError("invalid rate")
                con.execute("DELETE FROM rates WHERE provider=? AND model=?",(request["provider"],request["model"]))
            else:
                raise ValueError("invalid operation")

    def midnight(self, day):
        # A local calendar day need not be 86400 seconds long.
        return int(datetime.combine(day, datetime.min.time(), tzinfo=self.tz).timestamp())

    def selection(self, con, first_day, last_day, now):
        start = self.midnight(first_day)
        stop = min(self.midnight(last_day + timedelta(days=1)), now + 1)
        usage = con.execute("""
            SELECT sid,project,at,provider,model,label,uncached,read,write5,write60,
                   write_unknown,output,unknown,partial
            FROM usage WHERE at >= ? AND at < ? ORDER BY at
        """, (start, stop)).fetchall()
        cursor = con.cursor()
        cursor.row_factory = sqlite3.Row
        expenses = [dict(row) for row in cursor.execute("""
            SELECT * FROM expenses WHERE day BETWEEN ? AND ? ORDER BY day DESC,id DESC
        """, (first_day.isoformat(), last_day.isoformat()))]
        return usage, expenses

    def report(self, days, now=None, owner=None, project=""):
        """Only existing local metadata. No provider requests or additional scans."""
        if days not in (1,7,30) or not isinstance(project,str) or len(project)>160:
            raise ValueError("invalid period")
        now = int(time.time() if now is None else now)
        local = datetime.fromtimestamp(now, self.tz)
        today = local.date()
        first_day = today - timedelta(days=days - 1)

        start = self.midnight(first_day)
        month = today.replace(day=1).isoformat()
        with self.lock, self.connect() as con:
            self.prune(con, now)
            metadata = dict(con.execute("SELECT key,value FROM meta"))
            usage, expenses = self.selection(con, first_day, today, now)
            cards, sync = self.rates(con, {(row[3], row[4]) for row in usage})
            first = con.execute("SELECT min(at) FROM usage").fetchone()[0]
            # Studio budget is independent of the chosen period and project.
            month_spent, month_api = con.execute("""
                SELECT coalesce(sum(cents),0), coalesce(sum(CASE WHEN kind='api' THEN cents END),0)
                FROM expenses WHERE day BETWEEN ? AND ?
            """, (month, today.isoformat())).fetchone()

        project_options = sorted({r[1] for r in usage} | {e["project"] for e in expenses if e["project"]})
        if project:
            usage = [r for r in usage if project_key(r[1]) == project]
            expenses = [e for e in expenses if project_key(e["project"]) == project]
        owner_of = owner({r[0] for r in usage}, start, now) if owner else (lambda sid, at: None)
        trimmed = int(metadata.get("trimmed_until", "0"))
        calendar = dict(
            dates=[(first_day + timedelta(days=i)).isoformat() for i in range(days)],
            hour=local.hour,
            next_midnight=self.midnight(today + timedelta(days=1)),
            first_date=datetime.fromtimestamp(first, self.tz).date().isoformat() if first is not None else None,
            elapsed_days=today.day - 1 + (local.hour * 60 + local.minute) / 1440,
            month_days=monthrange(today.year, today.month)[1],
        )
        return dict(start=start, end=now, calendar=calendar, period_days=days, project_options=project_options, project=project,
                    **summarize_usage(usage, cards, owner_of, hourly=days == 1, tz=self.tz),
                    expenses=expenses,expense_total_cents=sum(e["cents"] for e in expenses),
                    monthly_budget_cents=int(metadata.get("budget","0")),month_spent_cents=month_spent,
                    month_api_cents=month_api,month=month,
                    rates=list(cards.values()), pricing=sync, rate_version=RATE_VERSION, rate_date=RATE_DATE,
                    first_event=first,collection_started=int(metadata.get("started","0")) or None,
                    retention_days=RETENTION//DAY,max_records=MAX_ROWS,trimmed=trimmed>=start,
                    failed=self.failed,partial=True,
                    coverage="Only indexed sessions with dated usage are included.")
