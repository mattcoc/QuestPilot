"""Shows QuestPilot on the user's own Discord profile, through the Discord app open on this PC."""
import json
import os
import struct
import threading
import time
import uuid

from questpilot.chat.i18n import tr

from questpilot.goals.quests import load_snapshot, quests_wanted
from questpilot.utils import load_toml_as_dict, normalize_brawler_filename

ICON = "https://raw.githubusercontent.com/mattcoc/QuestPilot/main/images/questpilot.jpg"
BRAWLER_ICON = "https://raw.githubusercontent.com/mattcoc/QuestPilot/main/images/brawlers/{name}.png"
UPDATE_SECONDS = 5
GAME_STATES = {
    "match": "In a match",
    "lobby": "In the lobby",
    "match_making": "Looking for a match",
    "loading": "Loading",
    "brawler_selection": "Choosing a brawler",
}
RUN_STATES = {
    "pausing": "Pausing after this match",
    "paused": "Paused",
    "waiting": "On a break",
    "stopping": "Stopping",
    "error": "Stopped by an error",
    "idle": "Stopped",
}


def client_id():
    return str(load_toml_as_dict("cfg/webhook_config.toml").get("discord_client_id") or "").strip()


def _pipe():
    for index in range(10):
        path = rf"\\.\pipe\discord-ipc-{index}" if os.name == "nt" else None
        if path is None:
            break
        try:
            return open(path, "r+b", buffering=0)
        except OSError:
            continue
    raise FileNotFoundError("Discord is not open")


def _send(pipe, opcode, payload):
    data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    pipe.write(struct.pack("<II", opcode, len(data)) + data)


def _read(pipe):
    header = pipe.read(8)
    if not header or len(header) < 8:
        raise ConnectionError("Discord closed the connection")
    opcode, length = struct.unpack("<II", header)
    payload = pipe.read(length) if length else b""
    return opcode, json.loads(payload.decode("utf-8")) if payload else {}


class DiscordPresence:
    def __init__(self, runtime_manager, data_service):
        self.runtime_manager = runtime_manager
        self.data_service = data_service
        self._stop = threading.Event()
        self._thread = None
        self._pipe = None
        self._client_id = ""
        self._last = None
        self._warned = False

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="discord-presence")
        self._thread.start()

    def _close(self):
        pipe, self._pipe = self._pipe, None
        self._last = None
        if pipe is not None:
            try:
                pipe.close()
            except OSError:
                pass

    def _connect(self, app_id):
        self._close()
        pipe = _pipe()
        _send(pipe, 0, {"v": 1, "client_id": app_id})
        opcode, payload = _read(pipe)
        if opcode != 1 or payload.get("evt") != "READY":
            pipe.close()
            raise ConnectionError(payload.get("message") or "Discord did not accept QuestPilot")
        self._pipe = pipe
        self._client_id = app_id
        self._warned = False
        print("Discord profile status connected.", flush=True)

    def _activity(self):
        runtime = self.runtime_manager.get_status()
        state = runtime.get("state") or "idle"
        queue = self.data_service.get_queue_data()
        snapshot = load_snapshot() if quests_wanted() else None
        started = runtime.get("session_started_at")
        name = None
        trophies = None
        if snapshot and started and snapshot.get("updated_at", 0) >= started:
            name = snapshot.get("playing")
        if not name and queue:
            name = queue[0].get("brawler")
            trophies = queue[0].get("trophies")
        elif name:
            trophies = next((item.get("trophies") for item in queue
                             if normalize_brawler_filename(item.get("brawler")) == normalize_brawler_filename(name)), None)
        game = None
        if state == "running":
            for line in reversed(self.runtime_manager.get_logs()):
                if line.startswith("State: "):
                    game = line[7:].strip()
                    break
        details = str(name).replace("_", " ").title() if name else "QuestPilot"
        if trophies not in (None, ""):
            details = f"{details} · " + tr("{n} trophies", n=trophies)
        if state == "running":
            status = GAME_STATES.get(game, "Playing")
        else:
            status = RUN_STATES.get(state, state)
        activity = {
            "type": 0,
            "details": details[:128],
            "state": tr(status)[:128],
            "assets": {
                "large_image": ICON,
                "large_text": "QuestPilot",
            },
        }
        if started and state in ("running", "pausing", "paused", "waiting"):
            activity["timestamps"] = {"start": int(started)}
        icon = normalize_brawler_filename(name) if name else ""
        if icon:
            activity["assets"]["small_image"] = BRAWLER_ICON.format(name=icon)
            activity["assets"]["small_text"] = details.split(" · ")[0]
        return activity

    def _publish(self, activity):
        _send(self._pipe, 1, {
            "cmd": "SET_ACTIVITY",
            "args": {"pid": os.getpid(), "activity": activity},
            "nonce": str(uuid.uuid4()),
        })
        opcode, payload = _read(self._pipe)
        if opcode == 3:
            _send(self._pipe, 4, payload)
            opcode, payload = _read(self._pipe)
        if payload.get("evt") == "ERROR":
            raise ConnectionError(payload.get("data", {}).get("message") or "Discord refused the status")

    def _run(self):
        while not self._stop.is_set():
            app_id = client_id()
            if not app_id:
                self._close()
                self._stop.wait(UPDATE_SECONDS)
                continue
            try:
                if self._pipe is None or app_id != self._client_id:
                    self._connect(app_id)
                activity = self._activity()
                packed = json.dumps(activity, sort_keys=True)
                if packed != self._last:
                    self._publish(activity)
                    self._last = packed
            except Exception as error:
                self._close()
                if not self._warned:
                    print(f"Discord profile status is off ({error}).", flush=True)
                    self._warned = True
                self._stop.wait(10)
                continue
            self._stop.wait(UPDATE_SECONDS)
