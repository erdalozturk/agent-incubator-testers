import threading
import time

from backend.recording.errors import FAILURES
import json
from datetime import UTC, datetime
from backend.sessions import session_health
from backend.repositories import git as repo
from backend.recording.replay_store import DAY


def commits(folder, remote, projects):
    rows = repo.git(
        folder,
        "log",
        "--all",
        "--since=24 hours ago",
        "--no-show-signature",
        "--format=%H%x00%ct%x00%s",
    )
    result = []
    for row in rows.splitlines():
        parts = row.split("\0", 2)
        if len(parts) != 3 or not parts[1].isdigit():
            continue
        sha, at, subject = parts
        result.append(
            {
                "id": "commit:" + remote + ":" + sha,
                "kind": "commit",
                "at": int(at),
                "repo": remote,
                "projects": projects,
                "ref": sha[:8],
                "title": subject[:140],
                "action": "Committed",
            }
        )
    return result


def pull_events(remote, projects):
    cutoff = datetime.fromtimestamp(time.time() - DAY, tz=UTC).date().isoformat()
    # Filter reviews inside gh so review bodies never reach the recorder.
    rows = json.loads(
        repo.command(
            "gh",
            "pr",
            "list",
            "--repo",
            "github.com/" + remote,
            "--state",
            "all",
            "--search",
            "updated:>=" + cutoff,
            "--limit",
            "100",
            "--json",
            "number,title,createdAt,mergedAt,closedAt,reviews,headRefName,headRefOid",
            "--jq",
            "map(.reviews |= map({state,submittedAt}))",
        )
    )
    events = []
    for p in rows:
        number = int(p["number"])
        actions = [("Opened", p["createdAt"])]
        if p.get("mergedAt"):
            actions.append(("Merged", p["mergedAt"]))
        elif p.get("closedAt"):
            actions.append(("Closed", p["closedAt"]))
        for review in p.get("reviews", []):
            label = {
                "APPROVED": "Approved",
                "CHANGES_REQUESTED": "Changes requested",
                "COMMENTED": "Reviewed",
            }.get(review.get("state"))
            if label and review.get("submittedAt"):
                actions.append((label, review["submittedAt"]))
        for action, stamp in actions:
            at = session_health.ts(stamp)
            events.append(
                {
                    "id": f"pr:{remote}:{number}:{action}:{stamp}",
                    "kind": "pr",
                    "at": at,
                    "repo": remote,
                    "projects": projects,
                    "ref": f"#{number}",
                    "title": p["title"][:140],
                    "action": action,
                    "branch": p.get("headRefName"),
                    "head": p.get("headRefOid"),
                }
            )
    return events


class RepositoryWatcher:
    def __init__(self, owner):
        self.owner = owner
        self.stop = owner.stop
        self.wake = threading.Event()
        self.origins = {}
        self.failed = set()
        self.requested = set()
        self.lock = threading.Lock()

    def scan_git(self):
        feed = self.owner.feed
        if not feed:
            return
        by_agent = {a["provider"] + "|" + a["id"]: a["project"] for a in feed["agents"]}
        roots = self.owner.repositories.known()
        groups = {}
        for folder, ids in roots.items():
            if self.stop.is_set():
                return
            root = repo.discover(folder)
            if root is None:
                continue
            groups.setdefault(root, set()).update(
                by_agent[i] for i in ids if i in by_agent
            )
        origins = {}
        work = {}
        for folder, projects in groups.items():
            if self.stop.is_set():
                return
            try:
                remote = repo.origin(folder)
                # Linked worktrees share refs. Scan them once.
                common = repo.git(
                    folder, "rev-parse", "--path-format=absolute", "--git-common-dir"
                ).strip()
                _, _, names = work.setdefault(common, (folder, remote, set()))
                names.update(projects)
                if remote:
                    origins.setdefault(remote, set()).update(projects)
            except FAILURES:
                continue
        if not self.owner.feed or self.owner.feed.get("sources") != feed.get("sources"):
            return
        self.origins = origins
        for folder, remote, names in work.values():
            if self.stop.is_set():
                return
            try:
                self.owner.archive.changes(
                    commits(folder, remote or folder.name, sorted(names))
                )
            except FAILURES:
                continue

    def request(self, remotes, enabled):
        allowed = set(self.origins)
        if enabled is False:
            allowed.update(self.owner.archive.watching())
        names = set(remotes) & allowed
        if enabled is not None:
            self.owner.archive.watch(names, enabled, self.origins)
        with self.lock:
            if enabled is False:
                self.requested.difference_update(names)
            else:
                self.requested.update(names)
        if names:
            self.wake.set()
        return bool(names)

    def run(self):
        next_local = 0
        checked = {}
        while not self.stop.is_set():
            try:
                now = time.time()
                if self.owner.feed and now >= next_local:
                    self.scan_git()
                    next_local = now + 60
                with self.lock:
                    requested, self.requested = self.requested, set()
                watch = self.owner.archive.subscriptions()
                for remote in requested | watch.keys():
                    if self.stop.is_set():
                        return
                    if not repo.ORIGIN.fullmatch(
                        "https://github.com/" + remote
                    ) or now - checked.get(remote, 0) < (
                        120 if remote in watch else 75
                    ):
                        continue
                    checked[remote] = now
                    try:
                        self.owner.archive.changes(
                            pull_events(
                                remote,
                                sorted(self.origins.get(remote, watch.get(remote, []))),
                            )
                        )
                        self.failed.discard(remote)
                    except FAILURES:
                        self.failed.add(remote)
            except FAILURES as exc:
                self.owner.failed(type(self).__name__, exc)
            self.wake.wait(3)
            self.wake.clear()
