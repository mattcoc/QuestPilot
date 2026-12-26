import re

import requests

from questpilot.utils import normalize_brawler_filename

URL = "https://api.brawlstars.com/v1/players/%23{tag}"
ERRORS = {
    403: "Brawl Stars refused the API key. Each key works only from the internet address it was made for: create a new one at developer.brawlstars.com.",
    404: "No player has this tag. Use the tag under your name in the game, not your Supercell ID.",
    429: "Too many requests to the Brawl Stars API. Try again in a minute.",
    503: "The Brawl Stars API is under maintenance. Try again later.",
}


def player_brawlers(tag, key):
    """{normalised name: (trophies, win streak or None)} of every brawler the player owns."""
    tag = str(tag or "").strip().upper().lstrip("#").replace("O", "0")
    key = str(key or "").strip()
    if not tag or not key:
        raise ValueError("Add your player tag and API key in Settings, Brawl Stars account.")
    if not re.fullmatch(r"[0289PYLQGRJCUV]{3,15}", tag):
        raise ValueError(ERRORS[404])
    if not re.fullmatch(r"[\w.-]+", key, re.ASCII):
        raise ValueError(ERRORS[403])
    try:
        response = requests.get(URL.format(tag=tag), headers={"Authorization": f"Bearer {key}"}, timeout=10, allow_redirects=False)
        if response.status_code != 200:
            raise ValueError(ERRORS.get(response.status_code, "The Brawl Stars API is not answering. Try again later."))
        return {normalize_brawler_filename(b["name"]): (int(b["trophies"]), b.get("currentWinStreak")) for b in response.json()["brawlers"]}
    except (requests.RequestException, KeyError, TypeError):
        raise ValueError("The Brawl Stars API is not answering. Try again later.") from None
