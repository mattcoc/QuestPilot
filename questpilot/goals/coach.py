"""Learns from the matches played: tries small changes to a few numbers of the play style, keeps those that prove
better, and writes suggestions for the rest. It never edits code."""
import json
import math
import os
import random
import threading
import time
from statistics import NormalDist

import cv2

from questpilot.goals.online_stats import summary
from questpilot.goals.objectives import NO_HEALING, fit, load_record, role
from questpilot.utils import config_bool, load_brawlers_info, load_toml_as_dict, resolve_project_path

FILE = "coach.json"
LOCK = threading.RLock()
KEEP_MATCHES, KEEP_CHANGES, SHOWN_CHANGES = 3000, 300, 60
PARAMS = {
    "position": {"step": 1.0, "min": 0.0, "max": 1.0, "objectives": ("win", "defeat", "damage")},
    "retreat": {"step": 0.25, "min": 0.5, "max": 1.5, "objectives": ("win", "defeat", "damage", "heal")},
    "alone": {"step": 1.0, "min": 0.0, "max": 1.0, "objectives": ("win",)},
    "distance": {"step": 0.15, "min": 0.7, "max": 1.3, "objectives": ("win", "defeat", "damage")},
    "ball": {"step": 0.5, "min": 0.5, "max": 2.0, "objectives": ("win",)},
    "far_shots": {"step": 1.0, "min": 0.0, "max": 1.0, "objectives": ("win", "defeat", "damage")},
}
ABORT_MATCHES, HALF_MATCHES, FULL_MATCHES, LONG_MATCHES = 8, 15, 30, 60
SURE, PROMISING, WORSE = 1.7, 1.0, -2.0
MIN_MINUTES, MAX_MINUTES = 0.4, 8
BIAS = 0.4
# Chance of a suggestion when all the brawlers are really the same: to show it as a first sign, and to call it sure.
FIRST_SIGN, FAIRLY_SURE = 0.10, 0.025
BALL_MODES = ("BRAWLBALL", "BRAWLHOCKEY", "BASKETBRAWL", "VOLLEYBRAWL")
CARDS = {"victory": (410, 541, 481, 726, 776), "defeat": (335, 453, 400, 730, 774)}
UNITS = {"defeat": "kills", "damage": "damage", "heal": "healing"}
TEXTS = {
    "avoid": "{name} wins {rate}% of its matches, your other brawlers {others}%. Better to choose it only when no other brawler can do the quest.",
    "best_defeat": "{name} defeats {rate} enemies a minute, your other brawlers {others}. Better to choose it for those quests.",
    "best_damage": "{name} deals {rate} damage a minute, your other brawlers {others}. Better to choose it for those quests.",
    "best_heal": "{name} heals {rate} health a minute, your other brawlers {others}. Better to choose it for those quests.",
    "deaths": "{name} is defeated {rate} times a match, your other brawlers {others}. It may need more upgrades or a play style of its own.",
}
PARAM_NAMES = {"position": "positioning in fights", "retreat": "when to retreat", "alone": "waiting for teammates when alone against more enemies", "distance": "fighting distance", "ball": "leaving a fight for the ball",
               "far_shots": "shooting at far enemies with little ammo"}


def empty():
    return {"matches": [], "tuned": {}, "trials": {}, "changes": [], "applied": {}, "last_trial": 0}


def load():
    with LOCK:
        try:
            data = json.loads(resolve_project_path(FILE).read_text(encoding="utf-8"))
            return {**empty(), **data}
        except FileNotFoundError:
            return empty()
        except (OSError, ValueError) as e:
            print(f"Coach: {FILE} could not be read ({type(e).__name__}), starting again.")
            return empty()


def save(data):
    with LOCK:
        path = resolve_project_path(FILE)
        temporary = path.with_suffix(".tmp")
        data["matches"], data["changes"] = data["matches"][-KEEP_MATCHES:], data["changes"][-KEEP_CHANGES:]
        try:
            temporary.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
            os.replace(temporary, path)
        except OSError as e:
            print(f"Coach: could not save ({type(e).__name__}).")


def mean(values):
    return sum(values) / len(values)


def welch(a, b):
    """How many standard errors b is above a."""
    if len(a) < 2 or len(b) < 2:
        return 0.0
    variance = sum(sum((x - mean(g)) ** 2 for x in g) / (len(g) - 1) / len(g) for g in (a, b))
    return (mean(b) - mean(a)) / math.sqrt(variance) if variance else 0.0


def proportions(wins_a, a, wins_b, b):
    pooled = (wins_a + wins_b) / (a + b)
    error = math.sqrt(pooled * (1 - pooled) * (1 / a + 1 / b))
    return (wins_a / a - wins_b / b) / error if error else 0.0


def amount(match, objective):
    return match.get(UNITS[objective])


def relative_scores(matches, objective):
    """[(match, score)]: how much better than usual for that brawler, so that different brawlers can be compared.
    For quests that count something the time matters too: the score rises with the amount per minute."""
    scores = []
    for name in {m["brawler"] for m in matches}:
        own = [m for m in matches if m["brawler"] == name]
        if objective == "win":
            values = [{"victory": 1, "draw": 0.5}.get(m["result"], 0) + 0.1 * max(-5, min(5, (m.get("kills") or 0) - (m.get("deaths") or 0)))
                      for m in own]
            usual = mean(values)
            scores += [(m, v - usual) for m, v in zip(own, values)]
            continue
        own = [m for m in own if amount(m, objective) is not None and m.get("minutes")]
        total = sum(amount(m, objective) for m in own)
        if total:
            rate, usual = total / sum(m["minutes"] for m in own), total / len(own)
            scores += [(m, (amount(m, objective) - rate * m["minutes"]) / usual) for m in own]
    return scores


def verdict(matches, objective):
    """(decision or None, gain of the change, matches with the usual value, matches with the change)."""
    scores = relative_scores(matches, objective)
    usual = [s for m, s in scores if not m["changed"]]
    changed = [s for m, s in scores if m["changed"]]
    n = min(len(usual), len(changed))
    if n < 2:
        return None, 0.0, len(usual), len(changed)
    gain, t = mean(changed) - mean(usual), welch(usual, changed)
    decision = None
    if (n >= ABORT_MATCHES and t <= WORSE) or (n >= HALF_MATCHES and gain <= 0):
        decision = "rejected"
    elif n >= FULL_MATCHES:
        decision = "adopted" if t >= SURE else "rejected" if t < PROMISING or n >= LONG_MATCHES else None
    return decision, gain, len(usual), len(changed)


def counts_in(param, mode):
    """Whether a number changes anything in this mode; an unknown mode is taken as one without a ball."""
    return param != "ball" or mode in BALL_MODES


def promise(tried):
    """How much a change is worth trying again after the trials that dropped it; 0 when it was never tried."""
    matches = sum(c["matches"] for c in tried)
    return sum(c["gain"] * c["matches"] for c in tried) / (matches + 2 * FULL_MATCHES) - 0.1 * len(tried)


def next_trial(tuned, objective, tried, mode=None):
    """The next value to try: first what was never tried, then what nearly made it, last what did worse."""
    options = []
    for name, p in PARAMS.items():
        if objective not in p["objectives"] or not counts_in(name, mode):
            continue
        value = tuned.get(name, 1.0)
        for sign in (1, -1):
            new = round(max(p["min"], min(p["max"], value + sign * p["step"])), 2)
            if new != value:
                before = [c for c in tried if (c["param"], c["from"], c["to"]) == (name, value, new)]
                options.append((promise(before), {"param": name, "sign": sign, "from": value, "to": new}))
    return max(options, key=lambda option: option[0])[1] if options else None


def read_digits(ocr, frame, x, y, half):
    result, _ = ocr(cv2.resize(frame[y - 19:y + 19, x - half:x + half], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC), use_det=False)
    text, sure = (result[0][0].strip(), float(result[0][1])) if result else ("", 0.0)
    if text in ("0", "O", "o", "。"):
        return 0
    return int(text) if text.isascii() and text.isdigit() and sure >= (0.8 if len(text) > 1 else 0.6) else None


def read_card(ocr, screenshot):
    """(enemies defeated, times defeated, damage or healing) from the player's card, always the middle one of the
    team, on the first page of the results. None while the card is not there."""
    frame = cv2.resize(screenshot, (1600, 900))
    for kills_x, deaths_x, value_x, y, value_y in CARDS.values():
        card = (read_digits(ocr, frame, kills_x, y, 32), read_digits(ocr, frame, deaths_x, y, 32),
                read_digits(ocr, frame, value_x, value_y, 62))
        if None not in card and card[0] < 60 and card[1] < 60:
            return card
    return None


class Coach:
    def __init__(self, playstyle_info=None):
        self.style = (playstyle_info or {}).get("name", "")
        self.tunable = False
        self.brawlers_info = load_brawlers_info()
        self.values = {}
        self.match = None
        self.card = None

    @staticmethod
    def tuning_enabled():
        return config_bool(load_toml_as_dict("cfg/bot_config.toml").get("coach_tuning"), True)

    def group(self, brawler, objective):
        return f"{self.style}|{role(self.brawlers_info.get(brawler, {}))}|{objective}"

    def measurable(self, brawler, objective):
        """The results card shows healing for a Support and damage for the others: without its number a trial never ends."""
        return objective not in ("damage", "heal") or (role(self.brawlers_info.get(brawler, {})) == "Support") == (objective == "heal")

    def start(self, brawler, objective, mode=None):
        """Decide the numbers for the match about to start."""
        self.values, self.card = {}, None
        self.match = {"time": time.time(), "brawler": brawler, "objective": objective, "changed": False, "trial": None}
        if not self.tunable or not self.tuning_enabled():
            return
        with LOCK:
            data = load()
            group = self.group(brawler, objective)
            self.values = dict(data["tuned"].get(group, {}))
            trial = data["trials"].get(group, {})
            if not self.measurable(brawler, objective) or ("param" in trial and not counts_in(trial["param"], mode)):
                return
            if "param" not in trial:
                found = next_trial(self.values, objective, [c for c in data["changes"] if c["group"] == group], mode)
                if not found:
                    return
                data["last_trial"] += 1
                trial = data["trials"][group] = {"id": data["last_trial"], "since": time.time(), **found}
                save(data)
            played = [m for m in data["matches"] if m["trial"] == trial["id"] and m["brawler"] == brawler]
        changed = sum(m["changed"] for m in played)
        usual = len(played) - changed
        self.match["trial"] = trial["id"]
        self.match["changed"] = random.random() < 0.5 if changed == usual else changed < usual
        if self.match["changed"]:
            self.values[trial["param"]] = trial["to"]
            print(f"Coach: trying {PARAM_NAMES[trial['param']]} at {trial['to']:.0%} instead of {trial['from']:.0%}.")

    def finish(self, result, gains):
        """Store the match and judge the change being tried. gains: progress of the quests, by objective."""
        match, self.match = self.match, None
        if match is None:
            return
        minutes = (time.time() - match["time"]) / 60
        match.update(result=result, minutes=round(minutes, 2) if MIN_MINUTES <= minutes <= MAX_MINUTES else None)
        if self.card:
            kills, deaths, value = self.card
            healer = role(self.brawlers_info.get(match["brawler"], {})) == "Support"
            match.update(kills=kills, deaths=deaths, **{"healing" if healer else "damage": value})
        for objective, unit in UNITS.items():
            if match.get(unit) is None and gains.get(objective):
                match[unit] = gains[objective]
        with LOCK:
            data = load()
            data["matches"].append(match)
            self.judge(data, self.group(match["brawler"], match["objective"]), match["objective"])
            save(data)
        read = f"{match['kills']} defeated, {match['deaths']} deaths" if self.card else "statistics not read"
        print(f"Coach: {match['brawler']}, {result}, {read}.")

    @staticmethod
    def judge(data, group, objective):
        trial = data["trials"].get(group, {})
        if "param" not in trial:
            return
        decision, gain, usual, changed = verdict([m for m in data["matches"] if m["trial"] == trial["id"]], objective)
        if not decision:
            return
        if decision == "adopted":
            data["tuned"].setdefault(group, {})[trial["param"]] = trial["to"]
        data["changes"].append({"time": time.time(), "group": group, "param": trial["param"], "from": trial["from"], "to": trial["to"],
                                "decision": decision, "gain": round(gain, 3), "matches": usual + changed})
        data["trials"][group] = {}
        print(f"Coach: {PARAM_NAMES[trial['param']]} at {trial['to']:.0%} {decision} after {usual + changed} matches.")


def bias(applied, brawler, objective):
    """What the suggestions the user applied add to a brawler when it is chosen for a quest."""
    return BIAS * bool(applied.get(f"best_{objective}:{brawler}")) - BIAS * bool(applied.get(f"avoid:{brawler}"))


def per_match(matches, unit):
    return [m[unit] for m in matches if m.get(unit) is not None]


def own_rates(matches):
    """{objective: {brawler: (its amount per minute compared with the other brawlers, matches)}}."""
    rates = {}
    for objective in ("damage", "defeat"):
        known = {}
        for m in matches:
            if amount(m, objective) is not None and m.get("minutes"):
                known.setdefault(m["brawler"], []).append(amount(m, objective) / m["minutes"])
        usual = mean([mean(values) for values in known.values()]) if len(known) > 1 else 0
        if usual:
            rates[objective] = {name: (max(0.5, min(1.6, mean(values) / usual)), len(values)) for name, values in known.items()}
    return rates


def needed(chance, compared):
    """Standard errors a difference needs when it is the most striking among this many brawlers."""
    return NormalDist().inv_cdf(1 - chance / max(1, compared))


def suggestions(data, record, brawlers_info):
    """What stands out, and everything the user applied: it counts until it is undone, so it must stay visible."""
    found = []
    applied = {tuple(key.split(":", 1)) for key, on in data["applied"].items() if on}

    def add(kind, name, rate, others, strength, compared, applicable=True):
        on = (kind, name) in applied
        if on or strength >= needed(FIRST_SIGN, compared):
            found.append({"id": f"{kind}:{name}", "kind": kind, "brawler": name, "text": TEXTS[kind], "rate": rate, "others": others,
                          "sure": strength >= needed(FAIRLY_SURE, compared), "strength": round(strength, 2),
                          "applicable": applicable, "applied": on})

    wins, played = sum(w for w, _ in record.values()), sum(n for _, n in record.values())
    enough = [name for name, (_, n) in record.items() if n >= 10 and played - n >= 20]
    for name in dict.fromkeys(enough + [name for kind, name in applied if kind == "avoid"]):
        won, n = record.get(name, (0, 0))
        others, others_won = played - n, wins - won
        strength = -proportions(won, n, others_won, others) if n and others else 0.0
        add("avoid", name, round(100 * won / max(1, n)), round(100 * others_won / max(1, others)), strength, len(enough))

    for objective, unit in UNITS.items():
        values = {}
        for m in data["matches"]:
            if m.get(unit) is not None and m.get("minutes") and (objective != "heal" or fit(m["brawler"], "heal", brawlers_info) > NO_HEALING):
                values.setdefault(m["brawler"], []).append(m[unit] / m["minutes"])
        known = {name: rates for name, rates in values.items() if len(rates) >= 6}
        kind, digits = f"best_{objective}", 1 if objective == "defeat" else None
        best = max(known, key=lambda n: mean(known[n])) if len(known) > 1 else None
        for name in dict.fromkeys([best] * (best is not None) + [name for k, name in applied if k == kind]):
            own, rest = values.get(name, []), [v for other, rates in known.items() if other != name for v in rates]
            rate, usual = mean(own) if own else 0, mean(rest) if rest else 0
            if (kind, name) in applied or rate >= 1.2 * usual:
                add(kind, name, round(rate, digits), round(usual, digits), welch(rest, own), len(known))

    names = {m["brawler"] for m in data["matches"]}
    for name in names:
        own = per_match([m for m in data["matches"] if m["brawler"] == name], "deaths")
        rest = per_match([m for m in data["matches"] if m["brawler"] != name], "deaths")
        if len(own) >= 8 and len(rest) >= 16 and mean(own) >= 1.4 * mean(rest):
            add("deaths", name, round(mean(own), 1), round(mean(rest), 1), welch(rest, own), len(names), applicable=False)
    return sorted(found, key=lambda s: (s["applied"], -s["strength"]))


def report():
    """Everything the interface and the messages show."""
    data = load()
    matches = data["matches"]

    def named(group, item):
        _, group_role, objective = group.rsplit("|", 2)
        return {**item, "role": group_role, "objective": objective}

    trials = []
    for group, trial in data["trials"].items():
        if "param" in trial:
            own = [m for m in matches if m["trial"] == trial["id"]]
            _, gain, usual, changed = verdict(own, group.rsplit("|", 1)[1])
            trials.append(named(group, {"param": trial["param"], "from": trial["from"], "to": trial["to"], "usual": usual, "changed": changed,
                                        "goal": FULL_MATCHES if min(usual, changed) < FULL_MATCHES else LONG_MATCHES, "last": max((m["time"] for m in own), default=trial["since"])}))
    brawlers = []
    for name in {m["brawler"] for m in matches}:
        own = [m for m in matches if m["brawler"] == name]
        row = {"brawler": name, "matches": len(own)}
        for unit in ("kills", "deaths", "damage", "healing"):
            values = per_match(own, unit)
            row[unit] = round(mean(values), 1 if unit in ("kills", "deaths") else None) if values else None
        brawlers.append(row)
    return {
        "enabled": Coach.tuning_enabled(), "matches": len(matches), "with_statistics": len(per_match(matches, "kills")),
        "suggestions": suggestions(data, load_record(), load_brawlers_info()),
        "trials": sorted(trials, key=lambda item: -item["last"]),
        "online": summary(),
        "changes": [named(c["group"], c) for c in reversed(data["changes"][-SHOWN_CHANGES:])],
        "brawlers": sorted(brawlers, key=lambda row: -row["matches"])}


def apply_suggestion(key, on):
    kind, _, name = str(key).partition(":")
    if kind not in TEXTS or kind == "deaths" or name not in load_brawlers_info():
        raise ValueError("Unknown suggestion.")
    with LOCK:
        data = load()
        data["applied"].pop(key, None)
        if on:
            data["applied"][key] = True
        save(data)
