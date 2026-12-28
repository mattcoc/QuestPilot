import hashlib
import io
import math
import os
import random
import threading
import time
from io import BytesIO
import ctypes
import json
from pathlib import Path
import requests
import toml
from PIL import Image
import cv2
from questpilot.chat.messages import RED, Message, notification
from packaging import version
import traceback

UI_DELAY_EXTRA_RATIO = 0.2
UI_DELAY_EXTRA_CAP_SECONDS = 0.35


def ui_delay(minimum_seconds):
    """Keep the existing UI wait as a minimum, with bounded extra time."""
    if minimum_seconds <= 0:
        return minimum_seconds
    extra_limit = min(minimum_seconds * UI_DELAY_EXTRA_RATIO, UI_DELAY_EXTRA_CAP_SECONDS)
    return minimum_seconds + random.uniform(0, extra_limit)


def sleep_ui(minimum_seconds):
    time.sleep(ui_delay(minimum_seconds))


def _get_project_root():
    import sys
    from pathlib import Path
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path.cwd().resolve()


PROJECT_ROOT = _get_project_root()


def resolve_project_path(*parts) -> Path:
    return PROJECT_ROOT.joinpath(*parts)


def resolve_within(base_path, *parts) -> Path:
    base = resolve_project_path(base_path).resolve()
    candidate = base.joinpath(*parts).resolve()
    if candidate != base and not candidate.is_relative_to(base):
        raise ValueError(f"Path escapes the allowed directory: {candidate}")
    return candidate


def resolve_playstyle_path(filename) -> Path:
    filename = str(filename or "").strip()
    if not filename or Path(filename).name != filename or not filename.lower().endswith(".pyla"):
        raise ValueError("Invalid playstyle filename.")
    return resolve_within("playstyles", filename)


cached_toml = {}
def load_toml_as_dict(file_path, cache=True):
    full_path = PROJECT_ROOT / str(file_path).lstrip('/\\')
    if str(full_path) in cached_toml and cache:
        return cached_toml[str(full_path)]
    try:
        with open(full_path, 'r', encoding='utf-8') as f:
            data = toml.load(f)
            cached_toml[str(full_path)] = data
            return data
    except Exception as e:
        print(f"Error loading {full_path}: {e}")
        # The last good reading, when there is one: an empty dict would look like a file without settings.
        return cached_toml.get(str(full_path), {})

def invalidate_toml_cache(file_path):
    full_path = PROJECT_ROOT / str(file_path).lstrip('/\\')
    cached_toml.pop(str(full_path), None)


_WRITE_LOCK = threading.Lock()


def write_text_atomic(path, text):
    """Replace a file in one step: a crash or a reader in the meantime never finds it empty or half written."""
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    with _WRITE_LOCK:
        with open(temporary, 'w', encoding='utf-8') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        for _ in range(20):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:     # Windows: someone is reading the file right now
                time.sleep(0.02)
        # A program keeps it open: writing into it still works.
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        temporary.unlink(missing_ok=True)


def save_dict_as_toml(data, file_path):
    full_path = PROJECT_ROOT / str(file_path).lstrip('/\\')
    text = toml.dumps(data)
    if full_path.exists():
        try:
            toml.loads(full_path.read_text(encoding='utf-8'))
        except (OSError, ValueError, IndexError):
            # Broken by hand: what is saved now may miss its settings, so the original is kept next to it.
            try:
                os.replace(full_path, full_path.with_name(full_path.name + ".broken"))
                print(f"{full_path.name} could not be read: the old file is kept as {full_path.name}.broken")
            except OSError:
                pass
    write_text_atomic(full_path, text)
    cached_toml[str(full_path)] = data



try:
    from early_access.early_access import OFFICIAL_API
    default_api = OFFICIAL_API
except (ImportError, ModuleNotFoundError):
    default_api = "localhost"
cfg_api_base_url = load_toml_as_dict("cfg/general_config.toml").get("api_base_url", "default")
api_base_url = cfg_api_base_url if cfg_api_base_url != "default" else default_api
brawlers_info_file_path = PROJECT_ROOT / "cfg" / "brawlers_info.json"


def count_hsv_pixels(cv_image, low_hsv, high_hsv, window_controller=None):
    try:
        hsv_image = cv2.cvtColor(cv_image, cv2.COLOR_RGB2HSV)
        mask = cv2.inRange(hsv_image, low_hsv, high_hsv)
        return cv2.countNonZero(mask)
    except cv2.error as e:
        print(f"[ERROR CATCHING] OpenCV error occurred in count_hsv_pixels: {e}")
        if cv_image is not None:
            print(f"Crop image dimensions (width x height): {cv_image.shape[1]}x{cv_image.shape[0]}")
        else:
            print("Crop image is None")
        if window_controller is not None:
            print(f"WindowController state: width={window_controller.width}, height={window_controller.height}, width_ratio={window_controller.width_ratio}, height_ratio={window_controller.height_ratio}")
            window_controller.reset_to_default_resolution()
        return 0



def count_mask_pixels(mask, x1, y1, x2, y2):
    height, width = mask.shape[:2]
    x1 = max(0, min(width, int(x1)))
    x2 = max(0, min(width, int(x2)))
    y1 = max(0, min(height, int(y1)))
    y2 = max(0, min(height, int(y2)))
    if x1 >= x2 or y1 >= y2:
        return 0
    return cv2.countNonZero(mask[y1:y2, x1:x2])

def save_brawler_data(data):
    """
    Save the given data to a json file. As a list of dictionaries.
    """
    queue_path = resolve_project_path("latest_brawler_data.json")
    write_text_atomic(queue_path, json.dumps(data, indent=4))


def load_brawler_data(reached=False):
    """The saved list; reached: with the brawlers whose goal is reached, still played while quests are open."""
    queue_path = resolve_project_path("latest_brawler_data.json")
    if not queue_path.exists():
        return []
    try:
        with open(queue_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if reached and isinstance(data, list) else clean_queue(data) if isinstance(data, list) else []
    except Exception as e:
        traceback.print_exc()
        print(f"Error loading queue data from {queue_path}: {e}")
        return []

def api_update_brawler_data(brawler_data):
    # The public edition has no authenticated player-profile lookup.
    return


def clear_brawler_data():
    queue_path = resolve_project_path("latest_brawler_data.json")
    if queue_path.exists():
        queue_path.unlink()


def clean_queue(data):
    cleaned_data = []
    for brawler_data in data:
        if brawler_data['type'] not in ["trophies", "wins", "win_streak"]:
            brawler_data['type'] = "trophies"
        type_of_push = brawler_data['type']
        if brawler_data.get(type_of_push, "") == "":
            brawler_data[type_of_push] = 0

        if brawler_data['push_until'] == "":
            if type_of_push == "wins":
                brawler_data['push_until'] = 300
            elif type_of_push == "win_streak":
                brawler_data['push_until'] = 5
            elif type_of_push == "trophies":
                brawler_data['push_until'] = 1000
        value = brawler_data[type_of_push]
        if isinstance(value, str):
            try:
                value = int(value)
            except ValueError:
                value = 0
        current_win_streak = brawler_data["win_streak"] if "win_streak" in brawler_data else 0
        if not isinstance(current_win_streak, int):
            try:
                current_win_streak = int(current_win_streak)
            except ValueError:
                current_win_streak = 0
        automatically_pick = brawler_data["automatically_pick"]
        if not isinstance(automatically_pick, bool):
            automatically_pick = str(automatically_pick).strip().lower() in {"1", "true", "yes", "on"}
        current_wins = brawler_data["wins"]
        if not isinstance(current_wins, int):
            try:
                current_wins = int(current_wins)
            except ValueError:
                current_wins = 0
        current_trophies = brawler_data["trophies"]
        if not isinstance(current_trophies, int):
            try:
                current_trophies = int(current_trophies)
            except ValueError:
                current_trophies = 0
        push_until = brawler_data['push_until']
        if not isinstance(push_until, int):
            try:
                push_until = int(push_until)
            except ValueError:
                push_until = 0

        if value < push_until:
            final_brawler_data = {"brawler": brawler_data['brawler'], "type": type_of_push, "trophies": current_trophies, "wins": current_wins, "push_until": push_until, "automatically_pick": automatically_pick, "win_streak": current_win_streak,
                                  "playstyle": str(brawler_data.get("playstyle") or "")}
            cleaned_data.append(final_brawler_data)
    return cleaned_data


def find_template_center(main_img, template, threshold=0.8):

    main_image_cv = cv2.cvtColor(main_img, cv2.COLOR_RGB2GRAY)
    if len(template.shape) == 3 and template.shape[2] == 3:
        template_cv = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)
    else:
        template_cv = template
    w, h = template_cv.shape[::-1]

    # Perform template matching
    result = cv2.matchTemplate(main_image_cv, template_cv, cv2.TM_CCOEFF_NORMED)
    min_val, max_val, min_loc, max_loc = cv2.minMaxLoc(result)

    # Check if the match is found based on a threshold value
    if max_val >= threshold:
        center_x = max_loc[0] + w // 2
        center_y = max_loc[1] + h // 2

        return center_x, center_y
    else:
        return False


def load_brawlers_info():
    if os.path.exists(brawlers_info_file_path):
        with open(brawlers_info_file_path, 'r') as f:
            return json.load(f)
    else:
        return {}


def update_brawlers_info(brawlers_info):
    write_text_atomic(brawlers_info_file_path, json.dumps(brawlers_info, indent=4))


def get_brawler_list():
    if api_base_url == "localhost":
        brawler_list = list(load_brawlers_info().keys())
        return brawler_list
    url = f'https://{api_base_url}/get_brawler_list'
    try:
        response = requests.post(url, timeout=3.0)
        if response.status_code == 201:
            data = response.json()
            return list(set(data.get('brawlers', []) + list(load_brawlers_info().keys())))
    except Exception:
        pass
    return list(load_brawlers_info().keys())



def update_missing_brawlers_info(brawlers):
    brawlers_info = load_brawlers_info()
    for brawler in brawlers:
        if brawler not in brawlers_info:
            brawler_info = get_brawler_info(brawler)
            if brawler_info:
                brawlers_info[brawler] = brawler_info
                update_brawlers_info(brawlers_info)
                print(f"Added info for brawler '{brawler}': {brawler_info}")
                # Download the brawler icon
                save_brawler_icon(brawler)
            else:
                print(f"Could not find info for brawler '{brawler}'")
        if not os.path.exists(PROJECT_ROOT / "images" / "brawlers" / f"{brawler}.png"):
            save_brawler_icon(brawler)


def get_brawler_info(brawler_name):
    url = f'https://{api_base_url}/get_brawler_info'  # Adjust the URL if necessary
    try:
        response = requests.post(url, json={'brawler_name': brawler_name}, timeout=5)
        if response.status_code == 200:
            return response.json().get('info', [])
        print(f"Error fetching info for '{brawler_name}': {response.status_code} - {response.text}")
    except (requests.RequestException, ValueError) as e:
        print(f"Connection error fetching info for '{brawler_name}': {type(e).__name__}")
    return None


def save_brawler_icon(brawler_name):
    # Clean the brawler name for filename
    brawler_name_clean = brawler_name.lower().replace(' ', '').replace('-', '').replace('.', '').replace('&',
                                                                                                         '')
    brawlers_url = "https://api.brawlapi.com/v1/brawlers"
    try:
        response = requests.get(brawlers_url, timeout=5)
        response.raise_for_status()
        brawlers_data = response.json()['list']
    except (requests.RequestException, ValueError, KeyError) as e:
        print(f"Failed to fetch brawlers from API: {type(e).__name__}")
        return

    # Find the brawler in the API data
    for brawler_obj in brawlers_data:
        api_brawler_name = brawler_obj['name'].lower().replace(' ', '').replace('-', '').replace('.', '').replace('&', '')
        if api_brawler_name == brawler_name_clean:
            icon_url = brawler_obj['imageUrl2']
            try:
                img_response = requests.get(icon_url, timeout=5)
                img_response.raise_for_status()
                image = Image.open(BytesIO(img_response.content))
                safe_name = os.path.basename(brawler_name_clean).replace('/', '').replace('\\', '')
                icon_path = PROJECT_ROOT / "images" / "brawlers" / f"{safe_name}.png"
                icon_path.parent.mkdir(parents=True, exist_ok=True)
                image.save(str(icon_path))
                print(f"Saved icon for brawler '{brawler_name}'")
            except (requests.RequestException, OSError) as e:
                print(f"Failed to download icon for '{brawler_name}': {type(e).__name__}")
            return
    print(f"Icon not found for brawler '{brawler_name}'")


PYLA_VERSION = "0.8.23"
DOWNLOAD_URL = "https://pyla-ai.angelfirela.dev/download"


def get_latest_version():
    url = f'https://{api_base_url}/check_version'
    try:
        response = requests.get(url, timeout=3)
        if response.status_code == 200:
            return response.json().get('version', '')
    except (requests.RequestException, ValueError):
        pass
    return None


def get_announcements():
    """Fetch active announcements without making startup depend on the API."""
    url = f'https://{api_base_url}/announcements'
    try:
        response = requests.get(url, timeout=3.0)
        if response.status_code == 200:
            data = response.json()
            announcements = data.get('announcements', [])
            return announcements if isinstance(announcements, list) else []
    except Exception:
        pass
    return []


def check_version():
    if api_base_url != "localhost":
        latest_version = get_latest_version()
        if latest_version:
            if version.parse(PYLA_VERSION) < version.parse(latest_version):
                print(
                    "Warning: You are not using the latest public version of PylaAI, which QuestPilot is based on. "
                    f"Download it here: {DOWNLOAD_URL}"
                )
        else:
            print("Error, couldn't get the version, please check your internet connection or go ask for help in the discord.")


def notify_user(message_type, screenshot, stage_manager) -> None:
    """The text is written now, from the state of this moment; sending takes seconds and happens on its own thread."""
    config = load_toml_as_dict("cfg/webhook_config.toml")
    if not notifications_configured(config):
        print("Couldn't notify: no Discord webhook or Telegram bot configured.")
        return
    send_in_background(notification(message_type, stage_manager), screenshot)


def notifications_configured(config):
    return bool(config["webhook_url"].strip() or config["telegram_token"].strip() and config["telegram_chat_id"].strip())


def notify_crash(error) -> None:
    """QuestPilot gave up after an error; there is no game screen to show."""
    config = load_toml_as_dict("cfg/webhook_config.toml")
    if config_bool(config.get("ping_when_stuck"), True) and notifications_configured(config):
        send_in_background(Message("QuestPilot stopped after an error", color=RED).add(
            [str(error).strip().split("\n")[0][:300], "Check the emulator, then press Start."]), None)


_SEND_LOCK = threading.Lock()


def send_in_background(message, screenshot):
    # Not a daemon: a message sent just before the program ends still arrives.
    threading.Thread(target=send_message, args=(message, screenshot), name="pyla-notify").start()


def send_message(message, screenshot) -> None:
    with _SEND_LOCK:
        _send_message(message, screenshot)


def _send_message(message, screenshot) -> None:
    user_id = load_toml_as_dict("cfg/webhook_config.toml")["discord_id"].strip()
    webhook_url = load_toml_as_dict("cfg/webhook_config.toml")["webhook_url"].strip()
    telegram_token = load_toml_as_dict("cfg/webhook_config.toml")["telegram_token"].strip()
    telegram_chat_id = load_toml_as_dict("cfg/webhook_config.toml")["telegram_chat_id"].strip()
    has_discord = webhook_url
    has_telegram = telegram_token and telegram_chat_id

    image_buffer = None
    if screenshot is not None:
        try:
            screenshot_pil = Image.fromarray(screenshot)
            image_buffer = io.BytesIO()
            screenshot_pil.save(image_buffer, format="PNG")
            image_buffer.seek(0)
        except Exception as e:
            print(f"Failed to prepare screenshot: {e}")
            image_buffer = None

    if has_discord:
        ping = f"<@{user_id}>" if user_id else ""
        files = {}
        if image_buffer is not None:
            image_buffer.seek(0)
            files["file"] = ("screenshot.png", image_buffer, "image/png")

        embed = message.embed()

        if files:
            embed["image"] = {"url": "attachment://screenshot.png"}

        payload = {
            "content": ping,
            "username": "QuestPilot",
            "embeds": [embed],
        }

        from questpilot.chat.bot_profile import set_webhook
        set_webhook(webhook_url)
        print("Sending Discord webhook...")
        try:
            if files:
                response = requests.post(webhook_url, data={"payload_json": json.dumps(payload)}, files=files, timeout=15)
            else:
                response = requests.post(webhook_url, json=payload, timeout=15)

            if response.status_code not in (200, 204):
                print(f"Failed to send Discord webhook: {response.status_code} {response.text}")

        except Exception as e:
            print(f"Error sending Discord webhook: {type(e).__name__}")

    if has_telegram:
        print("Sending Telegram notification...")
        try:
            if image_buffer is not None:
                image_buffer.seek(0)
                url = f"https://api.telegram.org/bot{telegram_token}/sendPhoto"
                response = requests.post(url,
                    data={
                        "chat_id": telegram_chat_id,
                        "caption": message.telegram(1000),
                        "parse_mode": "HTML",
                    },
                    files={
                        "photo": ("screenshot.png", image_buffer, "image/png")
                    }, timeout=15)

            else:
                url = f"https://api.telegram.org/bot{telegram_token}/sendMessage"
                response = requests.post(url,
                    data={
                        "chat_id": telegram_chat_id,
                        "text": message.telegram(),
                        "parse_mode": "HTML",
                    }, timeout=15)

            if response.status_code != 200:
                print(f"Failed to send Telegram notification: {response.status_code} {response.text}")

        except Exception as e:
            print(f"Error sending Telegram notification: {type(e).__name__}")


DEFAULT_DISCORD_LINK = "https://discord.gg/xUusk3fw4A"
_discord_link = None


def get_discord_link():
    """Asked once: QuestPilot must start, and its page load, while the API is down."""
    global _discord_link
    if _discord_link is None:
        _discord_link = DEFAULT_DISCORD_LINK
        if api_base_url != "localhost":
            try:
                response = requests.get(f'https://{api_base_url}/get_discord_link', timeout=3)
                if response.status_code == 200:
                    _discord_link = response.json().get('link') or DEFAULT_DISCORD_LINK
            except (requests.RequestException, ValueError):
                pass
    return _discord_link


def get_online_wall_model_hash():
    url = f'https://{api_base_url}/get_wall_model_hash'
    try:
        response = requests.get(url, timeout=5)
        if response.status_code == 200:
            return response.json().get('hash', '')
    except (requests.RequestException, ValueError):
        pass
    return None


def calculate_sha256(file_path):
    """
    Calculate the SHA-256 hash of a file.
    """
    sha256_hash = hashlib.sha256()
    with open(file_path, "rb") as file:
        # Read the file in chunks to handle large files
        for chunk in iter(lambda: file.read(4096), b""):
            sha256_hash.update(chunk)
    return sha256_hash.hexdigest()


def current_wall_model_is_latest() -> bool:
    """
    Check if the current wall model is the latest version.
    """
    if not os.path.exists("models/tileDetector.onnx"):
        return False
    local_hash = calculate_sha256("models/tileDetector.onnx")
    online_hash = get_online_wall_model_hash()
    return online_hash is None or local_hash == online_hash


def get_latest_wall_model_file():
    #download the new model to replace the current file and also updates the tile list
    url = f'https://{api_base_url}/get_wall_model_file'
    try:
        response = requests.get(url, timeout=60)
    except requests.RequestException as e:
        print(f"Failed to download the latest wall model: {type(e).__name__}")
        return
    if response.status_code == 200:
        with open("./models/tileDetector.onnx", "wb") as file:
            file.write(response.content)
        print("Downloaded the latest wall model.")
    else:
        print(f"Failed to download the latest wall model. Status code: {response.status_code}")


def get_latest_wall_model_classes():
    url = f'https://{api_base_url}/get_wall_model_classes'
    try:
        response = requests.get(url, timeout=5)
        if response.status_code == 200:
            return response.json().get('classes', [])
    except (requests.RequestException, ValueError):
        pass
    return None


def update_wall_model_classes():
    classes = get_latest_wall_model_classes()
    current_classes = load_toml_as_dict("cfg/bot_config.toml")["wall_model_classes"]
    if classes:
        if classes != current_classes:
            print("New wall model classes found. Updating...")
            full_config = load_toml_as_dict("cfg/bot_config.toml")
            full_config["wall_model_classes"] = classes
            save_dict_as_toml(full_config, "cfg/bot_config.toml")
            print("Updated the wall model classes.")
    else:
        print("Failed to update the wall model classes, please report this error.")


def cprint(text: str, hex_color: str):
    try:
        hex_color = hex_color.lstrip("#")
        r, g, b = tuple(int(hex_color[i:i+2], 16) for i in (0, 2, 4))
        print(f"\033[38;2;{r};{g};{b}m{text}\033[0m")
    except Exception:
        print(text)


def normalize_brawler_filename(brawler_name: str) -> str:
    return str(brawler_name).lower().replace(' ', '').replace('-', '').replace('.', '').replace('&', '')


def get_brawler_icon_path(brawler_name: str) -> Path | None:
    if not brawler_name:
        return None

    raw_name = str(brawler_name).lower().strip()
    if "/" in raw_name or "\\" in raw_name or raw_name in {".", ".."}:
        return None
    normalized = normalize_brawler_filename(brawler_name)
    candidates = [
        resolve_within(resolve_project_path("images", "brawlers"), f"{normalized}.png"),
        resolve_within(resolve_project_path("images", "brawlers_alt"), f"{raw_name}.png"),
    ]

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def get_dpi_scale():
    user32 = ctypes.windll.user32
    user32.SetProcessDPIAware()
    return int(user32.GetDpiForSystem())


SAFE_GLOBALS = {
    'math': math,
    'PI': math.pi,
    'random': random,
    'abs': abs,
    'min': min,
    'max': max,
    'sum': sum,
    'round': round,
    'len': len,
    'range': range,
    'zip': zip,
    'map': map,
    'int': int,
    'float': float,
    'str': str,
    'print': print,
    'time_now': lambda: time.time(),
    'random_int': random.randint,
    'normalize_move': lambda x, y, radius=100: (
        (x * (radius / math.hypot(x, y)), y * (radius / math.hypot(x, y)))
        if math.hypot(x, y) > 0 else (0.0, 0.0)
    ),
}



from questpilot.playstyle_sandbox import is_safe_ast


def interpret_pyla_code(pyla_code, context):
    safe_globals = SAFE_GLOBALS.copy()
    safe_globals.update(context)
    safe_globals['__builtins__'] = {}

    try:
        if isinstance(pyla_code, str):
            is_safe, error_msg = is_safe_ast(pyla_code)
            if not is_safe:
                print(f"Security/Syntax Validation Failed for playstyle: {error_msg}")
                return None, safe_globals
            compiled_code = compile(pyla_code, '<string>', 'exec')
        else:
            compiled_code = pyla_code

        if compiled_code is not None:
            exec(compiled_code, safe_globals)
    except Exception as e:
        print(f"Error executing .pyla code")
        traceback.print_exc()
        return None, safe_globals

    return safe_globals.get('movement', None), safe_globals


def compile_playstyle(code, filename="<pyla_script>"):
    """The compiled script; ValueError or SyntaxError with why it is refused."""
    is_safe, error = is_safe_ast(code)
    if not is_safe:
        raise ValueError(error)
    return compile(code, filename, "exec")


def load_pyla_script(filename):
    try:
        script_path = resolve_playstyle_path(filename)
        with open(script_path, 'r', encoding='utf-8') as file:
            metadata_header = file.readline().strip()
            metadata = json.loads(metadata_header) if metadata_header else {}
            pyla_script = file.read()
        return metadata, pyla_script
    except FileNotFoundError:
        print(f"Error: The playstyle file '{filename}' was not found.")
        return {}, ""
    except Exception as e:
        print(f"An error occurred while loading the .pyla script: {e}")
        traceback.print_exc()
        return {}, ""


def get_playstyles_list():
    playstyles_dir = resolve_project_path("playstyles")
    playstyles = []
    if playstyles_dir.exists():
        for filename in os.listdir(playstyles_dir):
            if filename.endswith(".pyla"):
                metadata, _ = load_pyla_script(filename)
                playstyles.append({
                    "filename": filename,
                    "metadata": metadata
                })
    return playstyles


def load_default_pyla_script():
    config = load_toml_as_dict("cfg/bot_config.toml")
    current_playstyle = config.get("current_playstyle", "default_up.pyla")
    return load_pyla_script(current_playstyle)


def hash_playstyle(playstyle_info):
    return hashlib.sha256(str(playstyle_info).encode('utf-8')).hexdigest()


def config_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)



def clamp(x: int, low: int, high: int) -> int:
    if x < low:
        return low
    if x > high:
        return high
    return x

JOYSTICK_RADIUS = 100


def normalize_move(x, y, radius=JOYSTICK_RADIUS):
    length = math.hypot(x, y)
    if length <= 0:
        return (0.0, 0.0)
    scale = radius / length
    return (x * scale, y * scale)


def mask_secret(value: str | None) -> dict:
    value = (value or "").strip()
    if not value:
        return {"configured": False, "length": 0, "masked": ""}
    return {
        "configured": True,
        "length": len(value),
        "masked": "*" * len(value),
    }

