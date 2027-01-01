"""The commands of the Telegram and Discord bots that change the brawler list or run the bot. bot is the DiscordBot, which holds both services."""
from questpilot.chat.messages import GOALS, STATES, Message, brawlers_message, history_message, modes_message
from questpilot.chat.i18n import tr
from questpilot.goals import game_modes
from questpilot.goals.quests import quests_wanted
from questpilot.utils import normalize_brawler_filename

UNITS = {"trophies": "trophies", "trophy": "trophies", "wins": "wins", "win": "wins", "streak": "win_streak"}
MAX_GOAL = 100_000


def listed(bot, title, items):
    running = bot.runtime_manager.get_status()["is_running"]
    message = brawlers_message(items, quests_wanted())
    message.sections.insert(0, (None, [f"**{tr(title)}**" + (" " + tr("It counts from the next lobby.") if running else "")]))
    return message


def goal(text):
    number = str(text).replace(",", "").replace(".", "")
    if not number.isdigit() or not 0 < int(number) <= MAX_GOAL:
        raise ValueError(tr("The goal must be a number from 1 to {max}.", max=f"{MAX_GOAL:,}"))
    return int(number)


def add(bot, args):
    kind = UNITS.get(args[-1].lower()) if args else None
    args = args[:-1] if kind else args
    if not args:
        raise ValueError("Write the brawler and the goal, like: /add shelly 750")
    has_goal = len(args) > 1 and any(c.isdigit() for c in args[-1]) and args[-1][0].isdigit()
    target = goal(args[-1]) if has_goal else None
    data = bot.data_service
    name = data.find_brawler(" ".join(args[:-1] if has_goal else args))
    kind = kind or "trophies"
    if target is None:
        if kind != "trophies":
            raise ValueError("Write the goal too, like: /add shelly 5 streak")
        target = int(data.get_settings_payload("general")["default_trophy_target"])
    known = next((item for item in data.get_queue_data() if item["brawler"].lower() == name.lower()), {})
    entry = {"trophies": 0, "wins": 0, "win_streak": 0, "automatically_pick": True, **known, "brawler": name, "type": kind, "push_until": target}
    return listed(bot, f"{name.title()}: {target:,} {tr(GOALS[kind])}.", data.add_or_update_queue_item(entry))


def remove(bot, args):
    name = bot.data_service.find_brawler(" ".join(args))
    if all(item["brawler"].lower() != name.lower() for item in bot.data_service.get_queue_data()):
        raise ValueError(tr("{name} is not in your list.", name=name.title()))
    return listed(bot, tr("{name} removed.", name=name.title()), bot.data_service.delete_queue_item(name))


def sort(bot, args):
    high = bool(args) and args[0].lower().startswith(("high", "most", "desc"))
    return listed(bot, "Most trophies first." if high else "Fewest trophies first.", bot.data_service.sort_queue(high))


def pushall(bot, args):
    result = bot.data_service.sync_queue_with_account(True, goal(args[0]) if args else None)
    return listed(bot, tr("{n} brawlers added.", n=result["added"]), result["items"])


def modes(bot):
    queue = bot.data_service.get_queue_data()
    return game_modes.report(normalize_brawler_filename(queue[0]["brawler"]) if queue else None)


def mode(bot, args):
    if args:
        choice = game_modes.parse_choice(" ".join(args))
        if not choice:
            raise ValueError("Write auto, lobby or a mode the bot plays, like: /mode brawl ball")
        bot.data_service.update_settings("bot", {"trophy_mode": choice})
    running = bot.runtime_manager.get_status()["is_running"]
    return modes_message(modes(bot), quests_wanted(), running and bool(args))


def history(bot, args):
    return history_message(bot.data_service.get_match_history_payload()["items"])


def start(bot, args):
    result = bot.runtime_manager.start_current_queue(bot)
    if result.get("ok"):
        if "resumed" in result["message"]:
            return Message("QuestPilot goes on")
        return Message("QuestPilot started").add("It reads the quests at the first lobby: use /quests in a minute." if quests_wanted()
                                                 else "It plays your brawler list for trophies.")
    if result.get("code") == "EMPTY_QUEUE":
        return Message("Your brawler list is empty").add("Add at least one, like: /add shelly 750, then start.")
    return Message("Not started").add(result.get("message", "QuestPilot could not start."))


def pause(bot, args):
    state = bot.runtime_manager.get_status()["state"]
    if state != "running":
        return Message(STATES.get(state, state))
    bot.runtime_manager.pause()
    return Message("Pausing after this match").add("QuestPilot then waits in the lobby. Use /start to go on.")


def stop(bot, args):
    state = bot.runtime_manager.get_status()["state"]
    if state not in ("running", "paused", "waiting"):
        return Message(STATES.get(state, state))
    bot.runtime_manager.stop()
    return Message("QuestPilot is stopping").add("It finishes the match first." if state == "running" else "")


ACTIONS = {"add": add, "remove": remove, "sort": sort, "pushall": pushall, "mode": mode, "history": history, "start": start, "pause": pause, "stop": stop}


def run(bot, name, text=""):
    try:
        return ACTIONS[name](bot, str(text).split())
    except ValueError as error:
        return Message("Not done").add(str(error))
