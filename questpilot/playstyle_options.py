"""Options a play style declares in its header under "options", and the values the player picked for them.

    "options": [
        {"key": "aimbot", "type": "toggle", "label": "Aimbot", "default": false, "help": "Shown under the option."},
        {"key": "corner", "type": "choice", "label": "Corner", "default": "auto",
         "choices": [{"value": "auto", "label": "Closest"}, "top-left", "top-right"]},
        {"key": "defend", "type": "number", "label": "Defend radius", "default": 3, "min": 1, "max": 8, "step": 0.5, "unit": "tiles"}
    ]

The script reads them from `options`, a dictionary with every declared key."""
import json
import math
import os
import re

from questpilot.utils import resolve_project_path

SAVED = "cfg/playstyle_options.json"
MAX_OPTIONS = 12
KEY = re.compile(r"[a-z0-9_]{1,40}")


def _number(value):
    return None if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) else value


def _checked(option):
    """The option with every field filled in, or None when it can't be used."""
    if not isinstance(option, dict) or not KEY.fullmatch(str(option.get("key", ""))):
        return None
    clean = {"key": option["key"], "type": option.get("type"), "label": str(option.get("label") or option["key"])[:80],
             "help": str(option.get("help") or "")[:400]}
    if clean["type"] == "toggle":
        clean["default"] = option.get("default") is True
    elif clean["type"] == "choice":
        choices = option.get("choices") if isinstance(option.get("choices"), list) else []
        clean["choices"] = [{"value": str(c["value"]), "label": str(c.get("label") or c["value"])} if isinstance(c, dict) and "value" in c
                            else {"value": str(c), "label": str(c)} for c in choices[:30]]
        if not clean["choices"]:
            return None
        values = [choice["value"] for choice in clean["choices"]]
        clean["default"] = str(option.get("default")) if str(option.get("default")) in values else values[0]
    elif clean["type"] == "number":
        low, high, step = (_number(option.get(name)) for name in ("min", "max", "step"))
        clean.update(min=low, max=high, step=step if step and step > 0 else None, unit=str(option.get("unit") or "")[:20])
        default = _number(option.get("default"))
        clean["default"] = fit(clean, default if default is not None else low or 0)
    else:
        return None
    return clean


def fit(option, value):
    """value as this option can take it; ValueError when it can't."""
    if option["type"] == "toggle":
        if not isinstance(value, bool):
            raise ValueError(f"{option['label']} must be on or off.")
        return value
    if option["type"] == "choice":
        if str(value) not in [choice["value"] for choice in option["choices"]]:
            raise ValueError(f"{option['label']} has no such choice.")
        return str(value)
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = math.nan
    if isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"{option['label']} must be a number.")
    if option["min"] is not None:
        value = max(option["min"], value)
    if option["max"] is not None:
        value = min(option["max"], value)
    return int(value) if value == int(value) else value


def declared(metadata):
    found = metadata.get("options") if isinstance(metadata, dict) else None
    options = {}
    for option in found if isinstance(found, list) else []:
        clean = _checked(option)
        if clean and clean["key"] not in options and len(options) < MAX_OPTIONS:
            options[clean["key"]] = clean
    return list(options.values())


def _load():
    try:
        saved = json.loads(resolve_project_path(SAVED).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def values(filename, metadata):
    """{key: value} of every declared option, at its default until changed."""
    saved = _load().get(filename)
    saved = saved if isinstance(saved, dict) else {}
    result = {}
    for option in declared(metadata):
        try:
            result[option["key"]] = fit(option, saved.get(option["key"], option["default"]))
        except ValueError:
            result[option["key"]] = option["default"]
    return result


def save(filename, metadata, changes):
    known = {option["key"]: option for option in declared(metadata)}
    unknown = [key for key in changes if key not in known]
    if unknown:
        raise ValueError(f"This play style has no option {unknown[0]!r}.")
    current = values(filename, metadata)
    current.update({key: fit(known[key], value) for key, value in changes.items()})
    everything = _load()
    everything[filename] = current
    path = resolve_project_path(SAVED)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(everything, indent=2), encoding="utf-8")
    os.replace(temporary, path)
    return current


def forget(filename):
    everything = _load()
    if everything.pop(filename, None) is not None:
        resolve_project_path(SAVED).write_text(json.dumps(everything, indent=2), encoding="utf-8")
