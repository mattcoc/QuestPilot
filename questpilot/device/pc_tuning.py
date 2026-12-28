"""Reads the components of this PC, times the vision models on them and saves the settings that suit them.

Runs only when the user agrees (first start or Settings > Emulator). Nothing leaves the computer: the answer and the last
result stay in cfg/pc_tuning.json.
"""
import ctypes
import json
import math
import os
import statistics
import threading
import time
import winreg

import numpy as np

from questpilot.utils import resolve_project_path, write_text_atomic
from questpilot.vision.detect import Detect

ENTITY_MODEL = "./models/mainInGameModel.onnx"
WALL_MODEL = "./models/tileDetector.onnx"
FRAME = (900, 1600, 3)
SECONDS = 0.7
ROUNDS = 2                  # each choice is timed twice and keeps the better one: another program can slow down one of them
WALL_SHARE = 0.25           # of the time spent looking for walls
WALL_INTERVAL = (0.2, 0.5)  # walls do not follow the camera between two readings: more than this and they are misplaced
CLEARLY_FASTER = 1.1
MIN_FPS = 15


def _state_path():
    return resolve_project_path("cfg", "pc_tuning.json")


def load_state():
    try:
        state = json.loads(_state_path().read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state):
    write_text_atomic(_state_path(), json.dumps(state, indent=2))


def should_ask():
    return "agreed" not in load_state()


def decline():
    save_state({**load_state(), "agreed": False})


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
        (name, ctypes.c_ulonglong) for name in ("total", "free", "total_page", "free_page", "total_virtual", "free_virtual", "extended")]


class _DisplayDevice(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("name", ctypes.c_wchar * 32), ("description", ctypes.c_wchar * 128),
                ("flags", ctypes.c_ulong), ("id", ctypes.c_wchar * 128), ("key", ctypes.c_wchar * 128)]


def read_components():
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            cpu = " ".join(winreg.QueryValueEx(key, "ProcessorNameString")[0].split())
    except OSError:
        cpu = ""
    memory = _MemoryStatus(length=ctypes.sizeof(_MemoryStatus))
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory))
    gpus, index = [], 0
    device = _DisplayDevice(size=ctypes.sizeof(_DisplayDevice))
    while ctypes.windll.user32.EnumDisplayDevicesW(None, index, ctypes.byref(device), 0):
        if device.id.startswith("PCI") and device.description not in gpus:
            gpus.append(device.description)
        index += 1
    return {"cpu": cpu, "threads": os.cpu_count() or 1, "ram_gb": round(memory.total / 2**30), "gpus": gpus}


def _median_ms(model, frame, seconds=SECONDS):
    model.detect_objects(frame)
    times, end = [], time.perf_counter() + seconds
    while len(times) < 3 or time.perf_counter() < end:
        started = time.perf_counter()
        model.detect_objects(frame)
        times.append((time.perf_counter() - started) * 1000)
    return statistics.median(times)


def measure(device, threads=None):
    frame = np.random.default_rng(0).integers(0, 255, FRAME, dtype=np.uint8)
    entities = Detect(ENTITY_MODEL, classes=["enemy", "teammate", "player"], device=device, threads=threads)
    walls = Detect(WALL_MODEL, device=device, threads=threads)
    result = {"entity_ms": _median_ms(entities, frame), "wall_ms": _median_ms(walls, frame),
              "threads": entities.optimal_threads_amount}
    on_cpu = "CPUExecutionProvider" in (entities.device, walls.device)
    return {**result, "device": "cpu" if on_cpu else "gpu", **expected(result["entity_ms"], result["wall_ms"])}


def expected(entity_ms, wall_ms):
    """How often to look for walls, and the images per second the vision can reach that way."""
    low, high = WALL_INTERVAL
    interval = min(max(low, math.ceil(wall_ms / WALL_SHARE / 100) / 10), high)
    busy = min(wall_ms / 1000 / interval, 0.95)
    return {"wall_interval": interval, "fps": (1 - busy) * 1000 / max(entity_ms, 0.1)}


def thread_choices(threads):
    return sorted({min(threads, n) for n in (2, 4, 6)})


def measure_all(threads):
    rounds = [[measure("auto"), *(measure("cpu", n) for n in thread_choices(threads))] for _ in range(ROUNDS)]
    return [max(same, key=lambda r: (r["device"] == "gpu", r["fps"])) for same in zip(*rounds)]


def choose(results):
    """The graphics card unless the processor is clearly faster; on the processor, the fewest threads that are enough."""
    gpu = next((r for r in results if r["device"] == "gpu"), None)
    cpus = [r for r in results if r["device"] == "cpu"]
    cpu = None
    if cpus:
        best = max(r["fps"] for r in cpus)
        cpu = min((r for r in cpus if r["fps"] * CLEARLY_FASTER >= best), key=lambda r: r["threads"])
    return gpu if gpu and (not cpu or gpu["fps"] * CLEARLY_FASTER >= cpu["fps"]) else cpu


def settings_for(result):
    on_gpu = result["device"] == "gpu"
    return {"general": {"cpu_or_gpu": "auto" if on_gpu else "cpu", "used_threads": "auto" if on_gpu else str(result["threads"])},
            "timers": {"wall_detection": result["wall_interval"]}}


class TuningJob:
    """Reads, measures and saves on a background thread, for the web UI."""

    def __init__(self, service):
        self.service = service
        self.pc = self.result = self.error = None
        self.changes = []
        self._thread = threading.Thread(target=self._run, daemon=True, name="pyla-runtime-pc-tuning")
        self._thread.start()

    def _run(self):
        try:
            self.pc = read_components()
            results = measure_all(self.pc["threads"])
            chosen = choose(results)
            self._apply(settings_for(chosen))
            self.result = {"device": chosen["device"], "fps": round(chosen["fps"]), "slow": chosen["fps"] < MIN_FPS}
            save_state({"agreed": True, "pc": self.pc, "measured": results, "chosen": self.result, "changes": self.changes})
            print(f"PC tuning: {self.pc}, {self.result}, changes: {self.changes or 'none'}")
        except Exception as exc:
            self.error = str(exc)
            print(f"PC tuning failed: {exc}")

    def _apply(self, settings):
        for section, values in settings.items():
            before = self.service.get_settings_payload(section)
            changed = {key: value for key, value in values.items() if str(before[key]) != str(value)}
            if changed:
                self.service.update_settings(section, changed)
            self.changes += [{"section": section, "key": key, "before": before[key], "after": value} for key, value in changed.items()]

    @property
    def running(self):
        return self._thread.is_alive()

    def status(self):
        return {"running": self.running, "pc": self.pc, "result": self.result, "error": self.error, "changes": self.changes}
