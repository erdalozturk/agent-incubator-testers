"""Extract only accounting metadata from the existing bounded session scan."""
from hashlib import sha256
import json
import re

from backend.sessions.metadata import timestamp
from backend.sessions.usage import USAGE_FIELDS

FIELDS = ("uncached", "read", "write5", "write60", "write_unknown", "output")
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}\Z")


def integer(value):
    return value if type(value) is int and 0 <= value < 2**53 else None


def model_id(value):
    return value if isinstance(value, str) and MODEL.fullmatch(value) else "unknown"


def row(key, at, model, counts, unknown, partial):
    if not at or not sum(counts) + unknown:
        return None
    return (sha256(key.encode()).hexdigest(), int(at), model_id(model), *counts, unknown, int(partial))


def claude_record(message, at, merged=None):
    """Streaming snapshots share a model response identifier. The ledger upserts."""
    ident, usage = message.get("id"), message.get("usage")
    if not isinstance(ident, str) or not ident or len(ident) > 256 or not isinstance(usage, dict):
        return None
    uncached, read, write, output = [integer(usage.get(field)) for field in USAGE_FIELDS]
    # The API's optional cache fields may be absent when there was no caching.
    # Missing base input/output is incomplete; never silently price missing usage.
    partial = (uncached is None or output is None or
               (message.get("stop_reason") is None and ("stop_reason" in message or (output or 0) <= 1)))
    uncached, read, write, output = merged or tuple(x or 0 for x in (uncached, read, write, output))
    ttl = usage.get("cache_creation")
    if isinstance(ttl, dict):
        five = integer(ttl.get("ephemeral_5m_input_tokens")) or 0
        sixty = integer(ttl.get("ephemeral_1h_input_tokens")) or 0
    else:
        five = sixty = 0
    if five + sixty > write:
        five = sixty = 0
        partial = True
    return row("Claude|" + ident, at, message.get("model"),
               (uncached, read, five, sixty, write-five-sixty, output), 0, partial)


def codex_counts(usage):
    if not isinstance(usage, dict):
        return None
    total = integer(usage.get("total_tokens"))
    if total is None:
        return None
    inp = integer(usage.get("input_tokens"))
    cached = integer(usage.get("cached_input_tokens"))
    output = integer(usage.get("output_tokens"))
    written = integer(usage.get("cache_write_input_tokens")) or 0
    if None in (inp, cached, output) or inp < cached + written or inp + output != total:
        return total, None
    # Reasoning tokens are part of output, never an extra billable bucket.
    return total, (inp-cached-written, cached, 0, 0, written, output)


def codex_record(item, previous, context_model, baseline_only=False, *, at=None):
    """Conservative cumulative deltas; never price an ambiguous multi-call interval."""
    payload = item.get("payload") or {}
    info = payload.get("info") or {}
    if not isinstance(info, dict):
        return previous, None
    total = codex_counts(info.get("total_token_usage"))
    last = codex_counts(info.get("last_token_usage"))
    if not total:
        return previous, None
    if baseline_only:
        return total, None
    amount = total[0] - previous[0] if previous is not None else (last[0] if last and last[0] <= total[0] else 0)
    # On reset, use the reset counter only as the next baseline.
    if amount <= 0:
        return total, None
    meta = (item.get("timestamp"), total, last)
    # Forked logs can copy exact historical events. Timestamp + reported usage
    # fingerprint avoids double counting across different session identities.
    key = "Codex|" + json.dumps(meta, separators=(",", ":"), sort_keys=True)
    explicit = info.get("model") or payload.get("model")
    model = explicit or context_model
    # The explicit per-call report is stable across copied/forked logs. A
    # larger cumulative delta can include earlier missing events. Do not add
    # that gap to an attributable call (it could duplicate another session).
    # If no last report exists, the measured cumulative delta is unpriced only.
    partial = not last or amount != last[0]
    counts = None
    if last and 0 < last[0] <= amount:
        amount, counts = last
    if at is None:
        at = timestamp(item.get("timestamp"))
    unknown = amount if counts is None else 0
    return total, row(key, at, model, counts or (0,) * len(FIELDS), unknown, partial or bool(unknown))
