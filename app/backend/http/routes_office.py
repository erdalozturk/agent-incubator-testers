import json
import secrets
import sqlite3
from backend.feed import assembly as feed


def post_updates(self, rec, updates, raw):
    if not updates:
        return self.send_error(404)
    if (self.headers["X-Incubator-Recorder"] != "updates"
            or self.headers.get("Origin") != "http://" + self.headers["Host"]):
        return self.send_error(403)
    try:
        size = int(self.headers.get("Content-Length", 0))
        if not 0 < size <= 512:
            return self.send_error(413)
        data = json.loads(self.rfile.read(size))
    except (ValueError, RecursionError):
        return self.send_error(400)
    if self.server.services and self.server.services.helpers.cleaner.lock.locked():
        return self.send_error(409)
    state = updates.request(data)
    if state is None:
        return self.send_error(409)
    return self.json_reply(state)


def post_stop(self, rec, updates, raw):
    if not hasattr(self.server, "stop_key"):
        return self.send_error(404)
    if updates and updates.snapshot()["phase"] in ("installing", "restarting"):
        return self.send_error(409)
    if not secrets.compare_digest(
        self.headers["X-Incubator-Recorder"], self.server.stop_key
    ):
        return self.send_error(403)
    if self.server.services and not self.server.services.helpers.cleaner.begin_stop():
        return self.send_error(409)
    self.json_reply({"stopping": True})
    self.server.shutdown()
    return


def post_office(self, rec, updates, raw):
    if self.headers["X-Incubator-Recorder"] != "office":
        return self.send_error(403)
    try:
        size = int(self.headers.get("Content-Length", 0))
        if not 0 < size <= 4096:
            return self.send_error(413)
        changes = json.loads(self.rfile.read(size))
        if not isinstance(changes, dict):
            raise ValueError
        return self.office_settings(changes)
    except (ValueError, TypeError, RecursionError):
        return self.send_error(400)
    except (OSError, sqlite3.Error):
        return self.send_error(503)


def get_updates(self, rec, path, query):
    updates = getattr(self.server, "updates", None)
    return self.json_reply(updates.snapshot(startup=query == "startup") if updates else None)


def get_status(self, rec, path, query):
    if not hasattr(self.server, "instance"):
        return self.send_error(404)
    return self.json_reply(
        {"app": "incubator", "instance": self.server.instance}
    )


def get_office(self, rec, path, query):
    return self.office_settings()


def get_agents(self, rec, path, query):
    return self.json_reply(feed.dashboard(rec, self.server.services))
