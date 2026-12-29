"""Check the official marketplace independently of office and session data."""

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from backend.platform.office_config import provider_home
from backend.repositories.git import command, git
from backend.setup import marketplace

ROOT = Path(__file__).resolve().parents[2]
REPO = marketplace.REPO
URL = f"https://github.com/{REPO}.git"
MANIFEST = "plugins/incubator/plugin.json"
CHANGELOG = "plugins/incubator/CHANGELOG.md"
CHECK_INTERVAL = 60 * 60
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}")
REQUIRED = (
    "launch.py",
    "incubator.py",
    "backend/platform/backups.py",
    "backend/http/routes_data.py",
    "backend/accounting_export.py",
    "dist/index.html",
    "dist/assets.json",
    "dist/worker/recorder.js",
    "shared/studios.json",
    "shared/decorations.json",
    "shared/roles.json", "shared/options.json", "shared/friendships.json",
    "shared/tools.json", "shared/appearance.json", "shared/refresh-request.json",
    "src/roles.js",
)
ERRORS = (
    zipfile.BadZipFile,
    RecursionError,
    StopIteration,
    OSError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    subprocess.SubprocessError,
    SystemExit,
)


def version(text):
    manifest = json.loads(text)
    number = manifest.get("version")
    if (
        manifest.get("name") != "incubator"
        or not isinstance(number, str)
        or not VERSION.fullmatch(number)
    ):
        raise ValueError("Unrecognized release")
    return number


def newer(candidate, current):
    return tuple(map(int, candidate.split("."))) > tuple(map(int, current.split(".")))


def notes(text, current, target):
    """Accept plain bullets only. Never render remote Markdown or HTML."""
    entries = {}
    bullets = None
    for line in text[:131072].splitlines():
        if line.startswith("#"):
            bullets = None
            number = line.removeprefix("## ").strip()
            if (
                line.startswith("## ")
                and VERSION.fullmatch(number)
                and (not current or newer(number, current))
                and not newer(number, target)
                and number not in entries
            ):
                bullets = entries[number] = []
        elif bullets is not None and line.startswith("- ") and len(bullets) < 12:
            item = line[2:].strip()
            if item and item.isprintable() and len(item) <= 500:
                bullets.append(item)
    ordered = sorted(entries, key=lambda v: tuple(map(int, v.split("."))), reverse=True)
    return [{"version": v, "items": entries[v]} for v in ordered[:64] if entries[v]]


def read_release(read, current):
    found = version(read(MANIFEST))
    changes = []
    if current and newer(found, current):
        try:
            changes = notes(read(CHANGELOG), current, found)
        except ERRORS:
            # A missing changelog must not disable updates.
            pass
    return found, changes


def github_file(path):
    return command(
        "gh",
        "api",
        "--hostname",
        "github.com",
        f"repos/{REPO}/contents/{path}?ref=main",
        "-H",
        "Accept: application/vnd.github.raw+json",
        timeout=10,
    )


def lookup(current=None):
    if shutil.which("gh"):
        try:
            return read_release(github_file, current)
        except (OSError, subprocess.SubprocessError):
            pass
    with tempfile.TemporaryDirectory(prefix="incubator-version-") as tmp:
        git(tmp, "init", "--quiet")
        git(
            tmp,
            "-c",
            "credential.interactive=false",
            "fetch",
            "--quiet",
            "--depth=1",
            "--no-tags",
            "--no-recurse-submodules",
            URL,
            "refs/heads/main",
            timeout=25,
        )
        return read_release(
            lambda path: git(tmp, "show", f"FETCH_HEAD:{path}"), current
        )


def latest():
    return lookup()[0]


def caches():
    return {
        client: (
            provider_home(client.title(), Path.home())
            / "plugins"
            / "cache"
            / marketplace.MARKET
            / "incubator"
        ).resolve()
        for client in ("codex", "claude")
    }


def valid_build(root, target=None):
    for name in ("plugin.json", ".claude-plugin/plugin.json"):
        found = version((root / name).read_text(encoding="utf-8"))
        if target is not None and found != target:
            raise ValueError("Release mismatch")
        target = found
    if not all((root / name).is_file() for name in REQUIRED):
        raise ValueError("Missing files")
    index = (root / "dist/index.html").read_text(encoding="utf-8")
    assets = re.findall(r'(?:src|href)="/(assets/[\w.-]+\.(?:js|css))"', index)
    # index.html only references onboarding. Include lazy dashboard chunks,
    # their stylesheets and fonts, even when setup has not yet run.
    manifest = json.loads((root / "dist/assets.json").read_text(encoding="utf-8"))
    if manifest["index.html"]["file"] not in assets:
        raise ValueError("Dashboard manifest mismatch")
    for chunk in manifest.values():
        assets.extend([chunk["file"], *chunk.get("css", []), *chunk.get("assets", [])])
        for dependency in (*chunk.get("imports", []), *chunk.get("dynamicImports", [])):
            if dependency not in manifest:
                raise ValueError("Missing dashboard chunk")
    if not any(name.endswith(".js") for name in assets) or not all(
        re.fullmatch(r"assets/[\w.-]+\.(?:js|css|woff2|svg)", name)
        and (root / "dist" / name).is_file()
        and (root / "dist" / name).stat().st_size
        for name in set(assets)
    ):
        raise ValueError("Missing dashboard assets")


def installed(client):
    if not marketplace.registered(client, unattended=True):
        return False
    if client == "codex":
        listing = marketplace.command(
            client, "list", "--marketplace", marketplace.MARKET, unattended=True
        )
        return any(
            row.get("name") == "incubator"
            and row.get("installed")
            and row.get("marketplaceName") == marketplace.MARKET
            for row in listing["installed"]
        )
    return any(
        row.get("id") == marketplace.PLUGIN and row.get("scope") == "user"
        for row in marketplace.command(client, "list", unattended=True)
    )


def refresh_clients(root, target):
    locations = caches()
    owner = next(client for client, base in locations.items() if base == root.parent)
    clients = [
        client
        for client, base in locations.items()
        if base.is_dir() and shutil.which(client) and installed(client)
    ]
    if owner not in clients:
        raise ValueError("No registered installation")
    # Update the running client's copy last. Never register a new marketplace
    # or install into a second client that the user has not enrolled.
    for client in sorted(clients, key=lambda name: name == owner):
        marketplace.refresh(client)
        base = locations[client]
        candidate = (base / target).resolve()
        if candidate.parent != base:
            raise ValueError("Unexpected install location")
        valid_build(candidate, target)
    return candidate


class Blocked(Exception):
    """The development checkout cannot safely advance."""


def official(repo):
    return git(repo, "remote", "get-url", "origin").strip() in (
        URL,
        URL.removesuffix(".git"),
        f"git@github.com:{REPO}.git",
    )


def clean_main(repo):
    if (
        not official(repo)
        or git(repo, "rev-parse", "--show-prefix").strip()
        or git(repo, "branch", "--show-current").strip() != "main"
        or git(
            repo,
            "status",
            "--porcelain",
            "--untracked-files=all",
            "--ignore-submodules=none",
        ).strip()
    ):
        raise Blocked()
    for marker in (
        "MERGE_HEAD",
        "CHERRY_PICK_HEAD",
        "REVERT_HEAD",
        "rebase-merge",
        "rebase-apply",
        "sequencer",
        "BISECT_START",
    ):
        if (repo / ".git" / marker).exists():
            raise Blocked()
    return git(repo, "rev-parse", "HEAD").strip()


def advance_checkout(root, target):
    repo = root.parents[1]
    before = clean_main(repo)
    git(
        repo,
        "-c",
        "credential.interactive=false",
        "fetch",
        "--no-tags",
        "--no-recurse-submodules",
        "origin",
        "refs/heads/main",
        timeout=90,
    )
    commit = git(repo, "rev-parse", "--verify", "FETCH_HEAD^{commit}").strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise Blocked()
    try:
        git(repo, "merge-base", "--is-ancestor", before, commit)
    except subprocess.CalledProcessError as exc:
        raise Blocked() from exc
    # The running server serves files directly from this checkout. Stage the
    # exact fetched tree and finish fallible setup before changing any of them.
    with tempfile.TemporaryDirectory(prefix="incubator-stage-") as folder:
        archive = Path(folder).resolve() / "candidate.zip"
        git(repo, "archive", "--format=zip", "-o", str(archive), commit, "plugins/incubator")
        with zipfile.ZipFile(archive) as package:
            package.extractall(folder)
        staged = Path(folder) / "plugins/incubator"
        if version((staged / "plugin.json").read_text(encoding="utf-8")) != target:
            raise Blocked()
        valid_build(staged, target)
        setup(staged)
    if clean_main(repo) != before:
        raise Blocked()
    git(
        repo,
        "merge",
        "--ff-only",
        "--no-autostash",
        "--no-overwrite-ignore",
        commit,
        timeout=90,
    )
    if clean_main(repo) != commit:
        raise Blocked()
    valid_build(root, target)
    return root


def install_mode(root):
    if root.parent in caches().values():
        return "plugin"
    if (
        root.name == "incubator"
        and root.parent.name == "plugins"
        and (root.parents[1] / ".git").is_dir()
    ):
        return "checkout"
    return "manual"


def setup(candidate):
    command(sys.executable, "-B", str(candidate / "launch.py"), "setup", timeout=300)


def prepare_update(root, mode, target):
    if mode == "checkout":
        return advance_checkout(root, target)
    if mode == "plugin":
        candidate = refresh_clients(root, target)
        setup(candidate)
        return candidate
    raise ValueError("Unsupported installation")


def restart(root, port):
    # Called after server_close and after releasing the profile lock.
    # The new launcher checks the port, settings and runtimes, and waits for
    # a fresh instance to answer before exiting.
    for candidate in dict.fromkeys((root, ROOT)):
        try:
            command(
                sys.executable,
                "-B",
                str(candidate / "launch.py"),
                "start",
                "--port",
                str(port),
                timeout=330,
            )
            return
        except ERRORS:
            continue
    raise SystemExit("Could not restart Incubator. Reopen the office from your client.")


class Updates:
    def __init__(self, server, root=ROOT):
        self.server = server
        self.root = root
        self.lock = threading.Lock()
        self.checked = None
        self.changes = []
        self.history = []
        self.token = None
        self.phase = "idle"
        self.target = None
        try:
            self.mode = install_mode(root)
            self.current = version((root / "plugin.json").read_text(encoding="utf-8"))
        except ERRORS:
            self.mode, self.current = "manual", None
        if os.environ.get("INCUBATOR_NO_UPDATE_CHECK") == "1":
            self.mode = "manual"
        if self.current:
            try:
                self.history = notes(
                    (root / "CHANGELOG.md").read_text(encoding="utf-8"),
                    None,
                    self.current,
                )
            except (OSError, ValueError):
                pass
        self.restart_root = None

    def tick(self, interval=CHECK_INTERVAL):
        # The HTTP server owns this clock, including when no tabs are open.
        with self.lock:
            if (
                self.mode != "manual"
                and self.phase not in ("checking", "installing", "restarting")
                and (
                    self.checked is None or time.monotonic() - self.checked >= interval
                )
            ):
                self._begin_check()

    def snapshot(self, *, startup=False):
        if startup:
            self.tick(interval=600)
        with self.lock:
            return self._state()

    def _state(self):
        return {
            "phase": self.phase,
            "mode": self.mode,
            "current": self.current,
            "latest": self.target,
            "changes": self.changes,
            "history": self.history,
            "token": self.token,
            "instance": self.server.instance,
        }

    def request(self, data):
        with self.lock:
            if self.mode == "manual" or self.phase in (
                "checking",
                "installing",
                "restarting",
            ):
                return None
            if data == {"action": "check"}:
                self._begin_check()
            elif (
                self.phase == "available"
                and self.target
                and self.token
                and data
                == {"action": "update", "token": self.token, "version": self.target}
            ):
                self.token = None
                self.phase = "installing"
                threading.Thread(target=self._install, daemon=True).start()
            else:
                return None
            return self._state()

    def _begin_check(self):
        self.phase = "checking"
        self.checked = time.monotonic()
        threading.Thread(target=self._check, daemon=True).start()

    def _check(self):
        try:
            if self.mode == "checkout" and not official(self.root.parents[1]):
                with self.lock:
                    self.mode = "manual"
                    self.phase = "idle"
                return
            found, changes = lookup(self.current)
            if self.mode == "checkout" and newer(found, self.current):
                clean_main(self.root.parents[1])
            with self.lock:
                if newer(found, self.current):
                    if self.target != found or not self.token:
                        self.token = secrets.token_hex(16)
                    if self.target != found or changes:
                        self.changes = changes
                    self.target = found
                    self.phase = "available"
                else:
                    self.target = self.token = None
                    self.changes = []
                    self.phase = "current"
        except Blocked:
            with self.lock:
                self.token = None
                self.phase = "blocked"
        except ERRORS:
            with self.lock:
                self.phase = "available" if self.token else "offline"

    def _install(self):
        try:
            if latest() != self.target:
                with self.lock:
                    self._begin_check()
                return
            candidate = prepare_update(self.root, self.mode, self.target)
            with self.lock:
                self.phase = "restarting"
                self.restart_root = candidate
            self.server.shutdown()
        except Blocked:
            with self.lock:
                self.token = None
                self.phase = "blocked"
        except ERRORS:
            with self.lock:
                self.phase = "failed"
