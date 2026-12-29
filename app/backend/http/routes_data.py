"""Local office maintenance. Never return session, project or file contents."""
import json
import sqlite3
import time
from contextlib import closing

from backend.accounting import MAX_ROWS, RETENTION as USAGE
from backend.platform.backups import DATABASES, footprint, regular
from backend.recording.replay_store import DAY
from backend.recording.session_history import RETENTION as HISTORY, MAX_SAMPLES

# Each tuple names the expiring records only. Other tables can persist longer.
WINDOWS = {
    "office_replay.sqlite3": ("motion", "stop", DAY, None),
    "studio_history.sqlite3": ("samples", "at", HISTORY, MAX_SAMPLES),
    "accounting.sqlite3": ("usage", "at", USAGE, MAX_ROWS),
}


def health(services):
    now = time.time()
    root = services.backups.profile
    stores = {}
    last_frame = None
    for name in DATABASES:
        path = root / name
        row = stores[name] = dict(bytes=0, available=False)
        try:
            if path.parent != root and not regular(path.parent, True):
                continue
            if not regular(path):
                continue
            row.update(bytes=footprint(path), available=True)
            if name not in WINDOWS:
                continue
            table, field, seconds, limit = WINDOWS[name]
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.25)) as db:
                count, oldest, latest = db.execute(
                    f"SELECT count(*), min({field}), max({field}) FROM {table}"
                ).fetchone()
            row.update(rows=count, limit=limit, window_days=seconds // DAY,
                       overdue=oldest is not None and oldest < now - seconds - 120)
            if table == "motion":
                last_frame = latest
        except (sqlite3.Error, ValueError, OSError):
            row["error"] = True
    return dict(index=services.sessions.backlog(), stores=stores, last_frame=last_frame,
                frame_age=None if last_frame is None else max(0, int(now - last_frame)),
                accounting_error=services.accounting.failed)


def get_health(self, rec, path, query):
    if not rec:
        return self.send_error(409)
    report = health(self.server.services)
    report["recorder_error"] = time.time() - rec.archive.error < 90
    self.json_reply(report)


def get_backups(self, rec, path, query):
    if not rec:
        return self.send_error(409)
    self.json_reply(self.server.services.backups.preview())


def post_backup(self, rec, updates, raw):
    if (self.headers.get("X-Incubator-Recorder") != "backups"
            or self.headers.get("Origin") != "http://" + self.headers["Host"]):
        return self.send_error(403)
    if len(raw) > 512:
        return self.send_error(413)
    request = json.loads(raw)
    if not isinstance(request, dict) or request.get("confirm") is not True:
        return self.send_error(400)
    services = self.server.services
    cleaner = services.helpers.cleaner
    # Cleanup, stop and update admission already consult this lock. Keep
    # the recovery ledger and its moved files together while copying them.
    if not cleaner.lock.acquire(blocking=False):
        return self.send_error(409)
    try:
        if cleaner.stopping or (updates and updates.snapshot()["phase"] in ("installing", "restarting")):
            return self.send_error(409)
        if request == {"action": "create", "confirm": True}:
            with self.server.lock, services.refresh_requests.lock, services.helpers.lock:
                result = dict(id=services.backups.create())
        elif set(request) == {"action", "confirm", "id"} and request["action"] == "restore":
            result = dict(folder=services.backups.restore(request["id"]).name)
        else:
            return self.send_error(400)
    finally:
        cleaner.lock.release()
    self.json_reply(result)
