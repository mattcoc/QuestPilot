"""Which brawler suits a quest, and what to focus on while playing for it."""
import csv

from questpilot.utils import resolve_project_path

FOCUS = {"damage": "damage", "defeat": "defeat", "heal": "heal"}
FIT = {
    "win": {"Damage Dealer": 0.8, "Marksman": 0.75, "Controller": 0.65, "Tank": 0.65, "Support": 0.6, "Artillery": 0.5, "Assassin": 0.45},
    "defeat": {"Damage Dealer": 0.9, "Marksman": 0.8, "Controller": 0.6, "Tank": 0.6, "Assassin": 0.55, "Support": 0.5, "Artillery": 0.5},
    "damage": {"Damage Dealer": 0.95, "Marksman": 0.8, "Artillery": 0.7, "Tank": 0.65, "Controller": 0.6, "Assassin": 0.5, "Support": 0.5},
    "heal": {"attack": 1.0, "super": 0.75, "self": 0.5},
}
NO_HEALING = 0.15
PRIOR_MATCHES = 6


def role(info):
    if info.get("class"):
        return info["class"]
    if float(info.get("safe_range", 0)) == 0 and float(info.get("attack_range", 0)) <= 256:
        return "Assassin"
    if info.get("ignore_walls_for_attacks"):
        return "Artillery"
    return "Marksman" if float(info.get("attack_range", 0)) >= 600 else "Damage Dealer"


def load_record():
    """{brawler: (wins, matches)} from the match history."""
    record = {}
    try:
        with open(resolve_project_path("cfg/match_history.csv"), encoding="utf-8", newline="") as file:
            for row in csv.DictReader(file):
                name, result = row.get("brawler_name"), row.get("result")
                if name and result in ("victory", "defeat"):
                    wins, matches = record.get(name, (0, 0))
                    record[name] = wins + (result == "victory"), matches + 1
    except OSError:
        pass
    return record


def focus_of(quest):
    return FOCUS.get(quest["kind"], "win")


def online_fit(brawler, focus, online):
    """The same 0..1 scale as FIT from what other players do with the brawler, None if unknown."""
    if focus == "win":
        rate = online.get("win", {}).get(brawler)
        return None if rate is None else max(0.3, min(0.95, 0.65 + (rate - 50) * 0.015))
    rating = online.get("attack", {}).get(brawler)
    return None if rating is None else 0.35 + 0.12 * rating


def fit(brawler, focus, brawlers_info, record=None, online=None, own=None):
    """How well a brawler suits an objective, 0..1: its role, because the bot does not play every role equally well,
    and the online statistics count the same; then the more it plays, the more its own results count."""
    info = brawlers_info.get(brawler, {})
    if focus == "heal":
        return FIT["heal"].get(info.get("heals"), NO_HEALING)
    value = FIT[focus].get(role(info), 0.5)
    others = online_fit(brawler, focus, online or {})
    if others is not None:
        value = (value + others) / 2
    if focus == "win":
        wins, matches = (record or {}).get(brawler, (0, 0))
        value = (wins + value * PRIOR_MATCHES) / (matches + PRIOR_MATCHES)
    else:
        ratio, matches = (own or {}).get(focus, {}).get(brawler, (1, 0))
        value *= (matches * ratio + PRIOR_MATCHES) / (matches + PRIOR_MATCHES)
    return value


def pick_focus(todo, brawler, brawlers_info, online=None):
    """The objective to play for: the brawler's own quests first, then what it does best, then what is nearly done."""
    quests = [q for q in todo if not q["brawlers"] or brawler in q["brawlers"]]
    if not quests:
        return "win"
    return focus_of(max(quests, key=lambda q: (bool(q["brawlers"]), fit(brawler, focus_of(q), brawlers_info, None, online), q["current"] / q["goal"])))
