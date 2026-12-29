"""Ordered, resumable upgrades for SQLite files owned by Incubator."""
import sqlite3
from collections.abc import Callable


def migrate(db: sqlite3.Connection, *steps: Callable[[sqlite3.Connection], None]) -> None:
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not 0 <= version <= len(steps):
        raise sqlite3.DatabaseError("Unsupported office database version")
    # Each step is idempotent, including legacy executescript operations that
    # can commit DDL. Never advance the version before the entire step succeeds.
    for index in range(version, len(steps)):
        with db:
            steps[index](db)
            db.execute(f"PRAGMA user_version={index + 1}")
