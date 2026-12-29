"""Provision only missing tools. Nothing is added to the user's shell profile."""

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.request import urlopen

LOCK = Path(__file__).resolve().parents[2] / "runtimes.lock"
SOURCES = {
    "node": "https://nodejs.org/dist/",
    "git": "https://github.com/git-for-windows/git/releases/download/",
}


def tools_dir():
    if override := os.getenv("INCUBATOR_TOOLS_DIR"):
        folder = Path(override)
        if not folder.is_absolute():
            raise ValueError("INCUBATOR_TOOLS_DIR must be absolute")
        return folder
    home = Path.home()
    if sys.platform == "win32":
        return (
            Path(os.getenv("LOCALAPPDATA") or home / "AppData/Local")
            / "AgentIncubatorTools"
        )
    if sys.platform == "darwin":
        return home / "Library/Application Support/AgentIncubatorTools"
    return (
        Path(os.getenv("XDG_DATA_HOME") or home / ".local/share")
        / "agent-incubator-tools"
    )


def target():
    machine = platform.machine().lower()
    cpu = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(
        machine, machine
    )
    return f"{'win' if sys.platform == 'win32' else sys.platform}-{cpu}"


def release(tool, system):
    for line in LOCK.read_text(encoding="ascii").splitlines():
        kind, name, digest, url = line.split()
        if (kind, name) != (tool, system):
            continue
        if not url.startswith(SOURCES[tool]) or len(bytes.fromhex(digest)) != 32:
            raise ValueError("Invalid runtime metadata. Reinstall Incubator.")
        return digest, url
    raise ValueError(
        f"No managed {tool} build for {system}. Install it on PATH and retry."
    )


def usable(tool, executable):
    if not executable or not Path(executable).is_file():
        return False
    try:
        result = subprocess.check_output(
            [str(executable), "--version"],
            timeout=10,
            text=True,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).strip()
        if tool == "node":
            return tuple(map(int, result.removeprefix("v").split(".")[:2])) >= (22, 12)
        return result.startswith("git version ")
    except (ValueError, OSError, subprocess.SubprocessError):
        return False


def download(url, digest, archive):
    sha = hashlib.sha256()
    with urlopen(url, timeout=60) as response, archive.open("xb") as out:
        if not response.geturl().startswith("https://"):
            raise ValueError("Runtime download redirected away from HTTPS")
        while chunk := response.read(1024 * 512):
            sha.update(chunk)
            out.write(chunk)
    if sha.hexdigest() != digest:
        raise ValueError("Runtime checksum mismatch. The download was discarded.")


def extract(tool, archive, url, folder):
    if tool == "git":
        # The pinned MinGit distribution includes its own DLLs and git-core.
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(folder)
        return
    # Incubator only runs Node. Do not install npm or global packages.
    if url.endswith(".zip"):
        root = Path(url).stem
        with (
            zipfile.ZipFile(archive) as bundle,
            bundle.open(root + "/node.exe") as source,
            (folder / "node.exe").open("xb") as dest,
        ):
            shutil.copyfileobj(source, dest)
    else:
        root = Path(url).name.removesuffix(".tar.gz")
        with (
            tarfile.open(archive, "r:gz") as bundle,
            (folder / "node").open("xb") as dest,
        ):
            member = bundle.getmember(root + "/bin/node")
            if not member.isfile():
                raise ValueError("Expected a regular Node.js executable")
            with bundle.extractfile(member) as source:
                shutil.copyfileobj(source, dest)
        (folder / "node").chmod(0o755)


def managed(tool):
    system = target()
    digest, url = release(tool, system)
    base = tools_dir()
    dest = base / f"{tool}-{digest[:16]}"
    relative = (
        "cmd/git.exe" if tool == "git" else "node.exe" if os.name == "nt" else "node"
    )
    executable = dest / relative
    if usable(tool, executable):
        return executable
    if dest.exists():
        raise ValueError(
            f"Incomplete {tool} runtime in {dest}. Move it aside and retry setup."
        )
    print(f"Installing private {tool} for Incubator...", file=sys.stderr, flush=True)
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=base, prefix=".setup-") as tmp:
        archive = Path(tmp) / "archive"
        package = Path(tmp) / "package"
        package.mkdir()
        download(url, digest, archive)
        extract(tool, archive, url, package)
        if not usable(tool, package / relative):
            raise ValueError(f"The downloaded {tool} failed its startup check.")
        # Windows can briefly hold a newly run executable open after it exits.
        for attempt in range(12):
            try:
                package.rename(dest)
                break
            except OSError as exc:
                if usable(tool, executable):
                    break
                if not isinstance(exc, PermissionError) or attempt == 11:
                    raise
                time.sleep(0.25)
    return executable


def prepare():
    # Never persist these changes or look up programs in the current project.
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    paths = [p for p in os.get_exec_path() if Path(p).is_absolute()]
    os.environ["PATH"] = os.pathsep.join(paths)
    for tool in ("node", "git"):
        if usable(tool, shutil.which(tool)):
            continue
        if tool == "git" and os.name != "nt":
            print(
                "Git unavailable. Install Git to clone the marketplace and use repository features.",
                file=sys.stderr,
            )
            continue
        try:
            exe = managed(tool)
        except (OSError, ValueError, tarfile.TarError, zipfile.BadZipFile) as exc:
            raise SystemExit(
                f"Could not prepare {tool}. {exc} Check network access or put a compatible tool on PATH."
            ) from exc
        os.environ["PATH"] = str(exe.parent) + os.pathsep + os.environ["PATH"]
