import threading
import time

from backend.recording.errors import FAILURES
import json
import subprocess
from pathlib import Path

WORKER = Path(__file__).resolve().parents[2] / "dist" / "worker" / "recorder.js"


class NodeWorker:
    def __init__(self, owner):
        self.owner = owner
        self.stop = owner.stop
        self.process = None

    def interrupt(self):
        process = self.process
        if process and process.poll() is None:
            process.kill()

    def read_frames(self, process):
        for line in process.stdout:
            try:
                self.owner.archive.save(line)
            except FAILURES as exc:
                self.owner.failed(type(self).__name__, exc)

    def run(self):
        while not self.stop.is_set():
            process = None
            try:
                process = subprocess.Popen(
                    ["node", str(WORKER)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self.process = process
                reader = threading.Thread(
                    target=self.read_frames, args=(process,), daemon=True
                )
                reader.start()
                last = None
                scores = None
                while not self.stop.is_set():
                    feed = self.owner.feed
                    if feed and time.time() - feed["now"] < 24:
                        studio = self.owner.services.sessions.studio_snapshot()
                        msg = {
                            "staffLooks": feed.get("staffLooks", {}),
                            "events": studio["current"],
                            "links": [l for l in studio["links"] if l["visit"]],
                        }
                        if self.owner.profile:
                            msg["office"] = {
                                k: self.owner.profile[k] for k in ("cat", "dog", "layout")
                            }
                        pair = self.owner.archive.pet_bond()
                        current = (
                            self.owner.archive.scores(), self.owner.archive.scores("dog"),
                            {"score": pair["score"], "count": pair["count"]},
                        )
                        if current != scores:
                            scores = current
                            msg["scores"], msg["dogScores"], msg["petBond"] = scores
                        if feed is not last:
                            msg["social"] = self.owner.archive.social(feed.get("employees", []))
                            # Saved profile details are not animation inputs.
                            msg["employees"] = [
                                {k: v for k, v in p.items() if k != "last"}
                                for p in feed.get("employees", [])
                            ]
                            msg["feed"] = [
                                {
                                    k: a[k]
                                    for k in (
                                        "id",
                                        "project",
                                        "look",
                                        "developer",
                                        "intern",
                                        "mentorId",
                                        "employee",
                                        "scheduled",
                                        "desk",
                                        "role",
                                        "task",
                                        "provider",
                                        "state",
                                        "health",
                                    )
                                    if k in a
                                }
                                for a in feed["agents"]
                            ]
                            last = feed
                        process.stdin.write(
                            json.dumps(msg, allow_nan=False).encode() + b"\n"
                        )
                        process.stdin.flush()
                    self.stop.wait(1)
            except FAILURES as exc:
                self.owner.failed(type(self).__name__, exc)
            finally:
                if process:
                    try:
                        process.stdin.close()
                    except OSError:
                        pass
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    reader.join()
                    self.process = None
                    process.stdout.close()
            self.stop.wait(10)
