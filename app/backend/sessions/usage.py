"""Timestamped usage from the session indexer's existing, bounded scan."""

DAY = 24 * 3600
USAGE_FIELDS = (
    "input_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
    "output_tokens",
)


class UsageLog:
    """Only the scan worker mutates this accumulator. Readers get immutable rows."""

    def __init__(self, now):
        self.seconds = {}
        self.previous = None
        self.partial = False
        self.oldest = int(now) - DAY - 60
        self.changed = False

    def add(self, at, tokens=0, compactions=0, cached=None):
        if not at or at <= 0:
            self.partial = True
            return
        second = int(at)
        if second < self.oldest:
            return
        if not tokens and not compactions:
            return
        t, c, reads = self.seconds.get(second, (0, 0, 0))
        if tokens:
            reads = reads + cached if reads is not None and cached is not None else None
        self.seconds[second] = (t + tokens, c + compactions, reads)
        self.changed = True

    def codex(self, at, total, last, cached=None, last_cached=None):
        # The first cumulative value can include a fork or missing log prefix.
        # Only its explicit per-call amount belongs to this timestamp.
        previous = self.previous
        self.previous = total, cached
        if previous is None:
            amount = last if type(last) is int and 0 <= last <= total else 0
            if amount < total and at > self.oldest + 60:
                self.partial = True
            reads = last_cached
        elif total < previous[0]:
            self.partial = True
            return
        else:
            amount = total - previous[0]
            reads = cached - previous[1] if cached is not None and previous[1] is not None else None
        self.add(at, tokens=amount, cached=reads if reads is not None and 0 <= reads <= amount else None)

    def publish(self, job, now):
        # Keep a one-minute margin for a feed already being assembled.
        cutoff = int(now) - DAY - 60
        if self.oldest + 60 <= cutoff:
            self.oldest = cutoff
            for second in list(self.seconds):
                if second < cutoff or second > now + 60:
                    del self.seconds[second]
                    self.changed = True
        if self.changed:
            job["dated_usage"] = tuple(self.seconds.items())
            self.changed = False
        job["usage_partial"] = self.partial


def summarize(job, now, lifetime):
    """Assign events to 24 rolling hours, oldest first. Never infer agent states."""
    if not job or job["read_error"]:
        return None
    start = now - DAY
    hours = [0] * 24
    compactions = 0
    for second, (tokens, count, _) in job.get("dated_usage", ()):
        if start < second <= now:
            hours[(second - start - 1) // 3600] += tokens
            compactions += count
    total = sum(hours)
    if not total and not compactions:
        return None
    # A provider report may include more usage than the available timed responses.
    incomplete = (job.get("usage_partial") or job["usage_skipped"]
                  or job["offset"] < job["size"])
    if job["provider"] == "Claude":
        incomplete = incomplete or (lifetime is not None and lifetime > sum(job["usage_sum"]))
    return hours, compactions, bool(incomplete)
