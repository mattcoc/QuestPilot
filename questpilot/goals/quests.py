import json
import os
import re
import time
from difflib import SequenceMatcher

import cv2
import onnxruntime

from questpilot.goals import coach
from questpilot.goals import online_stats
from questpilot.goals.game_modes import MODES, NOT_PLAYED, ModePicker, find_mode, letters, mode_name
from questpilot.chat.messages import newly_done
from questpilot.goals.objectives import fit, focus_of, load_record, pick_focus
from questpilot.match.state_finder import get_state
from questpilot.utils import config_bool, load_brawlers_info, load_toml_as_dict, normalize_brawler_filename, resolve_project_path

REF_WIDTH, REF_HEIGHT = 1600, 900
ROWS = (395, 610, 823)
MAX_PAGES = 24
SUMMARY_TOP, SUMMARY_BOTTOM, SUMMARY_RIGHT = 280, 885, 520
IDLE_RESCAN_SECONDS = 3600
UNSUPPORTED = ["RANKED", "TEAM", "PLAYAGAIN", "FRIEND", "CLUB", "MAPMAKER"]
SNAPSHOT = "latest_quests.json"
KINDS = [("PLAYAGAIN", "again"), ("DAMAGE", "damage"), ("ENEMIES", "defeat"), ("TROPHIES", "trophies"), ("HEAL", "heal"),
         ("WIN", "win"), ("PLAY", "play")]
PLACES = [("RANKED", "ranked"), ("TEAM", "team"), ("FRIEND", "friends"), ("CLUB", "club"), ("MAPMAKER", "map maker")]


def similarity(a, b):
    return SequenceMatcher(None, a, b).ratio()


def compact(text):
    return re.sub(r"[^A-Z0-9,]", "", text.upper()).replace("DAMACE", "DAMAGE")


def match_brawler(text, names):
    text = text.replace(",", "").lower()
    if text in names:
        return text, 1.0
    best = max(names, key=lambda name: similarity(text, name))
    score = similarity(text, best)
    return (best, score) if score >= 0.75 else (None, 0.0)


def parse_brawlers(text, names):
    found = []
    for part in filter(None, text.split(",")):
        whole, whole_score = match_brawler(part, names)
        options = [(whole_score, [whole])]
        for m in re.finditer("O?R", part):
            left, right = part[:m.start()], part[m.end():]
            if left and right:
                (a, sa), (b, sb) = match_brawler(left, names), match_brawler(right, names)
                options.append(((sa + sb) / 2, [a, b]))
            elif right:
                b, sb = match_brawler(right, names)
                options.append((sb, [b]))
            elif left:
                a, sa = match_brawler(left, names)
                options.append((sa, [a]))
        found += [name for name in max(options, key=lambda option: option[0])[1] if name]
    return list(dict.fromkeys(found))


def parse_quest(title, current, goal, locked, names, xp=None):
    text = compact(title)
    head, _, tail = text.partition("WITH")
    modes = [mode for mode in MODES if mode in letters(text)]
    brawlers = parse_brawlers(tail, names)
    unknown_mode = not modes and re.search("(BATTLES|MATCHES|ENEMIES|DAMAGE)IN", head)
    blocked = ("pass" if locked else "social" if any(word in head for word in UNSUPPORTED)
               else "unreadable" if unknown_mode or (tail and not brawlers) else None)
    return {"title": title, "kind": next((kind for word, kind in KINDS if word in head), None),
            "place": next((place for word, place in PLACES if word in head), None), "current": current, "goal": goal, "xp": xp, "locked": locked,
            "modes": modes, "brawlers": brawlers, "blocked": blocked, "supported": blocked is None}


def parse_progress(text):
    match = re.fullmatch(r"(\d+)/(\d+)", text.replace(" ", "").upper().replace("O", "0"))
    return (int(match[1]), int(match[2])) if match else None


def parse_page(tokens, names, read_bar):
    quests = []
    for bar_y in ROWS:
        cards = []
        for x, y, text in sorted(t for t in tokens if bar_y - 148 < t[1] < bar_y - 46):
            card = next((c for c in cards if abs(c[0][0] - x) < 45), None)
            card.append((x, y, text)) if card else cards.append([(x, y, text)])
        for card in cards:
            title = " ".join(text for _, _, text in sorted(card, key=lambda t: t[1]))
            bar_x = sum(t[0] for t in card) / len(card) - 152
            if len(compact(title)) < 8 or bar_x < 125 or bar_x + 310 > REF_WIDTH:
                continue
            progress = next(filter(None, (parse_progress(t) for x, y, t in tokens
                                          if (abs(x - bar_x) < 60 or abs(x - bar_x - 152) < 40) and abs(y - bar_y) < 20)), None)
            progress = progress or parse_progress(read_bar(bar_x, bar_y))
            if not progress:
                print(f"Quests: progress not readable for '{title}'")
                continue
            locked = any("EXCLUSIVE" in t.upper() and abs(x - bar_x - 47) < 140 and bar_y - 185 < y < bar_y - 135
                         for x, y, t in tokens)
            xp = next((int(value) for x, y, t in tokens if abs(x - bar_x - 253) < 45 and abs(y - bar_y) < 22
                       and (value := t.strip().upper().replace("O", "0")).isdigit()), None)
            quests.append(parse_quest(title, *progress, locked, names, xp))
    return quests


def parse_summary(tokens, names, read_bar):
    """(quest, points just gained or None) for each card on the results screen; a row is told by its progress or its XP."""
    cards = []
    rows = []
    for x, y, t in sorted(tokens, key=lambda t: t[1]):
        reward = x > 330 and re.fullmatch(r"(XP)?\d+", compact(t).replace("O", "0"))
        if (reward or (x < 230 and parse_progress(t))) and not any(abs(y - row) < 20 for row in rows):
            rows.append(y)
    for bar_y in rows:
        above = [t for t in tokens if bar_y - 95 < t[1] < bar_y - 35 and 170 < t[0] < 460]
        title = " ".join(t[2] for t in sorted(above, key=lambda t: t[1]) if "MEGA" not in compact(t[2]))
        if not any(word in compact(title) for word, _ in KINDS):
            continue
        progress = next(filter(None, (parse_progress(t) for x, y, t in tokens if x < 230 and abs(y - bar_y) < 20)), None)
        progress = progress or parse_progress(read_bar(130, bar_y))
        if not progress:
            print(f"Quests: progress not readable for '{title}'")
            continue
        gain = next((int(match[1]) for x, y, t in tokens if bar_y - 45 < y < bar_y - 12 and x < 230
                     and (match := re.fullmatch(r"\+(\d+)", t.replace(" ", "").upper().replace("O", "0")))), None)
        cards.append((parse_quest(title, *progress, False, names), gain))
    return cards


def merge_pages(pages):
    """Every quest once, though the pages overlap. Equal quests on the same page are different ones and stay."""
    quests = {}
    for page in pages:
        seen = {}
        for quest in page:
            key = (compact(quest["title"])[:3], quest["current"], quest["goal"], quest["locked"], quest["place"], quest["blocked"],
                   *quest["modes"], *quest["brawlers"])
            seen.setdefault(key, []).append(quest)
        for key, found in seen.items():
            known = quests.get(key, [])
            for quest, before in zip(found, known):
                if quest["xp"] is None:
                    quest["xp"] = before["xp"]
            quests[key] = found + known[len(found):]
    return [quest for found in quests.values() for quest in found]


def choose(quests, mode, reserve, playing=None, excluded=(), brawlers_info=None, record=None, applied=None, online=None, own=None):
    """(brawler that suits the open quests best or None, open quests)."""
    brawlers_info, record = brawlers_info or {}, record or {}
    todo = [q for q in quests if q["supported"] and q["current"] < q["goal"] and (not q["modes"] or mode in q["modes"])]
    anyone = [q for q in todo if not q["brawlers"]]
    names = [name for q in todo for name in q["brawlers"]]
    if any(focus_of(q) == "heal" for q in anyone):
        names += [name for name, info in brawlers_info.items() if info.get("heals")]
    names = [name for name in dict.fromkeys(names) if name not in excluded or name == reserve]
    if anyone and reserve not in names:
        names.append(reserve)

    def value(name):
        suited = sum(fit(name, focus_of(q), brawlers_info, record, online, own) + coach.bias(applied or {}, name, focus_of(q)) for q in todo if not q["brawlers"] or name in q["brawlers"])
        return suited + 0.5 * (name == playing) + 0.25 * (name == reserve) + 0.1 * (name in record)

    return max(names, key=value, default=None), todo


def quest_status(quest, mode, changes=False):
    if quest["current"] >= quest["goal"]:
        return "done"
    if quest["blocked"]:
        return quest["blocked"]
    if not quest["modes"] or mode in quest["modes"]:
        return "todo"
    return "later" if changes and any(m not in NOT_PLAYED for m in quest["modes"]) else "mode"


def load_snapshot():
    try:
        with open(resolve_project_path(SNAPSHOT), encoding="utf-8") as file:
            data = json.load(file)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def quests_wanted():
    return config_bool(load_toml_as_dict("cfg/bot_config.toml").get("do_quests"), False)


def stop_after_quests():
    return not config_bool(load_toml_as_dict("cfg/bot_config.toml").get("trophies_after_quests", "yes"), True)


def changes_mode():
    return config_bool(load_toml_as_dict("cfg/bot_config.toml").get("change_mode"), True)


def lobby_mode(tokens):
    """(game mode, "SOLO", "DUO" or "TRIO" for Showdown) selected in the lobby."""
    text = "".join(t for x, y, t in tokens if 700 < x < 1060 and 785 < y < 830)
    return find_mode(text), next((size for size in ("SOLO", "DUO", "TRIO") if size in letters(text)), None)


def lobby_trophies(tokens):
    """Trophies of the selected brawler: the number left of its power level. Both move when the brawler has gadgets."""
    numbers = sorted((x, int(t)) for x, t in ((x, re.sub(r"[.,\s]", "", t)) for x, y, t in tokens if 700 < x < 960 and 130 < y < 175)
                     if re.fullmatch("[0-9]{1,5}", t))
    return numbers[0][1] if numbers and (len(numbers) > 1 or numbers[0][0] < 820) else None


def summary_page(tokens):
    """(page, pages) of the quest cards on the results screen."""
    for x, y, t in tokens:
        match = re.fullmatch(r"(\d)/(\d)", t.replace(" ", "")) if 320 < x < 460 and 60 < y < 110 else None
        if match and 1 <= int(match[1]) <= int(match[2]):
            return int(match[1]), int(match[2])
    return 1, 1


def parse_rank(tokens):
    """(place from 1, trophies gained) on the Solo Showdown results."""
    title = "".join(t for x, y, t in tokens if y < 135).upper().replace(" ", "")
    match = re.search(r"RANK\D{0,2}(\d{1,2})", title)
    rank = 1 if "YOUARE" in title or "#1" in title else int(match[1]) if match else None
    gain = next((int(t.replace(" ", "")) for x, y, t in tokens if 135 < y < 205 and x < 260 and re.fullmatch(r"[+-] ?\d{1,2}", t.strip())), None)
    return rank, gain


class QuestManager:
    def __init__(self, window_controller):
        config = load_toml_as_dict("cfg/bot_config.toml")
        self.enabled = quests_wanted()
        self.every = max(1, int(config.get("quest_check_every", 3)))
        self.wc = window_controller
        self.brawlers_info = load_brawlers_info()
        self.names = list(self.brawlers_info)
        self.focus = "win"
        self.matches = 0
        self.last_scan = 0
        self.active = False
        self.failed = False
        self.tries = 0
        self.frame = None
        self.page = (1, 1)
        self.excluded = set()
        self.selected = None
        self.trophies = None
        self.brawl_pass = None
        self.first_pass = None
        self.snapshot = None
        self.completed = []
        self.quests = []
        self.mode = None
        self.lobby_mode = self.lobby_size = None
        self.modes = ModePicker(self)
        self.stale = False
        self.ocr = None
        try:
            from rapidocr_onnxruntime import RapidOCR
            gpu = ("DmlExecutionProvider" in onnxruntime.get_available_providers()
                   and load_toml_as_dict("cfg/general_config.toml").get("cpu_or_gpu") != "cpu")
            self.ocr = RapidOCR(use_cls=False, intra_op_num_threads=4, det_use_dml=gpu, rec_use_dml=gpu)
        except ImportError:
            print("Quests disabled: run 'pip install --no-deps rapidocr-onnxruntime==1.4.4 pyclipper shapely six pyyaml tqdm'.")
            self.enabled = False

    @property
    def stops(self):
        return stop_after_quests()

    @property
    def showdown(self):
        """"SOLO", "DUO" or "TRIO" when the match is a Showdown."""
        return (self.lobby_size or "TRIO") if self.lobby_mode == "SHOWDOWN" else None

    def refresh(self):
        """Follow the choice between quests and trophies made while the bot runs. True when quests were just turned off."""
        wanted = quests_wanted() and self.ocr is not None
        if wanted == self.enabled:
            return False
        self.enabled = wanted
        print("Quests turned on." if wanted else "Quests turned off: playing the brawler list for trophies.")
        self.focus = "win"
        self.last_scan = self.matches = self.tries = 0
        self.active = self.failed = self.stale = False
        self.selected = self.mode = self.snapshot = None
        self.quests, self.completed = [], []
        self.excluded.clear()
        return not wanted

    def choose(self, mode, quests, reserve, playing):
        learned, online = coach.load(), online_stats.known(mode, self.names)
        brawler, todo = choose(quests, mode, reserve, playing, self.excluded, self.brawlers_info, load_record(),
                               learned["applied"], online, coach.own_rates(learned["matches"]))
        self.focus = pick_focus(todo, brawler, self.brawlers_info, online)
        return brawler, todo

    def due(self):
        if not self.enabled:
            return False
        if not self.last_scan or self.stale or (self.failed and self.tries < 3):
            return True
        if time.time() - self.last_scan > IDLE_RESCAN_SECONDS:
            return True
        return self.matches >= self.every and (self.active or self.failed)

    def read(self):
        self.frame = cv2.resize(self.wc.screenshot(), (REF_WIDTH, REF_HEIGHT))
        result, _ = self.ocr(self.frame)
        return [((box[0][0] + box[2][0]) / 2, (box[0][1] + box[2][1]) / 2, text) for box, text, _ in result or []]

    def read_bar(self, x, y):
        x, y = int(x), int(y)
        crop = self.frame[y - 17:y + 17, max(0, x - 100):x + 100]
        result, _ = self.ocr(cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC), use_det=False)
        found = re.search(r"\d+/\d+", result[0][0].replace(" ", "").upper().replace("O", "0")) if result else None
        return found[0] if found else ""

    def click(self, name):
        x, y = load_toml_as_dict("cfg/buttons_config.toml")[name]
        self.wc.click(x, y, already_include_ratio=False, key=name)

    def go_home(self):
        """From a menu to the lobby, where the same spot opens the side menu instead."""
        if get_state(self.wc.screenshot()) != "lobby":
            self.click("quests_home")

    def read_lobby(self):
        tokens = self.read()
        self.lobby_mode, self.lobby_size = lobby_mode(tokens)
        self.trophies = lobby_trophies(tokens)
        level = next((int(t) for x, y, t in tokens if 195 < x < 255 and 745 < y < 800 and t.isdigit()), None)
        xp = next(filter(None, (parse_progress(t) for x, y, t in tokens if 90 < x < 235 and 832 < y < 866)), None)
        if level is not None and xp:
            self.brawl_pass = {"level": level, "xp": xp[0], "goal": xp[1]}
            self.first_pass = self.first_pass or self.brawl_pass
        return self.lobby_mode, any("QUEST" in compact(t) and x < 420 and y > 800 for x, y, t in tokens)

    def change_mode(self, mode, quests, sleep):
        return self.modes.change(mode, quests, sleep) if changes_mode() else mode

    def mode_moved(self):
        """The game replaces modes on its own: True when the lobby no longer shows the one the quests were chosen for."""
        if not self.active or not self.mode:
            return False
        mode, in_lobby = self.read_lobby()
        self.stale = self.stale or bool(in_lobby and mode and mode != self.mode)
        return self.stale

    def is_quest_screen(self, tokens):
        return any(compact(t) == "QUESTS" and x < 420 and y < 80 for x, y, t in tokens)

    def scan(self, sleep):
        self.last_scan = time.time()
        self.matches = 0
        self.stale = False
        self.failed = True
        self.tries += 1
        mode, has_button = self.read_lobby()
        if not has_button:
            print("Quests: button not found in the lobby.")
            return None
        self.click("quests")
        if sleep(2.5):
            return None
        pages, previous = [], None
        for _ in range(MAX_PAGES):
            before = self.frame
            tokens = self.read()
            if previous is not None and cv2.absdiff(before, self.frame)[230:850].mean() < 3:
                break
            if not self.is_quest_screen(tokens):
                print("Quests: screen not recognised, trying again later.")
                return None
            previous = parse_page(tokens, self.names, self.read_bar)
            pages.append(previous)
            if len(previous) > 3 and all(q["locked"] for q in previous):
                break
            wr, hr = self.wc.width / REF_WIDTH, self.wc.height / REF_HEIGHT
            self.wc.swipe(1300 * wr, 720 * hr, 500 * wr, 720 * hr, duration=0.9)
            if sleep(1):
                return None
        self.go_home()
        if sleep(2):
            return None
        self.failed = False
        quests = merge_pages(pages)
        print(f"Quests: {len(quests)} found in {len(pages)} pages, current mode {mode}.")
        return mode, quests

    def publish(self, mode, quests, playing):
        """Leave what was read for the web UI and the messages."""
        self.mode, self.quests = mode, quests
        data = {
            "updated_at": time.time(), "mode": mode_name(mode) if mode else None, "playing": playing, "focus": self.focus,
            "every": self.every,
            "pass": self.brawl_pass, "pass_at_start": self.first_pass,
            "quests": [{"title": q["title"], "kind": q["kind"], "place": q["place"], "current": q["current"], "goal": q["goal"], "xp": q["xp"],
                        "modes": [mode_name(m) for m in q["modes"]], "brawlers": q["brawlers"],
                        "status": quest_status(q, mode, changes_mode())} for q in quests]}
        if self.snapshot:
            self.completed += newly_done(self.snapshot["quests"], data["quests"])
        self.snapshot = data
        path = resolve_project_path(SNAPSHOT)
        temporary = path.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps(data), encoding="utf-8")
            os.replace(temporary, path)
        except OSError as e:
            print(f"Quests: could not save them for the interface ({type(e).__name__}).")

    def read_summary(self, screenshot):
        """Cards of the quests that advanced, on the screen that follows the match result."""
        if not self.quests:
            return []
        self.frame = cv2.resize(screenshot, (REF_WIDTH, REF_HEIGHT))
        result, _ = self.ocr(self.frame[SUMMARY_TOP:SUMMARY_BOTTOM, :SUMMARY_RIGHT])
        tokens = [((box[0][0] + box[2][0]) / 2, (box[0][1] + box[2][1]) / 2, text) for box, text, _ in result or []]
        self.page = summary_page(tokens)
        return parse_summary(tokens, self.names, lambda x, y: self.read_bar(x, y + SUMMARY_TOP))

    def read_rank(self, screenshot):
        if not self.ocr:
            return None, None
        result, _ = self.ocr(cv2.resize(screenshot, (REF_WIDTH, REF_HEIGHT))[:300, :600])
        return parse_rank([((box[0][0] + box[2][0]) / 2, (box[0][1] + box[2][1]) / 2, text) for box, text, _ in result or []])

    def counts(self, quest, brawler):
        """Whether a match just played by brawler can advance this quest."""
        return (quest["supported"] and quest["current"] < quest["goal"] and (not quest["brawlers"] or brawler in quest["brawlers"])
                and (not quest["modes"] or self.mode in quest["modes"]))

    def missed(self, cards, brawler, victory, stats):
        """Kinds of quests that must have advanced, or may have when the player's numbers were not read, without a card for them."""
        kinds = {"win"} if victory else set()
        if stats is None:
            kinds |= set() if cards else {"defeat", "damage", "heal"}
        elif stats[0]:
            kinds.add("defeat")
        return kinds & {q["kind"] for q in self.quests if self.counts(q, brawler)} - {card["kind"] for card, _ in cards}

    def apply_summary(self, cards, brawler, victory=False, stats=None):
        """Bring the known quests up to date; a completed one, or one whose card was missed, asks for a new reading of the whole list.
        A card that fits no quest, or more than one, is left to that reading."""
        missed = self.missed(cards, brawler, victory, stats)
        if missed:
            print(f"Quests: no progress seen on the results screen ({', '.join(sorted(missed))}), the list is read again.")
            self.stale = True
        updated = []
        groups = {}
        for card, gain in cards:
            groups.setdefault((card["kind"], card["goal"], card["current"]), []).append((card, gain))
        for same in groups.values():
            card, gain = same[0][0], next((gain for _, gain in same if gain), None)
            known = [q for q in self.quests if not any(q is u for u in updated) and self.counts(q, brawler) and q["kind"] == card["kind"]
                     and q["goal"] == card["goal"] and q["current"] < card["current"]]
            if len(known) > len(same):
                known = [q for q in known if gain and min(q["current"] + gain, q["goal"]) == card["current"]]
            if len(known) != len(same):
                print(f"Quests: '{card['title']}' {card['current']}/{card['goal']} (+{gain}), {len(same)} on the screen, fits {len(known)} known quests.")
                self.stale = self.stale or len(same) > 1 or len(known) > 1
                continue
            for quest in known:
                updated.append(quest)
                print(f"Quests: {quest['title']} {quest['current']} -> {card['current']}/{card['goal']}")
                self.stale = self.stale or card["current"] >= card["goal"]
                quest["current"] = card["current"]
        if updated or (self.snapshot and not cards and not missed):
            if updated and len(updated) == len(cards):
                self.matches = 0
            self.publish(self.mode, self.quests, self.snapshot["playing"])

    def can_select(self, brawler, opened):
        tokens = self.read()
        if opened:
            return any(compact(t) == "SELECT" and x < 420 and y > 780 for x, y, t in tokens)
        name = compact("".join(t for x, y, t in tokens if 270 < x < 580 and 292 < y < 332)).lower()
        return similarity(name, normalize_brawler_filename(brawler)) >= 0.7
