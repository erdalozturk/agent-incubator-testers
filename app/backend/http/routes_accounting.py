"""Accounting is a same-origin, local-only report and manual ledger."""
import json
from urllib.parse import parse_qs
from backend.accounting_export import export_csv


def post_export(self, rec, updates, raw):
    if (self.headers.get("X-Incubator-Recorder") != "accounting"
            or self.headers.get("Origin") != "http://" + self.headers["Host"]):
        return self.send_error(403)
    if len(raw) > 2048:
        return self.send_error(413)
    payload = export_csv(self.server.services.accounting, json.loads(raw))
    self.reply(payload, "text/csv; charset=utf-8")


def get_accounting(self, rec, path, query):
    if not rec or not getattr(self.server.services, "accounting", None):
        return self.send_error(404)
    params = parse_qs(query)
    days = int(params.get("days", ["7"])[0])
    project = params.get("project", [""])[0]
    owner = rec.workforce.accounting_owners if rec.workforce else None
    return self.json_reply(self.server.services.accounting.report(days, owner=owner, project=project))


def post_accounting(self, rec, updates, raw):
    if self.headers.get("X-Incubator-Recorder") != "accounting":
        return self.send_error(403)
    if len(raw) > 8192 or not getattr(self.server.services, "accounting", None):
        return self.send_error(400)
    data = json.loads(raw)
    if not isinstance(data, dict):
        return self.send_error(400)
    self.server.services.accounting.mutate(data)
    return self.json_reply({"saved": True})
