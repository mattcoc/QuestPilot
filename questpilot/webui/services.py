from __future__ import annotations

import csv
import io
from questpilot.goals import queue_edits
from questpilot import playstyle_options, quickstart, usage_stats
from questpilot.farm_schedule import ALL_DAYS, BREAK_ACTIONS, MODES, parse_days, parse_time
from datetime import date, datetime
from difflib import get_close_matches
import json
import logging
import math
import shutil
import threading
import toml
from pathlib import Path
from typing import Any
from packaging import version
from werkzeug.utils import secure_filename

from questpilot.goals.brawl_api import player_brawlers
from questpilot.goals.game_modes import parse_choice
from questpilot.utils import (
    api_base_url,
    clean_queue,
    compile_playstyle,
    get_brawler_list,
    DISCORD_LINK,
    get_announcements,
    get_latest_version,
    get_playstyles_list,
    load_brawlers_info,
    load_brawler_data,
    load_pyla_script,
    load_toml_as_dict,
    normalize_brawler_filename,
    resolve_playstyle_path,
    resolve_project_path,
    save_dict_as_toml, PYLA_VERSION, DOWNLOAD_URL, api_update_brawler_data, clear_brawler_data, save_brawler_data,
    mask_secret,
)


PATREON_LINK = "https://www.patreon.com/pyla/membership"
PATREON_LABEL = "www.patreon.com/c/pyla"
logger = logging.getLogger(__name__)
# Dismissed announcement ids, kept by the server: the embedded UI can be served from a different origin/port on a
# later launch (and desktop webview storage may not persist), which otherwise showed the same announcement every start.
SEEN_ANNOUNCEMENTS_PARTS = ("cfg", "seen_announcements.json")
_seen_announcements_lock = threading.Lock()


class WebDataService:
    PLAY_ORDER_VALUES = {"in_order", "lowest_to_highest", "highest_to_lowest"}
    INTERFACE_MODE_VALUES = {"desktop", "browser", "headless"}
    CPU_OR_GPU_VALUES = {"auto", "gpu", "cpu"}
    SECRET_WEBHOOK_FIELDS = {"webhook_url", "discord_bot_token", "telegram_token", "brawl_stars_key"}

    GENERAL_FIELDS: dict[str, tuple[str, Any]] = {
        "run_for_minutes": ("int", 0),
        "player_tag": ("str", ""),
        "default_trophy_target": ("int", 1000),
        "play_order": ("play_order", "in_order"),
        "max_fps": ("auto_int", "auto"),
        "interface_mode": ("interface_mode", "desktop"),
        "language": ("language", ""),
        "used_threads": ("auto_int", "auto"),
        "cpu_or_gpu": ("cpu_or_gpu", "auto"),
        "brawl_stars_package": ("str", "com.supercell.brawlstars"),
        "emulator_port": ("int", 5037),
        "device_serial": ("str", ""),
        "mumu_capture": ("bool", False),
        "trophies_multiplier": ("int", 1),
        "auto_load_queue_on_startup": ("bool", True),
        "check_updates": ("bool", True),
        "restart_emulator_on_adb_crash": ("bool", True),
        "schedule_mode": ("schedule_mode", "off"),
        "schedule_days": ("schedule_days", ALL_DAYS),
        "schedule_start": ("schedule_time", "18:00"),
        "schedule_hours": ("float", 3.0),
        "schedule_play_minutes": ("int", 120),
        "schedule_rest_minutes": ("int", 30),
        "schedule_break": ("schedule_break", "wait"),
        "schedule_pause": ("bool", False),
        "schedule_pause_from": ("schedule_time", "00:00"),
        "schedule_pause_to": ("schedule_time", "08:00"),
    }

    DEBUG_FIELDS: dict[str, tuple[str, Any]] = {
        "match_logging": ("bool", False),
        "press_showdown_exit": ("bool", True),
        "verbose_debug": ("bool", False),
        "state_finder_debug": ("bool", False),
        "re_apply_movement": ("bool", True),
        "debug_view": ("bool", False),
        "debug_view_fps": ("int", 30),
        "advanced_debug_visuals": ("bool", False),
        "record_debug_preview_clips": ("bool", False),
    }

    BOT_FIELDS: dict[str, tuple[str, Any]] = {
        "play_again_on_win": ("bool_str", False),
        "do_quests": ("bool_str", False),
        "trophies_after_quests": ("bool_str", True),
        "change_mode": ("bool_str", True),
        "trophy_mode": ("trophy_mode", "lobby"),
        "quest_check_every": ("int", 3),
        "coach_tuning": ("bool_str", True),
        "online_stats": ("bool_str", True),
        "play_the_ball": ("bool_str", True),
        "dodge_projectiles": ("bool_str", True),
        "lead_aim": ("bool_str", True),
        "learned_aim": ("bool_str", False),
        "avoid_hazards": ("bool_str", True),
        "collect_cubes": ("bool_str", True),
        "camp_bushes": ("bool_str", False),
        "aim_supers": ("bool_str", True),
        "movement_smoothing": ("bool_str", True),
        "switch_brawler_after_losses": ("int", 0),
        "emotes": ("bool_str", False),
        "spin_when_safe": ("bool_str", False),
        "minimum_movement_delay": ("float", 0.1),
        "unstuck_movement_delay": ("float", 2.4),
        "unstuck_movement_hold_time": ("float", 1.4),
        "perceived_tile_size": ("int", 54),
        "wall_detection_confidence": ("float", 0.6),
        "entity_detection_confidence": ("float", 0.6),
        "state_detection_confidence": ("float", 0.75),
        "seconds_to_hold_attack_after_reaching_max": ("float", 1.5),
        "idle_pixels_minimum": ("float", 75000.0),
        "super_pixels_minimum": ("float", 1800.0),
        "gadget_pixels_minimum": ("float", 1300.0),
        "hypercharge_pixels_minimum": ("float", 1800.0),
    }

    TIMER_FIELDS: dict[str, tuple[str, Any]] = {
        "super": ("float", 0.1),
        "hypercharge": ("float", 0.1),
        "gadget": ("float", 0.1),
        "wall_detection": ("float", 0.2),
        "no_detection_proceed": ("float", 8),
        "state_check": ("float", 3.0),
        "idle": ("float", 3.0),
        "check_if_brawl_stars_crashed": ("float", 5.0),
        "no_detections_restart": ("float", 300.0),
        "frozen_screen_restart": ("float", 60.0),
    }

    WEBHOOK_FIELDS: dict[str, tuple[str, Any]] = {
        "webhook_url": ("str", ""),
        "discord_id": ("str", ""),
        "discord_bot_token": ("str", ""),
        "discord_guild_id": ("str", ""),
        "discord_client_id": ("str", "1587834116030730282"),
        "telegram_token": ("str", ""),
        "telegram_chat_id": ("str", ""),
        "brawl_stars_key": ("str", ""),
        "ping_when_stuck": ("bool", True),
        "ping_when_target_is_reached": ("bool", True),
        "ping_every_x_match": ("int", 0),
        "ping_every_x_minutes": ("int", 0),
    }

    def __init__(self, runtime_manager):
        self._adb_scan_lock = threading.Lock()
        self.runtime_manager = runtime_manager
        self._latest_version_cache: str | None = None
        self._announcements_cache: list[dict[str, Any]] | None = None
        # Parsed match history, keyed by everything the payload depends on (see get_match_history_payload).
        self._history_cache: tuple[tuple, dict[str, Any]] | None = None
        self._history_cache_lock = threading.Lock()
        self._queue_items: list[dict[str, Any]] = []
        self._runtime_queue_mtime: float | None = None
        self._load_startup_queue_if_enabled()

    @staticmethod
    def _bool_from_string(value: Any) -> bool:
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    def _deserialize(self, value_type: str, value: Any):
        if value_type == "int":
            return int(value)
        if value_type == "float":
            return float(value)
        if value_type == "bool":
            if isinstance(value, str):
                return self._bool_from_string(value)
            return bool(value)
        if value_type == "bool_str":
            return self._bool_from_string(value)
        if value_type == "auto_int":
            value_str = str(value).strip()
            return value_str if value_str.lower() == "auto" else int(value_str)
        if value_type == "trophy_mode":
            return parse_choice(value) or "lobby"
        if value_type == "play_order":
            value_str = str(value or "").strip().lower()
            return value_str if value_str in self.PLAY_ORDER_VALUES else "in_order"
        if value_type == "interface_mode":
            value_str = str(value or "").strip().lower()
            return value_str if value_str in self.INTERFACE_MODE_VALUES else "desktop"
        if value_type == "language":
            from questpilot.chat.i18n import LANGUAGES
            value_str = str(value or "").strip().lower()
            return value_str if value_str in LANGUAGES else ""
        if value_type == "cpu_or_gpu":
            value_str = str(value or "").strip().lower()
            return value_str if value_str in self.CPU_OR_GPU_VALUES else "auto"
        if value_type == "schedule_mode":
            return value if value in MODES else "off"
        if value_type == "schedule_break":
            return value if value in BREAK_ACTIONS else "wait"
        if value_type == "schedule_days":
            return "".join(day for day in ALL_DAYS if day in str(value)) or ALL_DAYS
        return "" if value is None else str(value)

    def _serialize(self, value_type: str, value: Any):
        if value_type == "bool_str":
            return "yes" if bool(value) else "no"
        return value

    def _checked(self, key: str, value_type: str, value: Any):
        """The value as it is saved; ValueError when the bot could not work with it."""
        if value_type == "schedule_days":
            return parse_days(value)
        if value_type == "schedule_time":
            return parse_time(value).strftime("%H:%M")
        try:
            parsed = self._deserialize(value_type, value)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("A number is needed.") from None
        if isinstance(parsed, (int, float)) and not isinstance(parsed, bool):
            if not math.isfinite(parsed) or parsed < 0:
                raise ValueError("The number cannot be negative.")
            if key.endswith("confidence") and parsed > 1:
                raise ValueError("The number must be between 0 and 1.")
            if key == "emulator_port" and not 1 <= parsed <= 65535:
                raise ValueError("The port must be between 1 and 65535.")
            if key == "schedule_hours" and not 0 < parsed <= 24:
                raise ValueError("The hours must be between 0 and 24.")
            if parsed < 1 and (value_type == "auto_int" or key in {"debug_view_fps", "trophies_multiplier", "perceived_tile_size", "schedule_play_minutes", "schedule_rest_minutes"}):
                raise ValueError("The number must be at least 1.")
        return parsed

    def _select_fields(self, config: dict[str, Any], schema: dict[str, tuple[str, Any]]) -> dict[str, Any]:
        selected = {}
        for key, (value_type, default) in schema.items():
            raw_value = config.get(key, default)
            selected[key] = self._deserialize(value_type, raw_value)
        return selected

    def _apply_updates(self, config: dict[str, Any], schema: dict[str, tuple[str, Any]], updates: dict[str, Any], allow_secret_clear: bool = False) -> dict[str, Any]:
        for key, value in updates.items():
            if key not in schema:
                continue
            if (
                key in self.SECRET_WEBHOOK_FIELDS
                and not allow_secret_clear
                and isinstance(value, str)
                and not value.strip()
            ):
                continue
            value_type, _default = schema[key]
            parsed = self._checked(key, value_type, value)
            config[key] = self._serialize(value_type, parsed)
        return config

    def _normalize_debug_settings(self, config: dict[str, Any]) -> dict[str, Any]:
        if not self._deserialize("bool", config.get("debug_view", False)):
            config["advanced_debug_visuals"] = False
            config["record_debug_preview_clips"] = False
        return config

    def _load_config(self, path: str) -> dict[str, Any]:
        return load_toml_as_dict(path).copy()

    def _save_config(self, path: str, data: dict[str, Any]):
        save_dict_as_toml(data, path)

    def _load_startup_queue_if_enabled(self):
        general_config = self._load_config("cfg/general_config.toml")
        should_load = self._deserialize(
            "bool",
            general_config.get("auto_load_queue_on_startup", True),
        )
        if not should_load:
            return

        try:
            loaded_brawler_data = load_brawler_data()
            loaded_brawler_data = clean_queue(loaded_brawler_data)
            api_update_brawler_data(loaded_brawler_data)
            self.save_queue_data(loaded_brawler_data)
        except Exception as exc:
            print(f"Unable to load startup queue: {exc}")
            import traceback
            traceback.print_exc()

    def get_auth_state(self) -> dict[str, Any]:
        return {
            "required": False,
            "authenticated": True,
            "premium": False,
        }

    def get_current_version(self) -> str:
        return PYLA_VERSION

    def get_latest_version_safe(self) -> str | None:
        if api_base_url == "localhost":
            return self.get_current_version()
        if self._latest_version_cache is not None:
            return self._latest_version_cache
        try:
            self._latest_version_cache = get_latest_version()
        except Exception:
            self._latest_version_cache = None
        return self._latest_version_cache

    def get_warnings(self) -> list[str]:
        warnings: list[str] = []
        current_version = self.get_current_version()
        latest_version = self.get_latest_version_safe()
        if latest_version:
            try:
                if version.parse(current_version) < version.parse(latest_version):
                    warnings.append(f"New version available: {latest_version}")
            except Exception:
                pass
        return warnings

    def get_announcements_safe(self) -> list[dict[str, Any]]:
        if api_base_url == "localhost":
            return []
        if self._announcements_cache is None:
            try:
                received = get_announcements()
                self._announcements_cache = [item for item in received if isinstance(item, dict)]
            except Exception:
                self._announcements_cache = []
        seen = set(self._seen_announcement_ids())
        return [
            item for item in self._announcements_cache
            if item.get("audience", "all") in {"all", "non_early_access"}
            and str(item.get("id")) not in seen
        ]

    @staticmethod
    def _seen_announcement_ids() -> list[str]:
        path = resolve_project_path(*SEEN_ANNOUNCEMENTS_PARTS)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                values = json.load(handle)
        except FileNotFoundError:
            return []
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Unable to read %s: %s", path.name, exc)
            return []
        return [str(value) for value in values if str(value).strip()] if isinstance(values, list) else []

    def mark_announcement_seen(self, announcement_id: Any) -> dict[str, Any]:
        """Remember a dismissed announcement id server-side (SEEN_ANNOUNCEMENTS_PARTS), so it is not shown again."""
        announcement_id = str(announcement_id or "").strip()
        if not announcement_id:
            return {"ok": False}
        path = resolve_project_path(*SEEN_ANNOUNCEMENTS_PARTS)
        with _seen_announcements_lock:
            seen = self._seen_announcement_ids()
            if announcement_id not in seen:
                seen = (seen + [announcement_id])[-500:]
                temporary = path.with_name(path.name + ".tmp")
                try:
                    with open(temporary, "w", encoding="utf-8") as handle:
                        json.dump(seen, handle)
                    temporary.replace(path)
                except OSError as exc:
                    logger.warning("Unable to save seen announcement id: %s", exc)
                    return {"ok": False}
        return {"ok": True}

    def _resolve_brawler_catalog(self) -> list[str]:
        names = get_brawler_list()
        if not names:
            names = list(load_brawlers_info().keys())
        return sorted({name for name in names if name})

    def get_brawler_catalog(self) -> list[dict[str, Any]]:
        return [
            {
                "name": name,
                "slug": normalize_brawler_filename(name),
                "icon_url": f"/api/assets/brawlers/{name}",
            }
            for name in self._resolve_brawler_catalog()
        ]

    def normalize_queue_entry(self, entry: dict[str, Any]) -> dict[str, Any]:
        target_type = str(entry.get("type", "trophies")).strip().lower()
        if target_type not in {"trophies", "wins", "win_streak"}:
            target_type = "trophies"

        brawler = str(entry.get("brawler", "")).strip()
        if not brawler:
            raise ValueError("Brawler is required.")

        normalized = {
            "brawler": brawler,
            "push_until": int(entry.get("push_until", 0) or 0),
            "trophies": int(entry.get("trophies", 0) or 0),
            "wins": int(entry.get("wins", 0) or 0),
            "type": target_type,
            "automatically_pick": True if self._sorted_play_order_enabled() else bool(entry.get("automatically_pick", False)),
            "win_streak": int(entry.get("win_streak", 0) or 0),
            "playstyle": self._known_playstyle(entry.get("playstyle")),
        }
        return normalized

    @staticmethod
    def _known_playstyle(filename: Any) -> str:
        """The play style chosen for one brawler, or "" for the common one."""
        try:
            return str(filename) if filename and resolve_playstyle_path(filename).exists() else ""
        except ValueError:
            return ""

    def _sorted_play_order_enabled(self) -> bool:
        play_order = str(self._load_config("cfg/general_config.toml").get("play_order", "in_order")).strip().lower()
        return play_order in {"lowest_to_highest", "highest_to_lowest"}

    def get_queue_data(self) -> list[dict[str, Any]]:
        self._sync_running_queue_from_saved_file()
        if queue_edits.pending and not self.runtime_manager.get_status().get("is_running"):
            self.save_queue_data(self._apply_edits(queue_edits.take()))
        queue_items = []
        for item in queue_edits.preview([dict(item) for item in self._queue_items]):
            try:
                normalized = self.normalize_queue_entry(item)
                normalized["current_value"] = normalized[normalized["type"]]
                normalized["icon_url"] = f"/api/assets/brawlers/{normalized['brawler']}"
                queue_items.append(normalized)
            except Exception:
                continue
        return queue_items

    def _assert_queue_editable(self):
        status = self.runtime_manager.get_status()
        if status.get("is_running"):
            raise ValueError("Stop the bot first.")

    def _apply_edits(self, edits):
        items = [dict(item) for item in self._queue_items]
        for edit in edits:
            items = edit(items)
        return items

    def _edit_queue(self, edit) -> list[dict[str, Any]]:
        """Change the list now or, while the bot plays, in the next lobby."""
        if not self.runtime_manager.get_status().get("is_running"):
            self.save_queue_data(edit(self.get_queue_data()))
        elif not edit(self.get_queue_data()):
            raise ValueError("The list cannot be empty while the bot is running.")
        else:
            queue_edits.add(edit)
        return self.get_queue_data()

    def save_queue_data(self, queue_items: list[dict[str, Any]]):
        normalized_items = [self.normalize_queue_entry(item) for item in queue_items]
        self._queue_items = normalized_items
        try:
            save_brawler_data(normalized_items)
        except Exception as e:
            logger.error(f"Failed to save queue data to file: {e}")
            raise ValueError("The brawler list could not be saved. Close other programs using it and try again.") from e
        return normalized_items

    def _sync_running_queue_from_saved_file(self):
        runtime_status = self.runtime_manager.get_status()
        if not runtime_status.get("is_running"):
            return

        queue_path = resolve_project_path("latest_brawler_data.json")
        if not queue_path.exists():
            return

        current_mtime = queue_path.stat().st_mtime
        if self._runtime_queue_mtime == current_mtime:
            return

        loaded_brawler_data = load_brawler_data(reached=True)
        if isinstance(loaded_brawler_data, list):
            self._queue_items = [self.normalize_queue_entry(item) for item in loaded_brawler_data]
            self._runtime_queue_mtime = current_mtime

    def import_queue_file(self, file_storage) -> list[dict[str, Any]]:
        if file_storage is None or not file_storage.filename:
            raise ValueError("No queue file selected.")

        raw_content = file_storage.read()
        if not raw_content:
            raise ValueError("Queue file is empty.")

        try:
            payload = json.loads(raw_content.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Queue file is not valid JSON: {exc}") from exc

        if isinstance(payload, dict) and isinstance(payload.get("items"), list):
            payload = payload["items"]

        if not isinstance(payload, list):
            raise ValueError("Queue file must contain a JSON list of brawlers.")

        loaded_brawler_data = clean_queue(payload)
        loaded_brawler_data = [self.normalize_queue_entry(item) for item in loaded_brawler_data]
        return self._edit_queue(lambda items: [dict(item) for item in loaded_brawler_data])

    def add_or_update_queue_item(self, item: dict[str, Any]) -> list[dict[str, Any]]:
        normalized = self.normalize_queue_entry(item)
        name = normalized["brawler"].lower()

        def edit(items):
            if all(entry["brawler"].lower() != name for entry in items):
                return items + [dict(normalized)]
            return [dict(normalized) if entry["brawler"].lower() == name else entry for entry in items]

        return self._edit_queue(edit)

    def delete_queue_item(self, brawler_name: str) -> list[dict[str, Any]]:
        return self._edit_queue(lambda items: [entry for entry in items if entry["brawler"].lower() != brawler_name.lower()])

    def sort_queue(self, highest_first: bool = False) -> list[dict[str, Any]]:
        def edit(items):
            ordered = sorted(items, key=lambda entry: int(entry.get("trophies") or 0), reverse=highest_first)
            return [dict(entry, automatically_pick=True) for entry in ordered]

        return self._edit_queue(edit)

    def clear_queue(self) -> list[dict[str, Any]]:
        self._assert_queue_editable()
        self.save_queue_data([])
        clear_brawler_data()
        return self.get_queue_data()

    def reorder_queue(self, order: list[str]) -> list[dict[str, Any]]:
        def edit(items):
            by_name = {entry["brawler"]: entry for entry in items}
            ordered = [by_name[name] for name in order if name in by_name]
            ordered += [entry for name, entry in by_name.items() if name not in order]
            if items and ordered[0] is not items[0]:
                items[0]["automatically_pick"] = True
            return ordered

        return self._edit_queue(edit)

    def save_queue_to_file(self):
        queue_data = self.get_queue_data()
        queue_data = clean_queue(queue_data)
        save_brawler_data(queue_data)

    def sync_queue_with_account(self, add: bool = False, goal: int | None = None) -> dict[str, Any]:
        """Real trophies and win streaks for the brawlers in the list and, with add, every owned brawler below the goal."""
        general = self._load_config("cfg/general_config.toml")
        owned = player_brawlers(general.get("player_tag"), self._load_config("cfg/webhook_config.toml").get("brawl_stars_key"))
        goal = goal or int(self.get_settings_payload("general")["default_trophy_target"])
        listed = {normalize_brawler_filename(item["brawler"]) for item in self.get_queue_data()}
        missing = [(name, *owned[normalize_brawler_filename(name)]) for name in self._resolve_brawler_catalog()
                   if normalize_brawler_filename(name) not in listed
                   and owned.get(normalize_brawler_filename(name), (goal, None))[0] < goal] if add else []
        new = [self.normalize_queue_entry({"brawler": name, "type": "trophies", "push_until": goal, "trophies": now, "win_streak": streak,
                                           "automatically_pick": True}) for name, now, streak in sorted(missing, key=lambda found: found[1])]

        def edit(items):
            for item in items:
                now, streak = owned.get(normalize_brawler_filename(item["brawler"]), (item["trophies"], None))
                item.update(trophies=now, win_streak=item["win_streak"] if streak is None else streak)
            return items + [dict(item) for item in new]

        return {"items": self._edit_queue(edit), "added": len(new)}

    def find_brawler(self, text: str) -> str:
        """The brawler meant by what the user typed in a chat."""
        names = {normalize_brawler_filename(name): name for name in self._resolve_brawler_catalog()}
        wanted = normalize_brawler_filename(str(text))
        found = wanted if wanted in names else next(iter(get_close_matches(wanted, names, 1, 0.7)), None)
        if not found:
            raise ValueError(f"No brawler is called {str(text)[:30]!r}." if wanted else "Write the name of a brawler.")
        return names[found]

    def get_playstyles_payload(self) -> dict[str, Any]:
        bot_config = self._load_config("cfg/bot_config.toml")
        current_playstyle = bot_config.get("current_playstyle", "default_up.pyla")
        playstyles = []
        for item in get_playstyles_list():
            metadata = item.get("metadata") or {}
            filename = item.get("filename")
            playstyles.append({
                "filename": filename,
                "name": metadata.get("name") or filename.replace(".pyla", ""),
                "description": metadata.get("description") or "No description provided.",
                "author": metadata.get("author") or "Unknown",
                "date": metadata.get("date") or "",
                "brawlers": metadata.get("brawlers") or [],
                "gamemodes": metadata.get("gamemodes") or [],
                "is_active": filename == current_playstyle,
                "options": playstyle_options.declared(metadata),
                "values": playstyle_options.values(filename, metadata),
            })

        playstyles.sort(key=lambda playstyle: playstyle["name"].lower())
        current = next((item for item in playstyles if item["is_active"]), None)
        return {"current": current, "items": playstyles}

    def activate_playstyle(self, filename: str) -> dict[str, Any]:
        target_path = resolve_playstyle_path(filename)
        if not target_path.exists():
            raise FileNotFoundError(f"Playstyle '{filename}' was not found.")

        metadata, script = load_pyla_script(filename)
        if not script.strip():
            raise ValueError("Playstyle file is empty or invalid.")

        bot_config = self._load_config("cfg/bot_config.toml")
        bot_config["current_playstyle"] = filename
        self._save_config("cfg/bot_config.toml", bot_config)
        return {"ok": True, "playstyles": self.get_playstyles_payload(), "metadata": metadata}

    def delete_playstyle(self, filename: str) -> dict[str, Any]:
        safe_filename = secure_filename(filename)
        if safe_filename != filename or not safe_filename.endswith(".pyla"):
            raise ValueError("Invalid playstyle filename.")

        filename = safe_filename
        target_path = resolve_playstyle_path(filename)
        if not target_path.exists():
            raise FileNotFoundError(f"Playstyle '{filename}' was not found.")

        bot_config = self._load_config("cfg/bot_config.toml")
        if bot_config.get("current_playstyle") == filename:
            raise ValueError("Cannot delete the currently active playstyle.")

        target_path.unlink()
        playstyle_options.forget(filename)
        return {"ok": True, "playstyles": self.get_playstyles_payload()}

    def import_playstyle(self, file_storage) -> dict[str, Any]:
        if file_storage is None or not file_storage.filename:
            raise ValueError("No playstyle file uploaded.")

        original_name = secure_filename(file_storage.filename)
        base_name = Path(original_name).stem or "imported_playstyle"
        filename = f"{base_name}.pyla"
        target_path = resolve_playstyle_path(filename)

        temp_path = resolve_playstyle_path(f".__upload__{filename}")
        file_storage.save(temp_path)

        try:
            uploaded_content = temp_path.read_text(encoding="utf-8-sig")
            self._check_playstyle_text(uploaded_content)

            if target_path.exists():
                existing_content = target_path.read_text(encoding="utf-8")
                if existing_content == uploaded_content:
                    return {"ok": True, "filename": target_path.name, "playstyles": self.get_playstyles_payload()}

            target_path = self._free_playstyle_path(base_name)
            shutil.move(str(temp_path), str(target_path))
        finally:
            if temp_path.exists():
                temp_path.unlink()

        return {"ok": True, "filename": target_path.name, "playstyles": self.get_playstyles_payload()}

    @staticmethod
    def _free_playstyle_path(base_name: str) -> Path:
        """playstyles/<base_name>.pyla, or with _2, _3... when that file exists."""
        path, suffix = resolve_playstyle_path(f"{base_name}.pyla"), 2
        while path.exists():
            path = resolve_playstyle_path(f"{base_name}_{suffix}.pyla")
            suffix += 1
        return path

    @staticmethod
    def _check_playstyle_text(text: str) -> dict[str, Any]:
        """The header of a play style that can run here; ValueError with what is wrong."""
        first, _, code = text.partition("\n")
        try:
            metadata = json.loads(first)
        except json.JSONDecodeError:
            metadata = None
        if not isinstance(metadata, dict):
            raise ValueError("This is not a play style: its first line must describe it.")
        try:
            compile_playstyle(code)
        except (SyntaxError, ValueError) as error:
            raise ValueError(f"This play style can't run: {error}") from error
        return metadata

    def set_playstyle_options(self, filename: str, changes: Any) -> dict[str, Any]:
        if not isinstance(changes, dict) or not resolve_playstyle_path(filename).is_file():
            raise ValueError("This play style does not exist.")
        playstyle_options.save(filename, load_pyla_script(filename)[0], changes)
        return {"ok": True, "playstyles": self.get_playstyles_payload()}

    def get_settings_payload(self, section: str) -> dict[str, Any]:
        section = section.lower()
        if section == "general":
            payload = self._select_fields(self._load_config("cfg/general_config.toml"), self.GENERAL_FIELDS)
            payload["usage_stats"] = usage_stats.enabled()  # the server's default until the user picks
            return payload
        if section == "bot":
            payload = self._select_fields(self._load_config("cfg/bot_config.toml"), self.BOT_FIELDS)
            payload["current_playstyle"] = self._load_config("cfg/bot_config.toml").get("current_playstyle", "default_up.pyla")
            return payload
        if section == "timers":
            return self._select_fields(self._load_config("cfg/time_tresholds.toml"), self.TIMER_FIELDS)
        if section == "debug":
            return self._select_fields(self._normalize_debug_settings(self._load_config("cfg/debug_settings.toml")), self.DEBUG_FIELDS)
        if section == "webhook":
            config = self._load_config("cfg/webhook_config.toml")
            payload = self._select_fields(config, self.WEBHOOK_FIELDS)
            payload["_secret_status"] = {
                key: mask_secret(payload.get(key))
                for key in self.SECRET_WEBHOOK_FIELDS
            }
            for key in self.SECRET_WEBHOOK_FIELDS:
                payload[key] = ""
            return payload
        raise KeyError(f"Unknown settings section: {section}")

    def update_settings(self, section: str, payload: dict[str, Any]) -> dict[str, Any]:
        section = section.lower()
        payload = payload or {}
        if section == "general":
            if "usage_stats" in payload:
                usage_stats.set_choice(self._deserialize("bool", payload["usage_stats"]))
            config = self._load_config("cfg/general_config.toml")
            self._save_config("cfg/general_config.toml", self._apply_updates(config, self.GENERAL_FIELDS, payload))
            if "play_order" in payload and self.get_settings_payload("general").get("play_order") != "in_order":
                self.save_queue_data([
                    {**entry, "automatically_pick": True}
                    for entry in self.get_queue_data()
                ])
            return self.get_settings_payload("general")
        if section == "bot":
            config = self._load_config("cfg/bot_config.toml")
            if "current_playstyle" in payload:
                filename = str(payload["current_playstyle"])
                if not resolve_playstyle_path(filename).is_file():
                    raise ValueError("This play style does not exist.")
                config["current_playstyle"] = filename
            self._save_config("cfg/bot_config.toml", self._apply_updates(config, self.BOT_FIELDS, payload))
            return self.get_settings_payload("bot")
        if section == "timers":
            config = self._load_config("cfg/time_tresholds.toml")
            self._save_config("cfg/time_tresholds.toml", self._apply_updates(config, self.TIMER_FIELDS, payload))
            return self.get_settings_payload("timers")
        if section == "debug":
            config = self._load_config("cfg/debug_settings.toml")
            updated_config = self._normalize_debug_settings(self._apply_updates(config, self.DEBUG_FIELDS, payload))
            self._save_config("cfg/debug_settings.toml", updated_config)
            return self.get_settings_payload("debug")
        if section == "webhook":
            config = self._load_config("cfg/webhook_config.toml")
            # Empty secrets are ignored by _apply_updates, so the UI's clear button lists them explicitly.
            clear_secrets = payload.get("_clear_secrets")
            if isinstance(clear_secrets, list):
                for key in self.SECRET_WEBHOOK_FIELDS:
                    if key in clear_secrets:
                        config[key] = ""
            self._save_config("cfg/webhook_config.toml", self._apply_updates(config, self.WEBHOOK_FIELDS, payload))
            return self.get_settings_payload("webhook")
        raise KeyError(f"Unknown settings section: {section}")

    def reset_settings(self, section: str) -> dict[str, Any]:
        section = section.lower()
        schema_map = {
            "general": (self.GENERAL_FIELDS, "cfg/general_config.toml"),
            "bot": (self.BOT_FIELDS, "cfg/bot_config.toml"),
            "timers": (self.TIMER_FIELDS, "cfg/time_tresholds.toml"),
            "debug": (self.DEBUG_FIELDS, "cfg/debug_settings.toml"),
            "webhook": (self.WEBHOOK_FIELDS, "cfg/webhook_config.toml"),
        }
        if section not in schema_map:
            raise KeyError(f"Unknown settings section: {section}")

        schema, path = schema_map[section]
        
        # Load the existing configuration to preserve other non-schema keys (like wall_model_classes)
        config = self._load_config(path)
        
        # Reset schema fields to their default values defined in services.py
        for key, (value_type, default_val) in schema.items():
            config[key] = self._serialize(value_type, default_val)
            
        # Ensure specified credential fields are empty as requested
        if section == "general":
            config["player_tag"] = ""
        elif section == "webhook":
            config["discord_id"] = ""
            config["discord_bot_token"] = ""
            config["discord_guild_id"] = ""
            
        self._save_config(path, config)

        # Post-reset processing
        if section == "general":
            if self.get_settings_payload("general").get("play_order") != "in_order":
                self.save_queue_data([
                    {**entry, "automatically_pick": True}
                    for entry in self.get_queue_data()
                ])
        elif section == "debug":
            config = self._load_config("cfg/debug_settings.toml")
            self._save_config("cfg/debug_settings.toml", self._normalize_debug_settings(config))

        return self.get_settings_payload(section)

    def get_match_history_payload(
            self,
            start_date: date | None = None,
            end_date: date | None = None,
    ) -> dict[str, Any]:
        runtime_status = self.runtime_manager.get_status()
        session_started_at = runtime_status.get("session_started_at") if runtime_status.get("is_running") else None
        session_summary = {
            "active": bool(session_started_at),
            "started_at": session_started_at,
            "total_matches": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0.0,
            "trophy_delta": 0,
        }
        csv_path = resolve_project_path("cfg", "match_history.csv")

        # The UI polls this every ~1 s while a bot runs, in the bot's process: re-parse the CSV only when it changed.
        # Callers must not mutate the returned payload, it is shared.
        try:
            stat = csv_path.stat()
            file_key = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            file_key = None
        cache_key = (file_key, session_started_at, start_date, end_date)
        with self._history_cache_lock:
            cached = self._history_cache
        if cached is not None and cached[0] == cache_key:
            return cached[1]

        grouped: dict[str, dict[str, Any]] = {}

        # No file yet: no match was played.
        with csv_path.open("r", encoding="utf-8-sig", newline="") if file_key else io.StringIO() as handle:
            for row in csv.DictReader(handle):
                brawler = str(row.get("brawler_name", "")).strip()
                if not brawler:
                    continue

                result = str(row.get("result", "")).strip().lower()
                trophy_before = self._parse_int(row.get("current_trophies"))
                trophy_delta = self._parse_int(row.get("trophy_delta"), 0) or 0
                trophy_after = trophy_before + trophy_delta if trophy_before is not None else None
                win_streak = self._parse_int(row.get("new_winstreak"), 0) or 0
                power_level = self._parse_int(row.get("power_level"))
                played_at = self._parse_match_datetime(row.get("date_time"))

                # Session figures power the dashboard and must stay independent
                # from the optional History-page date filter.
                if session_started_at and played_at and played_at.timestamp() >= float(session_started_at):
                    session_summary["trophy_delta"] += trophy_delta
                    if result == "victory":
                        session_summary["wins"] += 1
                        session_summary["total_matches"] += 1
                    elif result == "defeat":
                        session_summary["losses"] += 1
                        session_summary["total_matches"] += 1

                played_on = played_at.date() if played_at else None
                if start_date and (played_on is None or played_on < start_date):
                    continue
                if end_date and (played_on is None or played_on > end_date):
                    continue

                item = grouped.setdefault(brawler, {
                    "brawler": brawler,
                    "wins": 0,
                    "losses": 0,
                    "total_matches": 0,
                    "trophy_delta": 0,
                    "matches": [],
                    "last_played": "",
                    "last_played_sort": "",
                })
                item["trophy_delta"] += trophy_delta

                played_at_sort = played_at.isoformat() if played_at else ""
                if played_at and played_at.isoformat() > item["last_played_sort"]:
                    item["last_played"] = played_at.strftime("%Y-%m-%d %H:%M")
                    item["last_played_sort"] = played_at.isoformat()

                item["matches"].append({
                    "date_time": played_at.strftime("%Y-%m-%d %H:%M") if played_at else str(row.get("date_time", "")).strip(),
                    "date_sort": played_at_sort,
                    "result": result,
                    "trophy_before": trophy_before,
                    "trophy_delta": trophy_delta,
                    "trophy_after": trophy_after,
                    "win_streak": win_streak,
                    "playstyle_name": str(row.get("playstyle_name", "") or "").strip(),
                    "playstyle_gamemodes": [
                        value for value in str(row.get("playstyle_gamemodes", "") or "").split("|") if value
                    ],
                    "pyla_version": str(row.get("pyla_version", "") or "").strip(),
                    "power_level": power_level,
                })

                if result == "victory":
                    item["wins"] += 1
                elif result == "defeat":
                    item["losses"] += 1
                else:
                    continue

                item["total_matches"] += 1

        items = []
        for brawler, stats in grouped.items():
            total_matches = int(stats["total_matches"])
            if total_matches == 0:
                continue

            wins = int(stats["wins"])
            losses = int(stats["losses"])
            matches = sorted(stats["matches"], key=lambda match: match["date_sort"] or match["date_time"])
            trophy_points = [
                {
                    "label": match["date_time"],
                    "value": match["trophy_after"],
                    "delta": match["trophy_delta"],
                    "result": match["result"],
                }
                for match in matches
                if match["trophy_after"] is not None
            ]
            trophy_values = [point["value"] for point in trophy_points]
            playstyle_counts: dict[str, int] = {}
            for match in matches:
                playstyle_name = match["playstyle_name"] or "Unknown"
                playstyle_counts[playstyle_name] = playstyle_counts.get(playstyle_name, 0) + 1

            items.append({
                "brawler": brawler,
                "icon_url": f"/api/assets/brawlers/{brawler}",
                "wins": wins,
                "losses": losses,
                "total_matches": total_matches,
                "win_rate": round((wins / total_matches) * 100, 1),
                "loss_rate": round((losses / total_matches) * 100, 1),
                "trophy_delta": int(stats["trophy_delta"]),
                "last_played": stats["last_played"],
                "last_played_sort": stats["last_played_sort"],
                "current_trophies": trophy_values[-1] if trophy_values else None,
                "peak_trophies": max(trophy_values) if trophy_values else None,
                "lowest_trophies": min(trophy_values) if trophy_values else None,
                "best_trophy_delta": max((match["trophy_delta"] for match in matches), default=0),
                "worst_trophy_delta": min((match["trophy_delta"] for match in matches), default=0),
                "best_win_streak": max((match["win_streak"] for match in matches), default=0),
                "latest_power_level": next((match["power_level"] for match in reversed(matches) if match["power_level"] is not None and match["power_level"] >= 0), None),
                "trophy_points": trophy_points,
                "recent_matches": list(reversed(matches[-8:])),
                "playstyles": [
                    {"name": name, "matches": count}
                    for name, count in sorted(playstyle_counts.items(), key=lambda item: (-item[1], item[0].lower()))
                ],
            })

        items.sort(key=lambda item: (-item["total_matches"], item["brawler"]))
        if session_summary["total_matches"]:
            session_summary["win_rate"] = round(
                (session_summary["wins"] / session_summary["total_matches"]) * 100,
                1,
            )
        response = self._build_match_history_response(items, session_summary=session_summary)
        response["date_filter"] = {
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "inclusive": True,
        }
        with self._history_cache_lock:
            self._history_cache = (cache_key, response)
        return response

    @staticmethod
    def _parse_match_datetime(value: Any) -> datetime | None:
        raw_value = str(value or "").strip()
        if not raw_value:
            return None
        try:
            return datetime.fromisoformat(raw_value)
        except ValueError:
            try:
                return datetime.strptime(raw_value, "%Y-%m-%d %H:%M:%S.%f")
            except ValueError:
                return None

    @staticmethod
    def _parse_int(value: Any, default: int | None = None) -> int | None:
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _build_match_history_response(
            items: list[dict[str, Any]],
            session_summary: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        total_matches = sum(item["total_matches"] for item in items)
        wins = sum(item["wins"] for item in items)
        losses = sum(item["losses"] for item in items)
        summary = {
            "total_matches": total_matches,
            "wins": wins,
            "losses": losses,
            "tracked_brawlers": len(items),
        }
        if total_matches:
            summary["win_rate"] = round((summary["wins"] / total_matches) * 100, 1)
            summary["loss_rate"] = round((summary["losses"] / total_matches) * 100, 1)
        else:
            summary["win_rate"] = summary["loss_rate"] = 0.0

        return {
            "summary": summary,
            "session_summary": session_summary or {
                "active": False,
                "started_at": None,
                "total_matches": 0,
                "wins": 0,
                "losses": 0,
                "win_rate": 0.0,
                "trophy_delta": 0,
            },
            "items": items,
        }

    def get_bootstrap_payload(self) -> dict[str, Any]:
        auth_payload = self.get_auth_state()
        return {
            "app": {
                "name": "QuestPilot",
                "version": self.get_current_version(),
                "latest_version": self.get_latest_version_safe(),
                "warnings": self.get_warnings(),
                "download_url": DOWNLOAD_URL,
            },
            "announcements": self.get_announcements_safe(),
            "privacy_prompt": usage_stats.prompt_state(),
            "quickstart": quickstart.prompt_state(),
            "auth": auth_payload,
            "runtime": self.runtime_manager.get_status(),
            "links": {
                "discord": {
                    "label": DISCORD_LINK,
                    "url": DISCORD_LINK,
                    "icon_url": "/api/assets/support/discord_logo.png",
                },
                "patreon": {
                    "label": PATREON_LABEL,
                    "url": PATREON_LINK,
                    "icon_url": "/api/assets/support/patreon.png",
                },
            },
            "queue": self.get_queue_data(),
            "playstyles": self.get_playstyles_payload(),
            "settings": {
                "general": self.get_settings_payload("general"),
                "bot": self.get_settings_payload("bot"),
                "timers": self.get_settings_payload("timers"),
                "debug": self.get_settings_payload("debug"),
                "webhook": self.get_settings_payload("webhook"),
            },
            "history": self.get_match_history_payload(),
            "brawlers": self.get_brawler_catalog(),
        }

    def import_settings_from_folder(self, folder_path):
        self._assert_queue_editable()
        raw = str(folder_path or "").strip().strip('"').strip("'")
        if not raw:
            raise ValueError("Enter the old installation folder.")
        root = Path(raw).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError("The import path must be a folder.")
        candidates = [root] + sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name.lower())
        source = root if root.name.lower() == "cfg" else next((p / "cfg" for p in candidates if (p / "cfg").is_dir()), None)
        if source is None:
            raise ValueError("No cfg folder found in that folder or its immediate subfolders.")
        sections = {
            "general": (self.GENERAL_FIELDS, "general_config.toml"),
            "bot": (self.BOT_FIELDS, "bot_config.toml"),
            "timers": (self.TIMER_FIELDS, "time_tresholds.toml"),
            "debug": (self.DEBUG_FIELDS, "debug_settings.toml"),
            "webhook": (self.WEBHOOK_FIELDS, "webhook_config.toml"),
        }
        imported, skipped = 0, []
        for section, (schema, filename) in sections.items():
            path = source / filename
            if section == "timers" and not path.exists():
                path = source / "time_thresholds.toml"
            if not path.is_file():
                continue
            try:
                with path.open(encoding="utf-8-sig") as handle:
                    values = toml.load(handle)
            except Exception as exc:
                skipped.append(f"{filename}: {exc}")
                continue
            for key, value in values.items():
                if key not in schema:
                    skipped.append(f"{section}.{key}: unsupported setting")
                    continue
                # These existing public flags belong to paid-only features.
                if key in {"advanced_debug_visuals", "record_debug_preview_clips"}:
                    skipped.append(f"{section}.{key}: not imported")
                    continue
                try:
                    value_type = schema[key][0]
                    if value_type in {"bool", "bool_str"} and str(value).strip().lower() not in {"true", "false", "yes", "no", "on", "off", "1", "0"}:
                        raise ValueError("Expected a boolean")
                    if value_type == "int" and (isinstance(value, bool) or float(value) != int(value)):
                        raise ValueError("Expected a whole number")
                    choices = {"play_order": self.PLAY_ORDER_VALUES, "interface_mode": self.INTERFACE_MODE_VALUES,
                               "cpu_or_gpu": self.CPU_OR_GPU_VALUES}
                    if value_type in choices and str(value).strip().lower() not in choices[value_type]:
                        raise ValueError("Unsupported option")
                    if value_type == "auto_int" and str(value).strip().lower() != "auto":
                        if isinstance(value, bool) or float(value) != int(value) or int(value) < 1:
                            raise ValueError("Expected auto or a positive whole number")
                    parsed = self._checked(key, value_type, value) if value_type.startswith("schedule") else self._deserialize(value_type, value)
                    if isinstance(parsed, (int, float)) and not isinstance(parsed, bool):
                        if not math.isfinite(parsed) or parsed < 0:
                            raise ValueError("Expected a finite nonnegative number")
                        if key.endswith("confidence") and parsed > 1:
                            raise ValueError("Confidence must be between 0 and 1")
                        if key == "emulator_port" and not 1 <= parsed <= 65535:
                            raise ValueError("Port must be between 1 and 65535")
                        if key in {"debug_view_fps", "trophies_multiplier"} and parsed < 1:
                            raise ValueError("Value must be at least 1")
                    self.update_settings(section, {key: parsed})
                    imported += 1
                except (TypeError, ValueError, OverflowError, OSError) as exc:
                    skipped.append(f"{section}.{key}: {exc}")
        return {"ok": True, "message": f"Imported {imported} settings.", "imported": imported,
                "skipped": len(skipped), "skipped_details": skipped}

    def scan_adb_devices(self, deep=False):
        if not self._adb_scan_lock.acquire(blocking=False):
            raise ValueError("An ADB scan is already running.")
        try:
            return self._scan_adb_devices_unlocked(deep)
        finally:
            self._adb_scan_lock.release()

    def _scan_adb_devices_unlocked(self, deep=False):
        from questpilot.device.window_controller import adb, online_devices, adb_device_port_sort_key, is_emulator
        from questpilot.device.screen_size import restore_pending
        from concurrent.futures import ThreadPoolExecutor
        import socket
        general = self.get_settings_payload("general")
        configured, chosen = int(general["emulator_port"]), general["device_serial"]
        candidates = list(dict.fromkeys([configured, 5137, 5555, 7555, 5635, 62001, 62025, 62026,
                                        7556, 7565, 16416] + list(range(5556, 5566)) +
                                       list(range(5565, 5756, 10)) + list(range(16384, 16415))))
        def open_port(port):
            try:
                with socket.socket() as sock:
                    sock.settimeout(0.05)
                    return port if sock.connect_ex(("127.0.0.1", port)) == 0 else None
            except OSError:
                return None
        if deep:
            with ThreadPoolExecutor(max_workers=128) as pool:
                candidates = [port for port in pool.map(open_port, range(1000, 65536)) if port is not None]
        def connect(port):
            try:
                adb.connect(f"127.0.0.1:{port}", timeout=1)
            except Exception:
                pass
        with ThreadPoolExecutor(max_workers=32) as pool:
            list(pool.map(connect, candidates))
        if not self.runtime_manager.get_status()["is_running"]:
            restore_pending(adb)
        devices = []
        for device in sorted(online_devices(), key=adb_device_port_sort_key):
            if is_emulator(device.serial):
                port = adb_device_port_sort_key(device)[0]
                devices.append({"serial": device.serial, "port": port, "selected": not chosen and port == configured})
        for info in adb.list():
            if not is_emulator(info.serial) and info.state in ("device", "unauthorized"):
                ready = info.state == "device"
                devices.append({"serial": info.serial, "port": None, "ready": ready, "selected": info.serial == chosen,
                                "name": self._device_name(adb, info.serial) if ready else ""})
        return {"ok": True, "devices": devices, "was_deep": deep}

    @staticmethod
    def _device_name(adb, serial):
        try:
            return adb.device(serial=serial).shell("getprop ro.product.model", timeout=3).strip()
        except Exception:
            return ""
