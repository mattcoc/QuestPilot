"""The ball detector is published by its author in another repository, so it is downloaded from there."""
import hashlib
import os
import threading
import urllib.request

BALL_MODEL = "models/gamemodeElements.onnx"
BALL_MODEL_URL = ("https://raw.githubusercontent.com/AngelFireLA/BrawlStarsBotMaking/4adcb5f0e043e8376d55e993c620e12820565229/"
                  "models/gamemode%20elements%20detection/.onnx/PylaGamemodeElementsDetectorV1.onnx")
BALL_MODEL_SHA256 = "d527c6ffe751f1d709df1b0afa74155519c1aa0612abf4926fe400327b76ce47"
_lock = threading.Lock()


def download_ball_model():
    with _lock:
        if os.path.exists(BALL_MODEL):
            return
        print("Downloading the ball detection model...")
        try:
            with urllib.request.urlopen(BALL_MODEL_URL, timeout=60) as response:
                data = response.read()
            if hashlib.sha256(data).hexdigest() != BALL_MODEL_SHA256:
                raise ValueError("the file is not the expected one")
            with open(BALL_MODEL + ".tmp", "wb") as file:
                file.write(data)
            os.replace(BALL_MODEL + ".tmp", BALL_MODEL)
            print("Ball detection model ready.")
        except (OSError, ValueError) as e:
            print(f"Ball model not downloaded ({e}). QuestPilot works without it, but does not play the ball in Brawl Ball.")
