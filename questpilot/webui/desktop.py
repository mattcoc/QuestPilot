"""Desktop startup helpers for the local PylaAI web interface."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable


IS_WINDOWS = os.name == "nt"
WINDOW_TITLE = "QuestPilot"
WINDOW_SIZE = (1440, 900)
APP_ICON_PATH = (Path(sys.executable) if getattr(sys, "frozen", False) else Path(__file__).parents[1]).resolve().parent / "images" / "questpilot.ico"
WINDOWS_APP_ID = "QuestPilot.Desktop"
_SW_HIDE = 0
_BUNDLED_WEBVIEW_BINARIES = (
    Path("pythonnet/runtime/Python.Runtime.dll"),
    Path("clr_loader/ffi/dlls/amd64/ClrLoader.dll"),
    Path("webview/lib/Microsoft.Web.WebView2.Core.dll"),
    Path("webview/lib/Microsoft.Web.WebView2.WinForms.dll"),
    Path("webview/lib/WebBrowserInterop.x64.dll"),
    Path("webview/lib/runtimes/win-x64/native/WebView2Loader.dll"),
)


def console_log_path() -> Path:
    return Path.cwd() / "questpilot.log"


def hide_console(log_path: Path | None = None) -> bool:
    """Hide a console owned only by PylaAI and redirect its streams to a log.

    A console shared with the terminal that launched PylaAI is deliberately left
    alone, because hiding it would also hide the user's terminal window.
    """
    if not IS_WINDOWS:
        return False

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32.GetConsoleWindow.restype = ctypes.c_void_p
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]

    console_hwnd = kernel32.GetConsoleWindow()
    if not console_hwnd or not _owns_console(kernel32):
        return False

    user32.ShowWindow(ctypes.c_void_p(console_hwnd), _SW_HIDE)
    redirect_standard_streams(log_path or console_log_path())
    kernel32.FreeConsole()
    return True


def _owns_console(kernel32: Any) -> bool:
    process_ids = (ctypes.c_ulong * 16)()
    attached_processes = kernel32.GetConsoleProcessList(process_ids, len(process_ids))
    return attached_processes == 1


def redirect_standard_streams(log_path: Path) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass

    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        null_fd = os.open(os.devnull, os.O_RDONLY)
    except OSError as error:
        print(f"Could not open the log file {log_path}: {error}")
        return

    # These descriptors must remain valid after FreeConsole(), otherwise later
    # print calls would still point at the detached console handles.
    os.dup2(log_fd, 1)
    os.dup2(log_fd, 2)
    os.dup2(null_fd, 0)
    if log_fd > 2:
        os.close(log_fd)
    if null_fd > 2:
        os.close(null_fd)

    sys.stdout = open(1, "w", buffering=1, encoding="utf-8", errors="replace", closefd=False)
    sys.stderr = open(2, "w", buffering=1, encoding="utf-8", errors="replace", closefd=False)
    sys.stdin = open(0, "r", encoding="utf-8", errors="replace", closefd=False)


def unblock_bundled_webview_binaries(base_dir: Path | None = None) -> list[Path]:
    """Remove Internet-zone markers from the .NET files shipped with PylaAI.

    Windows propagates the downloaded ZIP's ``Zone.Identifier`` stream to
    extracted files.  The executable itself may still run, but .NET Framework
    then refuses to load Python.Runtime.dll and clr_loader reports the rather
    misleading "Failed to resolve ... Loader.Initialize" error.

    Only PylaAI's explicitly listed pywebview/pythonnet binaries are touched.
    Source checkouts normally have none of these files next to desktop.py, so
    this is effectively a frozen-build startup repair.
    """
    if not IS_WINDOWS:
        return []

    bundle_dir = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parents[2]
    unblocked: list[Path] = []
    failures: list[tuple[Path, OSError]] = []

    for relative_path in _BUNDLED_WEBVIEW_BINARIES:
        binary_path = bundle_dir / relative_path
        if not binary_path.is_file():
            continue

        zone_identifier = f"{binary_path}:Zone.Identifier"
        try:
            os.remove(zone_identifier)
        except FileNotFoundError:
            continue
        except OSError as error:
            failures.append((binary_path, error))
        else:
            unblocked.append(binary_path)

    if unblocked:
        print(f"Removed Windows download blocking from {len(unblocked)} bundled UI file(s).")
    for binary_path, error in failures:
        print(f"Could not remove Windows download blocking from {binary_path}: {error}")

    return unblocked


def import_webview() -> tuple[Any | None, Exception | None]:
    """Return the optional pywebview module, or the reason it could not load."""
    unblock_bundled_webview_binaries()
    try:
        # Keep this as a regular import so PyInstaller can discover pywebview
        # and run its hook, which bundles the Windows WebView2/.NET files.
        import webview

        return webview, None
    except Exception as error:
        return None, error


def set_windows_app_id(app_id: str = WINDOWS_APP_ID) -> bool:
    """Give interpreted runs their own Windows taskbar identity.

    Without an explicit AppUserModelID, Windows groups the pywebview form under
    python.exe and may keep showing Python's icon even when Form.Icon is set.
    """
    if not IS_WINDOWS:
        return False

    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        set_app_id = shell32.SetCurrentProcessExplicitAppUserModelID
        set_app_id.argtypes = [ctypes.c_wchar_p]
        set_app_id.restype = ctypes.c_long
        return set_app_id(app_id) >= 0
    except (AttributeError, OSError):
        return False


def extend_titlebar(window, hwnd):
    from ctypes import wintypes

    controls = ctypes.WinDLL("comctl32")
    signature = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    subclass = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, *signature, ctypes.c_size_t, ctypes.c_size_t)
    controls.DefSubclassProc.argtypes = signature
    controls.DefSubclassProc.restype = ctypes.c_ssize_t
    controls.SetWindowSubclass.argtypes = (wintypes.HWND, subclass, ctypes.c_size_t, ctypes.c_size_t)
    controls.RemoveWindowSubclass.argtypes = (wintypes.HWND, subclass, ctypes.c_size_t)
    WM_NCCALCSIZE, WM_NCDESTROY = 0x0083, 0x0082

    @subclass
    def frame(handle, message, wp, lp, ident, data):
        if message == WM_NCDESTROY:
            controls.RemoveWindowSubclass(handle, frame, ident)
        if message == WM_NCCALCSIZE and lp and not ctypes.windll.user32.IsZoomed(ctypes.c_void_p(handle)):
            rect = wintypes.RECT.from_address(lp)
            top = rect.top
            controls.DefSubclassProc(handle, message, wp, lp)
            rect.top = top + 1
            return 0
        return controls.DefSubclassProc(handle, message, wp, lp)

    if controls.SetWindowSubclass(hwnd, frame, 1, 0):
        window._frame_callback = frame


def install_titlebar(window, local_url):
    resize_timer = None
    normal_size = None

    def toggle_maximize(form, hwnd, user32):
        nonlocal resize_timer, normal_size
        from ctypes import wintypes
        from System.Windows.Forms import Screen, Timer

        class Placement(ctypes.Structure):
            _fields_ = [
                ("length", wintypes.UINT), ("flags", wintypes.UINT), ("show", wintypes.UINT),
                ("minimum", wintypes.POINT), ("maximum", wintypes.POINT), ("normal", wintypes.RECT),
            ]

        if resize_timer is not None:
            return
        restoring = bool(user32.IsZoomed(hwnd))
        animation_setting = (ctypes.c_uint * 2)(ctypes.sizeof(ctypes.c_uint) * 2, 0)
        placement = Placement()
        placement.length = ctypes.sizeof(placement)
        if (not user32.SystemParametersInfoW(0x0048, ctypes.sizeof(animation_setting), animation_setting, 0)
                or not animation_setting[1] or not user32.GetWindowPlacement(hwnd, ctypes.byref(placement))):
            user32.SendMessageW(hwnd, 0x0112, 0xF120 if restoring else 0xF030, 0)
            return

        def bounds():
            return form.Left, form.Top, form.Width, form.Height

        def move(rect):
            user32.SetWindowPos(hwnd, None, *rect, 0x0014)

        start = bounds()
        if restoring:
            user32.ShowWindow(hwnd, 9)
            target = bounds()
            if normal_size is not None:
                target = (*target[:2], *normal_size)
                normal_size = None
            move(start)
        else:
            normal_size = start[2:]
            work = Screen.FromControl(form).WorkingArea
            border = (form.Width - form.ClientSize.Width) // 2
            target = (work.Left - border, work.Top - 1, work.Width + 2 * border, work.Height + border + 1)

        started = time.monotonic()
        timer = Timer()
        timer.Interval = 15
        resize_timer = timer

        def tick(*_):
            nonlocal resize_timer
            progress = min(1.0, (time.monotonic() - started) / 0.22)
            eased = 1 - (1 - progress) ** 3
            move(tuple(round(a + (b - a) * eased) for a, b in zip(start, target)))
            if progress == 1:
                timer.Stop()
                timer.Dispose()
                resize_timer = None
                if not restoring:
                    placement.show = 3
                    user32.SetWindowPlacement(hwnd, ctypes.byref(placement))

        timer.Tick += tick
        timer.Start()

    def stop_resize(*_):
        nonlocal resize_timer
        if resize_timer is not None:
            resize_timer.Stop()
            resize_timer.Dispose()
            resize_timer = None

    def update_bounds(form, *_):
        from System.Drawing import Rectangle
        from System.Windows.Forms import Screen

        if form.WindowState.ToString() == "Minimized":
            return
        screen = Screen.FromControl(form)
        work = screen.WorkingArea
        border = (form.Width - form.ClientSize.Width) // 2
        bounds = Rectangle(work.X - screen.Bounds.X - border, work.Y - screen.Bounds.Y - border,
                           work.Width + 2 * border, work.Height + 2 * border)
        if form.MaximizedBounds != bounds:
            form.MaximizedBounds = bounds

    def window_control(action, grab=None):
        if window.get_current_url().split("#", 1)[0].rstrip("/") != local_url.rstrip("/"):
            return None

        from System import Action

        if action == "close":
            threading.Timer(0.15, window.destroy).start()
            return None

        form = window.native
        user32 = ctypes.windll.user32
        result = None

        def control():
            nonlocal result
            hwnd = ctypes.c_void_p(form.Handle.ToInt64())
            WM_SYSCOMMAND = 0x0112
            SC_MINIMIZE = 0xF020
            if action == "init":
                GWL_STYLE, WS_DLGFRAME = -16, 0x00400000
                style = user32.GetWindowLongW(hwnd, GWL_STYLE)
                if style & WS_DLGFRAME:
                    if not user32.SetWindowLongW(hwnd, GWL_STYLE, style & ~WS_DLGFRAME):
                        return
                    extend_titlebar(window, hwnd)
                    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0027)
                    update_bounds(form)
                    form.Move += update_bounds
                    form.FormClosed += stop_resize
            elif action in ("drag", "resize-top"):
                from System.Windows.Forms import Cursor, Screen

                if resize_timer is not None or not user32.GetAsyncKeyState(1) & 0x8000:
                    return
                point = Cursor.Position
                if action == "drag":
                    fraction = min(1, max(0, float(grab)))
                    if user32.IsZoomed(hwnd):
                        user32.ShowWindow(hwnd, 9)
                    user32.SetWindowPos(hwnd, None, point.X - round(form.Width * fraction),
                                        point.Y - round(16 * form.DeviceDpi / 96), 0, 0, 0x0015)
                user32.ReleaseCapture()
                position = (point.X & 0xffff) | ((point.Y & 0xffff) << 16)
                user32.SendMessageW(hwnd, 0x00A1, 12 if action == "resize-top" else 2, position)
                if action == "drag" and not user32.IsZoomed(hwnd):
                    end = Cursor.Position
                    screen = Screen.FromPoint(end)
                    work = screen.WorkingArea
                    left = end.X <= screen.Bounds.Left + 1
                    right = end.X >= screen.Bounds.Right - 2
                    border = (form.Width - form.ClientSize.Width) // 2
                    if (left and form.Left < work.Left - border) or (right and form.Right > work.Right + border):
                        x = work.Left if left else work.Left + work.Width // 2
                        user32.SetWindowPos(hwnd, None, x - border, work.Top - 1, work.Width // 2 + 2 * border,
                                            work.Height + border + 1, 0x0014)
            elif action == "toggle":
                toggle_maximize(form, hwnd, user32)
            elif action == "minimize":
                if resize_timer is not None:
                    return
                user32.SendMessageW(hwnd, WM_SYSCOMMAND, SC_MINIMIZE, 0)
            result = bool(user32.IsZoomed(hwnd))

        form.Invoke(Action(control))
        return result

    window.expose(window_control)


def run_webview(
    app: Any,
    local_url: str,
    webview_module: Any,
    on_close: Callable[[], None] | None = None,
    window_size: tuple[int, int] = WINDOW_SIZE,
    window_title: str = WINDOW_TITLE,
) -> None:
    """Serve Flask in the background and run pywebview on the main thread."""
    from werkzeug.serving import make_server

    set_windows_app_id()
    host = "127.0.0.1"
    port = int(local_url.rsplit(":", 1)[1].split("/", 1)[0])
    server = make_server(host, port, app, threaded=True)
    server_thread = threading.Thread(
        target=server.serve_forever,
        daemon=True,
        name="pyla-web-server",
    )
    server_thread.start()

    try:
        window = webview_module.create_window(
            window_title,
            local_url,
            width=window_size[0],
            height=window_size[1],
            maximized=True,
        )
        if on_close is not None:
            window.events.closed += lambda *_args: on_close()
        if IS_WINDOWS:
            install_titlebar(window, local_url)
        print("QuestPilot is running in a pywebview desktop window.")
        icon = str(APP_ICON_PATH) if APP_ICON_PATH.is_file() else None
        webview_module.start(icon=icon)
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)
