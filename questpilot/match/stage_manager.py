import sys
import time
import cv2

from questpilot.goals.coach import Coach, read_card
from questpilot.goals.objectives import focus_of
from questpilot.goals import queue_edits
from questpilot.goals.brawl_api import player_brawlers
from questpilot.chat.messages import MILESTONE
from questpilot.device.window_controller import SAFE_TAP, SAFE_TAP_SPREAD
from questpilot.goals import game_modes
from questpilot.goals.game_modes import NOT_PLAYED
from questpilot.goals.quests import QuestManager, changes_mode, lobby_mode, lobby_trophies, stop_after_quests
from questpilot.match.result_reader import read_place
from questpilot.match.state_finder import get_state, is_in_match_making, is_underdog
from questpilot.match.trophy_observer import TrophyObserver, MatchResult
from questpilot.utils import sleep_ui, find_template_center, load_toml_as_dict, normalize_brawler_filename, notify_user, save_brawler_data, save_screen

# Brawlidays presents (Daily Wins): swiped open, see StageManager.handle_daily_wins. Coordinates in 1920x1080.
SUMMARY_ARROWS = (360, 437), (534, 437)
PRESENT_CENTER = (960, 590)
PRESENT_SWIPE_HALF_LENGTH = 260
PRESENT_SWIPE_DIRECTIONS = ((0, -1), (0, 1), (1, 0), (-1, 0))   # up, down, right, left
PRESENT_SWIPE_SECONDS = 0.15
PRESENT_SWIPES_PER_ROUND = 6
PRESENT_LOST_SECONDS = 10.0
PRESENT_SCREENS = ("present", "daily_wins", "match")
PRESENT_MAX_SECONDS = 90.0
PRESENT_ROUNDS_PER_CHECK = 3
# Buffie claw machine: its button is held while the claw drops, then the ball it brings up is tapped open.
CLAW_HOLD_MAX_SECONDS = 12.0
CLAW_RELEASE_AFTER_GONE = 1.0
BUFFIE_MAX_TAPS = 30
BUFFIE_TAP_INTERVAL = 0.4

def load_image(image_path, scale_factor):
    image = cv2.imread(image_path)
    if image is None:
        return None
    orig_height, orig_width = image.shape[:2]

    new_width = int(orig_width * scale_factor)
    new_height = int(orig_height * scale_factor)

    resized_image = cv2.resize(image, (new_width, new_height))
    return resized_image


WRONG_BRAWLER_TROPHIES, PRESTIGE_JUMP, MODE_RETRY_SECONDS, ACCOUNT_SECONDS = 100, 40, 600, 600


def total_trophies(shown, known):
    """Real trophies of a brawler: at every 1000 the game gives it a prestige badge and shows the count from 0 again."""
    known = int(known or 0)
    if shown is None or shown >= 1000:
        return shown
    total = max(0, round((known - shown) / 1000)) * 1000 + shown
    near = PRESTIGE_JUMP if total // 1000 > known // 1000 else WRONG_BRAWLER_TROPHIES
    return total if abs(total - known) <= near else known // 1000 * 1000 + shown


class StageManager:
    def __init__(self, brawlers_data, lobby_automator, window_controller, playstyle_info, state_getting, runtime_control=None):
        self.Lobby_automation = lobby_automator
        self.lobby_config = load_toml_as_dict("./cfg/lobby_config.toml")
        self.close_popup_icon = None
        self.brawlers_pick_data = brawlers_data
        self.Trophy_observer = TrophyObserver()
        self.matches_before = len(self.Trophy_observer.match_history)
        self.time_since_last_stat_change = time.time()
        self.play_again_on_win = load_toml_as_dict("./cfg/bot_config.toml")["play_again_on_win"] == "yes"
        self.window_controller = window_controller
        self.to_pick = None
        self.losses = 0
        self.doubted = None
        self.strange_mode_at = 0
        self.quests = QuestManager(window_controller)
        self.last_handled_state = None
        self.states = {
            'shop': self.quit_shop,
            'brawler_selection': self.quit_shop,
            'popup': self.close_pop_up,
            'match': lambda: 0,
            'match_making': self.cancel_matchmaking_for_pause,
            'loading': lambda: 0,     # wait: a tap now may reach the lobby (the friend menu's "+" slot, Play)
            'lobby': self.start_game,
            'star_drop_regular': lambda: self.click_star_drop("regular"),
            'star_drop_angelic': lambda: self.click_star_drop("angelic"),
            'star_drop_demonic': lambda: self.click_star_drop("demonic"),
            'star_drop_starr_nova': lambda: self.click_star_drop("starr_nova"),
            'daily_wins': self.handle_daily_wins,
            'present': self.handle_daily_wins,
            'buffie_machine': self.click_buffie_machine,
            'buffie': self.open_buffie,
            'exit_showdown': self.exit_showdown,
            'friend_menu': self.close_friend_menu,
            'trophy_reward': lambda: self.window_controller.press("proceed"),
            'prestige_milestone': lambda: self.window_controller.press("continue_or_equip"),
            'highlight': self.skip_highlight,
            'team_invite': lambda: self.window_controller.press("reject_team_invite"),
            'supercell_id': lambda: self.window_controller.press("close_supercell_id"),
            'end_draw': self.end_game,
            'end_victory': self.end_game,
            'end_defeat': self.end_game,
            'end_solo_showdown': self.end_game,
            'end_trio_showdown_0': self.end_game,
            'end_trio_showdown_1': self.end_game,
            'end_trio_showdown_2': self.end_game,
            'end_trio_showdown_3': self.end_game,
        }
        self.matches_since_last_webhook_ping = 0
        self.milestones = {}
        self.account, self.account_at, self.account_checked = {}, 0, None
        self.ping_every_x_match = load_toml_as_dict("cfg/webhook_config.toml")['ping_every_x_match']
        self.runtime_control = runtime_control
        self.ping_when_stuck = load_toml_as_dict("cfg/webhook_config.toml")["ping_when_stuck"]
        self.playstyle_info = playstyle_info
        self.coach = Coach(playstyle_info)
        self.get_latest_state = state_getting

    def _should_stop(self):
        return bool(self.runtime_control and self.runtime_control.should_stop())

    def _should_pause(self):
        """Paused by the player, or a break of the schedule has begun."""
        return bool(self.runtime_control and (self.runtime_control.should_pause() or self.runtime_control.should_rest()))

    def _sleep_interruptible(self, duration, allow_pause=True, poll_interval=0.1):
        end_time = time.time() + duration
        while time.time() < end_time:
            if self._should_stop():
                return True
            if allow_pause and self._should_pause():
                return True
            time.sleep(min(poll_interval, max(end_time - time.time(), 0)))
        return False

    @staticmethod
    def validate_trophies(trophies_string):
        trophies_string = trophies_string.lower()
        while "s" in trophies_string:
            trophies_string = trophies_string.replace("s", "5")
        numbers = ''.join(filter(str.isdigit, trophies_string))

        if not numbers:
            return False

        trophy_value = int(numbers)
        return trophy_value

    def _save_queue(self):
        save_brawler_data([item for item in self.brawlers_pick_data if not item.get("quest")])

    def _load_progress(self):
        item, observer = self.brawlers_pick_data[0], self.Trophy_observer
        observer.change_trophies(item["trophies"])
        observer.current_wins = item["wins"] or 0
        observer.win_streak = item["win_streak"]
        self.losses = 0

    def switch_after_losses(self):
        """Too many losses in a row: the brawler goes to the end of the list and the next one plays."""
        limit = int(load_toml_as_dict("cfg/bot_config.toml").get("switch_brawler_after_losses", 0))
        items, observer = self.brawlers_pick_data, self.Trophy_observer
        if not limit or self.losses < limit or self.quests.active or items[0].get("quest") or len(items) < 2:
            return
        print(f"{items[0]['brawler']} lost {self.losses} matches in a row, {items[1]['brawler']} plays now.")
        items[0].update(trophies=observer.current_trophies, wins=observer.current_wins or 0, win_streak=observer.win_streak)
        items.append(items.pop(0))
        self.to_pick = "next"
        self.losses = 0
        self._save_queue()

    def progress(self):
        """Current value of the goal of the brawler in play."""
        observer = self.Trophy_observer
        return {"trophies": observer.current_trophies, "wins": observer.current_wins or 0,
                "win_streak": observer.win_streak}[self.brawlers_pick_data[0]["type"]]

    def apply_queue_edits(self):
        """Take in what was changed in the list from the interface or a chat since the last lobby."""
        edits = queue_edits.take()
        if not edits:
            return
        quest = [item for item in self.brawlers_pick_data if item.get("quest")]
        items = [item for item in self.brawlers_pick_data if not item.get("quest")]
        before, observer = items[0], self.Trophy_observer
        playing = normalize_brawler_filename(before["brawler"])
        if not quest:
            before.update(trophies=observer.current_trophies, wins=observer.current_wins or 0, win_streak=observer.win_streak)
        live = {key: before[key] for key in ("trophies", "wins", "win_streak")}
        for edit in edits:
            items = edit(items) or items
        for item in items:
            if normalize_brawler_filename(item["brawler"]) == playing:
                item.update(live)
        self.brawlers_pick_data[:] = quest + items
        print(f"Brawler list changed: {', '.join(item['brawler'] for item in items)}.")
        if not quest and normalize_brawler_filename(items[0]["brawler"]) != playing:
            self.to_pick = "back"
        self._save_queue()

    def _drop_quest_brawler(self):
        if not self.brawlers_pick_data[0].get("quest"):
            return
        name = normalize_brawler_filename(self.brawlers_pick_data.pop(0)["brawler"])
        for item in self.brawlers_pick_data:
            if normalize_brawler_filename(item["brawler"]) == name:
                item["trophies"] = self.Trophy_observer.current_trophies
                item["win_streak"] = self.Trophy_observer.win_streak
                item["wins"] = int(item["wins"] or 0) + int(self.Trophy_observer.current_wins or 0)

    def update_quests(self):
        """True when the lobby has to be looked at again before a match is started."""
        found = self.quests.scan(self._sleep_interruptible)
        if found is None:
            return True
        mode, quests = found
        trophies = self.quests.trophies
        mode = self.quests.change_mode(mode, quests, self._sleep_interruptible)
        self.quests.trophies = self.quests.trophies or trophies
        if mode is None and changes_mode():
            self.quests.failed = True
            return True
        current = self.brawlers_pick_data[0]
        if current.get("quest") and self.quests.trophies is not None:
            self.Trophy_observer.current_trophies = total_trophies(self.quests.trophies, self.Trophy_observer.current_trophies)
        playing = normalize_brawler_filename(current["brawler"])
        if not current["automatically_pick"] and self.quests.selected != playing:
            playing = None
        reserve_item = next(item for item in self.brawlers_pick_data if not item.get("quest"))
        reserve = normalize_brawler_filename(reserve_item["brawler"])
        while True:
            target, todo = self.quests.choose(mode, quests, reserve, playing)
            brawler = target or reserve
            print(f"Quests: {len(todo)} to do, playing {brawler}, focus on {self.quests.focus}." if target else "Quests: nothing left to do, back to the queue.")
            self.quests.publish(mode, quests, brawler)
            if target is None and stop_after_quests():
                self._drop_quest_brawler()
                self._save_queue()
                self.report_quests(True)
                print("Bot stopping: no quest left to do.")
                self._close()
            if brawler == playing or (target is None and playing is None):
                break
            result = self.Lobby_automation.select_brawler(brawler, self.get_latest_state, runtime_control=self.runtime_control,
                                                          can_select=self.quests.can_select)
            if result == "success":
                self.quests.selected = brawler
                break
            self.quests.failed = True
            if result != "failed":
                return True
            self.quests.go_home()
            if self._sleep_interruptible(2) or brawler == reserve:
                return True
            self.quests.excluded.add(brawler)
        self.quests.failed = False
        self.quests.tries = 0
        finished = self.quests.active and target is None
        self.quests.active = target is not None
        # The brawler of a quest can also be the first of the list: it goes on from its own entry, with its goal.
        if brawler != playing or (brawler == reserve and current.get("quest")):
            self._drop_quest_brawler()
            if brawler != reserve:
                self.quests.read_lobby()
                known = self.account_trophies(brawler)
                if known is None:
                    known = next((item["trophies"] for item in self.brawlers_pick_data
                                  if normalize_brawler_filename(item["brawler"]) == brawler), 0)
                self.brawlers_pick_data.insert(0, {
                    "brawler": brawler, "type": "wins", "push_until": 0, "wins": 0, "win_streak": 0,
                    "trophies": total_trophies(self.quests.trophies, known) or 0, "automatically_pick": True, "quest": True})
            self._load_progress()
        if finished or self.quests.completed:
            self.report_quests(finished)
        return False

    def _pick_from_list(self):
        """Select the first brawler of the list. False when the lobby has to be looked at again."""
        if self.brawlers_pick_data[0]["automatically_pick"] or self.to_pick == "back":
            tried = 0
            while True:
                name = self.brawlers_pick_data[0]["brawler"]
                result = self.Lobby_automation.select_brawler(name, self.get_latest_state, runtime_control=self.runtime_control,
                                                              can_select=self.quests.can_select if self.quests.ocr else None)
                if result not in ("failed", "error"):
                    break
                if self.ping_when_stuck:
                    notify_user("bot_failed_brawler_selection", self.window_controller.screenshot(), self)
                    print(f"Skipping {name}")
                if self._should_stop() or self._should_pause():
                    return False
                self.brawlers_pick_data.append(self.brawlers_pick_data.pop(0))
                self.quests.go_home()
                tried += 1
                if self._sleep_interruptible(60 if tried >= len(self.brawlers_pick_data) else 2) or tried >= len(self.brawlers_pick_data):
                    return False
            if result != "success":
                return False
        else:
            print("Next brawler is in manual mode, waiting 10 seconds to let user switch.")
            if self._sleep_interruptible(10):
                return False
        self.to_pick = None
        self._load_progress()
        return True

    def account_trophies(self, brawler):
        """Trophies of a brawler from the Brawl Stars API, or None without a player tag and key."""
        if time.time() - self.account_at > ACCOUNT_SECONDS:
            self.account_at = time.time()
            try:
                self.account = player_brawlers(load_toml_as_dict("cfg/general_config.toml").get("player_tag"),
                                               load_toml_as_dict("cfg/webhook_config.toml").get("brawl_stars_key"))
            except ValueError:
                self.account = {}
        return self.account.get(normalize_brawler_filename(brawler), (None,))[0]

    def check_prestige(self):
        """Once per brawler: a list that counts from the last prestige gets the missing thousands from the API."""
        item, observer = self.brawlers_pick_data[0], self.Trophy_observer
        if self.account_checked == item["brawler"]:
            return
        self.account_checked = item["brawler"]
        real = self.account_trophies(item["brawler"])
        if real is not None and abs(real - int(observer.current_trophies or 0)) > 500:
            observer.change_trophies(real)
            item["trophies"] = real

    def sync_trophies(self):
        """Correct the count with the number in the lobby. The game counts up after a match, so a new number is read twice.
        A number too far from the known one means that another brawler is selected: True when it has to be picked again."""
        item, observer = self.brawlers_pick_data[0], self.Trophy_observer
        if item.get("quest") or not self.quests.ocr:
            return False
        self.check_prestige()
        tokens = self.quests.read()
        self.quests.lobby_mode, self.quests.lobby_size = lobby_mode(tokens)
        found = total_trophies(lobby_trophies(tokens), observer.current_trophies)
        if found == observer.current_trophies:
            self.doubted = None
        if found is None or found == observer.current_trophies or self._sleep_interruptible(1.5):
            return False
        again = total_trophies(lobby_trophies(self.quests.read()), observer.current_trophies)
        far = again is not None and abs(again - int(observer.current_trophies or 0)) > WRONG_BRAWLER_TROPHIES
        if again is None or again == observer.current_trophies or (far and again != found):
            return False
        if far and item["automatically_pick"] and self.doubted != item["brawler"]:
            print(f"The lobby shows {again} trophies instead of {observer.current_trophies}: selecting {item['brawler']} again.")
            self.doubted = item["brawler"]
            self.to_pick = "back"
            return True
        observer.change_trophies(again)
        item["trophies"] = again
        return False

    def keep_mode(self):
        """Before a match for trophies: go to the mode chosen for them or, if that is the one in the lobby, back to it when the
        game moved to one the bot does not play. True when the lobby has to be looked at again."""
        quests = self.quests
        if quests.active or not quests.ocr:
            return False
        if game_modes.trophy_mode() != game_modes.LOBBY:
            return quests.modes.play_trophies(normalize_brawler_filename(self.brawlers_pick_data[0]["brawler"]), self._sleep_interruptible)
        if not changes_mode():
            return False
        mode = quests.lobby_mode
        if mode and mode not in NOT_PLAYED:
            quests.modes.home = mode if not quests.enabled else quests.modes.home or mode
            return False
        if not quests.modes.home or time.time() - self.strange_mode_at < MODE_RETRY_SECONDS or self._sleep_interruptible(1.5):
            return False
        mode, in_lobby = quests.read_lobby()
        if not in_lobby or mode and mode not in NOT_PLAYED:
            return False
        self.strange_mode_at = time.time()
        quests.modes.recover(self._sleep_interruptible)
        return True

    def _close(self):
        self.window_controller.release_movement()
        self.window_controller.close()
        sys.exit(0)

    def report_quests(self, finished):
        if load_toml_as_dict("cfg/webhook_config.toml")["ping_when_target_is_reached"]:
            notify_user("quests_done" if finished else "quests_completed", self.window_controller.screenshot(), self)
            self.matches_since_last_webhook_ping = 0
        self.quests.completed = []

    def report_milestone(self, trophies, goal):
        """A message every MILESTONE trophies of a brawler played for trophies; the goal has its own."""
        reached = int(trophies or 0) // MILESTONE
        brawler = self.brawlers_pick_data[0]["brawler"]
        if reached <= self.milestones.setdefault(brawler, reached):
            return
        self.milestones[brawler] = reached
        if self.quests.active or trophies >= goal or not load_toml_as_dict("cfg/webhook_config.toml")["ping_when_target_is_reached"]:
            return
        notify_user("trophy_milestone", self.window_controller.screenshot(), self)
        self.matches_since_last_webhook_ping = 0

    def cancel_matchmaking_for_pause(self):
        if self.runtime_control and self.runtime_control.should_pause():
            frame = self.window_controller.screenshot()
            exit_button = is_in_match_making(frame, locate=True)
            if exit_button:
                self.window_controller.click(*exit_button)

    def start_game(self):
        if self._should_stop() or self._should_pause():
            return
        if self.window_controller.close_emulator_ad():
            return
        if self.window_controller.game_file_table_size() >= 32768:
            print("The game is running out of open files and would crash soon, restarting it.")
            self.window_controller.restart_brawl_stars()
            return
        self.apply_queue_edits()
        if self.quests.refresh() and self.brawlers_pick_data[0].get("quest"):
            self._drop_quest_brawler()
            self.to_pick = "back"
        if not self.to_pick:
            self.switch_after_losses()
        if self.to_pick and not self._pick_from_list():
            return
        if (self.quests.due() or self.quests.enabled and self.quests.mode_moved()) and self.update_quests():
            return
        if self.sync_trophies() or self.keep_mode():
            return

        print("state is lobby, starting game")
        type_of_push = self.brawlers_pick_data[0]['type']
        value = self.progress()
        push_current_brawler_till = self.brawlers_pick_data[0]['push_until']

        if type_of_push == "trophies":
            self.report_milestone(value, push_current_brawler_till)
        if value >= push_current_brawler_till and not self.quests.active:
            if len(self.brawlers_pick_data) <= 1:
                print("Brawler reached required trophies/wins. No more brawlers selected for pushing in the menu. "
                      "Bot will now pause itself until closed.", value, push_current_brawler_till)
                screenshot = self.window_controller.screenshot()
                notify_user("completed", screenshot, self)
                print("Bot stopping: all targets completed with no more brawlers.")
                self._close()
            ping_when_target_is_reached = load_toml_as_dict("cfg/webhook_config.toml")["ping_when_target_is_reached"]
            if ping_when_target_is_reached:
                screenshot = self.window_controller.screenshot()
                notify_user("brawler_goal", screenshot, self)
            print(f'Bot has reached the target trophies/wins for {self.brawlers_pick_data[0]["brawler"]}, moving on to the next one in the list.', value, push_current_brawler_till)
            self.brawlers_pick_data.pop(0)
            self.to_pick = "next"
            if not self._pick_from_list():
                return
        self._save_queue()
        if self.ping_every_x_match and self.matches_since_last_webhook_ping >= self.ping_every_x_match:
            screenshot = self.window_controller.screenshot()
            notify_user("regular_matches_ping", screenshot, self)
            self.matches_since_last_webhook_ping = 0

        if self._should_stop() or self._should_pause():
            return
        self.window_controller.release_movement()
        self.start_coach()
        if self._should_stop() or self._should_pause():
            return
        self.window_controller.press("proceed")
        print("Pressed to start a match")
        sleep_ui(2)

    def _should_leave_screen(self):
        """Not for a pause: it begins in the lobby, and only these taps lead there."""
        return self._should_stop()

    def _current_screen(self):
        """(frame, state) of the latest frame, read now; (None, None) when the feed is stale."""
        frame, frame_time = self.window_controller.get_latest_frame()
        if (frame is None or frame_time <= 0 or
                time.time() - frame_time > self.window_controller.FRAME_STALE_TIMEOUT):
            return None, None
        return frame, get_state(frame)

    def handle_daily_wins(self):
        """Daily Wins rewards, opened with a tap each, and the Brawlidays presents among them, ripped open by
        swiping. A present grows with every swipe until its effects cover most of the screen and neither it nor the
        Daily Wins title can be told any more, so the swipes go on through an unrecognised screen ('match') for
        PRESENT_LOST_SECONDS after the present was last seen. Also the handler of the 'present' state."""
        present_seen_at = None
        started = time.time()
        swipe_round = 0
        while not self._should_leave_screen():
            frame, state = self._current_screen()
            if frame is None:
                return
            now = time.time()
            if state == "present":
                if present_seen_at is None:
                    print("Present on screen, swiping it open")
                present_seen_at = now
            ripping = present_seen_at is not None and now - present_seen_at < PRESENT_LOST_SECONDS
            if state != "present" and state != "daily_wins" and not (ripping and state == "match"):
                if present_seen_at is not None and state in ("match", "brawler_selection"):
                    self.to_pick = self.to_pick or "back"      # a tap may have selected another brawler
                return
            # This loop holds the frame loop, so its idle check cannot run: a dialog over the screen would keep it
            # here forever.
            self.Lobby_automation.check_for_idle(frame)
            if time.time() - started > PRESENT_MAX_SECONDS:
                print(f"Reward still on screen after {PRESENT_MAX_SECONDS:.0f}s, restarting Brawl Stars.")
                self.window_controller.restart_brawl_stars()
                return
            if ripping:
                # Swipes on the Android home screen would open its notification panel.
                if swipe_round % PRESENT_ROUNDS_PER_CHECK == 0 and not self.window_controller.is_brawl_stars_running():
                    print("Brawl Stars closed while opening a present.")
                    return
                self.rip_present(swipe_round)
                swipe_round += 1
            else:
                self.window_controller.press("middle")
                if self._sleep_interruptible(1, allow_pause=False):
                    return

    def rip_present(self, swipe_round=0):
        """One round of PRESENT_SWIPES_PER_ROUND swipes across the present, then a tap for whatever it left (its
        reward, or the next Daily Wins reward). Which way the game wants the swipes isn't known, so the round turns
        through all four directions, starting one further each round. The screen is read again before every touch: once
        the present is gone, the rest of the round would land in the lobby and the menus behind it."""
        wc = self.window_controller
        cx, cy = PRESENT_CENTER
        for i in range(PRESENT_SWIPES_PER_ROUND):
            if self._should_leave_screen() or self._current_screen()[1] not in PRESENT_SCREENS:
                return
            dx, dy = PRESENT_SWIPE_DIRECTIONS[(swipe_round + i) % len(PRESENT_SWIPE_DIRECTIONS)]
            wc.swipe((cx - dx * PRESENT_SWIPE_HALF_LENGTH) * wc.width_ratio,
                     (cy - dy * PRESENT_SWIPE_HALF_LENGTH) * wc.height_ratio,
                     (cx + dx * PRESENT_SWIPE_HALF_LENGTH) * wc.width_ratio,
                     (cy + dy * PRESENT_SWIPE_HALF_LENGTH) * wc.height_ratio,
                     duration=PRESENT_SWIPE_SECONDS)
            time.sleep(0.05)
        state = self._current_screen()[1]
        if state == "match":
            wc.click(*SAFE_TAP, already_include_ratio=False, spread=SAFE_TAP_SPREAD)
        elif state in PRESENT_SCREENS:
            wc.press("middle")
        self._sleep_interruptible(0.3, allow_pause=False)

    def _claw_held(self):
        return hasattr(self, '_buffie_thread') and self._buffie_thread.is_alive()

    def click_buffie_machine(self):
        """Hold the claw machine's button (it drops the claw while held) until the machine's screen has been gone
        for CLAW_RELEASE_AFTER_GONE seconds, at most CLAW_HOLD_MAX_SECONDS. In a thread, so the frame loop and its
        state checker go on and tell when the screen changes."""
        if self._claw_held():
            return

        def _hold_claw_button():
            wc = self.window_controller
            started = time.time()
            gone_since = None
            print("Claw machine on screen, holding its button")
            wc.press("buffie_machine", touch_up=False)
            try:
                while time.time() - started < CLAW_HOLD_MAX_SECONDS and not self._should_leave_screen():
                    time.sleep(0.2)
                    if self.get_latest_state() == "buffie_machine":
                        gone_since = None
                    elif gone_since is None:
                        gone_since = time.time()
                    elif time.time() - gone_since >= CLAW_RELEASE_AFTER_GONE:
                        break
            finally:
                wc.press("buffie_machine", touch_down=False)

        import threading
        self._buffie_thread = threading.Thread(target=_hold_claw_button, daemon=True)
        self._buffie_thread.start()

    def open_buffie(self):
        """Tap the Buffie ball the claw brought up until it opens: its text counts down up to five taps."""
        # The claw button's hold and these taps share a touch pointer: a tap now would end the hold.
        if self._claw_held():
            return
        for _ in range(BUFFIE_MAX_TAPS):
            if self._should_leave_screen():
                return
            frame, state = self._current_screen()
            if state != "buffie":
                return
            self.Lobby_automation.check_for_idle(frame)
            self.window_controller.press("middle")
            if self._sleep_interruptible(BUFFIE_TAP_INTERVAL, allow_pause=False):
                return

    def exit_showdown(self):
        print("Player is out of the Showdown match, pressing Exit")
        self.window_controller.press("exit_showdown")
        sleep_ui(1)

    def close_friend_menu(self):
        # Its Quick Join button would put the bot in a stranger's team. Logged with the screen handled before it,
        # to find out how the menu gets opened.
        print(f"Friend menu is open (previous screen: {self.last_handled_state}), closing it")
        self.window_controller.press("exit_friend_menu")
        sleep_ui(1)

    def click_star_drop(self, drop_type="regular"):
        if hasattr(self, '_star_drop_thread') and self._star_drop_thread.is_alive():
            return

        def _handle_drop():
            if drop_type in ["angelic", "demonic", "starr_nova"]:
                self.window_controller.press("proceed", 8)
            else:
                for _ in range(8):
                    self.window_controller.press("proceed", 0.05)
                    sleep_ui(0.1)

        import threading
        self._star_drop_thread = threading.Thread(target=_handle_drop, daemon=True)
        self._star_drop_thread.start()

    def start_coach(self):
        if self.quests.lobby_mode == "SHOWDOWN":
            self.coach.match, self.coach.values, self.coach.card = None, {}, None
            return
        self.coach.start(normalize_brawler_filename(self.brawlers_pick_data[0]["brawler"]), self.quests.focus, self.quests.lobby_mode)

    def read_player_card(self, screenshot):
        """The player's numbers on the first page of the results: read until two readings agree, they may still be moving."""
        previous, deadline = None, time.time() + 3
        while self.quests.ocr and time.time() < deadline:
            card = read_card(self.quests.ocr, screenshot)
            if card and card == previous:
                self.coach.card = card
                return
            previous = card
            if self._sleep_interruptible(0.4, allow_pause=False):
                return
            screenshot = self.window_controller.screenshot()

    def read_quest_cards(self, screenshot):
        """The quests that advanced, on every page. They slide in a moment after the page opens, so a page counts when two readings agree."""
        pages, previous, deadline = {}, None, time.time() + 2.5
        limit = time.time() + 15
        while self.quests.quests:
            cards = self.quests.read_summary(screenshot)
            page, total = self.quests.page
            if cards and previous == (page, cards):
                pages[page], previous = cards, None
                missing = [n for n in range(1, total + 1) if n not in pages]
                if not missing:
                    break
                arrow = SUMMARY_ARROWS[0 if min(missing) < page else 1]
                self.window_controller.click(*arrow, already_include_ratio=False)
                deadline = time.time() + 2.5
            else:
                previous = page, cards
            if time.time() > min(deadline, limit) or self._sleep_interruptible(0.4, allow_pause=False):
                break
            screenshot = self.window_controller.screenshot()
        if not pages:
            return previous[1] if previous else []
        return [card for page in sorted(pages) for card in pages[page]]

    def read_showdown_result(self, screenshot, raw="solo_showdown"):
        """The place and the trophies of a Showdown whose title is "Rank: 6" or "You are #1!"."""
        rank, gain = self.quests.read_rank(screenshot)
        seen = raw.split("_")[-1]
        if rank is None and not seen.isdigit() and self.quests.ocr and not self._sleep_interruptible(0.7, allow_pause=False):
            rank, gain = self.quests.read_rank(self.window_controller.screenshot())      # the title was still moving
        # The title alone says solo when the lobby was not read.
        solo = self.quests.showdown == "SOLO" or (not seen.isdigit() and self.quests.lobby_size is None)
        size = "solo" if solo else "duo" if self.quests.showdown == "DUO" else "trio"
        rank = rank or read_place(screenshot)
        place = rank - 1 if rank else int(seen) if seen.isdigit() else 9
        result = self.Trophy_observer.parse_game_result(f"{size}_showdown_{place}")
        if gain is not None:
            result.delta = gain
        return result

    def skip_highlight(self):
        self.window_controller.release_movement()
        self.window_controller.press("proceed", delay=0.1)
        sleep_ui(1)

    def end_game(self):
        # A tablet ignores the taps on the buttons while another finger holds the joystick.
        self.window_controller.release_movement()
        screenshot = self.window_controller.screenshot()

        current_state = get_state(screenshot)
        button_pressed = False
        end_screen_time = time.time()
        parsed_result = None
        play_again = self.play_again_on_win
        quest_cards = []
        first_page = False
        presses = 0
        timeout = 14 if self.window_controller.real_device else 35
        if current_state in ("end_victory", "end_defeat", "end_draw"):
            self.read_player_card(screenshot)
            first_page = self.coach.card is not None
        while current_state.startswith("end") and time.time() - end_screen_time < timeout:

            if time.time() - self.time_since_last_stat_change > 25 and parsed_result is None :
                raw_found_result = '_'.join(current_state.split("_")[1:])
                parsed_result = (self.read_showdown_result(screenshot, raw_found_result) if "showdown" in raw_found_result
                                 else self.Trophy_observer.parse_game_result(raw_found_result))

                current_brawler = self.brawlers_pick_data[0]['brawler']
                power_level = None
                underdog = is_underdog(screenshot)
                if underdog:
                    print("Underdog detected for this match.")
                self.Trophy_observer.add_trophies(parsed_result, current_brawler, self.playstyle_info, underdog, power_level)
                self.Trophy_observer.add_win(parsed_result)
                self.losses = {MatchResult.VICTORY: 0, MatchResult.DEFEAT: self.losses + 1}.get(parsed_result.result, self.losses)
                game_modes.record(self.quests.lobby_mode, normalize_brawler_filename(current_brawler), parsed_result.result.value)
                self.quests.matches += 1
                self.matches_since_last_webhook_ping += 1
                # Play Again leaves the results before the page with the progress of the quests.
                play_again = self.play_again_on_win and not self.quests.active and not self.quests.due()
                self.time_since_last_stat_change = time.time()
                self.brawlers_pick_data[0][self.brawlers_pick_data[0]['type']] = self.progress()
                self.brawlers_pick_data[0]['win_streak'] = self.Trophy_observer.win_streak
                self._save_queue()

            if not first_page:
                quest_cards = self.read_quest_cards(screenshot) or quest_cards
            first_page = False

            if not button_pressed and play_again and parsed_result and parsed_result.result == MatchResult.VICTORY and not self._should_pause() and not self._should_stop():
                self.window_controller.press("play_again")
                button_pressed = True
            elif not button_pressed:
                print("Game has ended, proceeding")
                # The results have two pages: from the third press on, the taps are being ignored.
                presses += 1
                if presses > 2:
                    self.window_controller.press_through_android("proceed")
                else:
                    self.window_controller.press("proceed", delay=0.1)

            sleep_ui(3)
            screenshot = self.window_controller.screenshot()
            current_state = get_state(screenshot)

        if parsed_result:
            self.quests.apply_summary(quest_cards, normalize_brawler_filename(self.brawlers_pick_data[0]["brawler"]),
                                      parsed_result.result == MatchResult.VICTORY, self.coach.card)
        if parsed_result:
            self.coach.finish(parsed_result.result.value, {focus_of(quest): gain for quest, gain in quest_cards if gain})

        if play_again and parsed_result and parsed_result.result == MatchResult.VICTORY and not self._should_pause():
            print("Waiting for match to start...")
            self.start_coach()
            start_wait_time = time.time()
            interrupted = False
            while time.time() - start_wait_time < 25:
                if self._should_stop() or self._should_pause():
                    interrupted = True
                    break
                screenshot = self.window_controller.screenshot()
                current_state = get_state(screenshot)
                if current_state == "match":
                    print("Match started successfully!")
                    return
                if self._sleep_interruptible(0.5):
                    interrupted = True
                    break

            if current_state == "loading":
                return
            if interrupted:
                print("Play-again wait interrupted by stop or pause; skipping game restart.")
                return
            print("Match did not start within 25s, restarting the game.")
            self.window_controller.restart_brawl_stars()
            sleep_ui(2)
        elif current_state.startswith("end") and time.time() - end_screen_time > timeout:
            print("End screen timeout reached, restarting the game.")
            save_screen("results_stuck", screenshot)
            self.window_controller.restart_brawl_stars()
        print("Game has ended", current_state)

    def quit_shop(self):
        self.window_controller.click(100, 60, already_include_ratio=False, spread=(45, 20))
        sleep_ui(1)

    def close_pop_up(self):
        screenshot = self.window_controller.screenshot()
        if self.close_popup_icon is None:
            self.close_popup_icon = load_image("images/states/close_popup.png", self.window_controller.scale_factor)
        if self.close_popup_icon is None:
            return
        popup_location = find_template_center(screenshot, self.close_popup_icon)
        if popup_location:
            self.window_controller.click(*popup_location)

    def do_state(self, state, data=None):
        action = self.states.get(state)
        if action is None:
            return
        if data is not None:
            action(data)
        else:
            action()
        if state != "friend_menu":
            self.last_handled_state = state
