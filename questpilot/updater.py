"""Updates from the releases on GitHub.

Every CHECK_SECONDS the latest release is compared with this version. In the Windows program the user can install it
from the interface: the package is downloaded, checked against the SHA-256 GitHub publishes for it and unpacked in the
update folder. The new program, started from there with --finish-update, waits for this one to close, replaces the
files, keeping the user's own, and starts it again. If a file cannot be replaced, everything goes back as it was.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

from questpilot import __version__

RELEASES = "https://github.com/mattcoc/QuestPilot/releases"
LATEST = "https://api.github.com/repos/mattcoc/QuestPilot/releases/latest"
CHECK_SECONDS = 6 * 3600
CLOSE_SECONDS = 60
FOLDER = "update"
MANIFEST = "_internal/files.json"
SETTINGS = {f"cfg/{name}.toml" for name in ("general_config", "bot_config", "time_tresholds", "debug_settings", "webhook_config")}
PERSONAL = {"cfg/match_history.csv", "cfg/login.toml"}

_lock = threading.Lock()
_state = {"version": __version__, "latest": None, "notes": None, "status": "idle", "progress": 0, "error": ""}
_package = {}


def installable():
    return bool(getattr(sys, "frozen", False))


def program_folder():
    return Path(sys.executable).resolve().parent


def state():
    with _lock:
        return {**_state, "installable": installable()}


def _set(**values):
    with _lock:
        _state.update(values)


def check():
    import requests
    from packaging.version import Version

    release = requests.get(LATEST, timeout=10, headers={"Accept": "application/vnd.github+json"})
    release.raise_for_status()
    release = release.json()
    latest = release["tag_name"].lstrip("v")
    if Version(latest) <= Version(__version__):
        return _set(latest=None)
    if installable():
        asset = next((a for a in release["assets"] if a["name"] == f"QuestPilot-{latest}-windows.zip"), None)
        if asset is None or not str(asset.get("digest")).startswith("sha256:") or not asset["browser_download_url"].startswith(RELEASES + "/download/"):
            return _set(latest=None)
        _package.update(url=asset["browser_download_url"], sha256=asset["digest"][7:], size=asset["size"])
    _set(latest=latest, notes=f"{RELEASES}/tag/{release['tag_name']}")


def watch(enabled):
    def loop():
        while True:
            if enabled() and state()["status"] in ("idle", "error"):
                try:
                    check()
                except Exception as e:
                    print(f"Could not look for updates ({type(e).__name__}).")
            time.sleep(CHECK_SECONDS)
    threading.Thread(target=loop, daemon=True, name="updates").start()


def check_now():
    import requests

    if state()["status"] in ("idle", "error"):
        try:
            check()
        except requests.RequestException as e:
            print(f"Could not look for updates ({type(e).__name__}).")
            raise ValueError("GitHub is not answering. Try again later.")
    return state()


def install(is_running):
    with _lock:
        if not installable() or not _state["latest"]:
            raise ValueError("There is no update to install.")
        if is_running():
            raise ValueError("Stop the bot before updating.")
        if _state["status"] not in ("idle", "error"):
            return
        _state.update(status="downloading", progress=0, error="")
    threading.Thread(target=_install, args=(is_running,), daemon=True, name="update").start()


def _install(is_running):
    folder = program_folder() / FOLDER
    try:
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(exist_ok=True)
        archive = folder / "package.zip"
        _download(archive)
        _set(status="installing")
        with zipfile.ZipFile(archive) as package:
            package.extractall(folder / "new")
        archive.unlink()
        program = folder / "new" / "QuestPilot" / "QuestPilot.exe"
        if not program.is_file() or not (program.parent / MANIFEST).is_file():
            raise ValueError("The package is not complete.")
        if is_running():
            raise ValueError("Stop the bot before updating.")
        _start(program, "--finish-update", str(program_folder()), str(os.getpid()))
    except Exception as e:
        print(f"Update not installed: {e}")
        shutil.rmtree(folder, ignore_errors=True)
        return _set(status="error", error=str(e))
    print("Closing QuestPilot to finish the update.")
    time.sleep(1)
    os._exit(0)


def _download(path):
    import requests

    digest, done = hashlib.sha256(), 0
    with requests.get(_package["url"], stream=True, timeout=30) as response, open(path, "wb") as file:
        response.raise_for_status()
        for chunk in response.iter_content(1 << 20):
            file.write(chunk)
            digest.update(chunk)
            done += len(chunk)
            _set(progress=min(99, done * 100 // _package["size"]))
    if digest.hexdigest() != _package["sha256"]:
        raise ValueError("The download is damaged. Try again.")


def _start(program, *args):
    # Without this variable PyInstaller takes the new program for a part of this one.
    subprocess.Popen([str(program), *args], cwd=program.parent, close_fds=True,
                     env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})


def finish(target, pid):
    """Runs in the new program, started from the update folder of the one to replace."""
    target = Path(target)
    log = open(target / "update.log", "w", encoding="utf-8", buffering=1)
    try:
        _wait_for_exit(int(pid))
        replace_files(program_folder(), target, target / FOLDER / "old")
        print(f"Updated to {__version__}.", file=log)
    except Exception as e:
        print(f"Update not installed, the previous version is back: {type(e).__name__}: {e}", file=log)
    log.close()
    _start(target / "QuestPilot.exe")


def clean_up():
    """Removes what the last update left, once the program that installed it has closed."""
    folder = program_folder() / FOLDER

    def loop():
        for _ in range(30):
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                return
            time.sleep(2)
    if folder.exists():
        threading.Thread(target=loop, daemon=True, name="update-cleanup").start()


def _wait_for_exit(pid):
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    handle = kernel32.OpenProcess(0x00100000, False, pid)
    if handle and kernel32.WaitForSingleObject(handle, CLOSE_SECONDS * 1000):
        raise TimeoutError("QuestPilot did not close")


def _hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _manifest(folder):
    try:
        return json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _move(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(20):
        try:
            return os.replace(source, destination)
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.5)


def _merge(new, own):
    """The new settings with the values the user has."""
    return {**own, **{key: _merge(value, own[key]) if isinstance(value, dict) and isinstance(own.get(key), dict) else own.get(key, value)
                      for key, value in new.items()}}


def _own_copy(path):
    number = 1
    while (copy := path.with_name(f"{path.stem} (yours{'' if number == 1 else f' {number}'}){path.suffix}")).exists():
        number += 1
    return copy


def replace_files(source, target, backup):
    """Puts the files of source in target. The replaced ones go to backup, by rename: Windows allows it even for a
    program in use, like the ADB server."""
    import toml

    before, after = _manifest(target), _manifest(source)
    if not after:
        raise ValueError("The package is not complete.")
    moved, added = [], []

    def put_away(name):
        _move(target / name, backup / name)
        moved.append(name)

    try:
        for name in [*after, MANIFEST]:
            old, new = target / name, source / name
            if old.exists():
                if name in PERSONAL:
                    continue
                if name in SETTINGS:
                    merged = toml.dumps(_merge(toml.load(new), toml.load(old)))
                    put_away(name)
                    old.write_text(merged, encoding="utf-8")
                    continue
                if name.startswith("playstyles/") and _hash(old) not in (before.get(name), after[name]):
                    copy = _own_copy(old)
                    shutil.copy2(old, copy)
                    added.append(copy)
                put_away(name)
            else:
                added.append(old)
            old.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(new, old)
        for name in before:
            if name not in after and name.startswith("_internal/") and (target / name).exists():
                put_away(name)
    except Exception:
        for path in added:
            path.unlink(missing_ok=True)
        for name in reversed(moved):
            _move(backup / name, target / name)
        raise
