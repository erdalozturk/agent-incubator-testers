"""Build one sanitized roster for both the dashboard and recording."""
import sqlite3
import time
from typing import TypedDict

from backend.sessions import providers
from backend.sessions.discovery import CHILD_LIMIT
from backend.recording.session_history import overlay_usage, summary
from backend.workforce.identity import developer_identity
from backend.platform.office_config import SOURCES


class Employee(TypedDict):
    key: str
    role: str
    name: str
    look: int


class Feed(TypedDict, total=False):
    now: float
    agents: list[dict]
    employees: list[Employee]
    sources: list[str]
    warnings: list[str]
    tool_activity: bool
    coordination: bool
    repositories: bool
    replay: bool


def merge_children(feed, children, sessions):
    """Join provider history with office observations without creating shifts."""
    departures = feed.setdefault("departures", [])
    observed = {(d["provider"], d["id"]): d for d in departures}
    live = {(a["provider"], a["id"]): a for a in feed["agents"]}
    directory = {(c["provider"], c["id"]): c for c in children} | observed | live
    for child in children:
        provider, ident = child["provider"], child["id"]
        key = (provider, ident)
        if key in live:
            continue
        parent_id = child.pop("_parent")
        parent = directory.get((provider, parent_id))
        if parent_id:
            child["mentorId"] = parent_id
        if parent:
            child["mentor"] = parent["developer"]
            child["mentorId"] = parent["id"]
            if child["project"] == "Unassigned":
                child["project"] = parent["project"]
        prior = observed.get(key)
        if prior:
            # Keep its portrait, final observation time and measured history.
            for field in ("intern", "agent_nickname", "agent_type", "session_name", "mentor", "mentorId", "indexing"):
                if field in child:
                    prior[field] = child[field]
            # A child can leave before the indexer finishes. Retain its
            # observed time window and never add two overlapping measures.
            frozen = prior["history"]
            day = sessions.usage_window(provider, ident, frozen["to"], None)
            overlay_usage(frozen, day)
            continue
        end = int(child["departed_at"])
        day = sessions.usage_window(provider, ident, end, None)
        history = summary([], end, day)
        history["from"] = history.pop("from_")
        child.update(history=history, recovered=True)
        departures.append(child)
        observed[key] = child
    meta = feed.get("history_meta")
    if meta is not None:
        meta["child_limit"] = CHILD_LIMIT
        meta["indexing_children"] = sum(c["indexing"] for c in children)
    return feed


def snapshot(services, workforce=None, sources=SOURCES) -> Feed:
    now = time.time()
    items, warnings, children = [], [], []
    for source, reader in (("Claude", providers.read_claude), ("Codex", providers.read_codex)):
        if source not in sources:
            continue
        try:
            recovered = []
            items.extend(reader(now, services.sessions, archived=recovered))
            children.extend(recovered)
        except (OSError, sqlite3.Error, ValueError):
            warnings.append(source + " metadata unavailable")
    priority = {"busy": 0, "waiting": 1, "idle": 2, "unknown": 3, "recent": 4}
    items.sort(key=lambda a: (priority[a["state"]], -a["updated"], a["id"]))
    for agent in items:
        parent = agent.pop("_parent", None)
        if parent:
            agent["mentorId"] = parent
        agent["developer"], agent["look"] = developer_identity(
            agent["provider"], agent["id"]
        )
    services.repositories.register(items)
    payload = {
        "now": now,
        "agents": items,
        "sources": list(sources),
        "warnings": warnings,
        "tool_activity": True,
        "coordination": True,
        "repositories": True,
        "replay": True,
    }
    if workforce:
        def enrich(data):
            data = services.history.observe(data)
            providers.departure_names(data, services.sessions)
            return data

        data = workforce.observe(payload, enrich=enrich)
        for agent in data["agents"]:
            handoff = agent.get("predecessor")
            if (handoff and handoff["status"] == "ready" and agent["provider"] == "Codex"
                    and providers.codex_writer_busy(agent["id"])):
                handoff["status"] = "locked"
    else:
        data = services.history.observe(payload)
    data = merge_children(data, children, services.sessions)
    if accounting := getattr(services, "accounting", None):
        accounting.remember_projects(data)
    return data


def dashboard(rec, services):
    if getattr(rec, "workforce", None):
        feed = rec.feed
        data = dict(feed if feed and time.time() - feed["now"] < 12 else rec.refresh())
    else:
        data = snapshot(services)
    if rec:
        data.update(recording=True, staff=True, accounting=hasattr(services, "accounting"))
        if data.get("employees"):
            data["social"] = rec.archive.social(data["employees"])
    return data


from backend.recording.errors import FAILURES


class FeedLoop:
    def __init__(self, owner):
        self.owner = owner
        self.stop = owner.stop

    def run(self):
        while not self.stop.is_set():
            try:
                self.owner.archive.heartbeat()
                self.owner.archive.prune()
                if self.owner.workforce:
                    self.owner.refresh()
                else:
                    self.owner.feed = snapshot(self.owner.services)
            except FAILURES as exc:
                self.owner.failed(type(self).__name__, exc)
            self.stop.wait(8)
