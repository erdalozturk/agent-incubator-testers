"""Public standard token rates. Fetch complete public tables, match models locally."""
from datetime import datetime
from html.parser import HTMLParser
from http.client import HTTPException
import json
import math
import re
import threading
import time
from urllib.request import Request, urlopen

from backend.platform.office_config import write_json
from backend.sessions.accounting_capture import FIELDS, model_id
from backend.sessions.usage import DAY

SOURCES = {
    "Codex": "https://developers.openai.com/api/docs/pricing",
    "Claude": "https://platform.claude.com/docs/en/about-claude/pricing",
}
HEADERS = {
    "Codex": ["Model", "Input", "Output", "Cached input", "30m write", "12h write"],
    "Claude": ["Name", "Input", "Output", "5m writes", "1h writes", "Hits and refreshes"],
}
LIMIT = 3_000_000
SNAPSHOT = "2026-12-28"
# Fallback for first use offline. Each entry has base prices and optional long tier.
BUNDLED = {
    "Codex": {
        "gpt-6.3-astra": ([8, .4, None, None, None, 40], 272000, [16, .8, None, None, None, 60]),
        "gpt-6.2-sol": ([2, .1, None, None, None, 10], 272000, [4, .2, None, None, None, 15]),
        "gpt-5.3-codex": ([1.75, .175, None, None, None, 14], None, None),
    },
    "Claude": {
        "claude-opus-5-6": ([4, .2, 5, 8, None, 20], None, None),
        "claude-sonnet-5-6": ([2, .1, 2.5, 4, None, 10], None, None),
        "claude-haiku-5-5": ([.1, .01, .125, .2, None, .5], 100000, [.5, .05, .625, 1, None, 2.5]),
        **{model: ([5, .5, 6.25, 10, None, 25], None, None)
           for model in ("claude-opus-4-6", "claude-opus-4-7", "claude-opus-4-8")},
        "claude-sonnet-4-6": ([3, .3, 3.75, 6, None, 15], None, None),
    },
}


class FirstTable(HTMLParser):
    """Only the first model table, never the later Fast or Batch tables."""

    def __init__(self):
        super().__init__()
        self.rows = []
        self.cell = None
        self.in_table = False
        self.done = False

    def handle_starttag(self, tag, attrs):
        if self.done:
            return
        if tag == "table":
            self.in_table = True
        elif self.in_table and tag == "tr":
            self.rows.append([])
        elif self.in_table and tag in ("th", "td"):
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if not self.in_table:
            return
        if tag == "table":
            self.in_table = False
            self.done = True
        elif tag in ("th", "td") and self.cell is not None:
            self.rows[-1].append(" ".join(" ".join(self.cell).split()))
            self.cell = None


def checked(values):
    if len(values) != len(FIELDS) or any(
        v is not None and (type(v) not in (int, float) or not math.isfinite(v) or not 0 < v <= 10000)
        for v in values
    ) or any(values[i] is None for i in (0, 1, 5)):
        raise ValueError("Invalid public prices")
    return values


def claude_values(cells):
    amounts = [re.fullmatch(r"\$([\d.]+) / MTok(?: for prompts (?:up to|over) [\d,]+ tokens)?", c)
               for c in cells]
    if not all(amounts):
        raise ValueError("Unknown Claude price units")
    inp, out, five, hour, read = [float(m[1]) for m in amounts]
    return checked([inp, read, five, hour, None, out])


def parse_prices(provider, html):
    start = html.index("<table")
    end = html.index("</table>", start)
    table = FirstTable()
    table.feed(html[start:end + 8])
    rows = table.rows
    pos = rows.index(HEADERS[provider]) + 1
    results = {}
    if provider == "Codex":
        before = html[:start]
        pane = before.rsplit('data-content-switcher-pane="true"', 1)[-1]
        threshold = re.search(r"up to ([\d,]+) input tokens, including cached input", before)
        if 'data-value="standard"' not in pane[:100] or not threshold:
            raise ValueError("Cannot identify Standard pricing")
        limit = int(threshold[1].replace(",", ""))
        for row in rows[pos:]:
            if len(row) != 6 or not row[0].startswith("gpt-"):
                continue
            cells = [re.fullmatch(r"Short \$([\d.]+) Long \$([\d.]+)", c) for c in row[1:4]]
            if not all(cells):
                continue
            # Logs don't identify the 30m vs 12h write duration.
            def tier(i):
                inp, out, read = [float(m[i]) for m in cells]
                return checked([inp, read, None, None, None, out])
            results[row[0]] = (tier(1), limit, tier(2))
    else:
        for i in range(pos, len(rows)):
            row = rows[i]
            if len(row) != 6:
                continue
            match = re.match(r"Claude (Opus|Sonnet|Haiku|Mythos|Fable) (\d+(?:\.\d+)?)(?: |$)", row[0])
            if not match:
                continue
            model = "claude-" + match[1].lower() + "-" + match[2].replace(".", "-")
            limit = long = None
            if "for prompts" in row[1]:
                threshold = re.search(r"up to ([\d,]+) tokens", row[1])
                if not threshold or i+1 >= len(rows) or len(rows[i+1]) != 5 or (
                    "over " + threshold[1] + " tokens" not in rows[i+1][0]
                ):
                    continue
                limit = int(threshold[1].replace(",", ""))
                long = claude_values(rows[i+1])
            results[model] = (claude_values(row[1:]), limit, long)
    if not results:
        raise ValueError("No standard rates")
    return results


def fetch_prices(provider):
    url = SOURCES[provider]
    with urlopen(Request(url, headers={"User-Agent": "Incubator/0.17.0 pricing check"}), timeout=10) as page:
        if page.geturl().rstrip("/") != url:
            raise ValueError("Unexpected pricing source")
        data = page.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("Oversized pricing response")
    return parse_prices(provider, data.decode("utf-8"))


def card(provider, model, entry, stamp=None, origin="bundled"):
    prices, threshold, long = entry
    date = datetime.fromtimestamp(stamp).date().isoformat() if stamp else SNAPSHOT
    result = dict(provider=provider, model=model, effective=date, origin=origin,
                  version="published-" + date, prices=dict(zip(FIELDS, checked(prices))),
                  source=SOURCES[provider])
    if threshold is not None:
        if type(threshold) is not int or not 0 < threshold <= 10000000:
            raise ValueError("Bad threshold")
        result.update(long_after=threshold, long_prices=dict(zip(FIELDS, checked(long))))
    return result


class PublicPrices:
    """Refresh in the background on report reads. A failed check keeps last good rates."""

    def __init__(self, path, online=False):
        self.path = path
        self.online = online
        self.lock = threading.Lock()
        self.busy = False
        self.retry = {}
        self.cache = {}
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            for provider in SOURCES:
                entry = saved.get(provider)
                if entry and 0 < entry["at"] <= time.time() + 60:
                    for model, row in entry["rates"].items():
                        card(provider, model, row, entry["at"])
                    self.cache[provider] = entry
        except (OSError, ValueError, AttributeError, KeyError, TypeError, OverflowError):
            pass

    def snapshot(self, providers):
        now = int(time.time())
        with self.lock:
            due = [p for p in SOURCES if p in providers and now >= self.retry.get(p, 0)
                   and now - self.cache.get(p, {}).get("at", 0) >= DAY]
            if self.online and due and not self.busy:
                self.busy = True
                threading.Thread(target=self._refresh, args=(due,), name="PublicPrices", daemon=True).start()
            cards = {(p, m): card(p, m, data) for p, models in BUNDLED.items() for m, data in models.items()}
            for provider, saved in self.cache.items():
                for model, data in saved["rates"].items():
                    if model_id(model) != "unknown":
                        cards[provider, model] = card(provider, model, data, saved["at"], "fetched")
            return cards, dict(refreshing=self.busy, offline=not self.online,
                               failed=[p for p in self.retry if p in providers])

    def _refresh(self, providers):
        try:
            for p in providers:
                try:
                    updates = fetch_prices(p)
                    stamp = int(time.time())
                    for model, row in updates.items():
                        card(p, model, row, stamp)
                    with self.lock:
                        current = {**self.cache, p: dict(at=stamp, rates=updates)}
                        write_json(self.path, current)
                        self.cache = current
                        self.retry.pop(p, None)
                except (OSError, HTTPException, ValueError, TypeError, KeyError, OverflowError, IndexError):
                    # Optional synchronization must not interfere with the recorder.
                    with self.lock:
                        self.retry[p] = time.time() + 3600
        finally:
            with self.lock:
                self.busy = False
