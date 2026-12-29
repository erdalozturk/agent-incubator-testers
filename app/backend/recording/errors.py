import sqlite3
import subprocess

FAILURES = (
    OSError,
    sqlite3.Error,
    subprocess.SubprocessError,
    ValueError,
    KeyError,
    TypeError,
)
