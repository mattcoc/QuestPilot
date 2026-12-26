"""Choose the game mode in the lobby menu: which one the open quests need, and where to tap."""
import re
import time
from difflib import SequenceMatcher

import cv2

MODES = ["SHOWDOWN", "HOTZONE", "KNOCKOUT", "BASKETBRAWL", "BRAWLBALL", "BRAWLARENA", "GEMGRAB", "BOUNTY",
         "WIPEOUT", "DUELS", "HEIST", "BRAWLHOCKEY", "VOLLEYBRAWL", "PAYLOAD", "SIEGE", "HUNTERS"]
NOT_PLAYED = ["DUELS"]
OTHER_SECTIONS = ("RANKED", "FREEPLAY", "MAPMAKER", "COMMUNITY")
SECTION_HALF_WIDTH = 480
TITLE_ROWS = (250, 414, 563)
MAX_PAGES = 5
STAY = 1.25
MISSING_SECONDS, TRIO_RETRY_SECONDS = 1800, 3600


def letters(text):
    return re.sub(r"[^A-Z]", "", text.upper().replace("0", "O"))


def find_mode(text):
    text = letters(text)
    known = next((mode for mode in MODES if mode in text), None)
    if known or len(text) < 5:
        return known
    best = max(MODES, key=lambda mode: SequenceMatcher(None, text, mode).ratio())
    return best if SequenceMatcher(None, text, best).ratio() >= 0.85 else None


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

    def tap(self, x, y):
        self.quests.wc.click(x * 1.2, y * 1.2, already_include_ratio=False)

    def wanted(self, quests, current):
        now = time.time()
        modes = [m for m in rank_modes(quests, current) if self.missing.get(m, 0) < now]
        if not modes and self.home and self.home != current and self.missing.get(self.home, 0) < now:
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
        previous = None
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
                return
            previous = frame
            yield cards
            if last:
                return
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
            if wanted[0] in cards:
                return wanted[0], cards[wanted[0]]
        if not offered:
            return None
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
            spot = sizes.get(size)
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
        picked = self.select(wanted, sleep, "TRIO" if time.time() > self.no_trio_until else "SOLO")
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
        start = mode
        for _ in range(3):
            wanted = self.wanted(quests, mode)
            alone = mode == "SHOWDOWN" and self.quests.lobby_size in ("SOLO", "DUO") and time.time() > self.no_trio_until
            if not wanted or (wanted[0] == mode and not alone):
                break
            size = "SOLO" if time.time() < self.no_trio_until else "TRIO"
            print(f"Game modes: leaving {mode}, best for the quests: {', '.join(wanted)}.")
            picked = self.select(wanted, sleep, size if wanted[0] == "SHOWDOWN" else None)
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
            self.home = self.home or start
            print(f"Game modes: now in {mode}.")
        return mode
