import json
import sqlite3
import time
from urllib.parse import parse_qs
from backend.janitor.helpers import DraftTooLong, codex_models, interactive
from backend.workforce.identity import developer_identity
from backend.workforce.employees import DuplicateEmployeeName, session


def post_workforce(self, rec, updates, raw):
    if (
        not rec.workforce
        or self.headers["X-Incubator-Recorder"] != "workforce"
    ):
        return self.send_error(403)
    request = json.loads(raw)
    if not isinstance(request, dict):
        return self.send_error(400)
    try:
        rec.refresh(request)
    except DuplicateEmployeeName:
        return self.send_error(409)
    self.send_response(204)
    self.end_headers()


def post_friendships(self, rec, updates, raw):
    if self.headers["X-Incubator-Recorder"] != "office-cat":
        return self.send_error(403)
    rec.archive.import_bonds(json.loads(raw))
    self.send_response(204)
    self.end_headers()


def get_codex_models(self, rec, path, query):
    self.json_reply({"models": codex_models(), "launch": bool(interactive("Codex"))})


def post_handover(self, rec, updates, raw):
    data = json.loads(raw)
    if (self.headers.get("X-Incubator-Recorder") != "handover"
            or self.headers.get("Origin") != "http://" + self.headers["Host"]
            or not isinstance(data, dict) or set(data) != {"agent", "ref", "action", "confirm"}
            or data["confirm"] is not True):
        return self.send_error(403)
    self.json_reply(self.server.services.refresh_requests.handle(
        rec, data["agent"], data["ref"], data["action"]
    ))


def post_fresh(self, rec, updates, raw):
    request = json.loads(raw)
    if (self.headers.get("X-Incubator-Recorder") != "hr"
            or not isinstance(request, dict) or request.get("confirm") is not True):
        return self.send_error(409)
    options = {}
    if set(request) == {"agent", "confirm", "handoff", "draft"}:
        options["draft"] = request["handoff"], request["draft"]
    elif set(request) == {"agent", "confirm", "model", "effort", "handoff"}:
        options["settings"] = request["model"], request["effort"], request["handoff"]
    elif set(request) != {"agent", "confirm"}:
        return self.send_error(409)
    try:
        if not self.server.services.helpers.launch(rec, request["agent"], **options):
            return self.send_error(409)
    except DraftTooLong:
        return self.send_error(413)
    self.send_response(204)
    self.end_headers()


def get_career(self, rec, path, query):
    if not getattr(rec, "workforce", None):
        return self.send_error(404)
    return self.json_reply(rec.workforce.career(path.rsplit("/", 1)[1]))


def get_employee_history(self, rec, path, query):
    if not getattr(rec, "workforce", None):
        return self.send_error(404)
    params = parse_qs(query)
    window = 3600 * int(params.get("hours", [24])[0])
    if window not in (21600, 86400, 259200, 604800):
        return self.send_error(400)
    feed = rec.feed or {}
    now = feed.get("now", time.time())
    end = min(now, int(params["end"][0])) if "end" in params else now
    if end < window:
        return self.send_error(400)
    recent = [*feed.get("departures", []), *feed.get("agents", [])]
    available, sessions = self.server.services.history.employee_window(end, window, recent)
    for item in sessions:
        item["sid"] = session(item)
    data = rec.workforce.history(end - window, end, (item["sid"] for item in sessions))
    return self.json_reply(dict(**data, start=end - window, end=end, available=available, sessions=sessions))


def post_history_assignment(self, rec, updates, raw):
    if not rec.workforce or self.headers["X-Incubator-Recorder"] != "workforce":
        return self.send_error(403)
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != {"provider", "id", "employee"}:
        return self.send_error(400)
    key = data["provider"], data["id"]
    if (key[0] not in ("Claude", "Codex") or not isinstance(key[1], str) or not 0 < len(key[1]) <= 128
            or (data["employee"] is not None and not isinstance(data["employee"], str))):
        return self.send_error(400)
    with rec.workforce.lock:
        feed = rec.feed or {}
        if any((a["provider"], a["id"]) == key for a in feed.get("agents", [])):
            return self.send_error(409)
        if any((a["provider"], a["id"]) == key and a.get("intern") for a in feed.get("departures", [])):
            return self.send_error(400)
        known = self.server.services.history.session_details(*key)
        if known is None or known.get("intern"):
            return self.send_error(404)
        rec.workforce.map_history(session(data), data["employee"], known["departed_at"])
    self.send_response(204)
    self.end_headers()


def get_assignment(self, rec, path, query):
    if not getattr(rec, "workforce", None):
        return self.send_error(404)
    key, entry = path.split("/")[-2:]
    try:
        data = rec.workforce.assignment(key, entry)
    except KeyError:
        return self.send_error(404)
    except sqlite3.Error:
        return self.send_error(503)
    return self.json_reply(data)


def get_friendships(self, rec, path, query):
    if not rec:
        return self.send_error(404)
    params = parse_qs(query)
    try:
        data = rec.archive.friendships(
            params.get("agent", [None])[0],
            int(params["before"][0]) if "before" in params else None,
            params.get("pet", ["cat"])[0],
        )
    except (ValueError, OverflowError):
        return self.send_error(400)
    except sqlite3.Error:
        return self.send_error(503)
    people = {
        "Studio|" + p["key"]: p
        for p in (getattr(rec, "feed", None) or {}).get("employees", [])
    }
    for event in data["history"]:
        p = people.get(event["agent"])
        event["developer"], event["look"] = (
            (p["name"], p["look"])
            if p
            else developer_identity(*event["agent"].split("|"))
        )
    return self.json_reply(data)
