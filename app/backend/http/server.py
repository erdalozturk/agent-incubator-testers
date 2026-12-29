"""Own one local profile and its recorder lifecycle."""

import json
import os
import secrets
import threading
from contextlib import contextmanager
from http.server import ThreadingHTTPServer

from backend.http.routes import Handler
from backend.platform.office_config import DATA, read_profile, validate, write_json
from backend import app


class ProfileLocked(OSError):
    pass


class ListenError(OSError):
    pass


@contextmanager
def office_lock():
    """Keep concurrent launches from writing two recordings to one profile."""
    with (DATA / "office.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ProfileLocked("This office is already in use or cannot be locked.") from exc
        yield


class OfficeServer(ThreadingHTTPServer):
    """One office per local account. A new install starts without a recorder."""

    def server_bind(self):
        try:
            super().server_bind()
        except OSError as exc:
            raise ListenError(f"Cannot listen on port {self.server_address[1]}.") from exc

    def __init__(self, address):
        self.settings = DATA / "office.json"
        self.legacy_settings = DATA / "legacy-browser.json"
        self.lock = threading.Lock()
        self.profile = read_profile(self.settings)
        self.recorder = None
        self.services = None
        self.instance = secrets.token_hex(16)
        self.stop_key = secrets.token_hex(32)
        super().__init__(address, Handler)
        try:
            if self.profile:
                self.start_recorder(self.profile)
        except Exception:
            self.server_close()
            raise

    def service_actions(self):
        super().service_actions()
        if updates := getattr(self, "updates", None):
            updates.tick()

    def start_recorder(self, profile):
        self.recorder = app.start(profile)
        self.services = self.recorder.services

    def browser_import(self):
        """Only a migrated standalone profile opts into importing old browser preferences."""
        if self.profile and self.legacy_settings.is_file():
            keys = json.loads(self.legacy_settings.read_text(encoding="utf-8"))
            if isinstance(keys, dict) and set(keys) == {"cat", "dog"} and all(
                isinstance(key, str) and key.isascii() and key.isalpha() for key in keys.values()
            ):
                return keys
        return None

    def configure(self, changes):
        with self.lock:
            if not isinstance(changes, dict):
                raise ValueError
            profile = validate({**(self.profile or {}), **changes})
            write_json(self.settings, profile)
            self.legacy_settings.unlink(missing_ok=True)
            if self.recorder is None:
                self.start_recorder(profile)
            else:
                self.recorder.configure(profile)
            self.profile = profile
            return profile

    def server_close(self):
        if self.recorder:
            self.recorder.close()
            self.recorder = None
        super().server_close()
