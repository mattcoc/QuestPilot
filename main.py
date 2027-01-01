from questpilot.device.process_tuning import tune_process

# Before anything imports numpy (its BLAS reserves memory per thread at import), and before the bot's threads start.
tune_process()

import argparse
import inspect
import os
import sys
import tomllib
from pathlib import Path

# Monkey-patch inspect.getfile to prevent Nuitka + PyTorch crash
_original_getfile = inspect.getfile
def _patched_getfile(obj):
    res = _original_getfile(obj)
    return res if res is not None else "<unknown_nuitka_file>"

inspect.getfile = _patched_getfile


if __name__ == "__main__" and len(sys.argv) >= 9 and sys.argv[1] == "--debug-viewer-worker":
    from questpilot.device.debug_view import DEFAULT_DEBUG_VIEW_FPS, run_viewer_worker

    run_viewer_worker(
        shared_memory_name=sys.argv[2],
        debug_memory_name=sys.argv[3],
        height=int(sys.argv[4]),
        width=int(sys.argv[5]),
        channels=int(sys.argv[6]),
        dtype_text=sys.argv[7],
        title=sys.argv[8],
        clip_fps=float(sys.argv[9]) if len(sys.argv) >= 10 else DEFAULT_DEBUG_VIEW_FPS,
        record_clips=(len(sys.argv) >= 11 and sys.argv[10] == "1"),
    )
    sys.exit(0)

if __name__ == "__main__" and getattr(sys, "frozen", False):
    os.chdir(Path(sys.executable).resolve().parent)
    from questpilot import updater

    if len(sys.argv) == 4 and sys.argv[1] == "--finish-update":
        updater.finish(*sys.argv[2:])
        sys.exit(0)
    if sys.stdout is None:
        from questpilot.webui.desktop import console_log_path, redirect_standard_streams

        redirect_standard_streams(console_log_path())
    updater.clean_up()

def parse_cli_args(argv=None):
    parser = argparse.ArgumentParser(
        prog="QuestPilot",
        description="QuestPilot, a Brawl Stars bot that plays for the quests. Based on PylaAI.",
    )
    parser.add_argument(
        "--no-console",
        action="store_true",
        help="Hide QuestPilot's own console and write output to a log file.",
    )
    interface_group = parser.add_mutually_exclusive_group()
    interface_group.add_argument(
        "--desktop",
        dest="interface_mode",
        action="store_const",
        const="desktop",
        help="Force the UI to open in the integrated pywebview window.",
    )
    interface_group.add_argument(
        "--web",
        "--browser",
        "--no-webapp",
        dest="interface_mode",
        action="store_const",
        const="browser",
        help="Force the UI to open in the system browser instead of pywebview.",
    )
    interface_group.add_argument(
        "--headless",
        dest="interface_mode",
        action="store_const",
        const="headless",
        help="Force headless mode: serve the local web UI without opening it.",
    )
    parser.add_argument(
        "--benchmark",
        action="store_true",
        help="Test the emulator delay and this PC's processing, print the report and exit.",
    )
    parser.add_argument(
        "--frame-age",
        action="store_true",
        help="With --benchmark: also measure the one-way frame age (installs a small test app for the test).",
    )
    parser.add_argument(
        "--input-latency",
        action="store_true",
        help="With --benchmark: also measure the touch input latency (installs a small test app for the test).",
    )
    parser.add_argument(
        "--ping",
        action="store_true",
        help="With --benchmark: also measure the round trip to the Brawl Stars game server (TCP handshakes, no data).",
    )
    args, _unknown_args = parser.parse_known_args(argv)
    return args


INTERFACE_MODES = frozenset({"desktop", "browser", "headless"})


def _startup_project_root():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path.cwd().resolve()


def load_saved_interface_mode(config_path=None):
    path = Path(config_path) if config_path is not None else _startup_project_root() / "cfg" / "general_config.toml"
    try:
        with path.open("rb") as config_file:
            configured_mode = str(tomllib.load(config_file).get("interface_mode", "desktop")).strip().lower()
    except (OSError, tomllib.TOMLDecodeError) as error:
        print(f"Could not read interface_mode from {path}: {error}. Using desktop mode.")
        return "desktop"

    if configured_mode not in INTERFACE_MODES:
        print(f"Unknown interface_mode {configured_mode!r} in {path}. Using desktop mode.")
        return "desktop"
    return configured_mode


def resolve_interface_mode(cli_args, config_path=None):
    return cli_args.interface_mode or load_saved_interface_mode(config_path)


# Parse these before the heavy application imports so console hiding happens as
# early as possible. Imported modules receive harmless default values.
CLI_ARGS = parse_cli_args(sys.argv[1:] if __name__ == "__main__" else [])
INTERFACE_MODE = resolve_interface_mode(CLI_ARGS)
CONSOLE_HIDDEN = False
CONSOLE_LOG_FILE = None

if CLI_ARGS.no_console:
    from questpilot.webui.desktop import console_log_path, hide_console

    CONSOLE_LOG_FILE = console_log_path()
    CONSOLE_HIDDEN = hide_console(CONSOLE_LOG_FILE)

if CLI_ARGS.no_console and not CONSOLE_HIDDEN:
    print(
        "--no-console ignored: this console belongs to the terminal QuestPilot was "
        "started from, so output stays here."
    )


from adbutils import AdbError
from questpilot import __version__
import socket
import threading
import time
from questpilot.ball_model import download_ball_model
from questpilot import playstyle_options
from questpilot.match.lobby_automation import LobbyAutomation
from questpilot.match.play import Play
from questpilot.match.stage_manager import StageManager
from questpilot.match.state_finder import get_state
from questpilot.match.time_management import TimeManagement
from questpilot.utils import load_toml_as_dict, current_wall_model_is_latest, api_base_url, load_pyla_script, save_brawler_data, \
    clean_queue, DISCORD_LINK, normalize_brawler_filename
from questpilot.utils import get_brawler_list, update_missing_brawlers_info, check_version, notify_user, update_wall_model_classes, get_latest_wall_model_file, cprint
from questpilot.utils import save_screen
from questpilot.device.window_controller import WindowController

BLIND_PRESS_SECONDS = 15


def apply_play_order(queue_data):
    play_order = str(load_toml_as_dict("cfg/general_config.toml").get("play_order", "in_order")).strip().lower()
    if play_order == "lowest_to_highest":
        ordered_data = sorted(queue_data, key=lambda item: int(item.get("trophies", 0) or 0))
    elif play_order == "highest_to_lowest":
        ordered_data = sorted(queue_data, key=lambda item: int(item.get("trophies", 0) or 0), reverse=True)
    else:
        return queue_data

    for item in ordered_data:
        item["automatically_pick"] = True
    return ordered_data


# Screen state checks (state_checker_loop): seconds between checks, and how often a full check runs while playing.
STATE_CHECK_INTERVAL = 0.1
LOADING_RESTART_SECONDS = 150
UNKNOWN_SCREEN_RESTART_SECONDS = 90
STATE_CHECK_INTERVAL_PLAYING = 0.3
STATE_CHECK_INTERVAL_MENUS = 0.5
PLAYER_SEEN_SECONDS = 1.0
FULL_STATE_CHECK_SECONDS = 2.0
# Longest wait of the main loop for a new picture.
FRAME_WAIT_SECONDS = 0.05


class ForegroundAppCheck(threading.Thread):
    """One ADB query of the foreground app; result: (package, is it Brawl Stars, error or None, is its process alive)."""

    def __init__(self, window_controller):
        super().__init__(daemon=True, name="pyla-app-check")
        self.window_controller = window_controller
        self.result = (None, True, None, True)
        self.started_at = time.time()
        self.start()

    def run(self):
        try:
            self.window_controller.close_notification_panel()
            opened_app = self.window_controller.device.app_current().package.strip()
            in_front = self.window_controller.is_brawl_stars_package(opened_app)
            self.result = (opened_app, in_front, None, not in_front or self.window_controller.is_game_running())
        except Exception as exc:  # AdbError and friends: handled by reconnecting, as a failed check always was
            self.result = (None, False, exc, True)


def pyla_main(discord_bot, queue_data, stop_event=None, runtime_control=None):
    class Main:
        def __init__(self):
            current_playstyle = load_toml_as_dict("cfg/bot_config.toml").get("current_playstyle", "default_up.pyla")
            try:
                self.max_fps = int(load_toml_as_dict("cfg/general_config.toml")['max_fps'])
            except ValueError:
                self.max_fps = None

            if self.max_fps:
                self.window_controller = WindowController(self.max_fps)
            else:
                self.window_controller = WindowController()
            data = clean_queue(queue_data)
            data = apply_play_order(data)
            if not data:
                raise ValueError("No valid brawler data found. Please add a brawler configuration in the UI before starting the bot.")
            save_brawler_data(data)
            print("Starting with queue data:", data)
            self.playstyle = current_playstyle
            self.playstyle_info, pyla_code = load_pyla_script(current_playstyle)
            self.Play = Play(*self.load_models(), self.window_controller, pyla_code)
            self.Play.options = playstyle_options.values(current_playstyle, self.playstyle_info)
            self.Time_management = TimeManagement()
            self.lobby_automator = LobbyAutomation(self.window_controller)
            self.runtime_control = runtime_control
            self.Stage_manager = StageManager(data, self.lobby_automator, self.window_controller, self.playstyle_info, self.get_latest_state, runtime_control=runtime_control)
            self.Stage_manager.coach.tunable = "tuning" in pyla_code
            self.states_requiring_data = ["lobby"]
            from questpilot.match.frozen_screen import (FROZEN_SCREEN_RESTART_SECONDS, NO_DETECTIONS_RESTART_SECONDS,
                                       FrozenScreenWatch, load_threshold)
            thresholds = load_toml_as_dict("cfg/time_tresholds.toml")
            # Only the player counts: a match can go minutes without an enemy in view.
            self.no_detections_action_threshold = load_threshold(thresholds, "no_detections_restart",
                                                                 NO_DETECTIONS_RESTART_SECONDS)
            self.frozen_screen_watch = FrozenScreenWatch(load_threshold(thresholds, "frozen_screen_restart",
                                                                        FROZEN_SCREEN_RESTART_SECONDS))
            self.state = None
            self.stop_event = stop_event
            self.state_lock = threading.Lock()
            self.latest_state_frame_time = 0.0
            self.max_cached_state_age = 1.0
            self.state_checker_stop_event = threading.Event()
            self.state_checker_thread = None
            self._app_check = None
            self.dead_checks = 0
            self.loading_since = None
            self.loading_restarts = 0
            self.unknown_since = None
            self.update_trophy_observer()

            self.run_for_minutes = int(load_toml_as_dict("cfg/general_config.toml")['run_for_minutes'])
            self.webhook_ping_every_minutes = load_toml_as_dict("cfg/webhook_config.toml")['ping_every_x_minutes']
            self.time_since_last_webhook_ping = time.time()
            self.start_time = time.time()
            self.time_to_stop = False
            self.in_cooldown = False
            self.cooldown_start_time = 0
            self.cooldown_duration = 3 * 60
            self.window_controller.screenshot()
            discord_bot.set_window_controller(self.window_controller)
            self.start_state_checker()
            print("Initialization complete, starting main loop.")
            self.picked_first_brawler = False
            self.time_since_checked_if_brawl_stars_crashed = time.time()
            self.check_if_brawl_stars_crashed_timer = load_toml_as_dict("cfg/time_tresholds.toml")["check_if_brawl_stars_crashed"]
            self.ping_when_stuck = load_toml_as_dict("cfg/webhook_config.toml")["ping_when_stuck"]

        def follow_playstyle(self):
            """Use the play style of the brawler in play, or the common one. Changed between matches only."""
            items = self.Stage_manager.brawlers_pick_data
            playing = normalize_brawler_filename(items[0]["brawler"])
            wanted = (next((item["playstyle"] for item in items if item.get("playstyle")
                            and normalize_brawler_filename(item["brawler"]) == playing), None)
                      or load_toml_as_dict("cfg/bot_config.toml").get("current_playstyle", "default_up.pyla"))
            if wanted == self.playstyle:
                self.Play.options = playstyle_options.values(wanted, self.playstyle_info)
                return
            self.playstyle = wanted
            info, pyla_code = load_pyla_script(wanted)
            if not pyla_code.strip():
                print(f"The play style {wanted} cannot be read, keeping the previous one.")
                return
            self.playstyle_info = self.Stage_manager.playstyle_info = info
            self.Play.use_script(pyla_code)
            self.Play.options = playstyle_options.values(wanted, info)
            self.Stage_manager.coach.style = info.get("name", "")
            self.Stage_manager.coach.tunable = "tuning" in pyla_code
            print(f"Play style: {info.get('name') or wanted}.")

        def update_trophy_observer(self):
            current_brawler_data = self.Stage_manager.brawlers_pick_data[0]
            self.Stage_manager.Trophy_observer.win_streak = current_brawler_data['win_streak']
            self.Stage_manager.Trophy_observer.current_trophies = current_brawler_data['trophies']
            self.Stage_manager.Trophy_observer.current_wins = current_brawler_data['wins'] if current_brawler_data['wins'] != "" else 0

        @staticmethod
        def load_models():
            folder_path = "./models/"
            return [
                folder_path + 'mainInGameModel.onnx',
                folder_path + 'tileDetector.onnx',
            ]

        def restart_brawl_stars(self):
            self.window_controller.restart_brawl_stars()
            self.time_since_checked_if_brawl_stars_crashed = time.time()
            self.Play.time_since_detections["player"] = time.time()
            self.Play.time_since_detections["enemy"] = time.time()
            self.frozen_screen_watch.reset()
            if not self.window_controller.is_brawl_stars_running():
                ping_when_stuck = load_toml_as_dict("cfg/webhook_config.toml")["ping_when_stuck"]
                if ping_when_stuck:
                    screenshot = self.window_controller.screenshot()
                    notify_user("bot_is_stuck", screenshot, self.Stage_manager)
                    print("Bot got stuck. User notified.")
                print("Shutting down.")
                self.window_controller.release_movement()
                self.window_controller.close()
                discord_bot.set_window_controller(None)
                sys.exit(1)

        def should_stop(self):
            return bool(self.stop_event and self.stop_event.is_set()) or bool(self.runtime_control and self.runtime_control.should_stop())

        def should_pause(self):
            return bool(self.runtime_control and self.runtime_control.should_pause())

        def should_rest(self):
            return bool(self.runtime_control and self.runtime_control.should_rest())

        def restart_emulator(self):
            if not self.window_controller.restart_emulator():
                return False
            now = time.time()
            self.time_since_checked_if_brawl_stars_crashed = now
            self.Play.time_since_detections.update(player=now, enemy=now)
            self.frozen_screen_watch.reset()
            return True

        def check_loading(self, state, now):
            """The loading screen that never ends: restart the game, and the emulator when that was not enough."""
            if state != "loading":
                self.loading_since = None
                if state == "lobby":
                    self.loading_restarts = 0
                return
            self.loading_since = self.loading_since or now
            waited = now - self.loading_since
            if waited < LOADING_RESTART_SECONDS * (1 if self.loading_restarts < 3 else 2):
                return
            self.loading_since = None
            self.loading_restarts += 1
            print(f"Still loading after {waited:.0f}s -- restarting")
            if self.loading_restarts < 2 or not self.restart_emulator():
                self.restart_brawl_stars()

        def check_unknown_screen(self, state, now):
            """A screen that is not recognised and where no brawler shows up is not a match: restart the game."""
            if state != "match":
                self.unknown_since = None
                return
            self.unknown_since = max(self.unknown_since or now, *self.Play.time_since_detections.values())
            if now - self.unknown_since < UNKNOWN_SCREEN_RESTART_SECONDS:
                return
            print(f"Unknown screen for {now - self.unknown_since:.0f}s -- restarting Brawl Stars")
            save_screen("unknown_screen", self.window_controller.screenshot())
            self.unknown_since = None
            self.restart_brawl_stars()

        def reconnect_or_restart(self):
            """Get the picture back: connect again, else restart the emulator, else the game."""
            if self.window_controller.reconnect_scrcpy():
                return
            if self.restart_emulator():
                return
            print("Reconnect failed -- restarting Brawl Stars")
            self.restart_brawl_stars()

        def sleep_interruptible(self, duration, allow_pause=True, poll_interval=0.1):
            end_time = time.time() + duration
            while time.time() < end_time:
                if self.should_stop():
                    return "stop"
                if allow_pause and self.should_pause():
                    return "pause"
                time.sleep(min(poll_interval, max(end_time - time.time(), 0)))
            return None

        def stop_gracefully(self):
            cprint("Shutting down gracefully", "#AAE5A4")
            self.stop_state_checker()
            self.window_controller.release_movement()
            self.window_controller.close()
            discord_bot.set_window_controller(None)

        def start_state_checker(self):
            if self.state_checker_thread and self.state_checker_thread.is_alive():
                return
            self.state_checker_stop_event.clear()
            self.state_checker_thread = threading.Thread(
                target=self.state_checker_loop,
                daemon=True,
                name="pyla-state-checker"
            )
            self.state_checker_thread.start()

        def stop_state_checker(self):
            self.state_checker_stop_event.set()
            if self.state_checker_thread and self.state_checker_thread.is_alive():
                self.state_checker_thread.join(timeout=1.0)

        def set_latest_state(self, state):
            with self.state_lock:
                self.state = state

        def get_latest_state(self):
            with self.state_lock:
                return self.state

        def handle_detected_state(self, state):
            if state is None:
                return
            self.set_latest_state(state)
            if state != "match":
                self.Play.match_logger.stop("state_changed", state)

            print(f"State: {state}")
            frame_data = None
            self.Stage_manager.do_state(state, frame_data)
            if state != "match":
                self.follow_playstyle()
            if state != "match":
                self.Play.time_since_last_proceeding = time.time()

        def state_checker_loop(self):
            last_checked_frame_time = 0.0
            last_full_check = 0.0
            while not self.state_checker_stop_event.is_set():
                frame, frame_time = self.window_controller.get_latest_frame()
                if frame is None or frame_time <= last_checked_frame_time:
                    self.state_checker_stop_event.wait(0.01)
                    continue

                last_checked_frame_time = frame_time
                # While the player is played only the end screen can come next, so the other screens are skipped,
                # except in one check every FULL_STATE_CHECK_SECONDS (a screen that covers a visible player).
                now = time.time()
                end_screen_only = self.is_playing() and now - last_full_check < FULL_STATE_CHECK_SECONDS
                if not end_screen_only:
                    last_full_check = now
                try:
                    self.set_latest_state(get_state(frame, playing=end_screen_only))
                except Exception as e:
                    print(f"State checker failed: {e}")
                self.state_checker_stop_event.wait(self.state_check_interval())

        def is_playing(self):
            """In a match with the player seen within PLAYER_SEEN_SECONDS."""
            play = getattr(self, "Play", None)
            return (play is not None and self.get_latest_state() == "match"
                    and time.time() - play.time_since_player_last_found < PLAYER_SEEN_SECONDS)

        def state_check_interval(self):
            """Seconds between screen state checks: less often while the player is being played, when only the end
            of the match has to be noticed, and on recognised menu screens (lobby, matchmaking, end screens, ...),
            where noticing the next screen up to half a second later costs nothing. A match without the player
            (loading, dead) keeps the fast checks so the end screen is seen at once."""
            if self.is_playing():
                return STATE_CHECK_INTERVAL_PLAYING
            if self.get_latest_state() not in (None, "match"):
                return STATE_CHECK_INTERVAL_MENUS
            return STATE_CHECK_INTERVAL

        def wait_while_paused(self):
            if not self.runtime_control:
                return

            self.window_controller.release_movement()
            self.runtime_control.mark_paused()
            cprint("QuestPilot is paused in the lobby. Waiting for Start to resume.", "#AAE5A4")
            # Whoever paused may play by hand meanwhile: the quests are read again before the next match.
            self.Stage_manager.quests.stale = True

            while self.should_pause() and not self.should_stop():
                state = self.get_latest_state()
                if state is None:
                    if self.sleep_interruptible(0.25, allow_pause=False) == "stop":
                        return
                    continue
                if self.sleep_interruptible(1, allow_pause=False) == "stop":
                    return

            if not self.should_stop():
                self.runtime_control.mark_running()
                now = time.time()
                self.time_since_last_webhook_ping = now
                # Nobody was playing during the pause: that time does not mean the game is stuck.
                self.Play.time_since_detections.update(player=now, enemy=now)
                self.Play.time_since_last_proceeding = now
                self.time_since_checked_if_brawl_stars_crashed = now
                self.frozen_screen_watch.reset()
                print("Pause released, resuming run.")

        def handle_pause_request(self):
            if self.should_pause() and not self.should_stop():
                cprint("Pause requested from UI - waiting", "#AAE5A4")
                self.wait_while_paused()

        def manage_time_tasks(self, frame):
            if self.Time_management.state_check():
                state = self.get_latest_state()
                if state is not None:
                    self.check_loading(state, time.time())
                    self.check_unknown_screen(state, time.time())
                    self.handle_detected_state(state)
            if self.Time_management.no_detections_check():
                unseen_for = time.time() - self.Play.time_since_detections["player"]
                if unseen_for > self.no_detections_action_threshold:
                    print(f"No player detected for {unseen_for:.0f}s -- restarting Brawl Stars")
                    self.restart_brawl_stars()
            if self.frozen_screen_watch.update(frame, time.time()):
                print(f"Screen unchanged for {self.frozen_screen_watch.limit:.0f}s, Brawl Stars looks frozen -- restarting it")
                self.restart_brawl_stars()
            if self.Time_management.idle_check():
                self.lobby_automator.check_for_idle(frame)

            current_time = time.time()
            if self.webhook_ping_every_minutes and current_time - self.time_since_last_webhook_ping >= self.webhook_ping_every_minutes * 60:
                screenshot = self.window_controller.screenshot()
                notify_user("regular_minutes_ping", screenshot, self.Stage_manager)
                self.time_since_last_webhook_ping = current_time
                print(f"Sent regular webhook ping after {self.webhook_ping_every_minutes} minutes.")

        def check_and_handle_brawl_stars_crash(self):
            """Every check_if_brawl_stars_crashed seconds, ask ADB which app is in front, and restart Brawl Stars when
            it is not. The query runs on its own thread: it takes 150-350 ms on emulators, a freeze the frame loop
            used to sit through every few seconds. Its answer is handled here on a later frame."""
            check = self._app_check
            if check is not None and not check.is_alive():
                self._app_check = None
                if check.started_at > self.window_controller.restarted_at:
                    self.handle_foreground_app(*check.result)
            c_time = time.time()
            if self._app_check is None and c_time - self.time_since_checked_if_brawl_stars_crashed > self.check_if_brawl_stars_crashed_timer:
                self.time_since_checked_if_brawl_stars_crashed = c_time
                self._app_check = ForegroundAppCheck(self.window_controller)

        def handle_foreground_app(self, opened_app, is_brawl_stars, error, running=True):
            self.dead_checks = 0 if running else self.dead_checks + 1
            if error is not None:
                print("There was an error checking if Brawl Stars is running. Attempting to reconnect scrcpy...")
                self.reconnect_or_restart()
            elif not is_brawl_stars:
                print(f"Brawl stars has crashed, {opened_app} is the app opened ! Restarting...")
                pressed_at, screen = self.Play.blind_press
                if time.time() - pressed_at < BLIND_PRESS_SECONDS:
                    # The press meant for an unknown screen opened a link: leave that screen instead of pressing again.
                    save_screen("opened_another_app", screen)
                    self.Play.blind_press = (0, None)
                    self.restart_brawl_stars()
                else:
                    self.window_controller.open_brawl_stars()
                time.sleep(3)
                self.time_since_checked_if_brawl_stars_crashed = time.time()
            elif self.dead_checks >= 2:
                print("Brawl Stars closed but its screen is still there. Restarting it...")
                self.dead_checks = 0
                self.restart_brawl_stars()

        def main(self):
            s_time = time.time()
            c = 0
            last_received_at = None
            self.time_since_last_webhook_ping = time.time()
            if self.runtime_control:
                self.runtime_control.mark_running()

            while True:
                if self.runtime_control and self.runtime_control.must_rest():
                    self.stop_gracefully()
                    break
                if self.get_latest_state() == "lobby":
                    if self.should_stop() or self.should_rest():
                        self.stop_gracefully()
                        break

                    if self.should_pause():
                        self.handle_pause_request()
                        if self.should_stop():
                            self.stop_gracefully()
                            break
                        if self.should_pause():
                            continue

                if not self.picked_first_brawler and self.get_latest_state() == "lobby":
                    if self.Stage_manager.brawlers_pick_data[0]['automatically_pick']:
                        print("Picking brawler automatically")
                        if self.runtime_control:
                            self.runtime_control.mark_running()
                        if not self.Stage_manager._pick_from_list():
                            continue
                        self.picked_first_brawler = True
                        self.follow_playstyle()
                    else:
                        self.picked_first_brawler = True
                t_now = time.time()
                if self.max_fps:
                    frame_start = time.perf_counter()

                if self.run_for_minutes > 0 and not self.in_cooldown:
                    elapsed_time = (t_now - self.start_time) / 60
                    if elapsed_time >= self.run_for_minutes:
                        cprint(f"timer is done, {self.run_for_minutes} is over. continuing for 3 minutes if in game", "#AAE5A4")
                        self.in_cooldown = True
                        self.cooldown_start_time = t_now
                        self.Stage_manager.states['lobby'] = lambda: 0

                if self.in_cooldown and t_now - self.cooldown_start_time >= self.cooldown_duration:
                    cprint("stopping bot fully", "#AAE5A4")
                    self.stop_gracefully()
                    break

                if abs(s_time - t_now) > 1:
                    elapsed = t_now - s_time
                    if elapsed > 0:
                        print(f"{c / elapsed:.2f} FPS")
                        if self.runtime_control:
                            self.runtime_control.fps = c / elapsed
                    s_time = t_now
                    c = 0
                self.check_and_handle_brawl_stars_crash()
                # Looking twice at the same picture finds nothing new and slows down the capture. The wait is short, so
                # that what goes by the clock (a held attack, the checks below) goes on while the screen is still.
                self.window_controller.wait_for_new_frame(last_received_at, timeout=FRAME_WAIT_SECONDS)
                frame, last_received_at, _ = self.window_controller.screenshot_with_timing()
                if frame is None:       # the capture is being restarted by another thread
                    continue

                _, last_ft = self.window_controller.get_latest_frame()
                if last_ft > 0 and (t_now - last_ft) > self.window_controller.FRAME_STALE_TIMEOUT:
                    stale_age = t_now - last_ft
                    self.Play.window_controller.release_movement()
                    if stale_age > 30:
                        print(f"Scrcpy feed stale for {stale_age:.0f}s -- attempting reconnect")
                        self.reconnect_or_restart()
                    else:
                        print("Stale frame detected -- pausing actions until feed resumes")
                        if self.sleep_interruptible(1) == "stop":
                            self.stop_gracefully()
                            break
                    continue

                self.manage_time_tasks(frame)

                brawler = self.Stage_manager.brawlers_pick_data[0]['brawler']
                self.Play.current_brawler = brawler
                self.Play.main(frame, brawler, self)
                c += 1

                if self.max_fps:
                    target_period = 1 / self.max_fps
                    work_time = time.perf_counter() - frame_start
                    if work_time < target_period:
                        time.sleep(target_period - work_time)

        def clean_up(self):
            """Leave nothing running, however the run ended, also when __init__ stopped halfway."""
            if getattr(self, "state_checker_stop_event", None):
                self.stop_state_checker()
            if getattr(self, "window_controller", None):
                self.window_controller.close()
            discord_bot.set_window_controller(None)

    os.makedirs("debug_frames", exist_ok=True)
    download_ball_model()
    main = Main.__new__(Main)
    try:
        main.__init__()
        main.main()
    finally:
        main.clean_up()


all_brawlers = get_brawler_list()
if api_base_url != "localhost":
    update_missing_brawlers_info(all_brawlers)
    check_version()
    from questpilot import usage_stats
    usage_stats.start()  # anonymous daily user count, see usage_stats.py
    if not os.path.isfile('./models/tileDetector.json'):
        update_wall_model_classes()
        if not current_wall_model_is_latest():
            print("New Wall detection model found, downloading... (this might take a few minutes depending on your internet)")
            get_latest_wall_model_file()


def find_open_port(start_port=5185, host="127.0.0.1"):
    for port in range(start_port, start_port + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if sock.connect_ex((host, port)) != 0:
                return port
    raise RuntimeError("Could not find an open localhost port for the Flask UI.")


def open_browser_later(local_url):
    def _open():
        import webbrowser

        time.sleep(1.5)
        webbrowser.open(local_url)

    threading.Thread(target=_open, daemon=True, name="pyla-browser-launcher").start()

def stop_on_window_close(app):
    """Ask a running bot instance to stop when its desktop window closes."""
    def _on_close():
        print("QuestPilot window closed, shutting down.")
        try:
            app.config["runtime_manager"].stop()
        except Exception as error:
            print(f"Could not stop the bot cleanly: {error}")

    return _on_close


def run_interface(app, local_url, interface_mode):
    """Present the loopback web UI using the selected startup interface."""
    if interface_mode == "desktop":
        from questpilot.webui.desktop import import_webview, run_webview

        webview_module, webview_error = import_webview()
        if webview_module is not None:
            try:
                run_webview(app, local_url, webview_module, on_close=stop_on_window_close(app))
                return
            except Exception as error:
                print(f"Could not start pywebview ({error}); opening the system browser instead.")
        else:
            print(f"pywebview is unavailable ({webview_error}); opening the system browser instead.")
        interface_mode = "browser"

    if interface_mode == "browser":
        open_browser_later(local_url)
        print("QuestPilot is opening the local web UI in the system browser.")
    else:
        print(f"QuestPilot is running headless. Open {local_url} manually to use the local web UI.")

    app.run(host="127.0.0.1", port=int(local_url.rsplit(":", 1)[1]), debug=False, use_reloader=False)

if __name__ == "__main__" and CLI_ARGS.benchmark:
    from questpilot.device.benchmark import format_report, run_benchmark

    print(format_report(run_benchmark(frame_age=CLI_ARGS.frame_age, input_latency=CLI_ARGS.input_latency,
                                      ping=CLI_ARGS.ping)))
    sys.exit(0)

if __name__ == "__main__":
    print(f"Starting QuestPilot {__version__}, based on PylaAI")
    print("QuestPilot Discord:", DISCORD_LINK)
    from questpilot.webui import create_app

    if getattr(sys, "frozen", False):
        threading.Thread(target=download_ball_model, daemon=True, name="ball-model").start()
    port = find_open_port()
    app = create_app(pyla_main, start_discord_bot=True)
    local_url = f"http://127.0.0.1:{port}"
    print(f"Starting the web UI at {local_url}")
    if CONSOLE_HIDDEN:
        print(f"Console output is written to {CONSOLE_LOG_FILE}")
    if CLI_ARGS.interface_mode is not None:
        print(f"{INTERFACE_MODE.capitalize()} interface mode was forced by a command-line argument.")
    run_interface(app, local_url, INTERFACE_MODE)
