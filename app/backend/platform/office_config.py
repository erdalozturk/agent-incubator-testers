"""User-owned data lives outside the host's versioned plugin cache."""

import json
import os
import secrets
import sys
from pathlib import Path


def data_dir():
    if override := os.getenv("INCUBATOR_DATA_DIR"):
        path = Path(override).expanduser()
        if not path.is_absolute():
            raise ValueError("INCUBATOR_DATA_DIR must be an absolute path")
        return path
    home = Path.home()
    if sys.platform == "win32":
        return (
            Path(os.getenv("LOCALAPPDATA") or home / "AppData/Local") / "AgentIncubator"
        )
    if sys.platform == "darwin":
        return home / "Library/Application Support/AgentIncubator"
    return Path(os.getenv("XDG_DATA_HOME") or home / ".local/share") / "agent-incubator"


DATA = data_dir()
PORT = 8769
HOST = "127.0.0.1"
SOURCES = ("Codex", "Claude")


def provider_home(source, home):
    variable = "CODEX_HOME" if source == "Codex" else "CLAUDE_CONFIG_DIR"
    if custom := os.getenv(variable):
        path = Path(custom).expanduser()
        if path.is_absolute():
            return path
    return home / ("." + source.lower())


from backend.platform.facts import load

OPTIONS = {k: tuple(v) for k, v in load("options").items()}
NAMES = {"name": 40, "catName": 20, "dogName": 20}


def validate(profile):
    fields = {"sources", "cat", "dog", *NAMES, *OPTIONS}
    if not isinstance(profile, dict) or set(profile) != fields:
        raise ValueError("Invalid office fields")
    profile = profile.copy()
    for key, limit in NAMES.items():
        value = profile[key]
        if (
            not isinstance(value, str)
            or not 1 <= len(value.strip()) <= limit
            or not value.isprintable()
        ):
            raise ValueError("Invalid name")
        profile[key] = value.strip()
    for key, values in OPTIONS.items():
        if profile[key] not in values:
            raise ValueError("Unknown option")
    if any(type(profile[key]) is not bool for key in ("cat", "dog")):
        raise ValueError("Invalid pet choice")
    sources = profile["sources"]
    if (
        not isinstance(sources, list)
        or len(sources) > len(SOURCES)
        or any(s not in SOURCES for s in sources)
        or len(set(sources)) != len(sources)
    ):
        raise ValueError("Invalid session sources")
    return profile


def read_profile(path):
    try:
        return validate(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None


def write_json(path, data):
    tmp = path.with_suffix("." + secrets.token_hex(8) + ".tmp")
    try:
        with tmp.open("x", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
