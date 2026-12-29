"""Spreadsheet-safe local calendar export. Never export raw session identities."""
import csv
import io
import time
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal

from backend.accounting import (
    RETENTION, add, cost, daystr, price_event, price_table, project_key, stats,
)

COLUMNS = (
    "record_type", "local_date", "project", "provider", "model", "observed_tokens",
    "priced_tokens", "unpriced_tokens", "partial_calls", "estimated_usd", "rate_date",
    "rate_source", "payment_kind", "payment_label", "manual_payment_usd",
)


def cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + value
    return value


def export_csv(ledger, request, now=None):
    if not isinstance(request, dict) or set(request) != {"start", "end", "project"}:
        raise ValueError("Invalid export")
    first, last = (date.fromisoformat(daystr(request[k])) for k in ("start", "end"))
    project = request["project"]
    now = int(time.time() if now is None else now)
    if (not isinstance(project, str) or len(project) > 160 or first > last
            or last > datetime.fromtimestamp(now, ledger.tz).date()
            or (last - first).days >= RETENTION // 86400):
        raise ValueError("Invalid range")
    with ledger.lock, ledger.connect() as con:
        ledger.prune(con, now)
        usage, expenses = ledger.selection(con, first, last, now)
        if project:
            usage = [r for r in usage if project_key(r[1]) == project]
            expenses = [e for e in expenses if project_key(e["project"]) == project]
        cards, _ = ledger.rates(con, {(r[3], r[4]) for r in usage})

    prices = price_table(cards)
    groups = defaultdict(stats)
    for _, name, at, provider, model, _, *metrics in usage:
        day = datetime.fromtimestamp(at, ledger.tz).date().isoformat()
        values = cost(metrics, price_event(prices, provider, model, metrics))
        add(groups[day, name, provider, model], values)

    output = io.StringIO(newline="")
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    writer.writerow(COLUMNS)
    for (day, name, provider, model), values in sorted(groups.items()):
        card = cards.get((provider, model), {})
        estimate = (format(Decimal(values["equivalent_micro"]) / 1_000_000, ".6f")
                    if values["priced_tokens"] else "")
        writer.writerow(("usage", day, cell(name), provider, cell(model), values["tokens"],
                         values["priced_tokens"], values["unpriced_tokens"], values["partial_calls"],
                         estimate, card.get("effective", ""), card.get("origin", "manual" if card else ""),
                         "", "", ""))
    for expense in expenses:
        writer.writerow(("payment", expense["day"], cell(expense["project"]), *([""] * 9),
                         expense["kind"], cell(expense["label"]),
                         format(Decimal(expense["cents"]) / 100, ".2f")))
    return output.getvalue().encode("utf-8-sig")
