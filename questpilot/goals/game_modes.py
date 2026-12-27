"""Choose the game mode in the lobby menu: which one the open quests need or suits a brawler played for trophies, and where to tap."""
import json
import os
import re
import time
from difflib import SequenceMatcher

import cv2

from questpilot.goals import online_stats
from questpilot.utils import load_brawlers_info, load_toml_as_dict, resolve_project_path

MODES = ["SHOWDOWN", "HOTZONE", "KNOCKOUT", "BASKETBRAWL", "BRAWLBALL", "BRAWLARENA", "GEMGRAB", "BOUNTY",
         "WIPEOUT", "DUELS", "HEIST", "BRAWLHOCKEY", "VOLLEYBRAWL", "PAYLOAD", "SIEGE", "HUNTERS"]
NOT_PLAYED = ["DUELS"]
MODE_NAMES = {"HOTZONE": "Hot Zone", "BASKETBRAWL": "Basket Brawl", "BRAWLBALL": "Brawl Ball", "BRAWLARENA": "Brawl Arena",
              "GEMGRAB": "Gem Grab", "BRAWLHOCKEY": "Brawl Hockey", "VOLLEYBRAWL": "Volley Brawl"}
AUTO, LOBBY = "auto", "lobby"
FILE = "game_modes.json"
# The bot fights in these too, but does not carry the gems, hold the zone or attack the safe on purpose.
HARDER = {"HOTZONE": 0.05, "GEMGRAB": 0.05, "HEIST": 0.06}
MODE_PRIOR, BRAWLER_PRIOR, STAY_TROPHIES = 20, 12, 0.03
OPEN_SECONDS, CLOSED_SECONDS, MENU_RETRY_SECONDS = 7200, 1800, 600
OTHER_SECTIONS = ("RANKED", "FREEPLAY", "MAPMAKER", "COMMUNITY")
SECTION_HALF_WIDTH = 480
TITLE_ROWS = (250, 414, 563)
MAX_PAGES = 5
STAY = 1.25
MISSING_SECONDS, TRIO_RETRY_SECONDS = 1800, 3600


def mode_name(mode):
    return MODE_NAMES.get(mode, mode.title())


def letters(text):
    return re.sub(r"[^A-Z]", "", text.upper().replace("0", "O"))


def find_mode(text):
    text = letters(text)
    known = next((mode for mode in MODES if mode in text), None)
    if known or len(text) < 5:
        return known
    best = max(MODES, key=lambda mode: SequenceMatcher(None, text, mode).ratio())
    return best if SequenceMatcher(None, text, best).ratio() >= 0.85 else None


def parse_choice(text):
    """"auto", "lobby" or a mode the bot plays, None when it is none of them."""
    word = letters(str(text))
    if word in ("AUTO", "AUTOMATIC"):
        return AUTO
    if word == "LOBBY":
        return LOBBY
    mode = find_mode(word)
    return mode if mode not in NOT_PLAYED else None


def trophy_mode():
    return parse_choice(load_toml_as_dict("cfg/bot_config.toml").get("trophy_mode", LOBBY)) or LOBBY


def load():
    try:
        data = json.loads(resolve_project_path(FILE).read_text(encoding="utf-8"))
        return {"open": [], "read_at": 0, "playing": None, "results": {}, **data}
    except (OSError, ValueError, TypeError):
        return {"open": [], "read_at": 0, "playing": None, "results": {}}


def save(**changes):
    path = resolve_project_path(FILE)
    temporary = path.with_suffix(".tmp")
    try:
        temporary.write_text(json.dumps({**load(), **changes}), encoding="utf-8")
        os.replace(temporary, path)
    except OSError as e:
        print(f"Game modes: could not save ({type(e).__name__}).")


def record(mode, brawler, result):
    """Count a match, to learn in which modes the bot really wins."""
    if mode not in MODES or result not in ("victory", "defeat"):
        return
    results = load()["results"]
    wins, matches = results.setdefault(mode, {}).get(brawler, (0, 0))
    results[mode][brawler] = [wins + (result == "victory"), matches + 1]
    save(results=results)


def chances(brawler, results, online):
    """{mode: estimated chance to win with a brawler}. It starts from the public win rate compared with the other brawlers of
    the mode; the more the bot plays, the more its own results in the mode, and with that brawler, count."""
    values = {}
    for mode in {**online, **results}:
        rates, own = online.get(mode, {}), results.get(mode, {})
        if mode in NOT_PLAYED or brawler not in rates and brawler not in own:
            continue
        middle = sorted(rates.values())[len(rates) // 2] if rates else 0
        suited = (rates[brawler] - middle) / 100 if brawler in rates else 0
        wins, matches = (sum(row[i] for row in own.values()) for i in (0, 1))
        value = (wins + (0.5 - HARDER.get(mode, 0)) * MODE_PRIOR) / (matches + MODE_PRIOR) + suited
        wins, matches = own.get(brawler, (0, 0))
        values[mode] = (wins + value * BRAWLER_PRIOR) / (matches + BRAWLER_PRIOR)
    return values


def rank_for_trophies(brawler, current=None):
    """The modes that suit a brawler, best first, with some reluctance to leave the current one."""
    parts = online_stats.load()["parts"] if online_stats.enabled() else {}
    online = {mode: parts.get(mode, {}).get("values", {}) for mode in online_stats.PAGES}
    values = chances(brawler, load()["results"], online)
    return sorted(values, key=lambda mode: -values[mode] - STAY_TROPHIES * (mode == current))


def report(brawler=None):
    """The choice and what is known about the modes, for the interface and the chats."""
    data = load()
    playable = [mode for mode in data["open"] if mode not in NOT_PLAYED]
    best = [mode for mode in rank_for_trophies(brawler, data["playing"]) if not playable or mode in playable] if brawler else []
    return {"choice": trophy_mode(), "playing": data["playing"], "open": playable, "read_at": data["read_at"], "best": best[:3],
            "names": {mode: mode_name(mode) for mode in MODES if mode not in NOT_PLAYED}}


def rank_modes(quests, current):
    """Modes that open quests ask for, the most rewarding first: XP, more when nearly done, and some reluctance to leave the current one."""
    values = {}
    for q in quests:
        if q["supported"] and q["current"] < q["goal"]:
            for mode in q["modes"]:
                if mode not in NOT_PLAYED:
                    values[mode] = values.get(mode, 0) + (q["xp"] or 250) * (0.5 + 0.5 * q["current"] / q["goal"]) * (STAY if mode == current else 1)
    return sorted(values, key=lambda mode: -values[mode])


def read_cards(tokens):
    """({mode: (x, y)} of the trophy modes on this page, spots of the covered cards, whether the section ends here)."""
    ends = [x for x, y, t in tokens if 115 < y < 160 and any(name in letters(t) for name in OTHER_SECTIONS)]
    limit = min(ends) - SECTION_HALF_WIDTH if ends else 1600
    cards, covered = {}, []
    for x, y, t in tokens:
        if x > limit:
            continue
        if re.fullmatch(r"NEW[!I1L]?", t.strip().upper()) and 290 < y < 680:
            covered.append((x, y))
        elif any(abs(y - row) < 20 for row in TITLE_ROWS) and (mode := find_mode(t)):
            cards.setdefault(mode, (x, y))
    return cards, covered, bool(ends)


class ModePicker:
    """Uses the screen reading and the clicks of the quest manager."""

    def __init__(self, quests):
        self.quests = quests
        self.missing = {}
        self.home = None
        self.no_trio_until = 0
        self.choice = None
        self.read_all = self.complete = False
        self.menu_retry = 0

    def tap(self, x, y):
        self.quests.wc.click(x * 1.2, y * 1.2, already_include_ratio=False)

    def wanted(self, quests, current):
        now = time.time()
        modes = [m for m in rank_modes(quests, current) if self.missing.get(m, 0) < now]
        if not modes and trophy_mode() == LOBBY and self.home and self.home != current and self.missing.get(self.home, 0) < now:
            modes = [self.home]
        return modes

    def open(self, sleep):
        self.quests.click("mode_menu")
        if sleep(2.5):
            return False
        self.quests.click("mode_ranked_tab")
        if sleep(1):
            return False
        self.quests.click("mode_trophies_tab")
        return not sleep(1.8)

    def pages(self, sleep):
        """The cards of each page, uncovering the new ones on the way."""
        previous, self.complete = None, False
        for _ in range(MAX_PAGES):
            tokens = self.quests.read()
            if not any("TROPHIES" in letters(t) and y > 820 for x, y, t in tokens):
                print("Game modes: menu not recognised.")
                return
            cards, covered, last = read_cards(tokens)
            for x, y in covered:
                self.tap(x, y)
                if sleep(1.8):
                    return
            if covered:
                cards, _, last = read_cards(self.quests.read())
            frame = self.quests.frame
            if previous is not None and cv2.absdiff(previous, frame)[160:800].mean() < 3:
                self.complete = True
                return
            previous = frame
            self.complete = last
            yield cards
            if last:
                return
            self.complete = False
            wr, hr = self.quests.wc.width / 1600, self.quests.wc.height / 900
            self.quests.wc.swipe(1300 * wr, 480 * hr, 500 * wr, 480 * hr, duration=0.9)
            if sleep(1.2):
                return

    def find(self, wanted, sleep):
        """Open the menu and leave the best wanted mode on screen: (mode, spot), or None when none is offered."""
        if not self.open(sleep):
            return None
        offered = []
        for cards in self.pages(sleep):
            offered += cards
            if wanted[0] in cards and not self.read_all:
                return wanted[0], cards[wanted[0]]
        if not offered:
            return None
        if self.complete:
            self.read_all = False
            save(open=list(dict.fromkeys(offered)), read_at=time.time())
        for mode in wanted:
            if mode not in offered:
                self.missing[mode] = time.time() + MISSING_SECONDS
        best = next((mode for mode in wanted if mode in offered), None)
        print(f"Game modes: offered {', '.join(dict.fromkeys(offered))}.")
        if not best:
            return None
        self.quests.click("mode_ranked_tab")
        if sleep(1):
            return None
        self.quests.click("mode_trophies_tab")
        if sleep(1.8):
            return None
        return next(((best, cards[best]) for cards in self.pages(sleep) if best in cards), None)

    def select(self, wanted, sleep, size=None):
        found = self.find(wanted, sleep)
        if not found or found[0] == self.quests.lobby_mode and not size:
            return False
        self.tap(*found[1])
        if sleep(2):
            return False
        if found[0] == "SHOWDOWN":
            sizes = {letters(t): (x, y) for x, y, t in self.quests.read() if letters(t) in ("SOLO", "TRIO")}
            spot = sizes.get(size or self.size())
            if not spot:
                return False
            self.tap(*spot)
            if sleep(2):
                return False
        return found[0]

    def recover(self, sleep):
        """Leave a mode the bot does not play for the one played before or, when it is not offered, for another it knows."""
        wanted = [self.home] + [mode for mode in MODES if mode != self.home and mode not in NOT_PLAYED]
        print(f"Game modes: this one is not played, going back to {self.home}.")
        picked = self.select(wanted, sleep, self.size())
        if not picked:
            self.quests.click("quests_home")
        sleep(2)
        return picked

    def change(self, mode, quests, sleep):
        """The mode in the lobby after moving to the one the quests need. None when interrupted or the lobby is not there."""
        for _ in range(3):
            if mode:
                break
            if sleep(1.5):
                return None
            mode, _ = self.quests.read_lobby()
        moved = self.move(mode, lambda current: self.wanted(quests, current), sleep)
        if moved and moved != mode:
            self.home = self.home or mode
        return moved

    def wanted_for_trophies(self, brawler, current):
        """The modes worth leaving the current one for, best first, then the current one."""
        now, data = time.time(), load()
        ranked = rank_for_trophies(brawler, current) if self.choice == AUTO else [self.choice]
        known = now - data["read_at"] < OPEN_SECONDS
        modes = [mode for mode in ranked if self.missing.get(mode, 0) < now and (self.read_all or not known or mode in data["open"])]
        if current and current not in NOT_PLAYED:
            return modes[:modes.index(current) + 1] if current in modes else modes + [current]
        return modes + [mode for mode in MODES if mode not in modes and mode not in NOT_PLAYED]

    def size(self):
        return "SOLO" if time.time() < self.no_trio_until else "TRIO"

    def alone(self, mode):
        return mode == "SHOWDOWN" and self.quests.lobby_size in ("SOLO", "DUO") and time.time() > self.no_trio_until

    def play_trophies(self, brawler, sleep):
        """Go to the mode chosen for trophies, or to the one that suits the brawler. True when the menu was opened."""
        now, current, data = time.time(), self.quests.lobby_mode, load()
        choice = trophy_mode()
        if choice == AUTO:
            online_stats.known("BRAWLBALL", list(load_brawlers_info()))
        if choice != self.choice:
            self.choice, self.menu_retry = choice, 0
            self.missing.clear()
        if not current:
            if sleep(1.5):
                return True
            current, in_lobby = self.quests.read_lobby()
            if not in_lobby:
                return False
        closed = choice != AUTO and choice not in data["open"]
        self.read_all = now - data["read_at"] > (CLOSED_SECONDS if closed else OPEN_SECONDS) and choice != current
        wanted = self.wanted_for_trophies(brawler, current)
        if now < self.menu_retry or wanted[0] == current and not self.read_all and not self.alone(current):
            self.read_all = False
            if current != data["playing"]:
                save(playing=current)
            return False
        unread = self.read_all
        mode = self.move(current, lambda current: self.wanted_for_trophies(brawler, current), sleep)
        self.read_all = False
        if mode:
            save(playing=mode)
            if unread and load()["read_at"] == data["read_at"] or self.wanted_for_trophies(brawler, mode)[0] != mode:
                self.menu_retry = time.time() + MENU_RETRY_SECONDS
        return True

    def move(self, mode, choose, sleep):
        """Open the menu until the lobby shows the mode choose prefers among those offered."""
        start = mode
        for _ in range(3):
            wanted = choose(mode)
            if not wanted or (wanted[0] == mode and not self.alone(mode) and not self.read_all):
                break
            size = self.size()
            print(f"Game modes: in {mode}, looking for {', '.join(wanted)}.")
            picked = self.select(wanted, sleep, size if wanted[0] == "SHOWDOWN" else None)
            self.read_all = False
            if not picked:
                self.quests.click("quests_home")
            for _ in range(4):
                if sleep(2):
                    return None
                mode, in_lobby = self.quests.read_lobby()
                if mode and in_lobby:
                    break
            else:
                print("Game modes: lobby not recognised after the change.")
                return None
            if not picked:
                break
            solo = mode == "SHOWDOWN" and size == "TRIO" and self.quests.lobby_size == "SOLO"
            if picked == mode and not solo:
                continue
            if picked == "SHOWDOWN" and size == "TRIO":
                print("Game modes: Trio Showdown is not open now, playing Solo.")
                self.no_trio_until = time.time() + TRIO_RETRY_SECONDS
            else:
                self.missing[picked] = time.time() + MISSING_SECONDS
        if mode != start:
            print(f"Game modes: now in {mode}.")
        return mode
