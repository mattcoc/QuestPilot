# QuestPilot

**A Brawl Stars bot that plays for your quests.** QuestPilot reads the Quests screen, picks the brawler that suits each quest, plays for its goal and starts again until there is nothing left it can do.

It sees the game the way you do, through the screen of an Android emulator, and plays with touch input. It never reads the game's memory and never modifies the client.

![The QuestPilot interface, with sample data](docs/questpilot.png)

> [!WARNING]
> Bots are against the Supercell terms of service: an account that uses one can be banned. QuestPilot is not affiliated with Supercell. Use it at your own risk.

## Features

**Quests**
- Reads titles, progress and XP with text recognition, and changes brawler in the lobby.
- Chooses among the brawlers a quest accepts by their role, public win rates and your own results.
- Updates the progress from the results screen after every match, and opens the quest list only when it needs a check.

**Playing for the goal**
- To win, it goes for the ball, escorts it and targets weak enemies. For damage and defeats it keeps fighting. To heal, it stays with the team.
- Aims ahead of moving enemies, using the speed of each brawler's shots.
- Dodges by looking at every shot coming in and moving where none of them hits.

**Coach**
- Reads your takedowns, deaths, damage and healing after each match and suggests which brawlers to use more or less. You decide whether to apply it.
- Tries small changes to the play style, one at a time and in half of the matches, and keeps one only if it does clearly better after 30 matches each way.
- Never edits code. Turning it off restores the original play style.

**Remote control**
- Telegram and Discord messages when a quest is completed, and commands to follow the bot from your phone.
- A web interface with quests, Brawl Pass progress, live game screen, history, log and settings, in English and Italian.

## What it does not do

It skips quests for a game mode other than the one selected in the lobby, for Ranked, for teams or friends, and those that need the Brawl Pass. The interface lists them with the reason.

## Requirements

- Windows
- [Python 3.11](https://www.python.org/downloads/release/python-3119/)
- An Android emulator with ADB enabled. It has been tested on MuMuPlayer at 1600x900.
- Brawl Stars **in English**
- A GPU is recommended: CUDA on NVIDIA, DirectML on AMD and Intel. It falls back to the CPU.

## Installation

```sh
git clone https://github.com/mattcoc/QuestPilot.git
cd QuestPilot
python -m venv .venv
.venv\Scripts\activate
python setup.py install
```

The setup also downloads the ball detection model from [its author's repository](https://github.com/AngelFireLA/BrawlStarsBotMaking).

## Usage

1. Open Brawl Stars and stay in the lobby, with the game mode you want to play.
2. Start QuestPilot:

   ```sh
   python main.py
   ```

3. In **Settings > Emulator**, find your emulator port.
4. In **Brawlers**, add at least one brawler. It is used when no quest asks for a specific one.
5. Press **Start** on the Quests page.

| Flag | Effect |
| --- | --- |
| *(none)* | Console visible, interface in the QuestPilot window |
| `--no-console` | Hides the console; output goes to `questpilot.log`. Ignored when started from an existing terminal. |
| `--no-webapp` | Opens the interface in the default browser |

## Telegram and Discord

Both are optional. Add your own bot token in **Settings > Notifications**.

| Command | Telegram | Discord | What it does |
| --- | :---: | :---: | --- |
| `/quests` | ✓ | ✓ | Quests to do, with progress and XP |
| `/status` | ✓ | ✓ | What the bot is doing, Brawl Pass and session |
| `/coach` | ✓ | ✓ | Coach suggestions, with buttons to apply or undo them |
| `/screenshot` | ✓ | ✓ | The game right now |
| `/brawlers` | ✓ | ✓ | Your brawler list and its goals |
| `/start`, `/pause`, `/stop` | | ✓ | Control the bot |
| `/restart_brawl_stars` | | ✓ | Close and reopen the game |

Telegram answers only the chat you configured. On Discord, set your user ID too: without it, anyone who can see the bot can use its commands.

> [!CAUTION]
> Tokens are saved in `cfg/webhook_config.toml`. Never commit or share that file once you have filled it in.

## Privacy

Matches, statistics and settings stay on your computer. QuestPilot connects to:

- **PylaAI**: version check, announcements, brawler data and an anonymous daily user count, which you can turn off in the settings.
- **BrawlPick** and **BrawlAPI**: public win rates, attack ratings and shot speeds, read once a week. This can be turned off too.
- **Telegram** and **Discord**: only if you configure them.

## Project structure

| Path | Contents |
| --- | --- |
| `main.py`, `play.py` | Main loop, movement and attacks |
| `quests.py`, `objectives.py` | Reading the quests and choosing the brawler |
| `senses.py` | Ball, projectiles, enemy movement and health bars |
| `coach.py`, `online_stats.py` | Coach and public statistics |
| `playstyles/` | Play styles, editable without touching the bot |
| `webui/`, `static/`, `templates/` | Web interface |
| `telegram_bot.py`, `discord_bot.py`, `messages.py` | Remote control and notifications |

Built with OpenCV, ONNX Runtime, RapidOCR, scrcpy, Flask and pywebview.

## Credits

QuestPilot is a modified version of [PylaAI](https://github.com/PylaAI/PylaAI) v0.8.23 and would not exist without it. It is not made or supported by the PylaAI team, so please do not ask them for help with QuestPilot.

- **PylaAI developers**: ivanyordanovgt (original author), AngelFireLA (main developer), awarzu
- **PylaAI contributors**: Maayan080, simonrejzek, bocchi-the-cat, Ariko842, Nauwk07, aetherwtff, fazelukario, k00shi, mydd7, Elpo55
- **Detection models**: [AngelFireLA](https://github.com/AngelFireLA/BrawlStarsBotMaking)

**Changes from PylaAI**: quest reading and selection, goal-based play, ball play, aiming, dodging, coach, online statistics, new interface and new Telegram and Discord commands.

## License

[CC BY-NC 4.0](LICENSE), the same as PylaAI. You may share and adapt it with credit, but not sell it or make money from it.
