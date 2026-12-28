"""Starts, stops and restarts MuMuPlayer with the command line tool installed with it."""
import json
import subprocess
import time

from questpilot.utils import load_toml_as_dict

TOOLS = "nx_main/mumu-cli.exe", "nx_main/MuMuManager.exe", "shell/MuMuManager.exe"
FIRST_PORT, PORT_STEP = 16384, 32
START_SECONDS = 180
# The device of the last connection: the only one that may be touched.
last_serial = ""


def current_serial():
    general = load_toml_as_dict("cfg/general_config.toml")
    return last_serial or str(general.get("device_serial") or "").strip() or f"127.0.0.1:{general.get('emulator_port')}"


def _tools():
    try:
        from questpilot.device.mumu_capture import installations
        folders = list(dict.fromkeys(installations()))
    except ImportError:
        return []
    return [folder / name for folder in folders for name in TOOLS if (folder / name).is_file()]


def _run(tool, *arguments, timeout=30):
    return subprocess.run([str(tool), *arguments], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout


def _info(tool, index="all"):
    """{index: details} of the emulators of this installation."""
    try:
        found = json.loads(_run(tool, "info", "-v", str(index)))
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    if not isinstance(found, dict):
        return {}
    if "index" in found:
        found = {found["index"]: found}
    return {str(key): value for key, value in found.items() if isinstance(value, dict) and not value.get("error_code")}


def find(serial):
    """(tool, index) of the MuMuPlayer behind an ADB serial, or None."""
    host, _, port = str(serial).rpartition(":")
    if host != "127.0.0.1" or not port.isdigit():
        return None
    port = int(port)
    for tool in _tools():
        known = _info(tool)
        for index, details in known.items():
            if details.get("adb_port") == port:
                return tool, index
        # A stopped emulator does not tell its port, which follows from its number.
        index, rest = divmod(port - FIRST_PORT, PORT_STEP)
        if index >= 0 and not rest and str(index) in known and "adb_port" not in known[str(index)]:
            return tool, str(index)
    return None


def _wait(tool, index, started, seconds, stopped=lambda: False):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not stopped():
        details = _info(tool, index).get(index, {})
        if details and bool(details.get("is_android_started" if started else "is_process_started")) == started:
            return True
        time.sleep(2)
    return False


def _control(found, action):
    tool, index = found
    try:
        _run(tool, "control", "-v", index, action)
        return True
    except (OSError, subprocess.SubprocessError) as error:
        print(f"MuMuPlayer did not answer ({type(error).__name__}).")
        return False


def restart(serial):
    """Close and open again the emulator of this device; False when it is not a MuMuPlayer or does not start."""
    found = find(serial)
    if not found:
        return False
    print("Restarting MuMuPlayer.")
    return _control(found, "shutdown") and _wait(*found, False, 60) and _control(found, "launch") and _wait(*found, True, START_SECONDS)


def shut_down(serial):
    """Close the emulator of this device; what start needs to open it again, or None."""
    found = find(serial)
    if not found or not _control(found, "shutdown"):
        return None
    print("MuMuPlayer closed for the break.")
    return found


def start(found, stopped):
    _wait(*found, False, 30, stopped)
    if stopped():
        return
    print("Opening MuMuPlayer.")
    if _control(found, "launch") and not _wait(*found, True, START_SECONDS, stopped) and not stopped():
        print("MuMuPlayer is taking long to open.")


def close_game(serial):
    from adbutils import adb
    try:
        adb.device(serial=serial).app_stop(load_toml_as_dict("cfg/general_config.toml")["brawl_stars_package"].strip())
        print("Brawl Stars closed for the break.")
    except Exception as error:
        print(f"Brawl Stars could not be closed ({type(error).__name__}).")
