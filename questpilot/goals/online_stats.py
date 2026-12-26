"""Public statistics about the brawlers, used to choose who plays a quest: win rates of every mode from BrawlPick and the
attack rating the game gives to each brawler from BrawlAPI, with the speed of their shots, used to aim ahead of moving enemies. Read once a week and kept in online_stats.json. Nothing about the player is sent."""
import json
import os
import re
import threading
import time

import requests

from questpilot.utils import config_bool, load_toml_as_dict, normalize_brawler_filename, resolve_project_path

FILE = "online_stats.json"
PAGES = {"BRAWLBALL": "brawl-ball", "GEMGRAB": "gem-grab", "HEIST": "heist", "HOTZONE": "hot-zone", "KNOCKOUT": "knockout", "BOUNTY": "bounty"}
WIN_RATES = "https://www.brawlpick.app/best-brawlers-for-"
GAME_DATA = "https://api.brawlapi.com/"
HEADERS = {"User-Agent": "QuestPilot"}
KEEP_SECONDS, RETRY_SECONDS = 7 * 86400, 6 * 3600
MIN_GAMES, MIN_BRAWLERS = 150, 60
ROW = re.compile(r'href="/brawlers/[^"]*">([^<]+)</a>.*?<td class="num strong">([\d.]+)%.*>([\d,]+)\*?</td>$', re.S)
LOCK = threading.Lock()
REMEMBERED = {}


def enabled():
    return config_bool(load_toml_as_dict("cfg/bot_config.toml").get("online_stats"), True)


def load():
    try:
        data = json.loads(resolve_project_path(FILE).read_text(encoding="utf-8"))
        return data if isinstance(data.get("parts"), dict) else {"parts": {}, "tried": 0}
    except (OSError, ValueError, AttributeError):
        return {"parts": {}, "tried": 0}


def save(data):
    path = resolve_project_path(FILE)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    os.replace(temporary, path)


def download(url):
    response = requests.get(url, headers=HEADERS, timeout=15)
    response.raise_for_status()
    return response


def parse_win_rates(page, names):
    """{brawler: win rate} from the tables of a mode; brawlers with few games are left out."""
    rates = {}
    for row in re.findall(r"<tr.*?</tr>", page.replace("<!-- -->", ""), re.S):
        found = ROW.search(row.removesuffix("</tr>"))
        name = normalize_brawler_filename(found[1].replace("&amp;", "&")) if found else None
        if name in names and int(found[3].replace(",", "")) >= MIN_GAMES and 0 < float(found[2]) < 100:
            rates.setdefault(name, float(found[2]))
    return rates


def parse_attack(brawlers, characters, names):
    """{brawler: attack rating from 1 to 5}."""
    ratings = {c.get("id"): c.get("OffenseRating") for c in characters.values() if c.get("Type") == "Hero"}
    found = {normalize_brawler_filename(b["name"]): ratings.get(b["id"]) for b in brawlers["list"]}
    return {name: rating for name, rating in found.items() if name in names and isinstance(rating, int) and 1 <= rating <= 5}


def parse_shot_speed(brawlers, characters, skills, shots, names):
    """{brawler: speed of the main attack in game units per second}."""
    weapons = {c.get("id"): c.get("WeaponSkill") for c in characters.values() if c.get("Type") == "Hero"}
    found = {normalize_brawler_filename(b["name"]): shots.get((skills.get(weapons.get(b["id"])) or {}).get("Projectiles")) for b in brawlers["list"]}
    return {name: shot["Speed"] for name, shot in found.items() if name in names and shot and isinstance(shot.get("Speed"), int) and 800 <= shot["Speed"] <= 8000}


def shot_speed(brawler, info):
    speed = info.get(brawler, {}).get("attack_projectile_speed")
    if speed or not enabled():
        return speed
    if "shot_speed" not in REMEMBERED:
        REMEMBERED["shot_speed"] = load()["parts"].get("shot_speed", {}).get("values", {})
    return REMEMBERED["shot_speed"].get(brawler)


def read_part(part, names):
    if part == "shot_speed":
        tables = [download(GAME_DATA + "game/csv_logic/" + table).json() for table in ("characters", "skills", "projectiles_logic")]
        return parse_shot_speed(download(GAME_DATA + "v1/brawlers").json(), *tables, names)
    if part == "attack":
        return parse_attack(download(GAME_DATA + "v1/brawlers").json(), download(GAME_DATA + "game/csv_logic/characters").json(), names)
    return parse_win_rates(download(WIN_RATES + PAGES[part]).text, names)


def refresh(names):
    if not LOCK.acquire(blocking=False):
        return
    try:
        data, now = load(), time.time()
        old = [part for part in [*PAGES, "attack", "shot_speed"] if now - data["parts"].get(part, {}).get("time", 0) > KEEP_SECONDS]
        if not old or now - data.get("tried", 0) < RETRY_SECONDS:
            return
        data["tried"] = now
        done = 0
        for part in old:
            try:
                values = read_part(part, set(names))
                if len(values) < MIN_BRAWLERS:
                    raise ValueError(f"only {len(values)} brawlers")
                data["parts"][part] = {"time": now, "values": values}
                done += 1
            except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as e:
                print(f"Online statistics: {part} not read ({type(e).__name__}), keeping what is known.")
            time.sleep(1)
        save(data)
        REMEMBERED.clear()
        print(f"Online statistics: {done} of {len(old)} updated.")
    except OSError as e:
        print(f"Online statistics: could not save ({type(e).__name__}).")
    finally:
        LOCK.release()


def known(mode, names):
    """{"win": {brawler: win rate in this mode}, "attack": {brawler: rating}}; the first time it waits a little for the download."""
    if not enabled():
        return {}
    reading = threading.Thread(target=refresh, args=(names,), daemon=True)
    reading.start()
    if not load()["parts"]:
        reading.join(40)
    parts = load()["parts"]
    return {"win": parts.get(mode, {}).get("values", {}), "attack": parts.get("attack", {}).get("values", {})}


def summary():
    parts = load()["parts"]
    return {"enabled": enabled(), "modes": [mode for mode in PAGES if mode in parts],
            "updated": min((part["time"] for part in parts.values()), default=None)}
