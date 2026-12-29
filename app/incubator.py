"""Run the Incubator dashboard in the foreground on loopback."""

import argparse
import sqlite3
import time

from backend.http.routes import DIST
from backend.platform.office_config import DATA, HOST, PORT, write_json
from backend.http.server import OfficeServer, office_lock
from backend.setup.updates import Updates, restart


def clear_marker(path):
    # A concurrent status read can briefly block deletion on Windows.
    # Retry while we still hold the profile lock, never after handing it off.
    for attempt in range(21):
        try:
            path.unlink(missing_ok=True)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) != 32 or attempt == 20:
                raise
            time.sleep(0.05)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    if not (DIST / "index.html").is_file():
        parser.error("Missing client build. Run npm ci and npm run build first.")
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with office_lock(), OfficeServer((HOST, args.port)) as server:
            server.updates = Updates(server)
            server.updates.snapshot(startup=True)
            run = DATA / "server.json"
            write_json(
                run,
                dict(
                    port=server.server_port,
                    instance=server.instance,
                    key=server.stop_key,
                ),
            )
            print(
                f"Incubator at http://{HOST}:{server.server_port}/ (Ctrl+C to stop)",
                flush=True,
            )
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                clear_marker(run)
        if server.updates.restart_root:
            restart(server.updates.restart_root, server.server_port)
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.error(f"Office unavailable. Check the port and local office data. {exc}")
