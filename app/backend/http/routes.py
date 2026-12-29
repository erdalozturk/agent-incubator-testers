"""Same-origin HTTP interface to the local office and prebuilt client."""

import gzip
import json
import re
import sqlite3
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit

from backend.sessions import providers
from backend.platform.office_config import HOST
from backend.http import routes_office as office
from backend.http import routes_people as people
from backend.http import routes_janitor as janitor
from backend.http import routes_recording as recording
from backend.http import routes_accounting as accounting
from backend.http import routes_data as data

GET = {
    "/api/office-health": data.get_health,
    "/api/backups": data.get_backups,
    "/api/updates": office.get_updates,
    "/api/status": office.get_status,
    "/api/office": office.get_office,
    "/api/agents": office.get_agents,
    "/api/employee-history": people.get_employee_history,
    "/api/codex-models": people.get_codex_models,
    "/api/accounting": accounting.get_accounting,
    "/api/friendships": people.get_friendships,
    "/api/janitor/cached": janitor.get_cached,
    "/api/janitor/history": janitor.get_history,
    "/api/janitor": janitor.get_janitor,
    "/api/repositories": recording.get_repositories,
    "/api/replay": recording.get_replay,
    "/api/activity": recording.get_activity,
    "/api/studio": recording.get_studio,
}
PATTERNS = (
    (re.compile(r"/api/workforce/[a-z]+-[0-9]+"), people.get_career),
    (re.compile(r"/api/workforce/[a-z]+-[0-9]+/[0-9a-f]{20}"), people.get_assignment),
    (re.compile(r"/api/janitor/preview/[0-9a-f]{24}"), janitor.get_preview),
    (re.compile(r"/api/motion/[0-9]{1,10}"), recording.get_motion),
)
POST = {
    "/api/backups": data.post_backup,
    "/api/updates": office.post_updates,
    "/api/stop": office.post_stop,
    "/api/office": office.post_office,
    "/api/janitor/cleanup": janitor.post_cleanup,
    "/api/workforce": people.post_workforce,
    "/api/employee-history": people.post_history_assignment,
    "/api/accounting": accounting.post_accounting,
    "/api/accounting/export": accounting.post_export,
    "/api/motion": recording.post_motion,
    "/api/friendships": people.post_friendships,
    "/api/fresh": people.post_fresh,
    "/api/handover": people.post_handover,
    "/api/watch": recording.post_watch,
}

DIST = Path(__file__).resolve().parents[2] / "dist"
TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".woff2": "font/woff2",
    ".svg": "image/svg+xml",
    ".html": "text/html; charset=utf-8",
}


class Handler(BaseHTTPRequestHandler):
    def json_reply(self, body):
        payload = json.dumps(body, allow_nan=False, separators=(",", ":")).encode()
        self.reply(payload, "application/json; charset=utf-8")

    def reply(self, payload, content_type):
        self.send_response(200)
        if (
            self.path.startswith("/api/")
            and not content_type.startswith("image/")
            and len(payload) > 8192
            and "gzip" in self.headers.get("Accept-Encoding", "")
        ):
            payload = gzip.compress(payload, compresslevel=2)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; img-src 'self'; font-src 'self'; "
            "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(payload)

    def office_settings(self, changes=None):
        profile = (
            self.server.profile if changes is None else self.server.configure(changes)
        )
        result = {"office": profile, "detected": providers.detected()}
        if changes is None and (keys := self.server.browser_import()):
            result["browserImport"] = keys
        self.json_reply(result)

    def stream_cleanup(self, rec, request):
        # Send progress while keeping one approval and recovery batch. A
        # disconnected viewer must not interrupt an already approved operation.
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        next_update = 0
        last_stage = None

        def send(data):
            self.wfile.write(json.dumps(data, separators=(",", ":")).encode() + b"\n")

        def update(done, total, **details):
            nonlocal next_update, last_stage
            stage = (details.get("repositoryIndex"), details.get("stage"))
            if time.monotonic() < next_update and stage == last_stage and done != total:
                return
            last_stage = stage
            next_update = time.monotonic() + 0.4
            try:
                send({"done": done, "total": total, **details})
            except OSError:
                if isinstance(request, dict) and not request.get("confirm"):
                    raise
                next_update = float("inf")

        try:
            result = self.server.services.helpers.cleanup_request(rec, request, update)
        except (
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
            RecursionError,
            sqlite3.Error,
            OSError,
        ):
            result = {"failed": True}
        try:
            send({"result": result})
        except OSError:
            pass

    def do_POST(self):
        port = self.server.server_port
        rec = getattr(self.server, "recorder", None)
        if (
            self.headers.get("Host") not in (f"{HOST}:{port}", f"localhost:{port}")
            or self.headers.get("Origin", "http://" + self.headers["Host"])
            != "http://" + self.headers["Host"]
            or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
            or self.headers.get("Content-Type") != "application/json"
            or not self.headers.get("X-Incubator-Recorder")
        ):
            return self.send_error(403)
        updates = getattr(self.server, "updates", None)
        route = POST.get(self.path)
        if not route:
            return self.send_error(404)
        if self.path in ("/api/updates", "/api/office", "/api/stop"):
            return route(self, rec, updates, None)
        if not rec:
            return self.send_error(404)
        try:
            size = int(self.headers.get("Content-Length", 0))
            # Each cleanup location is a 24-character opaque ID.
            limit = 1048576
            if self.path == "/api/janitor/cleanup":
                limit = max(limit, 32 * len(self.server.services.helpers.cleaner.targets) + 64)
            if not 0 < size <= limit:
                return self.send_error(413)
            return route(self, rec, updates, self.rfile.read(size))
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            return self.send_error(400)
        except (sqlite3.Error, OSError):
            return self.send_error(503)

    def do_GET(self):
        port = self.server.server_port
        if self.headers.get("Host") not in (f"{HOST}:{port}", f"localhost:{port}"):
            return self.send_error(403)
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            return self.send_error(403)
        try:
            url = urlsplit(self.path)
            self.serve(url.path, url.query)
        except (ValueError, OverflowError):
            self.send_error(400)
        except (OSError, sqlite3.Error):
            self.send_error(503)

    def serve(self, path, query):
        rec = getattr(self.server, "recorder", None)
        if (path.startswith("/api/") and hasattr(self.server, "profile") and not rec
                and path not in {"/api/updates", "/api/status", "/api/office"}):
            return self.send_error(409, "Finish office setup first")
        route = GET.get(path) or next((fn for pattern, fn in PATTERNS if pattern.fullmatch(path)), None)
        if route:
            return route(self, rec, path, query)
        return self.serve_client(path)

    def serve_client(self, path):
        if path == "/":
            file = DIST / "index.html"
        elif path == "/sprout.svg" or re.fullmatch(
            r"/assets/[\w.-]+\.(js|css|woff2|svg)", path
        ):
            file = DIST / path[1:]
        else:
            return self.send_error(404)
        try:
            if not file.resolve().is_relative_to(DIST.resolve()):
                return self.send_error(404)
            payload = file.read_bytes()
        except OSError:
            return self.send_error(404)
        content_type = TYPES[file.suffix]
        self.reply(payload, content_type)

    def log_message(self, *_args):
        pass
