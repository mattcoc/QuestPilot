"""Changes to the brawler list made while the bot plays: functions from list to list, applied in the next lobby."""
import threading

LOCK = threading.Lock()
pending = []


def add(edit):
    with LOCK:
        pending.append(edit)


def preview(items):
    with LOCK:
        edits = list(pending)
    for edit in edits:
        items = edit(items)
    return items


def take():
    with LOCK:
        edits = list(pending)
        pending.clear()
    return edits
