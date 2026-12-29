"""Composition and lifetime of the services belonging to one local office."""
import os

from backend.platform.diagnostics import Diagnostics
from backend.platform.office_config import DATA
from backend.repositories.git import Repositories
from backend.sessions.session_health import SessionIndex
from backend.sessions.refresh_requests import Requests
from backend.janitor.helpers import Helpers
from backend.recording.session_history import SessionHistory
from backend.accounting import Accounting
from backend.platform.backups import Backups


class Services:
    def __init__(self, archive=None, folder=DATA, *, background=True):
        self.log = Diagnostics(folder)
        self.backups = Backups(folder)
        self.repositories = Repositories()
        self.accounting = Accounting(folder / "accounting.sqlite3")
        self.sessions = SessionIndex(archive, background=background, accounting=self.accounting)
        self.history = SessionHistory(usage=self.sessions.usage_window, dated_usage=self.sessions.dated_usage)
        self.refresh_requests = Requests(self.sessions, folder)
        self.helpers = Helpers(self.repositories, self.sessions, folder / ".janitor-bin")

    def close(self):
        self.helpers.close()
        self.sessions.close()
        self.repositories.close()
        self.log.close()


def start(profile):
    from backend.recording.recorder import Recorder
    from backend.recording.replay_store import Archive
    from backend.workforce.employees import Workforce

    archive = Archive()
    services = Services(archive)
    services.accounting.public.online = os.getenv("INCUBATOR_NO_PRICE_CHECK") != "1"
    try:
        recorder = Recorder(archive, Workforce(), profile, services=services)
        recorder.start()
        return recorder
    except Exception as exc:
        services.log.failure("startup", exc)
        services.close()
        raise
