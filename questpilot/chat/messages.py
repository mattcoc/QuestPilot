import html
import re
import time
from collections import Counter
from dataclasses import dataclass, field

from questpilot.chat.i18n import chat_language, tr

YELLOW, GREEN, RED = 0xFFC400, 0x2E9E5B, 0xD93A2B
VERBS = {"win": "Win {} battles", "play": "Play {} battles", "damage": "Deal {} damage", "defeat": "Defeat {} enemies",
         "trophies": "Gain {} trophies", "heal": "Heal {} health", "again": "Use Play Again {} times"}
PLACES = {"ranked": "in Ranked", "team": "in a team", "friends": "with friends", "club": "with the club"}
SKIPPED = {"mode": "for another game mode", "social": "for Ranked, teams or friends", "pass": "need the Brawl Pass",
           "unreadable": "not readable"}
STATES = {"running": "QuestPilot is running", "pausing": "Pausing after this match", "paused": "QuestPilot is paused",
          "waiting": "QuestPilot is on a break and goes on by itself",
          "stopping": "QuestPilot is stopping", "error": "QuestPilot stopped with an error", "idle": "QuestPilot is stopped"}
MILESTONE = 100
GOALS = {"trophies": "trophies", "wins": "wins", "win_streak": "wins in a row"}
COMMANDS = {
    "quests": "Quests to do, with progress and XP",
    "status": "What the bot is doing, Brawl Pass and session",
    "coach": "What the coach suggests and is trying",
    "screenshot": "See the game right now",
    "history": "The last matches",
    "brawlers": "Your brawler list and its goals",
    "add": "Add a brawler or change its goal, like: shelly 750, or: shelly 5 streak",
    "remove": "Take a brawler off the list",
    "sort": "Fewest trophies first, or with high: most first",
    "pushall": "Add every brawler you own below a goal, like: 500",
    "mode": "Game mode for trophies: auto, lobby or a mode, like: brawl ball",
    "start": "Start, or go on after a pause",
    "pause": "Finish the match, then wait in the lobby",
    "stop": "Stop the bot",
}


@dataclass
class Message:
    title: str
    sections: list = field(default_factory=list)
    color: int = YELLOW
    footer: list = field(default_factory=list)

    def add(self, lines, heading=None):
        lines = [lines] if isinstance(lines, str) else [line for line in lines if line]
        if lines and lines[0]:
            self.sections.append((heading, lines))
        return self

    def close(self, lines):
        """The summary at the end, kept when a long message is cut."""
        self.footer = [line for line in lines if line]
        return self

    def body(self, bold, escape, limit, locale):
        def rich(text):
            return re.sub(r"\*\*(.+?)\*\*", lambda m: bold(m[1]), escape(tr(text, locale=locale)))

        blocks = [([bold(escape(tr(heading, locale=locale)))] if heading else []) + [rich(line) for line in lines]
                  for heading, lines in self.sections]
        while blocks and sum(len(line) + 1 for block in blocks for line in block) + len(blocks) > limit:
            max(blocks, key=len).pop()
            blocks = [block for block in blocks if block]
        return "\n\n".join("\n".join(block) for block in blocks)

    def telegram(self, limit=4000):
        locale = chat_language()
        title = f"<b>{html.escape(tr(self.title, locale=locale))}</b>"
        footer_text = "\n".join(tr(line, locale=locale) for line in self.footer)
        footer = f"<blockquote>{html.escape(footer_text)}</blockquote>" if self.footer else ""
        body = self.body(lambda text: f"<b>{text}</b>", html.escape, limit - len(title) - len(footer) - 4, locale)
        return "\n\n".join(part for part in (title, body, footer) if part)

    def embed(self):
        locale = chat_language()
        embed = {"title": tr(self.title, locale=locale)[:256],
                 "description": self.body(lambda text: f"**{text}**", str, 4000, locale), "color": self.color}
        if self.footer:
            embed["footer"] = {"text": "\n".join(tr(line, locale=locale) for line in self.footer)}
        return embed


def bar(current, goal):
    filled = max(0, min(10, int(10 * current / goal))) if goal else 10
    return "▰" * filled + "▱" * (10 - filled)


def count(n, one, many=None):
    many = many or one + "s"
    locale = chat_language()
    if locale in ("ru", "pl"):
        if n % 10 == 1 and n % 100 != 11 and (locale == "ru" or n == 1):
            return tr("{n} " + one, locale=locale, n=f"{n:,}")
        if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            few = "{n} " + many + " | few"
            translated = tr(few, locale=locale, n=f"{n:,}")
            if not translated.endswith(" | few"):
                return translated
    return tr("{n} " + (one if n == 1 else many), locale=locale, n=f"{n:,}")


def either(names):
    return names[0] if len(names) == 1 else tr("{start} or {last}", start=", ".join(names[:-1]), last=names[-1])


def quest_title(quest):
    if quest["kind"] not in VERBS:
        return quest["title"].capitalize()
    text = tr(VERBS[quest["kind"]].replace("{}", "{n}"), n=f"{quest['goal']:,}")
    if quest["brawlers"]:
        text += " " + tr("with {names}", names=either([name.title() for name in quest["brawlers"]]))
    if quest["modes"]:
        text += " " + tr("in {modes}", modes=either(quest["modes"]))
    if quest["place"]:
        text += " " + tr(PLACES.get(quest["place"], ""))
    return text.strip()


def quest_line(quest):
    xp = f" · {quest['xp']:,} XP" if quest["xp"] else ""
    return f"• {quest_title(quest)}\n{bar(quest['current'], quest['goal'])} **{quest['current']:,}** / {quest['goal']:,}{xp}"


def total_xp(quests):
    return sum(quest["xp"] or 0 for quest in quests)


def with_xp(text, quests, sign=""):
    xp = total_xp(quests)
    return f"{text}, {sign}{xp:,} XP" if xp else text


FOCUS = {"win": "playing to win", "damage": "playing for damage", "defeat": "playing to defeat enemies", "heal": "playing to heal"}


def split_quests(snapshot):
    """Quests to do: those the brawler in play counts for, then the others, nearest to completion first."""
    todo = sorted((q for q in snapshot["quests"] if q["status"] == "todo"), key=lambda q: -q["current"] / q["goal"])
    mine = [q for q in todo if not q["brawlers"] or snapshot["playing"] in q["brawlers"]]
    return mine, [q for q in todo if q not in mine]


def newly_done(before, after):
    def key(quest):
        return (quest["kind"] or quest["title"], quest["goal"], quest["place"], *quest["modes"], *quest["brawlers"])

    was_done = Counter(key(q) for q in before if q["current"] >= q["goal"])
    was_open = Counter(key(q) for q in before if q["current"] < q["goal"])
    done = []
    for quest in after:
        if quest["current"] < quest["goal"]:
            continue
        for seen in (was_done, was_open):
            if seen[key(quest)]:
                seen[key(quest)] -= 1
                if seen is was_open:
                    done.append(quest)
                break
    return done


def pass_line(snapshot):
    data = (snapshot or {}).get("pass")
    return tr("Brawl Pass, level {level}", level=data["level"]) + f" · {data['xp']:,} / {data['goal']:,} XP" if data else ""


def session_line(matches, wins, trophies):
    return tr("Session: {matches} · {wins} · {trophies} trophies",
              matches=count(matches, "match", "matches"), wins=count(wins, "win"), trophies=f"{trophies:+,}") if matches else ""


def goal_line(item, current):
    return f"{item['brawler'].title()}\n{goal_progress(item, current)}"


def goal_progress(item, current):
    current, goal = current or 0, int(item["push_until"])
    return f"{bar(current, goal)} **{current:,}** / {goal:,} {tr(GOALS[item['type']])}"


def open_quests(snapshot):
    return [q for q in (snapshot or {}).get("quests", []) if q["status"] in ("todo", "later")]


def add_quests(message, snapshot, limit=None):
    mine, others = split_quests(snapshot)
    modes = sorted((q for q in snapshot["quests"] if q["status"] == "later"), key=lambda q: -q["current"] / q["goal"])
    for quests, heading in ((mine, tr("Now, with {name}", name=snapshot["playing"].title())), (others, "Later, with other brawlers"), (modes, "Later, in other modes")):
        lines = [quest_line(q) for q in quests[:limit]]
        if limit and len(quests) > limit:
            lines.append(tr("and {n} more", n=len(quests) - limit))
        message.add(lines, heading)
    return message


def quests_message(snapshot, running_since=None, wanted=True):
    if not wanted:
        return Message("Playing for trophies").add("Quests are off. Choose Quests in the interface to turn them on.")
    if not snapshot:
        return Message("No quests read yet").add("They are read when the bot reaches the lobby.")
    todo = open_quests(snapshot)
    message = Message(with_xp(tr("{quests} to do", quests=count(len(todo), "quest")), todo) if todo else "Every quest the bot can do is done")
    add_quests(message, snapshot)
    statuses = Counter(q["status"] for q in snapshot["quests"])
    message.add([f"{statuses[status]} {tr(reason)}" for status, reason in SKIPPED.items() if statuses[status]], "Skipped")
    read_at = time.strftime("%H:%M" if time.time() - snapshot["updated_at"] < 43200 else "%d %b, %H:%M", time.localtime(snapshot["updated_at"]))
    old = running_since is None or snapshot["updated_at"] < running_since
    read = "Read at {time}, before this session." if old and running_since else "Read at {time}."
    return message.close([pass_line(snapshot), tr(read, time=read_at)])


def status_message(runtime, session, snapshot, queue, wanted=True):
    snapshot = snapshot if wanted else None
    state = runtime["state"]
    message = Message(STATES.get(state, state.capitalize()), color=RED if state == "error" else YELLOW)
    if state == "error" and runtime.get("last_error"):
        message.add(runtime["last_error"])
    todo = open_quests(snapshot)
    if not runtime["is_running"]:
        message.add([with_xp(tr("{quests} to do at the last reading", quests=count(len(todo), "quest")), todo) if todo else "", pass_line(snapshot)])
        return message.add("Your brawler list is empty: add one in the interface before starting." if not queue else "")
    if snapshot and snapshot["updated_at"] >= runtime["session_started_at"]:
        mine, _ = split_quests(snapshot)
        where = " " + tr("in {modes}", modes=snapshot["mode"]) if snapshot["mode"] else ""
        message.add([tr("Playing **{name}**", name=snapshot["playing"].title()) + where,
                     tr("Working on {current} of {total} to do, {focus}", current=len(mine),
                        total=count(len(todo), "quest"), focus=tr(FOCUS[snapshot.get("focus", "win")]))
                     if mine else "No quest left to do: playing your brawler list."])
    elif queue:
        message.add([tr("Playing **{name}**", name=queue[0]["brawler"].title())] if wanted else ["Playing for trophies", goal_line(queue[0], queue[0]["current_value"])])
    minutes = int(time.time() - runtime["session_started_at"]) // 60
    return message.close([pass_line(snapshot), session_line(session["total_matches"], session["wins"], session["trophy_delta"]),
                        (tr("Running for {h} h {m} min", h=minutes // 60, m=minutes % 60) if minutes >= 60 else tr("Running for {m} min", m=minutes))
                        + (f" · {runtime['fps']} FPS" if runtime.get("fps") else "")])


TRIALS = {"position": ("watching every enemy in fights", "watching only the nearest enemy in fights"),
          "retreat": ("retreating sooner", "retreating later"), "distance": ("fighting from farther away", "fighting from closer"),
          "alone": ("waiting for teammates when alone against more enemies", "fighting on when alone against more enemies"),
          "ball": ("finishing the fight before going for the ball", "leaving the fight sooner to go for the ball"),
          "far_shots": ("shooting at far enemies even with little ammo", "saving the shots for close enemies with little ammo")}


def trial_name(trial):
    action = tr(TRIALS[trial["param"]][trial["to"] < trial["from"]])
    return tr("{action}, {focus} with a {role}", action=action[:1].upper() + action[1:],
              focus=tr(FOCUS[trial["objective"]]), role=tr(trial["role"]))


def coach_message(report):
    message = Message(tr("{suggestions} from the coach", suggestions=count(len(report["suggestions"]), "suggestion"))
                      if report["suggestions"] else "The coach has no suggestions yet")
    for item in report["suggestions"]:
        text = tr(item["text"], name=item["brawler"].title(), rate=f"{item['rate']:,}", others=f"{item['others']:,}")
        note = tr("Applied.") if item["applied"] else "" if item["sure"] else tr("First sign, more matches are needed.")
        message.add(f"• {text} {note}".strip())
    if report["enabled"]:
        message.add([f"• {trial_name(t)}: " + tr("{done} of {goal} matches each way", done=min(t["usual"], t["changed"]), goal=t["goal"])
                     for t in report["trials"][:4]], "Being tried")
    message.add([f"• {trial_name(c)}: " + tr("kept" if c["decision"] == "adopted" else "dropped")
                 for c in report["changes"][:5]], "Latest results")
    return message.add(tr("Learned from {matches}.", matches=count(report["matches"], "match", "matches")))


CHOICES = {"avoid": "use {name} less", "best_damage": "{name} for damage", "best_defeat": "{name} to defeat enemies", "best_heal": "{name} to heal"}


def coach_buttons(report):
    """[(text, suggestion, whether to apply it)] for the suggestions the user can accept or undo from a chat."""
    return [(tr("Undo" if item["applied"] else "Apply") + ": " + tr(CHOICES[item["kind"]], name=item["brawler"].title()), item["id"], not item["applied"])
            for item in report["suggestions"] if item["applicable"]]


def coach_page(report, page=0, focus=None):
    items = report["suggestions"]
    size = 10
    last = max(0, (len(items) - 1) // size)
    page = next((i // size for i, item in enumerate(items) if item["id"] == focus), min(last, max(0, page)))
    current = {**report, "suggestions": items[page * size:(page + 1) * size]}
    message = coach_message(current)
    buttons = coach_buttons(current)
    if last:
        message.title = tr("{suggestions} from the coach", suggestions=count(len(items), "suggestion")) + f" · {page + 1}/{last + 1}"
    if page:
        buttons.append(("‹ " + tr("Previous"), page - 1, None))
    if page < last:
        buttons.append((tr("Next") + " ›", page + 1, None))
    return message, buttons


def brawlers_message(queue, wanted=True):
    if not queue:
        return Message("Your brawler list is empty").add("Add at least one in the interface: the bot plays it when a quest does not ask for a specific brawler." if wanted else
                                                              "Add at least one in the interface: the bot plays it until its goal.")
    return Message("Your brawler list").add([f"{i}. {goal_line(item, item['current_value'])}" for i, item in enumerate(queue, 1)]).add(
        "Quests that name a brawler come first. This list is for everything else." if wanted else "The bot moves to the next one when a goal is reached.")


def mode_label(choice, names):
    return tr({"auto": "Automatic", "lobby": "The one in the lobby"}.get(choice) or names[choice])


def modes_message(report, quests, changed=False):
    names, choice, opened = report["names"], report["choice"], report["open"]
    message = Message(tr("Mode for trophies") + ": " + mode_label(choice, names))
    if choice == "auto":
        message.add("The bot picks the mode that suits the brawler, from public win rates and its own results.")
        message.add(", ".join(tr(names[mode]) for mode in report["best"]), "Best for the brawler in play")
    elif choice == "lobby":
        message.add("The bot stays in the mode you select in the game.")
    elif opened and choice not in opened:
        message.add(tr("{mode} was not open at the last look. Until it opens, the bot plays the mode in the lobby.", mode=tr(names[choice])))
    message.add(", ".join(tr(names[mode]) for mode in opened) or "Not read yet: the bot opens the menu at the first match for trophies.", "Open at the last look")
    message.add("Quests come first and choose their own mode." if quests else "")
    return message.add("It counts from the next lobby." if changed else "")


def mode_buttons(report):
    """[(text, choice)]: automatic, the lobby and the open modes, or all of them when the menu was not read yet."""
    names = report["names"]
    choices = ["auto", "lobby", *dict.fromkeys([*(report["open"] or names), *([report["choice"]] if report["choice"] in names else [])])]
    return [(("✓ " if choice == report["choice"] else "") + mode_label(choice, names), choice) for choice in choices]


RESULTS = {"victory": "Won", "defeat": "Lost", "draw": "Draw"}


def history_message(items):
    """The last matches, newest first; items are the brawlers of the match history."""
    matches = sorted(((match, item["brawler"]) for item in items for match in item["recent_matches"]), key=lambda pair: pair[0]["date_sort"], reverse=True)[:8]
    if not matches:
        return Message("No matches yet")
    won, lost = (sum(match["result"] == result for match, _ in matches) for result in ("victory", "defeat"))
    return Message(tr("Last {matches}: {won} won, {lost} lost", matches=count(len(matches), "match", "matches"), won=won, lost=lost)).add([
        tr("{time} **{name}** {result}, {trophies} trophies", time=match["date_sort"][11:16], name=name.title(),
           result=tr(RESULTS.get(match["result"], match["result"])), trophies=f"{match['trophy_delta']:+,}") for match, name in matches])


def help_message(commands):
    return Message("Commands").add([f"/{name}: {tr(description)}" for name, description in commands.items()])


def notification(kind, stage):
    """What is sent on its own; stage is the StageManager."""
    item = stage.brawlers_pick_data[0]
    name = item["brawler"].title()
    snapshot = stage.quests.snapshot
    observer = stage.Trophy_observer
    todo = open_quests(snapshot)
    current = stage.progress()
    done = stage.quests.completed

    if kind == "quests_done":
        message = Message("All quests done", color=GREEN)
        message.add([f"• {quest_title(q)}" for q in done], "Just completed")
        message.add("QuestPilot has stopped, as you chose. Press Start to look for new quests." if stage.quests.stops else
                    tr("QuestPilot goes on with your brawler list and looks for new quests every hour. Now playing **{name}**.", name=name))
    elif kind == "quests_completed":
        message = Message(with_xp(tr("Quest completed") if len(done) == 1 else tr("{n} quests completed", n=len(done)), done, "+"), color=GREEN)
        message.add([quest_title(done[0])] if len(done) == 1 else [f"• {quest_title(q)}" for q in done])
        if todo:
            message.add([with_xp(tr("{quests} left", quests=count(len(todo), "quest")), todo),
                         tr("Now playing **{name}**, {focus}", name=name, focus=tr(FOCUS[snapshot.get("focus", "win")]))])
    elif kind == "completed":
        message = Message(tr("{name} reached {goal} {unit}", name=name, goal=f"{int(item['push_until']):,}", unit=tr(GOALS[item["type"]])),
                          color=GREEN).add(goal_progress(item, current))
        message.add("That was the last goal in your list, so QuestPilot has stopped. Add brawlers and press Start to go on.", "List finished")
    elif kind == "brawler_goal":
        following = stage.brawlers_pick_data[1]
        message = Message(tr("{name} reached {goal} {unit}", name=name, goal=f"{int(item['push_until']):,}", unit=tr(GOALS[item["type"]])),
                          color=GREEN).add(goal_progress(item, current))
        message.add(goal_line(following, following[following["type"]]), "Next in your list")
    elif kind == "trophy_milestone":
        message = Message(tr("{name} passed {n} trophies", name=name, n=f"{current // MILESTONE * MILESTONE:,}"), color=GREEN).add(goal_progress(item, current))
        message.add(tr("**{n}** trophies to your goal", n=f"{int(item['push_until']) - current:,}"))
    elif kind == "bot_is_stuck":
        message = Message("Brawl Stars does not restart", color=RED).add(
            "QuestPilot has stopped. Open the game, then press Start.")
        message.add(with_xp(tr("{quests} still to do", quests=count(len(todo), "quest")), todo) if todo else "")
    elif kind == "bot_failed_brawler_selection":
        message = Message(tr("Could not select {name}", name=name), color=RED).add(
            tr("{name} goes to the end of your list and QuestPilot tries the next brawler. Check that {name} is unlocked and that the game is in English.", name=name))
    elif todo and stage.quests.active:
        message = add_quests(Message(with_xp(tr("{quests} to do", quests=count(len(todo), "quest")), todo)), snapshot, 3)
    else:
        message = Message(tr("Playing for {unit} with {name}", unit=tr(GOALS[item["type"]]), name=name)).add(goal_progress(item, current))
        message.add("No quest left to do for now." if stage.quests.enabled else "")

    played = observer.match_history[stage.matches_before:]
    return message.close([pass_line(snapshot), session_line(
        len(played), sum(row["result"] == "victory" for row in played), sum(int(row["trophy_delta"] or 0) for row in played))])
