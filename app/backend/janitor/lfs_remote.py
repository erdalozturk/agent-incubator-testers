"""Read-only GitHub LFS Batch checks. Never persist credentials or download URLs."""

import base64
import http.client
import json
import subprocess
import time
from datetime import datetime
from urllib.parse import urlsplit

from backend.repositories import git as repo

MIME = "application/vnd.git-lfs+json"
BATCH = 100
ERRORS = (
    OSError,
    subprocess.SubprocessError,
    http.client.HTTPException,
    ValueError,
    RecursionError,
    OverflowError,
)


def endpoint(source):
    root, _, expected = source
    name = repo.origin(root)
    if not name or name != expected:
        return None
    # Use the same trusted GitHub origins as the Git view. Never send an
    # authorization header to a URL supplied by a repository or redirect.
    url = f"https://github.com/{name}.git/info/lfs"
    endpoints = [
        line.split("=", 1)[1].split(" ", 1)[0]
        for line in repo.git(root, "lfs", "env").splitlines()
        if line.startswith(("Endpoint=", "Endpoint (origin)="))
    ]
    if not endpoints or any(value.rstrip("/") != url for value in endpoints):
        return None
    return url


def credentials(url):
    # Use noninteractive helpers from the server, not commands in a scanned
    # repository's local credential configuration. Never put tokens in argv.
    try:
        raw = repo.command(
            "git",
            "-c",
            "credential.interactive=false",
            "credential",
            "fill",
            input_bytes=("url=" + url + "\n\n").encode(),
        )
        saved = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
        if saved.get("username") and saved.get("password"):
            yield saved["username"], saved["password"]
    except ERRORS:
        pass
    try:
        token = repo.command("gh", "auth", "token", "--hostname", "github.com").strip()
        if token:
            yield "x-access-token", token
    except ERRORS:
        pass
    yield None


def request(url, objects, auth):
    headers = {
        "Accept": MIME,
        "Content-Type": MIME,
        "User-Agent": "Incubator-Janitor/1",
        "Cache-Control": "no-cache",
    }
    if auth:
        headers["Authorization"] = "Basic " + base64.b64encode(
            ":".join(auth).encode()
        ).decode("ascii")
    body = json.dumps(
        {
            "operation": "download",
            "transfers": ["basic"],
            "hash_algo": "sha256",
            "objects": [{"oid": o.oid, "size": o.size} for o in objects],
        }
    )
    connection = http.client.HTTPSConnection("github.com", timeout=12)
    try:
        connection.request("POST", urlsplit(url).path + "/objects/batch", body, headers)
        response = connection.getresponse()
        if response.status != 200:
            return response.status, None
        data = response.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024:
            raise ValueError
        return 200, json.loads(data)
    finally:
        connection.close()


def classify(payload, objects):
    # A repository-wide 404, omitted item, duplicate or failed authentication
    # says nothing conclusive about the presence of a particular object.
    states = {o.oid: "unknown" for o in objects}
    sizes = {o.oid: o.size for o in objects}
    if (
        not isinstance(payload, dict)
        or payload.get("transfer", "basic") != "basic"
        or payload.get("hash_algo", "sha256") != "sha256"
        or "error" in payload
        or not isinstance(payload.get("objects"), list)
    ):
        return states
    seen = set()
    for item in payload["objects"]:
        if not isinstance(item, dict):
            continue
        oid = item.get("oid")
        if not isinstance(oid, str) or oid not in states:
            continue
        if oid in seen:
            states[oid] = "unknown"
            continue
        seen.add(oid)
        if type(item.get("size")) is not int or item["size"] != sizes[oid]:
            continue
        if "error" in item:
            err = item["error"]
            if (
                isinstance(err, dict)
                and err.get("code") in (404, 410)
                and "actions" not in item
            ):
                states[oid] = "local"
            continue
        try:
            action = item["actions"]["download"]
            href = action["href"]
            if (
                not isinstance(href, str)
                or not href.startswith("https://")
                or not urlsplit(href).hostname
            ):
                continue
            if "expires_in" in action:
                if type(action["expires_in"]) is not int or action["expires_in"] <= 0:
                    continue
            elif "expires_at" in action:
                expiry = datetime.fromisoformat(action["expires_at"])
                if not expiry.tzinfo or expiry.timestamp() <= time.time():
                    continue
            states[oid] = "verified"
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
    return states


def verify(source, objects, progress=None):
    objects = list(objects)
    states = {o.oid: "unknown" for o in objects}
    if not objects:
        return states
    if progress:
        progress(0, len(objects))
    try:
        url = endpoint(source)
        if not url:
            return states
        choices = credentials(url)
        auth = next(choices)
    except ERRORS:
        return states
    for start in range(0, len(objects), BATCH):
        group = objects[start : start + BATCH]
        try:
            while True:
                status, payload = request(url, group, auth)
                if status not in (401, 403, 404) or auth is None:
                    break
                auth = next(choices)
            if status != 200:
                break
            states.update(classify(payload, group))
        except ERRORS:
            break
        if progress:
            progress(start + len(group), len(objects))
    return states
