"""Local project reports and operator-confirmed actions."""

import json
import os
import re
import subprocess
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urlencode

from backend.janitor import cleanup
from backend.janitor import scan as janitor
from backend.janitor.checkout_guard import checkout_guard
from backend.platform.office_config import DATA, provider_home


def executable(name):
    # Resolve from explicit absolute installation directories, never a project cwd.
    if os.name != "nt":
        return None
    for part in os.get_exec_path():
        folder = Path(part)
        if (
            not folder.is_absolute()
            or str(folder).startswith("\\\\")
            or folder == Path.cwd()
        ):
            continue
        path = folder / name
        if path.is_file():
            return str(path)
    return None


def interactive(provider):
    name = {"Claude": "claude", "Codex": "codex"}.get(provider)
    if not name:
        return None
    pwsh = executable("pwsh.exe")
    script = executable(name + ".ps1")
    if pwsh and script:
        return [pwsh, "-NoProfile", "-NoLogo", "-File", script]
    binary = executable(name + ".exe")
    return [binary] if binary else None


def codex_models():
    """Only expose selectable CLI names and the effort levels used by Manager."""
    path = provider_home("Codex", Path.home()) / "models_cache.json"
    try:
        with path.open("rb") as cache:
            data = json.loads(cache.read(4 * 1024 * 1024))
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        return {}
    models = {}
    for row in data["models"]:
        if not isinstance(row, dict) or row.get("visibility") != "list":
            continue
        slug = row.get("slug")
        levels = row.get("supported_reasoning_levels")
        if not isinstance(slug, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}", slug):
            continue
        if not isinstance(levels, list):
            continue
        efforts = [e for e in ("low", "medium", "high")
                   if any(isinstance(v, dict) and v.get("effort") == e for v in levels)]
        if efforts:
            priority = row.get("priority")
            models[slug] = (priority if type(priority) is int else 9999, efforts)
    return {key: models[key][1] for key in sorted(models, key=lambda k: models[k][0])}


class DraftTooLong(ValueError):
    pass


def desktop_draft(provider, root, ref, brief):
    # Use only new-chat routes. These pass a draft, without submitting a turn.
    if (not isinstance(brief, str) or "\x00" in brief or not brief.startswith("Continue in ")
            or not brief.endswith(f"\n\n[Incubator handoff {ref}]")
            or len(re.findall(r"(?m)^\[Incubator handoff [0-9a-f]{32}\]\r?$", brief)) != 1):
        return None
    if provider == "Codex":
        base, params = "codex://threads/new", {"path": str(root), "prompt": brief}
    elif provider == "Claude":
        base, params = "claude://code/new", {"folder": str(root), "q": brief}
        # Claude Desktop clips draft text at 14,336 UTF-16 code units.
        if len(brief.encode("utf-16-le")) > 2 * 14336:
            raise DraftTooLong
    else:
        return None
    url = base + "?" + urlencode(params, quote_via=quote)
    # Leave room in the Windows activation command for the app path and flags.
    if len(url) > 30000:
        raise DraftTooLong
    return url


def open_desktop(url):
    if os.name != "nt":
        raise OSError("Desktop activation unavailable")
    import winreg

    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, url.partition(":")[0]) as key:
        winreg.QueryValueEx(key, "URL Protocol")
    os.startfile(url)


class Helpers:
    def __init__(self, repositories, sessions, folder=DATA / ".janitor-bin"):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="janitor")
        self.lock = threading.Lock()
        self.job = None
        self.last = 0
        self.recent = deque(maxlen=12)
        self.launched = {}
        self.receipts = folder.parent / "refresh-launches"
        self.cleaner = cleanup.Service(folder, lambda feed: checkout_guard(feed, repositories, sessions))
        self.repositories = repositories

    def scan(self, roots, merges, rec):
        targets = {}
        cache_roots = {}
        report = janitor.report(
            roots,
            merges,
            targets,
            session_guard=self.cleaner.session_guard(rec.feed)
            if self.cleaner.session_guard
            else None,
            cache_roots=cache_roots,
        )
        self.cleaner.publish(targets, cache_roots)
        return report

    def _result(self):
        # Caller holds self.lock. A cache read must never start or wait for a self.scan.
        if self.job is None:
            return {"empty": True}
        if not self.job.done():
            return {"pending": True}
        try:
            return self.job.result()
        except (OSError, ValueError, subprocess.SubprocessError):
            return {"error": True}

    def cached_report(self, known):
        with self.lock:
            result = self._result()
            if "at" in result and known == str(result["at"]):
                return {"unchanged": True}
            return result

    def housekeeping(self, rec, refresh=False):
        feed = rec.feed
        if feed is None:
            return {"pending": True}
        projects = {a["provider"] + "|" + a["id"]: a["project"] for a in feed["agents"]}
        with self.repositories.lock:
            roots = [
                (root, tuple(sorted({projects[i] for i in ids if i in projects})))
                for root, ids in self.repositories.roots.items()
                if any(i in projects for i in ids)
            ]
        with self.lock:
            now = time.monotonic()
            if self.job is None or (self.job.done() and now - self.last >= (2 if refresh else 300)):
                self.last = now
                self.job = self.pool.submit(self.scan, roots, rec.archive.merged_heads(), rec)
            return self._result()

    def history(self):
        batches = self.cleaner.history()
        with self.lock:
            return {"batches": batches, "recent": list(self.recent)}

    def cleanup_request(self, rec, request, progress=None):
        result = self.cleaner.request(rec, request, progress)
        if request.get("confirm") is True and result.get("changed"):
            action = next(k for k in ("plan", "undo", "purge", "purgeLfs") if k in request)
            receipt = {
                "at": time.time(),
                "action": action,
                "changed": result["changed"],
                "skipped": sum(bool(row.get("error")) for row in result["rows"]),
            }
            # Only final deletion results count. Preview sizes and moves to
            # Recovery do not measure released allocation.
            if action in ("purge", "purgeLfs") and "reclaim" in result:
                receipt["reclaim"] = result["reclaim"]
            with self.lock:
                self.recent.appendleft(receipt)
                if action in ("plan", "undo"):
                    self.job = None
        return result

    def launch(self, rec, key, *, settings=None, draft=None):
        # Resolve the project locally. Drafts never become terminal arguments.
        feed = rec.feed
        if not feed or time.time() - feed["now"] > 30 or not isinstance(key, str):
            return False
        person = next(
            (a for a in feed["agents"] if a["provider"] + "|" + a["id"] == key), None
        )
        if not person or person.get("intern"):
            return False
        with self.repositories.lock:
            paths = [root for root, ids in self.repositories.roots.items() if key in ids]
        if len(paths) != 1 or not paths[0].is_dir():
            return False
        receipt = None
        url = None
        if draft is not None or settings is not None:
            ref = draft[0] if draft is not None else settings[2]
            if not isinstance(ref, str) or not re.fullmatch(r"[a-f0-9]{32}", ref):
                return False
            receipt = self.receipts / ref
        if draft is not None:
            if settings is not None:
                return False
            url = desktop_draft(person["provider"], paths[0], ref, draft[1])
            if not url:
                return False
        else:
            cmd = interactive(person["provider"])
            if not cmd:
                return False
            if settings is not None:
                model, effort, _ = settings
                if (person["provider"] != "Codex" or not isinstance(model, str)
                        or effort not in codex_models().get(model, ())):
                    return False
                cmd = [*cmd, "--model", model, "-c", "model_reasoning_effort=" + effort]
        with self.lock:
            now = time.monotonic()
            if now - self.launched.get(key, -60) < 15:
                return False
            # Claim the handoff before spawning, even across reloads or lost responses.
            if receipt:
                self.receipts.mkdir(parents=True, exist_ok=True)
                try:
                    receipt.touch(exist_ok=False)
                except FileExistsError:
                    return False
            try:
                if url:
                    open_desktop(url)
                else:
                    subprocess.Popen(
                        cmd, cwd=paths[0], shell=False, creationflags=subprocess.CREATE_NEW_CONSOLE
                    )
            except OSError:
                if receipt:
                    receipt.unlink(missing_ok=True)
                return False
            self.launched[key] = now
        return True

    def close(self):
        self.pool.shutdown(cancel_futures=True)
