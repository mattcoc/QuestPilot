import threading
import time
from io import BytesIO

import requests
from PIL import Image

from questpilot.chat.bot_profile import set_telegram
from questpilot.chat import commands as remote
from questpilot.chat.i18n import chat_language, tr
from questpilot.goals.coach import apply_suggestion, report
from questpilot.chat.messages import COMMANDS, Message, brawlers_message, coach_page, help_message, mode_buttons, quests_message, status_message
from questpilot.goals.quests import load_snapshot, quests_wanted
from questpilot.utils import load_toml_as_dict

POLL_SECONDS = 25
RETRY_SECONDS = 10
# Commands sent while QuestPilot was closed are not carried out when it opens, unless they are this recent.
OLD_COMMAND_SECONDS = 300
COMMANDS = {**COMMANDS, "screen": "Same as /screenshot"}


class TelegramBot:
    def __init__(self, bot):
        self.bot = bot
        self.offset = None
        self.registered_token = None
        self.registered_language = None

    @staticmethod
    def credentials():
        config = load_toml_as_dict("cfg/webhook_config.toml", cache=False)
        return str(config.get("telegram_token", "")).strip(), str(config.get("telegram_chat_id", "")).strip()

    @staticmethod
    def call(token, method, timeout=15, **kwargs):
        response = requests.post(f"https://api.telegram.org/bot{token}/{method}", timeout=timeout, **kwargs)
        data = response.json()
        if not data.get("ok"):
            raise RuntimeError(f"{method}: {response.status_code} {data.get('description', '')}")
        return data["result"]

    def send(self, token, chat_id, message):
        self.call(token, "sendMessage", data={"chat_id": chat_id, "text": message.telegram(), "parse_mode": "HTML"})

    def show_coach(self, token, chat_id, message_id=None, page=0, focus=None):
        message, buttons = coach_page(report(), page, focus)
        self.show(token, chat_id, message, [
            [{"text": text, "callback_data": f"coach_page:{key}" if on is None else f"coach:{int(on)}:{key}"}]
            for text, key, on in buttons], message_id)

    def show_modes(self, token, chat_id, text="", message_id=None):
        message = remote.run(self.bot, "mode", text)
        buttons = [{"text": label, "callback_data": f"mode:{choice}"} for label, choice in mode_buttons(remote.modes(self.bot))]
        self.show(token, chat_id, message, [buttons[:2], *(buttons[i:i + 2] for i in range(2, len(buttons), 2))], message_id)

    def show(self, token, chat_id, message, buttons, message_id=None):
        payload = {"chat_id": chat_id, "text": message.telegram(), "parse_mode": "HTML", "reply_markup": {"inline_keyboard": buttons}}
        if message_id is None:
            self.call(token, "sendMessage", json=payload)
            return
        try:
            self.call(token, "editMessageText", json={**payload, "message_id": message_id})
        except RuntimeError as e:
            if "not modified" not in str(e):
                raise

    def handle_button(self, token, chat_id, query):
        message = query.get("message") or {}
        if str(message.get("chat", {}).get("id")) != chat_id:
            return
        action, _, rest = str(query.get("data", "")).partition(":")
        if action == "mode":
            self.call(token, "answerCallbackQuery", json={"callback_query_id": query["id"]})
            self.show_modes(token, chat_id, rest, message.get("message_id"))
            return
        if action == "coach_page" and rest.isdecimal():
            self.call(token, "answerCallbackQuery", json={"callback_query_id": query["id"]})
            self.show_coach(token, chat_id, message.get("message_id"), page=int(rest))
            return
        on, _, key = rest.partition(":")
        if action != "coach":
            return
        try:
            apply_suggestion(key, on == "1")
            answer = "Applied: it counts from the next choice of brawler." if on == "1" else "Undone."
        except ValueError:
            answer = "This suggestion is no longer available."
        self.call(token, "answerCallbackQuery", json={"callback_query_id": query["id"], "text": tr(answer)[:200]})
        self.show_coach(token, chat_id, message.get("message_id"), focus=key)

    def send_screenshot(self, token, chat_id):
        window_controller = self.bot.window_controller
        frame = window_controller.get_latest_frame()[0] if window_controller else None
        if frame is None:
            self.send(token, chat_id, Message("No screenshot").add("QuestPilot is not running, so there is no game screen to show."))
            return
        image = BytesIO()
        Image.fromarray(frame).save(image, format="JPEG", quality=90)
        image.seek(0)
        self.call(token, "sendPhoto", timeout=30, files={"photo": ("screenshot.jpg", image, "image/jpeg")},
                  data={"chat_id": chat_id, "caption": tr("Brawl Stars at {time}", time=time.strftime("%H:%M:%S"))})

    def handle(self, token, chat_id, message):
        if str(message.get("chat", {}).get("id")) != chat_id:
            return
        text = str(message.get("text", "")).strip()
        if not text.startswith("/"):
            return
        command = text.split()[0][1:].split("@")[0].lower()
        if command in ("screenshot", "screen"):
            self.send_screenshot(token, chat_id)
        elif command == "coach":
            self.show_coach(token, chat_id)
        elif command == "mode":
            self.show_modes(token, chat_id, text.partition(" ")[2])
        elif command in remote.ACTIONS:
            self.send(token, chat_id, remote.run(self.bot, command, text.partition(" ")[2]))
        else:
            self.send(token, chat_id, self.answer(command))

    def answer(self, command):
        runtime = self.bot.runtime_manager.get_status()
        if command == "quests":
            return quests_message(load_snapshot(), runtime["session_started_at"], quests_wanted())
        if command == "status":
            session = self.bot.data_service.get_match_history_payload()["session_summary"]
            return status_message(runtime, session, load_snapshot(), self.bot.data_service.get_queue_data(), quests_wanted())
        if command == "brawlers":
            return brawlers_message(self.bot.data_service.get_queue_data(), quests_wanted())
        return help_message(COMMANDS)

    def poll(self, token, chat_id):
        locale = chat_language()
        token_changed = self.registered_token != token
        if token_changed or self.registered_language != locale:
            self.call(token, "setMyCommands", json={"commands": [
                {"command": name, "description": tr(description, locale=locale)[:256]} for name, description in COMMANDS.items()]})
            self.registered_language = locale
        if token_changed:
            self.offset = None
            self.registered_token = token
            print("Telegram commands ready.")
            set_telegram(token, self.call)
        updates = self.call(token, "getUpdates", timeout=POLL_SECONDS + 10, json={
            "offset": self.offset, "timeout": POLL_SECONDS, "allowed_updates": ["message", "callback_query"]})
        starting = self.offset is None
        for update in updates:
            self.offset = update["update_id"] + 1
            if starting and time.time() - (update.get("message") or {}).get("date", time.time()) > OLD_COMMAND_SECONDS:
                continue
            if "callback_query" in update:
                self.handle_button(token, chat_id, update["callback_query"])
            else:
                self.handle(token, chat_id, update.get("message") or {})

    def run(self):
        while True:
            token, chat_id = self.credentials()
            if not token or not chat_id:
                time.sleep(RETRY_SECONDS)
                continue
            try:
                self.poll(token, chat_id)
            except RuntimeError as e:
                print(f"Telegram commands: {e}")
                time.sleep(RETRY_SECONDS)
            except Exception as e:
                # Only the type: the text of a requests error holds the URL, and with it the token.
                print(f"Telegram commands: {type(e).__name__}")
                time.sleep(RETRY_SECONDS)

    def start(self):
        threading.Thread(target=self.run, daemon=True, name="pyla-telegram-bot").start()
