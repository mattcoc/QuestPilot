"""Gives the user's own Telegram and Discord bots the name and picture of QuestPilot, once each, so that later changes by the user stay."""
import base64
import json

import requests

from questpilot.utils import resolve_project_path

NAME = "QuestPilot"
SAVED = "bot_profiles.json"


def photo():
    return resolve_project_path("images", "questpilot.jpg").read_bytes()


def saved():
    try:
        return list(json.loads(resolve_project_path(SAVED).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return []


def pending(bot):
    return bot not in saved()


def save(bot):
    resolve_project_path(SAVED).write_text(json.dumps([*saved(), bot]), encoding="utf-8")
    print(f"{bot.split(':')[0].capitalize()} bot: name and picture set to {NAME}.")


def set_telegram(token, call):
    bot = f"telegram:{token.split(':')[0]}"
    if not pending(bot):
        return
    try:
        if call(token, "getMyName").get("name") != NAME:
            call(token, "setMyName", data={"name": NAME})
        call(token, "setMyProfilePhoto", timeout=30, data={"photo": json.dumps({"type": "static", "photo": "attach://file"})},
             files={"file": ("questpilot.jpg", photo(), "image/jpeg")})
        save(bot)
    except Exception as e:
        # Only the type for the others: the text of a requests error holds the URL, and with it the token.
        print(f"Telegram bot: name and picture not set, {e if type(e) is RuntimeError else type(e).__name__}")


async def set_discord(user):
    bot = f"discord:{user.id}"
    if not pending(bot):
        return
    try:
        await user.edit(avatar=photo(), **({} if user.name == NAME else {"username": NAME}))
        save(bot)
    except Exception as e:
        print(f"Discord bot: name and picture not set, {e}")


def set_webhook(url):
    bot = f"webhook:{url.rstrip('/').split('/')[-2]}" if url.count("/") > 3 else None
    if not bot or not pending(bot):
        return
    try:
        response = requests.patch(url, timeout=15, json={"name": NAME, "avatar": f"data:image/jpeg;base64,{base64.b64encode(photo()).decode()}"})
        response.raise_for_status()
        save(bot)
    except Exception as e:
        print(f"Discord webhook: name and picture not set, {type(e).__name__}")
