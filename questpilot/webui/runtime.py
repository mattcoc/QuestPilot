from __future__ import annotations

import collections
import re
import sys
import threading
import time
import traceback
from datetime import datetime
from typing import Any, Callable

from questpilot.device import emulator_control
from questpilot.farm_schedule import FINISH_SECONDS, FarmSchedule, pc_awake


GLOBAL_LOGS = collections.deque(maxlen=2000)
GLOBAL_LOGS_LOCK = threading.Lock()


class ThreadFilterStream:
    ANSI_CLEAN_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")

    def __init__(self, original_stream, prefix_filter="pyla-", is_stderr=False):
        self.original_stream = original_stream
        self.prefix_filter = prefix_filter
        self.is_stderr = is_stderr
        self.thread_buffers: dict[str, list[str]] = {}

    def write(self, text):
        self.original_stream.write(text)
        if not text:
            return

        thread_name = threading.current_thread().name
        if not thread_name.startswith(self.prefix_filter):
            return

        with GLOBAL_LOGS_LOCK:
            self.thread_buffers.setdefault(thread_name, []).append(text)
            combined = "".join(self.thread_buffers[thread_name])
            if "\n" not in combined:
                return

            lines = combined.split("\n")
            self.thread_buffers[thread_name] = [lines[-1]]
            for line in lines[:-1]:
                log_line = self.ANSI_CLEAN_RE.sub("", line)
                if self.is_stderr:
                    log_line = f"[stderr] {log_line}"
                GLOBAL_LOGS.append(log_line)

    def flush(self):
        self.original_stream.flush()

    def __getattr__(self, name):
        return getattr(self.original_stream, name)


if not getattr(sys.stdout, "_is_pyla_redirected", False):
    sys.stdout = ThreadFilterStream(sys.stdout, prefix_filter="pyla-")
    sys.stdout._is_pyla_redirected = True

if not getattr(sys.stderr, "_is_pyla_redirected", False):
    sys.stderr = ThreadFilterStream(sys.stderr, prefix_filter="pyla-", is_stderr=True)
    sys.stderr._is_pyla_redirected = True


# A run that worked for a while and then failed (emulator closed, ADB gone) is started again: seconds before each try.
RESTART_DELAYS = (15, 60, 180)
WORKED_SECONDS, STABLE_SECONDS = 120, 1800
# How often the schedule is looked at while playing: it may be changed meanwhile.
SCHEDULE_CHECK_SECONDS = 2.0


class RuntimeControl:
    def __init__(self, state_callback: Callable[[str], None]):
        self._state_callback = state_callback
        self._stop_event = threading.Event()
        self._pause_requested = threading.Event()
        self.fps = 0.0
        self.playing_since: float | None = None
        self.began = datetime.now()
        self.break_until: datetime | None = None
        self._schedule_checked_at = 0.0
        self._break_due_at: float | None = None

    def scheduled_break(self) -> datetime | None:
        """When the break that the schedule wants now ends, or None."""
        schedule = FarmSchedule.load()
        return schedule.break_until(datetime.now(), self.began) if schedule else None

    def should_rest(self) -> bool:
        """A break of the schedule has begun: no other match is started."""
        now = time.monotonic()
        if now - self._schedule_checked_at >= SCHEDULE_CHECK_SECONDS:
            self._schedule_checked_at = now
            if self.scheduled_break() is None:
                self._break_due_at = None
            elif self._break_due_at is None:
                print("Time for a break: the match in progress is finished first.")
                self._break_due_at = now
        return self._break_due_at is not None

    def must_rest(self) -> bool:
        """The match in progress has had its time to finish."""
        return self.should_rest() and time.monotonic() - self._break_due_at > FINISH_SECONDS

    @property
    def break_due(self) -> bool:
        return self._break_due_at is not None

    def end_break(self):
        self.break_until = self._break_due_at = None

    def request_pause(self):
        self._pause_requested.set()

    def resume(self):
        self._pause_requested.clear()

    def request_stop(self):
        self._stop_event.set()
        self._pause_requested.clear()

    def should_stop(self) -> bool:
        return self._stop_event.is_set()

    def wait_stop(self, seconds) -> bool:
        return self._stop_event.wait(seconds)

    def should_pause(self) -> bool:
        return self._pause_requested.is_set() and not self._stop_event.is_set()

    def mark_running(self):
        self.playing_since = self.playing_since or time.monotonic()
        self._state_callback("running")

    def mark_paused(self):
        self._state_callback("paused")


class RuntimeManager:
    def __init__(self, pyla_main):
        self.pyla_main = pyla_main
        self._thread: threading.Thread | None = None
        self.rt_control: RuntimeControl | None = None
        self._lock = threading.Lock()
        self._state = "idle"
        self._last_error = ""
        self._session_started_at: float | None = None
        self.queue_provider: Callable[[], list[dict[str, Any]]] | None = None
        self._auth_provider: Callable[[], dict[str, Any]] | None = None
        self.on_failure: Callable[[Exception], None] | None = None

    def _set_state(self, state: str):
        with self._lock:
            self._state = state

    def configure_start_gate(
            self,
            queue_provider: Callable[[], list[dict[str, Any]]],
            auth_provider: Callable[[], dict[str, Any]],
    ):
        self.queue_provider = queue_provider
        self._auth_provider = auth_provider

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            thread_alive = self._thread.is_alive() if self._thread else False
            if not thread_alive and self._state != "error":
                self._state = "idle"
                self._thread = None
                self.rt_control = None
                self._session_started_at = None
            return {
                "state": self._state,
                "is_running": thread_alive,
                "last_error": self._last_error,
                "break_until": self.rt_control.break_until.timestamp() if thread_alive and self.rt_control and self.rt_control.break_until else None,
                "session_started_at": self._session_started_at if thread_alive else None,
                "fps": round(self.rt_control.fps) if thread_alive and self.rt_control else None,
            }

    def start(self, queue_data: list[dict[str, Any]], discord_bot) -> dict[str, Any]:
        with self._lock:
            thread_alive = self._thread.is_alive() if self._thread else False

            if thread_alive:
                if self._state == "paused" and self.rt_control:
                    self.rt_control.resume()
                    self._state = "running"
                    self._last_error = ""
                    return {"ok": True, "message": "QuestPilot resumed."}
                return {"ok": False, "message": f"QuestPilot cannot start while state is {self._state}."}

            self.rt_control = RuntimeControl(self._set_state)
            self._state = "running"
            self._last_error = ""
            self._session_started_at = time.time()
            self._thread = threading.Thread(
                target=self._run_worker,
                args=(queue_data, self.rt_control, discord_bot),
                daemon=True,
                name="pyla-runtime",
            )
            self._thread.start()
            return {"ok": True, "message": "QuestPilot started."}

    def start_current_queue(self, discord_bot) -> dict[str, Any]:
        if not self.queue_provider or not self._auth_provider:
            return {
                "ok": False,
                "message": "Runtime start gate is not configured.",
                "code": "START_GATE_NOT_CONFIGURED",
            }

        runtime_state = self.get_status()["state"]
        queue_data = self.queue_provider()
        if runtime_state != "paused" and not queue_data:
            return {"ok": False, "message": "Queue is empty.", "code": "EMPTY_QUEUE"}

        auth_state = self._auth_provider()
        if auth_state.get("required") and not auth_state.get("authenticated"):
            return {
                "ok": False,
                "message": auth_state.get("message") or "Login required before starting.",
                "code": auth_state.get("code") or "LOGIN_REQUIRED",
                "auth": auth_state,
            }

        return self.start(queue_data, discord_bot)

    def _run_with_restarts(self, queue_data, control, discord_bot):
        """Run the bot, again after an error when it had been working. An error at the first start is shown at once."""
        failures, worked = 0, False
        while True:
            control.playing_since = None      # set once the bot is connected and in its main loop
            try:
                return self.pyla_main(discord_bot, queue_data, runtime_control=control)
            except Exception as exc:
                lasted = time.monotonic() - control.playing_since if control.playing_since else 0
                worked = worked or lasted >= WORKED_SECONDS
                failures = 1 if lasted >= STABLE_SECONDS else failures + 1
                if control.should_stop():
                    print(f"QuestPilot stopped; the last error was: {exc}")
                    return None
                if not worked or failures > len(RESTART_DELAYS):
                    if worked and self.on_failure:
                        try:
                            self.on_failure(exc)
                        except Exception as error:
                            print(f"Could not send the message about the error ({type(error).__name__}).")
                    raise
                traceback.print_exc()
                delay = RESTART_DELAYS[failures - 1]
                print(f"QuestPilot had an error, starting again in {delay} s (try {failures} of {len(RESTART_DELAYS)}).")
                if control.wait_stop(delay):
                    return None
                # The list as it was left by the last match, not as it was at the start.
                queue_data = (self.queue_provider() if self.queue_provider else None) or queue_data

    def _take_break(self, control):
        """Wait for the next turn of the schedule. False when the bot was stopped meanwhile."""
        until = control.scheduled_break()
        if until is None:
            return not control.should_stop()
        schedule = FarmSchedule.load()
        action, serial = schedule.on_break if schedule else "wait", emulator_control.current_serial()
        closed = emulator_control.shut_down(serial) if action == "close_emulator" else None
        if closed is None and action != "wait":
            emulator_control.close_game(serial)
        control.break_until = until
        self._set_state("waiting")
        print(f"Break until {until:%d/%m %H:%M}.")
        while until and not control.wait_stop(min(5.0, max(0.1, (until - datetime.now()).total_seconds()))):
            until = control.break_until = control.scheduled_break()
        control.end_break()
        if closed and not control.should_stop():
            emulator_control.start(closed, control.should_stop)
        if control.should_stop():
            return False
        self._set_state("running")
        return True

    def _run_scheduled(self, queue_data, control, discord_bot):
        """Run the bot, and again after every break of the schedule. A finished list or a run that ends by itself ends it."""
        if FarmSchedule.load() is None:
            self._run_with_restarts(queue_data, control, discord_bot)
            if control.should_stop() or not control.break_due:
                return
        with pc_awake():
            while self._take_break(control):
                queue_data = (self.queue_provider() if self.queue_provider else None) or queue_data
                self._run_with_restarts(queue_data, control, discord_bot)
                if control.should_stop() or not control.break_due:
                    return

    def _run_worker(self, queue_data: list[dict[str, Any]], control: RuntimeControl, discord_bot):
        try:
            self._run_scheduled(queue_data, control, discord_bot)
            with self._lock:
                if self._state != "error":
                    self._state = "idle"
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 0
            with self._lock:
                if code in (0, None):
                    self._state = "idle"
                    self._last_error = ""
                else:
                    self._state = "error"
                    self._last_error = f"QuestPilot exited with code {code}."
        except Exception as exc:
            with self._lock:
                self._state = "error"
                self._last_error = str(exc)
            print(str(exc))
            traceback.print_exc()
        finally:
            with self._lock:
                self._thread = None
                self.rt_control = None
                self._session_started_at = None

    def pause(self) -> dict[str, Any]:
        with self._lock:
            thread_alive = self._thread.is_alive() if self._thread else False
            if not thread_alive or not self.rt_control:
                return {"ok": False, "message": "QuestPilot is not running."}

            if self._state == "running":
                self.rt_control.request_pause()
                self._state = "pausing"
                return {"ok": True, "message": "Pause requested. QuestPilot will pause in the lobby."}

            if self._state in {"pausing", "paused"}:
                return {"ok": True, "message": "Pause already requested."}

            return {"ok": False, "message": f"QuestPilot cannot pause while state is {self._state}."}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            thread_alive = self._thread.is_alive() if self._thread else False
            if not thread_alive or not self.rt_control:
                self._state = "idle"
                self._session_started_at = None
                return {"ok": True, "message": "QuestPilot is already stopped."}

            thread = self._thread
            was_paused = self._state in ("paused", "waiting")
            self.rt_control.request_stop()
            self._state = "stopping"

        if was_paused and thread:
            thread.join(timeout=2)
            if not thread.is_alive():
                with self._lock:
                    stopped_state = self._state
                    self._thread = None
                    self.rt_control = None
                    self._session_started_at = None
                    if self._state != "error":
                        self._state = "idle"
                        stopped_state = "idle"
                if stopped_state == "error":
                    return {"ok": False, "message": self._last_error or "QuestPilot stopped with an error."}
                return {"ok": True, "message": "QuestPilot stopped."}

        return {"ok": True, "message": "Stop requested. QuestPilot is shutting down."}

    def get_logs(self) -> list[str]:
        with GLOBAL_LOGS_LOCK:
            return list(GLOBAL_LOGS)

    def clear_logs(self):
        with GLOBAL_LOGS_LOCK:
            GLOBAL_LOGS.clear()
