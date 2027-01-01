"""The Quick start shows where everything is: on the first start, and again after an update that raises REVISION.

The last revision the user has seen is in cfg/quickstart.json. Updates leave that file alone, so only a new REVISION
shows the Quick start again.
"""
import json

from questpilot.utils import resolve_project_path, write_text_atomic

REVISION = 1


def _path():
    return resolve_project_path("cfg", "quickstart.json")


def _seen():
    try:
        seen = json.loads(_path().read_text(encoding="utf-8")).get("seen")
    except (OSError, ValueError, AttributeError):
        return 0
    return seen if isinstance(seen, int) and not isinstance(seen, bool) else 0


def prompt_state():
    return {"show": _seen() < REVISION}


def mark_seen():
    write_text_atomic(_path(), json.dumps({"seen": REVISION}, indent=2))
