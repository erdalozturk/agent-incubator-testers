"""Private local snapshots. Only known office stores may enter a new profile."""
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import tempfile
import time
from contextlib import closing
from pathlib import Path

from backend.platform.office_config import read_profile

DATABASES = {
    "workforce.sqlite3": ("employees", "careers"),
    "studio_history.sqlite3": ("sessions", "samples"),
    "office_replay.sqlite3": ("motion", "watch"),
    "accounting.sqlite3": ("usage", "expenses", "rates"),
    ".janitor-bin/history.sqlite3": ("records",),
}
SETTINGS = ("office.json", "legacy-browser.json", "public-prices.json")
FOLDERS = (".janitor-bin", "refresh-requests", "refresh-launches")
ID = re.compile("[0-9a-f]{32}")


def regular(path, directory=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)):
        raise ValueError("Unexpected file type")
    return True


def inventory(root):
    """Derive every path from the disk allowlist, never from a request or manifest."""
    if not regular(root, True):
        raise ValueError("Missing office")
    for name in (*SETTINGS, *DATABASES):
        path = root / name
        if path.parent != root and not regular(path.parent, True):
            continue
        if regular(path):
            yield name
    for folder in FOLDERS:
        if regular(root / folder, True):
            for child in (root / folder).iterdir():
                if ID.fullmatch(child.name) and regular(child):
                    yield folder + "/" + child.name


def footprint(path):
    return sum(p.stat().st_size for p in (path, Path(str(path) + "-wal"))
               if regular(p))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(root, hashes):
    names = set(inventory(root))
    if names != set(hashes) or not read_profile(root / "office.json"):
        raise ValueError("Incomplete snapshot")
    for name in names:
        path = root / name
        if digest(path) != hashes[name]:
            raise ValueError("Changed snapshot")
        if name in DATABASES:
            with closing(sqlite3.connect(path.as_uri() + "?immutable=1", uri=True)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not tables.issuperset(DATABASES[name]) or db.execute(
                    "PRAGMA integrity_check"
                ).fetchall() != [("ok",)]:
                    raise ValueError("Invalid office database")


def backup_database(source, target):
    deadline = time.monotonic() + 180

    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise TimeoutError("Database busy")

    with (closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as live,
          closing(sqlite3.connect(target)) as copy):
        live.backup(copy, pages=256, progress=progress)
        # Leave each snapshot self-contained, even when the live store uses WAL.
        copy.execute("PRAGMA journal_mode=DELETE")


class Backups:
    def __init__(self, profile):
        self.profile = profile.absolute()
        self.folder = self.profile.with_name(self.profile.name + "-backups")

    def manifest(self, ident):
        if not isinstance(ident, str) or not ID.fullmatch(ident):
            raise ValueError("Invalid snapshot")
        root = self.folder / ident
        path = root / "snapshot.json"
        if not (regular(self.folder, True) and regular(root, True) and regular(path)):
            raise ValueError("Missing snapshot")
        data = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("format") != 1
                or type(data.get("created")) is not int or type(data.get("bytes")) is not int
                or not isinstance(data.get("files"), dict)):
            raise ValueError("Invalid snapshot")
        return data

    def catalog(self):
        """Recovery must also work without a readable live profile."""
        snapshots = []
        invalid = 0
        if regular(self.folder, True):
            for child in self.folder.iterdir():
                if not ID.fullmatch(child.name):
                    continue
                try:
                    data = self.manifest(child.name)
                    snapshots.append(dict(id=child.name, created=data["created"], bytes=data["bytes"]))
                except (OSError, ValueError, RecursionError):
                    invalid += 1
        return dict(invalid=invalid, backups=sorted(snapshots, key=lambda b: -b["created"]))

    def preview(self):
        names = list(inventory(self.profile))
        size = sum(footprint(self.profile / n) if n in DATABASES else
                   (self.profile / n).stat().st_size for n in names)
        return dict(folder=self.folder.name, bytes=size, files=len(names),
                    databases=[name for name in DATABASES if name in names], **self.catalog())

    def create(self):
        regular(self.folder, True)
        self.folder.mkdir(mode=0o700, exist_ok=True)
        ident = secrets.token_hex(16)
        with tempfile.TemporaryDirectory(dir=self.folder) as tmp:
            stage = Path(tmp) / "profile"
            stage.mkdir(mode=0o700)
            hashes = {}
            size = 0
            for name in inventory(self.profile):
                source, target = self.profile / name, stage / name
                target.parent.mkdir(mode=0o700, exist_ok=True)
                if name in DATABASES:
                    backup_database(source, target)
                else:
                    shutil.copyfile(source, target)
                size += target.stat().st_size
                hashes[name] = digest(target)
            verify(stage, hashes)
            data = dict(format=1, created=int(time.time()), bytes=size, files=hashes)
            (stage / "snapshot.json").write_text(json.dumps(data), encoding="utf-8")
            stage.rename(self.folder / ident)
        return ident

    def restore(self, ident):
        data = self.manifest(ident)
        source = self.folder / ident
        destination = self.profile.with_name(self.profile.name + "-restored-" + secrets.token_hex(8))
        with tempfile.TemporaryDirectory(dir=self.profile.parent) as tmp:
            stage = Path(tmp) / "profile"
            stage.mkdir(mode=0o700)
            for name in inventory(source):
                target = stage / name
                target.parent.mkdir(mode=0o700, exist_ok=True)
                shutil.copyfile(source / name, target)
            verify(stage, data["files"])
            if os.path.lexists(destination):
                raise FileExistsError()
            stage.rename(destination)
        return destination
