"""Opens the program in dist/QuestPilot-<version>-windows.zip and checks that its window and its interface work."""
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from questpilot import __version__

SECONDS = 180


def get(url, **headers):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
        return response.read()


def main():
    folder = Path(tempfile.mkdtemp())
    with zipfile.ZipFile(ROOT / "dist" / f"QuestPilot-{__version__}-windows.zip") as package:
        package.extractall(folder)
    program = folder / "QuestPilot"
    log = program / "questpilot.log"
    process = subprocess.Popen([str(program / "QuestPilot.exe")], cwd=program)
    text = ""
    try:
        end = time.time() + SECONDS
        while "pywebview desktop window" not in text:
            if process.poll() is not None or time.time() > end:
                sys.exit(f"The program did not open (exit code {process.poll()}).")
            time.sleep(2)
            text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        time.sleep(5)
        url = re.search(r"http://127\.0\.0\.1:\d+", text)[0]
        token = re.search(r'name="ui-token" content="([^"]+)"', get(url).decode())[1]
        data = json.loads(get(f"{url}/api/bootstrap", **{"X-Pyla-UI-Token": token}))
        assert f"Starting QuestPilot {__version__}," in text
        assert data["links"]["discord"]["url"].startswith("https://discord.gg/")
        assert get(f"{url}/static/discord.png").startswith(b"\x89PNG")
        assert process.poll() is None
        print(f"QuestPilot {__version__} opens and its interface answers.")
    finally:
        process.kill()
        print(log.read_text(encoding="utf-8", errors="replace") if log.exists() else "No log.")


if __name__ == "__main__":
    main()
