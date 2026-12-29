"""Protect attached worktrees, including sessions outside the visible roster."""

import json
import pathlib
import re
import sqlite3
import time
from contextlib import closing

from backend.sessions import providers
from backend.sessions.coordination import file_token
from backend.workforce.identity import developer_identity
from backend.platform.office_config import SOURCES, provider_home


class CheckoutGuard:
    """Use one snapshot for cleanup exclusions and their visible evidence."""

    def __init__(self):
        self.paths = {}
        self.resolved = {}
        self.locations = {}
        self.details = {}

    def remember(self, raw, provider, ident, title, updated):
        if not isinstance(raw, str) or not raw:
            raise ValueError
        path = pathlib.Path(raw.removeprefix("\\\\?\\"))
        if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
            return
        key = provider + "|" + str(ident) if ident else None
        if path not in self.resolved:
            self.resolved[path] = path.resolve()
        for p in (path, self.resolved[path]):
            self.paths.setdefault(p, set()).add(key)
        if key:
            self.details[key] = (str(title or "")[:170], providers.timestamp(updated))

    def __call__(self, root):
        if any(p.is_relative_to(root) for p in self.paths):
            return "Session attached"
        if file_token(str(root), "") in self.locations:
            return "Recent tool activity"
        return ""

    def sessions(self, root):
        direct = {
            key
            for p, ids in self.paths.items()
            if p.is_relative_to(root)
            for key in ids
        }
        tools = self.locations.get(file_token(str(root), ""), {})
        result = []
        for key in sorted((direct | tools.keys()) - {None}):
            provider, _, ident = key.partition("|")
            if provider not in ("Claude", "Codex") or not re.fullmatch(
                r"[A-Za-z0-9_-]{1,100}", ident
            ):
                continue
            developer, look = developer_identity(provider, ident)
            task, updated = self.details.get(key, ("", 0))
            result.append(
                {
                    "provider": provider,
                    "id": ident,
                    "developer": developer,
                    "look": look,
                    "task": task,
                    "updated": updated,
                    "directory": key in direct,
                    "toolAt": tools.get(key, 0),
                }
            )
        return sorted(
            result, key=lambda s: max(s["updated"], s["toolAt"]), reverse=True
        )


def checkout_guard(feed, repositories, sessions):
    """Additional exclusions beyond the limited set of visible roster entries."""
    now = time.time()
    if not feed or feed.get("warnings") or abs(now - feed.get("now", 0)) >= 35:
        return lambda _: "Session status unavailable"
    guard = CheckoutGuard()

    try:
        # Never weaken checkout protection by guessing about a disconnected client.
        if any(
            s not in feed.get("sources", SOURCES) and present
            for s, present in providers.detected().items()
        ):
            return lambda _: "Session status unavailable for a disconnected source"
        db = provider_home("Codex", providers.HOME) / "state_5.sqlite"
        if "Codex" in feed.get("sources", SOURCES) and db.is_file():
            with closing(
                sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.5)
            ) as con:
                columns = {row[1] for row in con.execute("PRAGMA table_info(threads)")}
                # Older indexes can still protect a checkout without a session ID.
                fields = (
                    "id,substr(title,1,170)"
                    if {"id", "title"} <= columns
                    else "NULL,NULL"
                )
                name = "name" if "name" in columns else "NULL"
                for cwd, ident, title, updated, display in con.execute(
                    f"SELECT cwd,{fields},updated_at,{name} FROM threads WHERE archived=0 AND updated_at>?",
                    (int(now - 72 * 3600),),
                ):
                    guard.remember(cwd, "Codex", ident, providers.session_name(display) or title, updated)
        folder = provider_home("Claude", providers.HOME) / "sessions"
        if "Claude" in feed.get("sources", SOURCES) and folder.is_dir():
            for p in folder.iterdir():
                if p.suffix != ".json":
                    continue
                if p.stat().st_size > 256 * 1024:
                    raise ValueError
                data = json.loads(p.read_text(encoding="utf-8"))
                if providers.alive(data.get("pid")) is not False:
                    guard.remember(
                        data.get("cwd"),
                        "Claude",
                        data.get("sessionId"),
                        data.get("name"),
                        data.get("statusUpdatedAt")
                        or data.get("updatedAt")
                        or p.stat().st_mtime,
                    )
    except (
        OSError,
        sqlite3.Error,
        ValueError,
        AttributeError,
        RuntimeError,
        TypeError,
    ):
        return lambda _: "Session status unavailable"
    for path, ids in repositories.known().items():
        guard.paths.setdefault(path, set()).update(ids)
    for a in feed.get("agents", []):
        guard.details[a["provider"] + "|" + a["id"]] = (
            a.get("session_name") or a.get("task", ""),
            a.get("updated", 0),
        )
    for owner, tail in sessions.recent():
        for code, at in tail.get("locations", {}).items():
            if now - at < 1800:
                key = "|".join(owner) if isinstance(owner, tuple) else None
                guard.locations.setdefault(code, {})[key] = at
    return guard
