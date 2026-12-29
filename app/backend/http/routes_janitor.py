import json
from backend.janitor import cleanup


def post_cleanup(self, rec, updates, raw):
    if updates and updates.snapshot()["phase"] in ("installing", "restarting"):
        return self.send_error(409)
    if self.headers.get("X-Incubator-Recorder") != "janitor":
        return self.send_error(403)
    request = json.loads(raw)
    if self.headers.get("Accept") == "application/x-ndjson":
        return self.stream_cleanup(rec, request)
    return self.json_reply(self.server.services.helpers.cleanup_request(rec, request))


def get_preview(self, rec, path, query):
    if not rec:
        return self.send_error(404)
    try:
        payload, content_type = self.server.services.helpers.cleaner.image(
            path.rsplit("/", 1)[1], query == "large"
        )
    except (
        cleanup.Blocked,
        OSError,
        ValueError,
        SyntaxError,
        KeyError,
        OverflowError,
    ):
        return self.send_error(404)
    return self.reply(payload, content_type)


def get_cached(self, rec, path, query):
    if not rec:
        return self.send_error(404)
    report = self.server.services.helpers.cached_report(query)
    return self.json_reply(report)


def get_history(self, rec, path, query):
    if not rec:
        return self.send_error(404)
    data = self.server.services.helpers.history() if query == "recent" else self.server.services.helpers.cleaner.history()
    return self.json_reply(data)


def get_janitor(self, rec, path, query):
    if not rec:
        return self.send_error(404)
    report = self.server.services.helpers.housekeeping(rec, query == "refresh")
    return self.json_reply(report)
