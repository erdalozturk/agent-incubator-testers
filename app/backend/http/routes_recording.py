import json


def post_motion(self, rec, updates, raw):
    rec.archive.save(
        raw,
        self.headers["X-Incubator-Recorder"],
        release=self.headers.get("X-Incubator-Release") == "1",
    )
    self.send_response(204)
    self.end_headers()


def post_watch(self, rec, updates, raw):
    params = json.loads(raw)
    if (
        not isinstance(params["enabled"], bool)
        or not isinstance(params["remotes"], list)
        or not rec.watcher.request(params["remotes"], params["enabled"])
    ):
        return self.send_error(400)
    self.send_response(204)
    self.end_headers()


def get_repositories(self, rec, path, query):
    github = self.headers.get("X-Incubator-GitHub", "").split(",")
    report = self.server.services.repositories.snapshot(github)
    if rec:
        if any(github):
            rec.watcher.request(github, None)
        report.update(
            watching=rec.archive.watching(),
            failed=list(rec.watcher.failed),
            recording=True,
        )
    return self.json_reply(report)


def get_motion(self, rec, path, query):
    if not rec:
        return self.send_error(404)
    return self.json_reply(rec.archive.motion(int(path.rsplit("/", 1)[1])))


def get_replay(self, rec, path, query):
    recording = self.server.services.history.replay()
    if rec:
        recording.update(rec.archive.index())
    return self.json_reply(recording)


def get_activity(self, rec, path, query):
    return self.json_reply(self.server.services.sessions.activity_snapshot())


def get_studio(self, rec, path, query):
    return self.json_reply(self.server.services.sessions.studio_snapshot())
