"""Reads the picture of MuMuPlayer from the library installed with it: about 30 ms earlier than the video of scrcpy
(measured 2026-12-26, median of 1188 frames). scrcpy stays connected for touch and as a fallback."""
import ctypes
import threading
import time
import winreg
from pathlib import Path

import cv2
import numpy as np

UNINSTALL = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
LIBRARIES = "nx_device/*/shell/sdk/external_renderer_ipc.dll", "nx_main/sdk/external_renderer_ipc.dll", "shell/sdk/external_renderer_ipc.dll"
FIRST_PORT, PORT_STEP = 16384, 32
POLL_SECONDS = 0.002
MAX_ERRORS = 100


def installations():
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, UNINSTALL, 0, winreg.KEY_READ | view) as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    name = winreg.EnumKey(root, i)
                    if name.lower().startswith("mumu"):
                        with winreg.OpenKey(root, name) as key:
                            yield Path(winreg.QueryValueEx(key, "InstallLocation")[0])
        except OSError:
            continue


class MumuCapture:
    """Calls on_frame with each new RGB picture until stop() or too many errors."""

    def __init__(self, port, on_frame):
        self.on_frame = on_frame
        self.stopped = threading.Event()
        self.library, self.handle = self.connect((port - FIRST_PORT) // PORT_STEP)
        self.thread = threading.Thread(target=self.run, daemon=True, name="mumu-capture")
        self.thread.start()

    @staticmethod
    def connect(instance):
        if instance < 0:
            raise RuntimeError(f"the emulator port is not one of MuMuPlayer ({FIRST_PORT} or higher)")
        for folder in dict.fromkeys(installations()):
            for path in (p for pattern in LIBRARIES for p in folder.glob(pattern)):
                try:
                    library = ctypes.CDLL(str(path))
                    library.nemu_connect.argtypes = [ctypes.c_wchar_p, ctypes.c_int]
                    library.nemu_capture_display.argtypes = [ctypes.c_int, ctypes.c_uint, ctypes.c_int, ctypes.POINTER(ctypes.c_int),
                                                            ctypes.POINTER(ctypes.c_int), ctypes.c_void_p]
                    handle = library.nemu_connect(str(folder), instance)
                except (OSError, AttributeError):
                    continue
                if handle:
                    return library, handle
        raise RuntimeError("MuMuPlayer was not found or is too old")

    def run(self):
        width, height = ctypes.c_int(), ctypes.c_int()
        buffer, seen, errors = None, None, 0
        while errors < MAX_ERRORS and not self.stopped.wait(POLL_SECONDS):
            size = (height.value, width.value)
            if buffer is None:
                failed = self.library.nemu_capture_display(self.handle, 0, 0, width, height, None)
                if not failed and width.value > 0 and height.value > 0:
                    buffer = np.empty((height.value, width.value, 4), np.uint8)
                    continue
            else:
                failed = self.library.nemu_capture_display(self.handle, 0, buffer.size, width, height, buffer.ctypes.data)
                if (height.value, width.value) != size:
                    buffer, failed = None, True
            if failed or buffer is None:
                errors += 1
                time.sleep(0.02)
                continue
            errors = 0
            sample = buffer[::24, ::24, :3].copy()
            if seen is None or seen.shape != sample.shape or (seen != sample).any():
                seen = sample
                self.on_frame(cv2.cvtColor(buffer[::-1], cv2.COLOR_RGBA2RGB))
        self.library.nemu_disconnect(self.handle)
        if errors:
            print("MuMuPlayer stopped giving its picture: going on with scrcpy.")

    def stop(self):
        self.stopped.set()
        if self.thread is not threading.current_thread():
            self.thread.join(timeout=1)
