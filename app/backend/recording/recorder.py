"""Own the shared feed. The three background jobs share a cancellation event."""
import threading
import time

from backend.feed import assembly as feed
from backend.app import Services
from backend.recording.node_worker import NodeWorker
from backend.recording.replay_store import Archive
from backend.repositories.watcher import RepositoryWatcher


class Recorder:
    def __init__(self, archive=None, workforce=None, profile=None, *, services=None):
        self.profile = profile
        self.workforce = workforce
        self.archive = archive or Archive()
        self.services = services or Services(self.archive, self.archive.path.parent)
        self.repositories = self.services.repositories
        if profile:
            self.archive.set_pets(profile)
        self.stop = threading.Event()
        self.feed = None
        self.observer = feed.FeedLoop(self)
        self.worker = NodeWorker(self)
        self.watcher = RepositoryWatcher(self)
        self.threads = []

    def start(self):
        for job in (self.observer, self.worker, self.watcher):
            thread = threading.Thread(target=job.run, daemon=True, name=type(job).__name__)
            thread.start()
            self.threads.append(thread)

    def failed(self, area, exception):
        self.archive.error = time.time()
        self.services.log.failure(area, exception)

    def close(self):
        self.stop.set()
        self.watcher.wake.set()
        for thread in reversed(self.threads):
            if thread.name == "NodeWorker":
                thread.join(3)
                if thread.is_alive():
                    self.worker.interrupt()
            thread.join()
        self.services.close()

    def refresh(self, request=None):
        # Publish the same assignment snapshot to every viewer and the worker.
        with self.workforce.lock:
            if request is not None:
                self.workforce.edit(request, self.feed or {"agents": []})
            self.feed = (
                feed.snapshot(self.services, self.workforce, self.profile["sources"])
                if self.profile
                else feed.snapshot(self.services, self.workforce)
            )
            return self.feed

    def configure(self, profile):
        with self.workforce.lock:
            if profile["sources"] != self.profile["sources"]:
                self.feed = None
                self.services.sessions.retain(profile["sources"])
                self.repositories.register([])
                self.watcher.origins = {}
            self.archive.set_pets(profile)
            self.profile = profile
