"""Start, reuse or stop the local Incubator dashboard from either client."""

import argparse
import json
import os
import subprocess
import sys
import time
import webbrowser
from http.client import HTTPConnection, HTTPException
from pathlib import Path

from backend.platform.office_config import DATA, HOST, PORT, read_profile
from backend.platform.diagnostics import StartupFailure
from backend.setup.runtime import prepare

ROOT = Path(__file__).resolve().parent


def running():
    try:
        info = json.loads((DATA / "server.json").read_text(encoding="utf-8"))
        conn = HTTPConnection(HOST, int(info["port"]), timeout=1)
        try:
            conn.request("GET", "/api/status")
            response = conn.getresponse()
            if response.status == 200 and json.loads(response.read(512)) == {
                "app": "incubator",
                "instance": info["instance"],
            }:
                return info
        finally:
            conn.close()
    except (OSError, ValueError, TypeError, KeyError, OverflowError, HTTPException):
        pass
    return None


def check_build():
    from backend.setup.updates import ERRORS, valid_build

    try:
        valid_build(ROOT)
    except ERRORS:
        raise SystemExit(
            "Incomplete office build. Reinstall the plugin or run npm run build from the repository root."
        ) from None


def start(port):
    check_build()
    try:
        read_profile(DATA / "office.json")
    except (ValueError, OSError):
        raise SystemExit(
            "Cannot read office.json. Check or restore your local settings before starting."
        )
    prepare()
    # Windows keeps a process's working directory open. Keep both the
    # server and its recorder out of the versioned client cache during upgrades.
    try:
        DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError:
        raise SystemExit("Cannot create the office profile. Check folder permissions and free space.") from None
    deadline = time.monotonic() + 30
    retry = 0.5
    while True:
        try:
            process = spawn(port)
        except OSError as exc:
            raise SystemExit(f"Cannot launch the office process (system error {exc.errno}).") from None
        while process.poll() is None:
            if info := running():
                return info
            if time.monotonic() >= deadline:
                raise SystemExit(
                    "Startup is taking longer than expected. Wait a minute and run Start again."
                )
            time.sleep(0.1)
        if info := running():
            return info
        code = process.returncode
        # Older releases can report Stop before the recorder releases its lock.
        # Retry only that failure, never a database error or a port collision.
        if code != StartupFailure.PROFILE or time.monotonic() + retry >= deadline:
            break
        if retry == 0.5:
            print("Waiting for the previous office to close...", flush=True)
        time.sleep(retry)
        retry = min(3, retry * 2)
        if info := running():
            return info

    messages = {
        StartupFailure.PROFILE: "Office profile is locked. Stop the previous office or restart the computer.",
        StartupFailure.LISTEN: (
            f"Cannot listen on port {port}. Another app may be using it or the system may have reserved it."
        ),
        StartupFailure.DATABASE: (
            "Cannot open the office database. Keep your profile and backups. Check free space and file access."
        ),
        StartupFailure.STORAGE: "Cannot access local office files. Check free space and folder permissions.",
        StartupFailure.SETTINGS: "Cannot load office data. Keep your profile and check your settings or backups.",
    }
    raise SystemExit(messages.get(code, f"Office startup failed (exit code {code}). Please report this code."))


def spawn(port):
    return subprocess.Popen(
        [sys.executable, "-B", str(ROOT / "incubator.py"), "--port", str(port), "--background"],
        cwd=DATA,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=os.name != "nt",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
    )


def stop(info):
    conn = HTTPConnection(HOST, info["port"], timeout=3)
    try:
        conn.request(
            "POST",
            "/api/stop",
            b"{}",
            {
                "Content-Type": "application/json",
                "X-Incubator-Recorder": info["key"],
            },
        )
        if conn.getresponse().status != 200:
            raise SystemExit("Stop declined. Check the running installation.")
    finally:
        conn.close()
    for _ in range(300):
        if not (DATA / "server.json").exists():
            print("Incubator stopped.")
            return
        time.sleep(0.1)
    raise SystemExit("Stop requested. The office is still closing. Wait before starting again.")


def restore():
    import sqlite3
    from backend.platform.backups import Backups

    copies = Backups(DATA)
    try:
        catalog = copies.catalog()
        if catalog["invalid"]:
            print(f"Skipping {catalog['invalid']} unreadable backup(s).")
        items = catalog["backups"]
        if not items:
            raise SystemExit(f"No readable backups in {copies.folder}")
        for i, item in enumerate(items, 1):
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(item["created"]))
            print(f"{i}. {when}  {item['bytes']:,} bytes  {item['id'][:8]}")
        choice = input("Restore to a new folder (number, or Enter to cancel)? ").strip()
        if not choice:
            return
        if not choice.isdecimal() or not 1 <= int(choice) <= len(items):
            raise SystemExit("Invalid backup number.")
        destination = copies.restore(items[int(choice) - 1]["id"])
    except EOFError:
        return
    except (OSError, ValueError, OverflowError, RecursionError, sqlite3.Error):
        raise SystemExit("Restore failed. Check the backup, free space and permissions.") from None
    print(f"Verified copy saved in {destination}")
    print("Set INCUBATOR_DATA_DIR to that path and start on an unused port to check it.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        nargs="?",
        default="open",
        choices=["open", "start", "status", "stop", "restore", "install", "setup"],
    )
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument(
        "--client", choices=["auto", "both", "codex", "claude"], default="auto"
    )
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("Run office.ps1 or office.sh to set up Python 3.11 or later.")
    if not 0 <= args.port <= 65535:
        parser.error("Choose a port between 0 and 65535.")
    if args.action == "restore":
        return restore()
    if args.action in ("setup", "install"):
        check_build()
        prepare()
        print("Incubator runtimes ready.", flush=True)
        if args.action == "install":
            from backend.setup.marketplace import install

            install(args.client)
        return
    info = running()
    if args.action in ("stop", "status") and not info:
        print("Incubator is stopped.")
        return
    if args.action == "stop":
        return stop(info)
    info = info or start(args.port)
    url = f"http://{HOST}:{info['port']}/"
    print(url)
    if args.action == "open":
        webbrowser.open(url)


if __name__ == "__main__":
    main()
