"""Discover Claude's nested session logs without treating a folder as a live process."""

import hashlib
import json
import re
from functools import lru_cache
from heapq import nlargest

from backend.sessions.titles import session_name
from backend.sessions.discovery import CHILD_LIMIT, CHILD_WINDOW

PROBE = 64 * 1024
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,128}")


def belongs(row, child):
    """A child transcript can include parent context. Accept only its own events."""
    parent, token = child
    return (
        isinstance(row, dict)
        and row.get("isSidechain") is True
        and row.get("sessionId") == parent
        and row.get("agentId") == token
        and row.get("type") in ("assistant", "user")
    )


def child_id(parent, token):
    # A raw agentId is scoped to its parent. Use a provider-safe session key.
    return "sub-" + hashlib.sha256(f"{parent}|{token}".encode()).hexdigest()[:24]


@lru_cache(maxsize=CHILD_LIMIT * 2)
def _verified(path, child, size, modified):
    # Cache only the verified working directory, never the event or message.
    with path.open("rb") as stream:
        for offset in (max(0, size - PROBE), 0):
            stream.seek(offset)
            lines = stream.read(PROBE).splitlines()
            for line in reversed(lines[1:] if offset else lines):
                try:
                    row = json.loads(line)
                    if belongs(row, child):
                        cwd = row.get("cwd")
                        return cwd if isinstance(cwd, str) else ""
                except (ValueError, RecursionError):
                    continue
            if not offset:
                break
    return None


def _metadata(path):
    try:
        meta = path.with_suffix(".meta.json")
        if meta.resolve() != meta or not meta.is_file():
            return "", ""
        with meta.open("rb") as stream:
            item = json.loads(stream.read(PROBE))
        if isinstance(item, dict):
            return session_name(item.get("description")), session_name(item.get("agentType"))[:80]
    except (ValueError, OSError, RecursionError, RuntimeError):
        pass
    return "", ""


def _candidates(root, parents, now):
    for parent, log in parents:
        if not IDENTIFIER.fullmatch(parent):
            continue
        try:
            # Some clients write the parent status before creating its transcript.
            if log is None:
                matches = [d for d in root.iterdir() if (d / parent / "subagents").is_dir()]
                if len(matches) != 1:
                    continue
                project = matches[0]
            else:
                project = log.parent
            folder = project / parent / "subagents"
            if project.parent != root or not folder.is_dir() or folder.resolve() != folder:
                continue
            for path in folder.glob("agent-*.jsonl"):
                token = path.stem[6:]
                if not IDENTIFIER.fullmatch(token):
                    continue
                try:
                    if not path.is_file() or path.is_symlink():
                        continue
                    st = path.stat()
                    if st.st_size and st.st_mtime >= now - CHILD_WINDOW:
                        yield st.st_mtime_ns, path, st.st_size, (parent, token)
                except OSError:
                    continue
        except (OSError, RuntimeError):
            continue


def discover(projects, parents, now):
    if not parents:
        return
    try:
        root = projects.resolve()
    except (OSError, RuntimeError):
        return
    # Prefer the newest verified copy of each parent + agent pair.
    seen = set()
    for modified, path, size, child in nlargest(CHILD_LIMIT * 2, _candidates(root, parents, now)):
        if child in seen:
            continue
        try:
            cwd = _verified(path, child, size, modified)
            if cwd is not None:
                seen.add(child)
                yield child, path, modified / 1e9, cwd, *_metadata(path)
                if len(seen) == CHILD_LIMIT:
                    break
        except OSError:
            continue
