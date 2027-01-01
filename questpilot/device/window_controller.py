import atexit
import math
import random
import re
from concurrent.futures import ThreadPoolExecutor
import threading
import time

import cv2
from questpilot.device import emulator_control, scrcpy, screen_size
from adbutils import adb, AdbDevice
from questpilot.device.debug_view import DebugViewPublisher
from questpilot.match.state_finder import is_in_loading_screen
from questpilot.utils import config_bool, load_toml_as_dict, save_dict_as_toml, invalidate_toml_cache

brawl_stars_width, brawl_stars_height = 1920, 1080

press_coords_dict = load_toml_as_dict("cfg/buttons_config.toml")
# Where an unknown screen is tapped when Play must not be pressed: any tap goes on from a reward, and in the lobby this
# is empty background, while the middle is the brawler and would open the brawler menu.
SAFE_TAP = (600, 250)
SAFE_TAP_SPREAD = (40, 30)
# Where a tap on each button may land: left, top, right, bottom on a 1920x1080 screen, well inside its edges.
TAP_AREAS = {
    "attack": (1701, 771, 1745, 815),
    "super": (1496, 865, 1528, 897),
    "gadget": (1629, 973, 1661, 1005),
    "proceed": (1540, 952, 1715, 980),
    "play_again": (1275, 978, 1325, 1002),
    "continue_or_equip": (610, 980, 790, 1020),
    "brawlers_menu": (60, 445, 155, 540),
    "select_brawler": (75, 942, 430, 1020),
    "middle": (880, 480, 1040, 600),
    "brawler_search": (1490, 38, 1640, 64),
    "first_brawler_icon": (350, 215, 560, 385),
    "exit_showdown": (890, 980, 1010, 1020),
    "exit_friend_menu": (1812, 36, 1848, 64),
    "reject_team_invite": (670, 651, 890, 701),
    "close_supercell_id": (204, 47, 236, 79),
    "quests": (364, 935, 454, 1030),
    "quests_home": (1796, 30, 1871, 70),
    "mode_menu": (808, 965, 1208, 1030),
    "mode_trophies_tab": (538, 1016, 658, 1040),
    "mode_ranked_tab": (902, 1016, 1022, 1040),
}
KNOWN_BS_PACKAGES = ("com.supercell.brawlstars", "bsd.suitcase.release")


def restart_adb_server() -> None:
    try:
        adb.server_kill()
    except Exception:
        pass
    time.sleep(0.5)
    try:
        adb.server_start()
    except Exception:
        pass
    time.sleep(0.5)


def online_devices():
    out = []
    for d in adb.device_list():
        try:
            state = d.get_state() if hasattr(d, "get_state") else d.state
        except Exception:
            state = "device"
        if state == "device":
            out.append(d)
    return out


def adb_device_port_sort_key(device: AdbDevice) -> tuple[float, int, str]:
    """Sort TCP/emulator ADB devices by their effective ADB port."""
    serial = device.serial
    if ":" in serial:
        try:
            return int(serial.rsplit(":", 1)[1]), 0, serial
        except ValueError:
            pass
    if serial.startswith("emulator-"):
        try:
            # Emulator serials contain the console port; ADB uses the next port.
            return int(serial.removeprefix("emulator-")) + 1, 1, serial
        except ValueError:
            pass
    return float("inf"), 2, serial


class DeviceNotReady(ConnectionError):
    """The tablet or phone chosen in the settings cannot be used now. Another device never takes its place."""


def is_emulator(serial):
    return serial.startswith(("127.0.0.1:", "emulator-"))


def chosen_serial():
    return str(load_toml_as_dict("cfg/general_config.toml").get("device_serial") or "").strip()


def chosen_device(serial) -> AdbDevice:
    if ":" in serial:
        try:
            adb.connect(serial, timeout=5)
        except Exception:
            pass
    state = {info.serial: info.state for info in adb.list()}.get(serial)
    if state == "unauthorized":
        raise DeviceNotReady("Unlock the tablet or phone and allow USB debugging, then start again.")
    if state != "device":
        raise DeviceNotReady("The tablet or phone in the settings is not connected. Check the cable or choose another device.")
    return adb.device(serial=serial)


def discover_device(verbose: bool = False) -> AdbDevice:
    if serial := chosen_serial():
        return chosen_device(serial)
    preferred_port = load_toml_as_dict("cfg/general_config.toml").get("emulator_port")

    def _safe_connect(port: int):
        dev = adb.connect(f"127.0.0.1:{port}")
        return dev

    if preferred_port:
        try:
            port_str = str(preferred_port).strip()
            if port_str.isdigit():
                port_num = int(port_str)
                if verbose:
                    print(f"Attempting connection to configured preferred port: {port_num}")
                try:
                    _safe_connect(port_num)
                except Exception:
                    pass

                devices = online_devices()
                pref = next((d for d in devices if adb_device_port_sort_key(d)[0] == port_num), None)
                if pref:
                    if verbose:
                        print(f"Successfully connected to configured preferred port: {pref.serial}")
                    return pref
        except Exception as e:
            if verbose:
                print(f"Warning: Error handling preferred port connection: {e}")

    candidates = [5137, 5555, 16384, 7555, 5635, 62001, 62025, 62026, 7556, 7565, 16416] + list(range(5556, 5566)) + list(range(5565, 5756, 10)) + list(range(16385, 16415))

    def _try(port):
        try:
            _safe_connect(port)
        except Exception:
            pass

    with ThreadPoolExecutor(max_workers=len(candidates)) as executor:
        executor.map(_try, candidates)

    devices = online_devices()
    if verbose:
        print(f"Online devices after scan: {[d.serial for d in devices]}")

    if not devices:
        raise ConnectionError("No ADB devices came online after scan.")

    if len(devices) == 1:
        return devices[0]

    sorted_devices = sorted(devices, key=adb_device_port_sort_key)
    chosen = sorted_devices[0]
    print(f"Multiple ADB devices online and no port configured. "
          f"Picking {chosen.serial} (lowest ADB port). Others: "
          f"{[d.serial for d in sorted_devices[1:]]}")
    return chosen

FAST_FRAME_SECONDS = 0.25
LANDSCAPE_SECONDS = 40
EMULATOR_RESTART_SECONDS = 600


class WindowController:
    match_logger = None
    closed = False
    real_device = False

    def __init__(self, max_fps="auto"):
        self.scale_factor = None
        self.scrcpy_size = None
        self.width = None
        self.height = None
        self.width_ratio = None
        self.height_ratio = None
        self.movement_joystick_x, self.movement_joystick_y = None, None
        self.original_movement_joystick = (None, None)
        self.BRAWL_STARS_PACKAGE = load_toml_as_dict("cfg/general_config.toml")["brawl_stars_package"]
        self.verbose_debug = config_bool(
            load_toml_as_dict("cfg/debug_settings.toml").get("verbose_debug"),
            False
        )
        print("Connecting to ADB (might take up to 2 minutes)...")
        try:
            self.device = discover_device(verbose=self.verbose_debug)
            print(f"Connected to device: {self.device.serial}")
            emulator_control.last_serial = self.device.serial
            self.real_device = bool(chosen_serial())
            resized = self.real_device and screen_size.fit(self.device)

            self.frame_lock = threading.Lock()
            # Notified with each new frame (wait_for_new_frame); shares frame_lock.
            self.frame_condition = threading.Condition(self.frame_lock)
            self.last_frame_received_at = 0.0
            self.fast_capture, self.fast_frame_at = None, 0.0
            self.max_fps = max_fps
            self.scrcpy_client = self.new_scrcpy_client()
            self.last_frame = None
            self.last_frame_time = 0.0
            self.last_joystick_pos = (None, None)
            self.FRAME_STALE_TIMEOUT = 15.0
            self.re_apply_movement = config_bool(
                load_toml_as_dict("cfg/debug_settings.toml").get("re_apply_movement"),
                True
            )
            self.debug_view = DebugViewPublisher.from_config()

            self.scrcpy_client.add_listener(scrcpy.EVENT_FRAME, self.on_scrcpy_frame)
            self.scrcpy_client.start(threaded=True)
            self._touch_recovered = False
            atexit.register(self.close)
            print("Scrcpy client started successfully.")
            self.start_fast_capture()
            if self.real_device:
                self.open_on_device(resized)

        except DeviceNotReady:
            self.close()
            raise
        except Exception:
            self.close()
            raise Exception("Error during ADB/scrcpy initialization\nFailed to connect to the emulator/device.\nMake sure you have ADB enabled in your emulator settings. If you don't know how, check https://vimeo.com/1174882529?fl=pl&fe=s.\n if it still doesn't work, check https://discord.com/channels/1205263029269438574/1227618442073342002/1499331741838610433 to try fixing it.")
        self.are_we_moving = False
        self.PID_JOYSTICK = 1
        self.PID_ATTACK = 2
        self.PID_EMOTE = 3

    def open_on_device(self, resized):
        """A tablet can be upright or on another app: the first picture sets where to press, so it must be the game's."""
        if "INJECT_EVENTS" in self.device.shell("input keyevent 0", timeout=10):
            raise DeviceNotReady("The tablet or phone blocks touches from the PC. In its developer options turn on USB debugging (Security settings), then start again.")
        if resized or not self.is_brawl_stars_running():
            self.restart_brawl_stars()
        deadline = time.time() + LANDSCAPE_SECONDS
        while time.time() < deadline:
            frame, _ = self.get_latest_frame()
            if frame is not None and frame.shape[1] > frame.shape[0]:
                return
            time.sleep(0.2)
        raise DeviceNotReady("Brawl Stars did not open on the tablet or phone. Open it there, in the lobby, then start again.")

    def new_scrcpy_client(self):
        limit = {} if self.max_fps == "auto" else {"max_fps": self.max_fps}
        return scrcpy.Client(device=self.device, max_width=0, bitrate=10000000, **limit)

    def start_fast_capture(self):
        general = load_toml_as_dict("cfg/general_config.toml")
        if self.real_device or not config_bool(general.get("mumu_capture"), False):
            return
        try:
            from questpilot.device.mumu_capture import MumuCapture
            port = int(str(self.device.serial).rpartition(":")[2] or 0)
            self.fast_capture = MumuCapture(port, self.on_fast_frame)
            print("Reading the picture straight from MuMuPlayer.")
        except Exception as error:
            print(f"The picture of MuMuPlayer cannot be read directly ({error}): using scrcpy.")

    def store_frame(self, frame):
        with self.frame_condition:
            self.last_frame = frame
            self.last_frame_time = time.time()
            self.last_frame_received_at = time.perf_counter()
            self.frame_condition.notify_all()

    def on_scrcpy_frame(self, frame):
        if frame is None:
            return
        self.scrcpy_size = frame.shape[1], frame.shape[0]
        if time.perf_counter() - self.fast_frame_at > FAST_FRAME_SECONDS:
            self.store_frame(frame)

    def on_fast_frame(self, frame):
        """Same size as the video of scrcpy, which rounds it to multiples of 8."""
        if not self.scrcpy_size:
            return
        if (frame.shape[1], frame.shape[0]) != self.scrcpy_size:
            frame = cv2.resize(frame, self.scrcpy_size)
        self.fast_frame_at = time.perf_counter()
        self.store_frame(frame)

    def get_latest_frame(self):
        with self.frame_lock:
            if self.last_frame is None:
                return None, 0.0
            return self.last_frame, self.last_frame_time

    def wait_for_new_frame(self, last_received_at, timeout=0.1):
        """Block until a frame newer than last_received_at arrives; False on timeout."""
        with self.frame_condition:
            return self.frame_condition.wait_for(
                lambda: self.last_frame is not None and self.last_frame_received_at != last_received_at,
                timeout=timeout,
            )

    def screenshot_with_timing(self):
        """The latest frame, its arrival time (perf_counter) and its Android timestamp (not read here: None)."""
        self.screenshot()
        with self.frame_lock:
            return self.last_frame, self.last_frame_received_at, None

    def force_rediscover(self) -> bool:
        print("Restarting ADB server and re-discovering device.")
        try:
            self.scrcpy_client.stop()
        except Exception:
            pass
        restart_adb_server()
        try:
            new_dev = discover_device(self.verbose_debug)
        except ConnectionError:
            return False
        self.device = new_dev
        print(f"Re-discovered device: {self.device.serial}")
        return True

    def reconnect_scrcpy(self, max_retries=3):
        for attempt in range(1, max_retries + 1):
            if self.closed:
                return False
            print(f"Scrcpy reconnect attempt {attempt}/{max_retries}")
            try:
                self.scrcpy_client.stop()
            except Exception:
                pass
            time.sleep(1)

            with self.frame_lock:
                self.last_frame = None
                self.last_frame_time = 0.0

            self.are_we_moving = False
            self.last_joystick_pos = (None, None)

            try:
                _ = self.device.get_state()
            except Exception:
                if not self.force_rediscover():
                    print("Device gone and re-discovery failed.")
                    time.sleep(2 * attempt)
                    continue

            try:
                self.scrcpy_client = self.new_scrcpy_client()
                self.scrcpy_client.add_listener(scrcpy.EVENT_FRAME, self.on_scrcpy_frame)
                self.scrcpy_client.start(threaded=True)
            except Exception as e:
                print(f"Scrcpy client creation failed: {e}")
                time.sleep(2 * attempt)
                continue

            deadline = time.time() + 8
            while time.time() < deadline:
                _, ft = self.get_latest_frame()
                if ft > 0 and (time.time() - ft) < 2:
                    print(f"Scrcpy feed restored on attempt {attempt}")
                    return True
                time.sleep(0.5)

            print(f"Attempt {attempt} did not restore frame feed")
            time.sleep(2 * attempt)

        print("All scrcpy reconnect attempts exhausted")
        return False

    def restart_emulator(self):
        """Last way to get a dead connection back; False when this is not a MuMuPlayer, or it was just tried."""
        wanted = config_bool(load_toml_as_dict("cfg/general_config.toml").get("restart_emulator_on_adb_crash"), True)
        if self.real_device or self.closed or not wanted or time.time() - self.emulator_restarted_at < EMULATOR_RESTART_SECONDS:
            return False
        self.emulator_restarted_at = time.time()
        if self.fast_capture:
            self.fast_capture.stop()
            self.fast_capture = None
        if not emulator_control.restart(emulator_control.last_serial) or not self.reconnect_scrcpy():
            return False
        self.start_fast_capture()
        self.open_brawl_stars()
        self.restarted_at = time.time()
        print("MuMuPlayer restarted.")
        return True

    restarted_at = 0
    emulator_restarted_at = 0

    def with_reconnect(self, action):
        """Run an ADB action; when it fails, connect again and try once more."""
        try:
            return action()
        except Exception as error:
            print(f"ADB did not answer ({type(error).__name__}), connecting again.")
            if not self.reconnect_scrcpy():
                raise
            return action()

    def open_brawl_stars(self):
        if self.real_device:
            self.close_floating_windows()
        self.with_reconnect(lambda: self.device.app_start(self.BRAWL_STARS_PACKAGE))

    def restart_brawl_stars(self):
        self.with_reconnect(lambda: self.device.app_stop(self.BRAWL_STARS_PACKAGE))
        time.sleep(1)
        self.close_notification_panel()
        self.open_brawl_stars()
        time.sleep(3)
        self.restarted_at = time.time()
        print("Brawl stars restarted successfully.")

    def close_notification_panel(self):
        """Android's notification panel stays over the game even when the game restarts; does nothing when closed."""
        try:
            self.device.shell("cmd statusbar collapse", timeout=5)
        except Exception as e:
            print(f"Notification panel not closed ({type(e).__name__}).")

    def close_floating_windows(self):
        """Close the apps in a small window over the game: opening the game or going Home leaves them there."""
        try:
            tasks = re.findall(r"\* Task\{\S+ #(\d+) ([^}]*mode=freeform)", self.device.shell("dumpsys activity activities", timeout=10))
            for task in {number for number, about in tasks if self.BRAWL_STARS_PACKAGE.strip() not in about}:
                self.device.shell(f"am stack remove {task}", timeout=5)
        except Exception as e:
            print(f"Floating windows not closed ({type(e).__name__}).")

    def is_game_running(self):
        """False when the game's process is gone: its start screen can stay in front without it."""
        out = self.device.shell(f"pidof {self.BRAWL_STARS_PACKAGE.strip()}; echo checked", timeout=5).split()
        return "checked" not in out or len(out) > 1

    def game_file_table_size(self):
        """Open-file table of the game, a power of two: 32768 means more than 16384 files, half of Android's limit."""
        try:
            out = self.device.shell(f"grep FDSize /proc/$(pidof {self.BRAWL_STARS_PACKAGE.strip()})/status", timeout=5)
            return int(out.split()[-1])
        except Exception:
            return 0

    def close_emulator_ad(self):
        """Close MuMu's full-screen ad over the game; True when there was one."""
        try:
            if "package=com.mumu.store" not in self.device.shell("dumpsys window windows | grep package=", timeout=5):
                return False
        except Exception:
            return False
        print("Emulator ad over the game, closing it.")
        self.press("close_emulator_ad")
        time.sleep(1)
        return True

    def is_brawl_stars_running(self):
        try:
            return self.is_brawl_stars_package(self.device.app_current().package.strip())
        except Exception as e:
            print(f"Error checking if Brawl Stars is running: {e}")
            return False

    def is_brawl_stars_package(self, opened_app):
        """Is this foreground package Brawl Stars? A known Brawl Stars package other than the configured one
        becomes the configured one."""
        if opened_app in KNOWN_BS_PACKAGES and opened_app != self.BRAWL_STARS_PACKAGE:
            general_config = load_toml_as_dict("cfg/general_config.toml")
            general_config["brawl_stars_package"] = opened_app
            save_dict_as_toml(general_config, "cfg/general_config.toml")
            self.BRAWL_STARS_PACKAGE = opened_app
            invalidate_toml_cache("cfg/general_config.toml")
            print(f"Detected Brawl Stars running under the '{opened_app}' package. Updating configuration to match.")
        return opened_app == self.BRAWL_STARS_PACKAGE.strip()

    def screenshot(self):
        frame, frame_time = self.get_latest_frame()

        deadline = time.time() + 15
        while frame is None:
            if time.time() > deadline:
                raise ConnectionError(
                    "No frame received from scrcpy within 15s. "
                    "Check USB/emulator connection."
                )
            print("Waiting for first frame...")
            time.sleep(0.1)
            frame, frame_time = self.get_latest_frame()

        age = time.time() - frame_time
        if frame_time > 0 and age > self.FRAME_STALE_TIMEOUT:
            print(f"WARNING: scrcpy frame is {age:.1f}s stale -- feed may be frozen")

        if not self.width or not self.height:
            self.width = frame.shape[1]
            self.height = frame.shape[0]
            if (self.width, self.height) != (brawl_stars_width, brawl_stars_height):
                print(f"WARNING: Unexpected resolution: {self.width}x{self.height}. Expected {brawl_stars_width}x{brawl_stars_height}. Please set your emulator resolution to 1920x1080 for best results.")
            self.width_ratio = self.width / brawl_stars_width
            self.height_ratio = self.height / brawl_stars_height
            movement_joystick = press_coords_dict.get("movement_joystick", [180, 900])
            self.movement_joystick_x, self.movement_joystick_y = movement_joystick[0] * self.width_ratio, movement_joystick[1] * self.height_ratio
            self.original_movement_joystick = (self.movement_joystick_x, self.movement_joystick_y)
            self.scale_factor = min(self.width_ratio, self.height_ratio)
            if not getattr(self, "_touch_recovered", True):
                self._touch_recovered = True
                self.recover_touch_input()
                frame, frame_time = self.get_latest_frame()
                if frame is not None:
                    return frame
        return frame

    def reset_to_default_resolution(self):
        print("Resetting window controller dimensions to 1920x1080 and updating scale ratios...")
        self.width = brawl_stars_width
        self.height = brawl_stars_height
        self.width_ratio = self.width / brawl_stars_width
        self.height_ratio = self.height / brawl_stars_height
        movement_joystick = press_coords_dict.get("movement_joystick", [180, 900])
        self.movement_joystick_x, self.movement_joystick_y = movement_joystick[0] * self.width_ratio, movement_joystick[1] * self.height_ratio
        self.original_movement_joystick = (self.movement_joystick_x, self.movement_joystick_y)
        self.scale_factor = min(self.width_ratio, self.height_ratio)

    def recover_touch_input(self):
        """A previous session can leave a finger down, and then every tap is ignored. Lift it and reconnect scrcpy so the next tap is a fresh press."""
        client = getattr(self, "scrcpy_client", None)
        if client is not None and client.resolution:
            try:
                client.control.touch(8, 8, scrcpy.ACTION_UP, -1)
                time.sleep(0.05)
            except Exception as exc:
                print(f"Could not lift a leftover touch: {exc}")
        if not self.reconnect_scrcpy():
            print("Touch input was not reset; taps may be ignored until the emulator is restarted.")

    def touch_down(self, x, y, pointer_id=0):
        started = time.perf_counter()
        try:
            try:
                self.scrcpy_client.control.touch(int(x), int(y), scrcpy.ACTION_DOWN, pointer_id)
            except Exception as e:
                print(f"Error during touch_down at ({x}, {y}) with pointer_id {pointer_id}: {e}")
                if self.reconnect_scrcpy() :
                    try:
                        self.scrcpy_client.control.touch(int(x), int(y), scrcpy.ACTION_DOWN, pointer_id)
                    except Exception as e2:
                        print(f"Retry after reconnect failed during touch_down at ({x}, {y}) with pointer_id {pointer_id}: {e2}")
        finally:
            if self.match_logger is not None:
                self.match_logger.log_touch("down", x, y, pointer_id, started, time.perf_counter())

    def touch_move(self, x, y, pointer_id=0):
        started = time.perf_counter()
        try:
            try:
                self.scrcpy_client.control.touch(int(x), int(y), scrcpy.ACTION_MOVE, pointer_id)
            except Exception as e:
                print(f"Error during touch_move at ({x}, {y}) with pointer_id {pointer_id}: {e}")
                if self.reconnect_scrcpy():
                    try:
                        self.scrcpy_client.control.touch(int(x), int(y), scrcpy.ACTION_MOVE, pointer_id)
                    except Exception as e2:
                        print(f"Retry after reconnect failed during touch_move at ({x}, {y}) with pointer_id {pointer_id}: {e2}")
        finally:
            if self.match_logger is not None:
                self.match_logger.log_touch("move", x, y, pointer_id, started, time.perf_counter())

    def touch_up(self, x, y, pointer_id=0):
        started = time.perf_counter()
        try:
            try:
                self.scrcpy_client.control.touch(int(x), int(y), scrcpy.ACTION_UP, pointer_id)
            except Exception as e:
                print(f"Error during touch_up at ({x}, {y}) with pointer_id {pointer_id}: {e}")
                if self.reconnect_scrcpy():
                    try:
                        self.scrcpy_client.control.touch(int(x), int(y), scrcpy.ACTION_UP, pointer_id)
                    except Exception as e2:
                        print(f"Retry after reconnect failed during touch_up at ({x}, {y}) with pointer_id {pointer_id}: {e2}")
        finally:
            if self.match_logger is not None:
                self.match_logger.log_touch("up", x, y, pointer_id, started, time.perf_counter())

    def move(self, x, y):
        if not self.are_we_moving:
            if self.original_movement_joystick[0] is not None:
                self.movement_joystick_x = self.original_movement_joystick[0] + random.randint(-15, 15) * self.width_ratio
                self.movement_joystick_y = self.original_movement_joystick[1] + random.randint(-15, 15) * self.height_ratio
            else:
                self.movement_joystick_x = 180 * self.width_ratio + random.randint(-15, 15) * self.width_ratio
                self.movement_joystick_y = 900 * self.height_ratio + random.randint(-15, 15) * self.height_ratio
        target_x = self.movement_joystick_x + x
        target_y = self.movement_joystick_y + y
        if not self.are_we_moving:
            self.touch_down(self.movement_joystick_x, self.movement_joystick_y, pointer_id=self.PID_JOYSTICK)
            time.sleep(0.05)
            self.touch_move(target_x, target_y, pointer_id=self.PID_JOYSTICK)
            self.are_we_moving = True
            self.last_joystick_pos = (target_x, target_y)
            return

        if not self.re_apply_movement and self.last_joystick_pos == (target_x, target_y):
            return

        self.touch_move(target_x, target_y, pointer_id=self.PID_JOYSTICK)
        self.last_joystick_pos = (target_x, target_y)

    def release_movement(self):
        if self.are_we_moving:
            self.touch_up(self.movement_joystick_x, self.movement_joystick_y, pointer_id=self.PID_JOYSTICK)
            self.are_we_moving = False
            self.last_joystick_pos = (None, None)

    def tap_point(self, x, y, key=None, spread=(10, 10)):
        """A random point of the button called key, or around x, y when it has no area or was moved out of it."""
        wr, hr = self.width_ratio, self.height_ratio
        left, top, right, bottom = TAP_AREAS.get(key, (0, 0, 0, 0))
        if left * wr <= x <= right * wr and top * hr <= y <= bottom * hr:
            x, y = random.uniform(left, right) * wr, random.uniform(top, bottom) * hr
        else:
            x += random.uniform(-spread[0], spread[0]) * wr
            y += random.uniform(-spread[1], spread[1]) * hr
        return max(0, min(self.width - 1, int(x))), max(0, min(self.height - 1, int(y)))

    def click(self, x: int, y: int, delay=0.02, already_include_ratio=True, touch_up=True, touch_down=True, key=None, spread=(10, 10)):
        if not already_include_ratio:
            x = x * self.width_ratio
            y = y * self.height_ratio
        if touch_down:
            x, y = self.tap_point(x, y, key, spread)
            self._click_position = (x, y)
            self.touch_down(x, y, pointer_id=self.PID_ATTACK)
        elif touch_up:
            x, y = getattr(self, "_click_position", (x, y))
        time.sleep(delay)
        if touch_up: self.touch_up(x, y, pointer_id=self.PID_ATTACK)

    def press_position(self, key):
        x, y = press_coords_dict[key]
        return x * self.width_ratio, y * self.height_ratio

    def can_proceed(self):
        frame, _ = self.get_latest_frame()
        return frame is not None and not is_in_loading_screen(frame)

    def press(self, key, delay=0.02, touch_up=True, touch_down=True):
        if key not in press_coords_dict:
            return
        if key == "proceed" and touch_down and not self.can_proceed():
            return False
        x, y = press_coords_dict[key]
        target_x = x * self.width_ratio
        target_y = y * self.height_ratio
        self.click(target_x, target_y, delay, touch_up=touch_up, touch_down=touch_down, key=key)
        return True

    def press_through_android(self, key):
        """A longer tap sent with Android's own command, for when the game ignores press()."""
        if key == "proceed" and not self.can_proceed():
            return
        x, y = self.tap_point(*self.press_position(key), key)
        try:
            self.device.shell(f"input swipe {x} {y} {x} {y} 120", timeout=5)
        except Exception as exc:
            print(f"Failed to tap through ADB: {exc}")

    def type_text(self, text: str) -> bool:
        """Type ASCII text into the currently focused Android input field."""
        text = str(text)
        if not text:
            return True
        if not text.isascii():
            print(f"Cannot type non-ASCII text through ADB: {text!r}")
            return False

        try:
            # Android's `input text` command uses %s to represent a space.
            # Right after the emulator starts this can take many seconds.
            self.device.shell(["input", "text", text.replace(" ", "%s")], timeout=25)
            if self.real_device:
                # Enter: the keyboard of the device would stay open over the game.
                self.device.shell("input keyevent 66", timeout=5)
            return True
        except Exception as exc:
            print(f"Failed to type text through ADB: {exc}")
            return False

    def swipe(self, start_x, start_y, end_x, end_y, duration=0.2, aimed=False):
        """Never twice from the same point. An aimed swipe moves only along its own line, which keeps its direction."""
        dist_x = end_x - start_x
        dist_y = end_y - start_y
        distance = math.sqrt(dist_x ** 2 + dist_y ** 2)

        if distance == 0:
            return

        if aimed:
            shift = random.uniform(-10, 10) * (self.scale_factor or 1)
            shift_x, shift_y = dist_x / distance * shift, dist_y / distance * shift
        else:
            shift_x, shift_y = random.uniform(-25, 25) * self.width_ratio, random.uniform(-25, 25) * self.height_ratio
        start_x, end_x = start_x + shift_x, end_x + shift_x
        start_y, end_y = start_y + shift_y, end_y + shift_y

        step_len = 25
        steps = max(int(distance / step_len), 1)
        step_delay = duration / steps

        self.touch_down(int(start_x), int(start_y), pointer_id=self.PID_ATTACK)
        for i in range(1, steps + 1):
            t = i / steps
            cx = start_x + dist_x * t
            cy = start_y + dist_y * t
            time.sleep(step_delay)
            self.touch_move(int(cx), int(cy), pointer_id=self.PID_ATTACK)
        self.touch_up(int(end_x), int(end_y), pointer_id=self.PID_ATTACK)

    def close(self):
        """Safe to call more than once, and on a controller that did not finish connecting."""
        if self.closed:
            return
        self.closed = True
        atexit.unregister(self.close)
        if self.match_logger is not None:
            self.match_logger.shutdown()
        if getattr(self, "debug_view", None):
            try:
                self.debug_view.close()
            except Exception as exc:
                print(f"Debug view close failed: {exc}")
        if getattr(self, "fast_capture", None):
            self.fast_capture.stop()
        if getattr(self, "scrcpy_client", None):
            self.stop_scrcpy_with_timeout()
        if self.real_device:
            screen_size.restore(self.device)

    def stop_scrcpy_with_timeout(self, timeout=2.0):
        def stop_client():
            try:
                self.scrcpy_client.stop()
            except Exception as exc:
                print(f"Scrcpy stop failed: {exc}")

        stop_thread = threading.Thread(target=stop_client, daemon=True, name="scrcpy-stop")
        stop_thread.start()
        stop_thread.join(timeout=timeout)
        if stop_thread.is_alive():
            print("Scrcpy stop is still running in the background; continuing shutdown.")
