"""Gives a real tablet or phone the 16:9 screen the bot expects while it plays, always on, and puts its own back at the end.

What it had stays in cfg/screen_size.json until it is back: when the cable comes out first, QuestPilot restores it as
soon as the device is connected again and the bot is not running.
"""
import json
import re
import time

from questpilot.utils import resolve_project_path, write_text_atomic

STEP = 8        # the video is rounded to multiples of 8
STAY_ON = "stay_on_while_plugged_in"
LARGEST = 120   # 120 x 16:9 = 1920x1080


def wide_size(width, height):
    """The largest 16:9 size, up to 1920x1080, that fits in the screen, turned the same way. A 16:9 screen stays as it is."""
    if min(width, height) * 16 == max(width, height) * 9 and min(width, height) <= 9 * LARGEST:
        return width, height
    unit = min(min(width, height) // 9, max(width, height) // 16, LARGEST) // STEP * STEP
    return (9 * unit, 16 * unit) if width < height else (16 * unit, 9 * unit)


def _path():
    return resolve_project_path("cfg", "screen_size.json")


def pending():
    """The sizes to put back, by device."""
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(sizes):
    write_text_atomic(_path(), json.dumps(sizes, indent=2))


def read_sizes(device):
    return dict(re.findall(r"(Physical|Override) size: (\d+x\d+)", device.shell("wm size", timeout=5)))


def _stay_on(device):
    return device.shell(f"settings get global {STAY_ON}", timeout=5).strip()


def _set_size(device, size):
    device.shell(f"wm size {size}", timeout=5)
    return read_sizes(device).get("Override", "reset")


def fit(device):
    """Keeps the screen on and makes it 16:9. True when its size changed: the game has to be opened again."""
    sizes = read_sizes(device)
    before = {"size": sizes.get("Override", "reset"), "stay_on": _stay_on(device)}
    _save({device.serial: before, **pending()})
    device.shell(f"settings put global {STAY_ON} 7", timeout=5)
    current = sizes.get("Override") or sizes.get("Physical")
    if not current:
        print("The size of the screen cannot be read: it stays as it is.")
        return False
    target = "x".join(map(str, wide_size(*map(int, current.split("x")))))
    if target == current:
        return False
    _set_size(device, target)
    if target not in read_sizes(device).values():
        print("The device does not allow another screen size: the bot may press in the wrong places.")
        return False
    print(f"Screen of the device: {target} instead of {current} while the bot plays.")
    time.sleep(1)
    return True


def restore(device):
    sizes = pending()
    before = sizes.get(device.serial)
    if before is None:
        return
    try:
        stay_on = before["stay_on"]
        device.shell(f"settings put global {STAY_ON} {stay_on}" if stay_on.isdigit() else f"settings delete global {STAY_ON}", timeout=5)
        if read_sizes(device).get("Override", "reset") != before["size"] and _set_size(device, before["size"]) not in (before["size"], "reset"):
            raise RuntimeError("the size did not change")
        if _stay_on(device) != stay_on:
            raise RuntimeError("it still stays on")
    except Exception as error:
        print(f"The screen of the device is not back as it was yet ({error}): keep it connected with QuestPilot open.")
        return
    sizes.pop(device.serial)
    _save(sizes)
    print("The screen of the device is back as it was.")


def restore_pending(adb):
    sizes = pending()
    if not sizes:
        return
    try:
        for info in adb.list():
            if info.serial in sizes and info.state == "device":
                restore(adb.device(serial=info.serial))
    except Exception as error:
        print(f"Could not look for devices ({type(error).__name__}).")
