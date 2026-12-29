"""Install or refresh only this repository, using each client's public CLI."""

import json
import os
import shutil
import subprocess

REPO = "erdalozturk/agent-incubator"
MARKET = "agent-incubator"
PLUGIN = "incubator@agent-incubator"


def command(client, *args, unattended=False):
    # CreateProcess does not expand PATHEXT for npm's Windows command shims.
    executable = shutil.which(client)
    if not executable:
        raise SystemExit(f"Cannot find {client} on PATH.")
    try:
        result = subprocess.run(
            [executable, "plugin", *args, "--json"],
            stdin=subprocess.DEVNULL if unattended else None,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if unattended else 0,
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never",
                     GH_PROMPT_DISABLED="1") if unattended else None,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=210,
            check=True,
        )
        # Some clients print a progress line before their final JSON object.
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError:
            return json.loads(result.stdout.strip().splitlines()[-1])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as exc:
        raise SystemExit(
            f"{client} plugin {' '.join(args)} failed. Check the client version, "
            f"GitHub access to {REPO} and any approval requested by the client. "
            "Retry the installer after resolving it."
        ) from exc


def registered(client, **options):
    listing = command(client, "marketplace", "list", **options)
    markets = listing["marketplaces"] if client == "codex" else listing
    for entry in markets:
        if entry.get("name") != MARKET:
            continue
        if client == "codex":
            source = entry.get("marketplaceSource", {}).get("source")
        else:
            source = (
                entry.get("repo")
                if entry.get("source") == "github"
                else entry.get("url")
            )
        if source not in (
            REPO,
            f"https://github.com/{REPO}",
            f"https://github.com/{REPO}.git",
            f"git@github.com:{REPO}.git",
        ):
            raise SystemExit(
                f"{client} already has another marketplace named {MARKET}. It was left unchanged."
            )
        return True
    return False


def install(selection):
    clients = ["codex", "claude"] if selection in ("auto", "both") else [selection]
    found = [name for name in clients if shutil.which(name)]
    if not found or (selection != "auto" and found != clients):
        missing = " and ".join(name for name in clients if name not in found)
        raise SystemExit(
            f"Install {missing} or select an available client, then retry."
        )
    if not shutil.which("git"):
        raise SystemExit("Git is required for GitHub marketplace installation.")
    for client in found:
        print(f"Installing {PLUGIN} in {client}...", flush=True)
        if registered(client):
            command(
                client,
                "marketplace",
                "upgrade" if client == "codex" else "update",
                MARKET,
            )
        else:
            command(client, "marketplace", "add", REPO)
        if client == "codex":
            command(client, "add", PLUGIN)
        else:
            installed = any(
                p.get("id") == PLUGIN and p.get("scope") == "user"
                for p in command(client, "list")
            )
            command(
                client, "update" if installed else "install", PLUGIN, "--scope", "user"
            )
        print(f"{client} is ready. Start a new session to load Incubator.", flush=True)


def refresh(client):
    """Only refresh an existing, source-checked installation."""
    command(client, "marketplace", "upgrade" if client == "codex" else "update",
            MARKET, unattended=True)
    if client == "codex":
        command(client, "add", PLUGIN, unattended=True)
    else:
        command(client, "update", PLUGIN, "--scope", "user", unattended=True)
