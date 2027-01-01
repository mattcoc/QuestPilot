"""When the bot plays by itself: at some hours of some days, or in turns of play and rest, with a pause every day if wanted."""
import ctypes
import re
import sys
from contextlib import contextmanager
from datetime import datetime, time as clock, timedelta

from questpilot.utils import load_toml_as_dict

MODES = {"off", "daily", "cycle"}
BREAK_ACTIONS = {"wait", "close_game", "close_emulator"}
ALL_DAYS = "0123456"      # Monday is 0
TIME = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")
# The match in progress is finished before a break, for this long at most.
FINISH_SECONDS = 600


def parse_time(text):
    match = TIME.fullmatch(str(text).strip())
    if not match:
        raise ValueError("Write the time as hours and minutes, for example 18:30.")
    return clock(int(match[1]), int(match[2]))


def parse_days(text):
    days = "".join(day for day in ALL_DAYS if day in str(text))
    if not days:
        raise ValueError("Choose at least one day.")
    return days


class FarmSchedule:
    def __init__(self, mode="off", days=ALL_DAYS, start="18:00", hours=3.0, play_minutes=120, rest_minutes=30, on_break="wait",
                 pause=None):
        self.mode = mode
        self.days = {int(day) for day in parse_days(days)}
        self.start = parse_time(start)
        self.length = timedelta(hours=min(24.0, max(0.1, float(hours))))
        self.play = timedelta(minutes=max(1, int(play_minutes)))
        self.rest = timedelta(minutes=max(1, int(rest_minutes)))
        self.on_break = on_break if on_break in BREAK_ACTIONS else "wait"
        # The hours of every day when it never plays: (from, to), also past midnight.
        self.pause = tuple(parse_time(value) for value in pause) if pause else None

    @classmethod
    def load(cls):
        config = load_toml_as_dict("cfg/general_config.toml")
        mode = config.get("schedule_mode", "off")
        pause = (config.get("schedule_pause_from", "00:00"), config.get("schedule_pause_to", "08:00")) if config.get("schedule_pause", False) else None
        if mode not in MODES - {"off"}:
            mode = "off"
            if not pause:
                return None
        try:
            return cls(mode, config.get("schedule_days", ALL_DAYS), config.get("schedule_start", "18:00"),
                       config.get("schedule_hours", 3), config.get("schedule_play_minutes", 120),
                       config.get("schedule_rest_minutes", 30), config.get("schedule_break", "wait"), pause)
        except (TypeError, ValueError) as error:
            print(f"The schedule cannot be used ({error}): playing without it.")
            return None

    def break_until(self, now, began):
        """When the break of this moment ends, or None when it is time to play. began: when the bot was started."""
        until = now
        # A break may end inside another one. The limit is for hours that leave no time to play.
        for _ in range(20):
            end = self._pause_until(until) or self._turn_until(until, began)
            if end is None:
                break
            until = end
        return until if until > now else None

    def _pause_until(self, now):
        if not self.pause or self.pause[0] == self.pause[1]:
            return None
        start, end = self.pause
        inside = start <= now.time() < end if start < end else now.time() >= start or now.time() < end
        if not inside:
            return None
        until = datetime.combine(now.date(), end)
        return until if until > now else until + timedelta(days=1)

    def _turn_until(self, now, began):
        if self.mode == "off":
            return None
        if self.mode == "cycle":
            into = (now - began) % (self.play + self.rest)
            return None if into < self.play else now + self.play + self.rest - into
        starts = [datetime.combine(now.date() + timedelta(days=offset), self.start) for offset in range(-1, 9)]
        starts = [start for start in starts if start.weekday() in self.days]
        if any(start <= now < start + self.length for start in starts):
            return None
        return min(start for start in starts if start > now)


@contextmanager
def pc_awake():
    """Windows does not go to sleep while the bot plays or waits for its next turn. The screen may still turn off."""
    if sys.platform != "win32":
        yield
        return
    continuous, system_required = 0x80000000, 0x1
    set_state = ctypes.windll.kernel32.SetThreadExecutionState
    set_state(ctypes.c_uint(continuous | system_required))
    try:
        yield
    finally:
        set_state(ctypes.c_uint(continuous))
