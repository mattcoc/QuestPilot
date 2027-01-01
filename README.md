# QuestPilot

**A Brawl Stars bot that plays for your quests.** QuestPilot reads the Quests screen, picks the brawler that suits each quest, plays for its goal and starts again until there is nothing left it can do.

It sees the game the way you do, through the screen of an Android emulator, and plays with touch input. It never reads the game's memory and never modifies the client.

![The QuestPilot interface, with sample data](docs/questpilot.png)

> [!WARNING]
> Bots are against the Supercell terms of service: an account that uses one can be banned. QuestPilot is not affiliated with Supercell. Use it at your own risk.

<p align="center">
  <a href="https://discord.gg/9R7T4YqW3D"><img src="docs/discord.png" width="720" alt="Join the QuestPilot Discord: setup help, bug reports, ideas and new versions"></a>
</p>

## Features

**Quests**
- Reads titles, progress and XP with text recognition, and changes brawler in the lobby.
- Changes game mode in the lobby, going where the open quests are worth the most XP. In Showdown it plays Trio, or Solo when an event closes Trio, and goes back to your mode at the end.
- Chooses among the brawlers a quest accepts by their role, public win rates and your own results.
- Updates the progress from the results screen after every match, going through all its pages, and opens the quest list only when it needs a check.
- When no quest is left, goes on with your list for trophies and looks for new quests every hour, or stops: you choose on the main page.

**Trophies only**
- Picks the game mode by itself, the open one that suits the brawler best, from public win rates and its own results in each mode. You can also choose a mode from the menu on the main page, or with `/mode`: until it opens, the bot stays in the one it is in.
- Choose **Trophies** instead of **Quests** on the main page, even during a match: the bot leaves the quests alone and plays your list, each brawler until its goal: trophies, wins or wins in a row.
- Gives a brawler its own play style, if you choose one, and takes changes to the list while it plays.
- Reads the trophies of the selected brawler in the lobby. With your own key for the official Brawl Stars API it can also fill the list with every brawler below a goal.
- Can move a brawler to the end of your list after a number of losses in a row, and play the next one.
- Selects the brawler again when the lobby shows trophies that are not its own and, if it may change game mode, goes back to a mode it knows when the event changes.

**Playing for the goal**
- To win, it goes for the ball, escorts it and targets weak enemies. For damage and defeats it keeps fighting. To heal, it stays with the team.
- Aims ahead of moving enemies, using the speed of each brawler's shots. An experimental setting lets a small neural network, trained on recorded matches, guess where they are going.
- Dodges by looking at every shot coming in and moving where none of them hits.
- With the ball, shoots at the side of the goal the enemies cover least, or passes to a free teammate further ahead.
- Aims the Super to suit the brawler: turrets in front, healing on the teammate, Piper jumps away from the enemy.
- Walks around ground that hurts and uses healing pads when badly hurt.
- In Showdown, breaks boxes and collects power cubes, looks for its teammates and does not follow one that stands still. It can also stay hidden in the bushes.
- Remembers for a few seconds the enemies that vanished into a bush, and keeps away from them.
- Turns the joystick smoothly instead of making it jump. Dodging and leaving danger stay immediate.
- If you want, sends emotes and spins when no enemy is around.
- Backs off when it is out of ammo, unless the brawler fights up close.
- With ranged brawlers, watches every enemy in a fight, keeps its distance and moves towards teammates when outnumbered. This is new and still being measured: the coach compares it with the simpler movement on your own matches.

**Coach**
- Reads your takedowns, deaths, damage and healing after each match and suggests which brawlers to use more or less. You decide whether to apply it.
- Tries small changes to the play style, one at a time and in half of the matches, and keeps one only if it does clearly better after 30 matches each way, or 60 when it looks promising.
- Never edits code. Turning it off restores the original play style.

**Schedule**
- Plays by itself at the hours and days you choose, or in turns of play and rest. A daily pause, from one time to another, works with any of them. The match in progress is finished before a break.
- During a break it waits in the lobby, closes Brawl Stars or closes MuMuPlayer, and opens it again for the next turn. The PC does not go to sleep meanwhile.

**Remote control**
- Telegram and Discord messages when a quest is completed, a goal is reached or a brawler gains another 100 trophies, and commands to follow the bot and change your list from your phone.
- A web interface with quests, Brawl Pass progress, live game screen, history, log and settings, in English and Italian.

**Recovery**
- Restarts Brawl Stars when it closes, freezes or stays on a reward that does not open, and closes the Android notification panel if it covers the game.
- Restarts MuMuPlayer when it stops answering and connecting again is not enough.
- Restarts Brawl Stars when it stays on the loading screen for two and a half minutes, and MuMuPlayer if it happens again.
- Restarts Brawl Stars when a screen it does not know stays for a minute and a half.
- Reads the screen again before every touch while it opens presents, and gets through the Mega Quests screen.

## What it does not do

It skips quests for Duels, for Ranked, for teams or friends, and those that need the Brawl Pass. The interface lists them with the reason.

## Requirements

- Windows 10 or 11, 64-bit
- An Android emulator with ADB enabled. It has been tested on MuMuPlayer at 1600x900, where an experimental setting reads the picture about 30 ms earlier. A tablet or phone with USB debugging works too, see below.
- Brawl Stars **in English**
- A GPU is recommended. The program uses DirectML, which runs on NVIDIA, AMD and Intel, and falls back to the CPU.

## Installation

1. Download `QuestPilot-<version>-windows.zip` from the [latest release](https://github.com/mattcoc/QuestPilot/releases/latest). You do not need Python.
2. Extract it to a folder you can write to, such as Documents, not Program Files.
3. Open `QuestPilot.exe`. The program is not signed, so Windows may show a warning the first time.

The first start downloads the ball detection model from [its author's repository](https://github.com/AngelFireLA/BrawlStarsBotMaking). It also asks if it may read the processor, graphics card and memory of the PC: if you agree, it tests them for a few seconds and sets where the vision runs, the threads and how often it looks for walls. You can undo it at once, or repeat it from **Settings > Emulator**.

It also shows the **Quick start**: the first steps and where everything is. It appears on the first start and again after an update that changes it, and the **Quick start** button at the top of the window opens it any time.

### Updates

QuestPilot looks for a new release on GitHub when it starts and every six hours, and shows it at the top of the window. To look right away, press **Look for updates** in **Settings > Interface**. Nothing is installed until you press **Update**: it then downloads the release, checks it and opens again. Your settings, brawler list, history and results stay. If you edited a play style that came with QuestPilot, your version is kept next to the new one with "(yours)" in its name.

You can turn the check off in the settings. If an update cannot be completed, the previous version comes back and `update.log` says why.

### From the source

With [Python 3.11](https://www.python.org/downloads/release/python-3119/):

```sh
git clone https://github.com/mattcoc/QuestPilot.git
cd QuestPilot
python -m venv .venv
.venv\Scripts\activate
python setup.py install
python main.py
```

On NVIDIA, the setup can also use CUDA. To update, run `git pull`. `tools/build.py` builds the Windows program. After the setup, `QuestPilot.vbs` opens it without a console.

### Linux preview from source

The browser interface and CPU inference use Python 3.11 on Linux. From the project directory:

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip install --no-deps rapidocr-onnxruntime==1.4.4
.venv/bin/python main.py --headless
```

Open the loopback address printed in the terminal. The Windows setup script and MuMuPlayer integration are specific to Windows. Android capture and touch on Linux still need an end-to-end device test.

### Linux (experimental beta)

The Linux beta is a zip with the source and three scripts. Expect rough edges and report them on the [QuestPilot Discord](https://discord.gg/9R7T4YqW3D).

> [!CAUTION]
> Bots break the Supercell terms of service. Any account you use can be suspended or banned, so do not use one you care about.

**What was tested**: Ubuntu 26.04 inside Windows (WSL2) with an RTX 3070 Ti, in one match on MuMuPlayer (about 46 fps) and one on an Android tablet (about 51 fps). Both were reached through the adb of Windows, with an earlier version than this one.

**What was not tested**: a PC that runs Linux natively, a phone or tablet connected by USB directly to Linux, long sessions, other graphics cards and other distributions.

**What you need**
- An Android phone or tablet with USB debugging. MuMuPlayer does not exist for Linux.
- Python 3.11, not a newer one.
- For good speed, an NVIDIA card with driver 580 or newer (CUDA 13). AMD and Intel cards are not used on Linux: the vision runs on the processor, at about 12 fps on the developer's PC (Core i5-12600KF).
- A few GB of free space for the CUDA libraries, on NVIDIA.

**Installation**, with the commands for Ubuntu:

1. Install the system packages. The last one holds the udev rules that let you use the phone or tablet without being root.

   ```sh
   sudo apt update
   sudo apt install curl unzip libgl1 libglib2.0-0 android-sdk-platform-tools-common
   ```

2. Install Python 3.11. Recent Ubuntu versions do not include it; [uv](https://docs.astral.sh/uv/) can add it without touching the one of the system. Open a new terminal afterwards.

   ```sh
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ~/.local/bin/uv python install 3.11
   ```

3. Extract the zip and run the setup. It is the same command on every PC: with an NVIDIA card it installs the CUDA version of ONNX Runtime and tries it, otherwise the one for the processor. Red lines about "dependency conflicts" are harmless: it worked if it says `SETUP COMPLETED!`.

   ```sh
   bash QuestPilot/install.sh
   ```

4. Start QuestPilot and open the address it prints, usually <http://127.0.0.1:5185>, in a browser on the same PC. Press `Ctrl+C` in the terminal to close it.

   ```sh
   bash QuestPilot/start.sh
   ```

5. Prepare the device as in [On a tablet or phone](#on-a-tablet-or-phone) and choose it in the settings. When you press **Start**, the terminal says `Using GPU (CUDA)` if the card is used.

An `adb` program comes with the setup. If the device is not found, unplug it and connect it again after step 1, check that it is unlocked and that you allowed the PC, and check that your user is in the `plugdev` group (`groups`). To update, run `bash update.sh` from the new zip with your current QuestPilot folder: settings, brawlers and history stay.

## Usage

1. Open Brawl Stars and stay in the lobby. The bot changes game mode for the quests; for trophies it picks the mode too, or plays the one you choose on the main page.
2. Open `QuestPilot.exe`.
3. In **Settings > Emulator**, find your emulator port.
4. In **Brawlers**, add at least one brawler. It is used when no quest asks for a specific one.
5. Choose **Quests** or **Trophies** on the main page and press **Start**.
6. To play only at some hours, set them in **Settings > Schedule** and leave QuestPilot open after pressing **Start**.

Some play styles have options of their own, in **Settings > Play style**. To add options to yours, see [the reference](docs/playstyle_reference.py).

| Flag | Effect |
| --- | --- |
| *(none)* | Interface in the QuestPilot window. The program writes its output to `questpilot.log`; from the source, the console stays visible |
| `--no-console` | From the source, hides the console and writes to `questpilot.log`. Ignored when started from an existing terminal |
| `--no-webapp` | Opens the interface in the default browser |

### On a tablet or phone

The game can run on a real Android device, so the PC only runs the bot. It does not need root.

1. On the device, turn on the developer options and **USB debugging**. Some brands, such as Xiaomi, also need **USB debugging (Security settings)** to accept touches from the PC.
2. Connect it with a USB cable, unlock it and allow the PC.
3. In **Settings > Emulator > Tablet or phone**, press **Find** and choose it.

While the bot plays, the screen is set to 16:9 and stays on; Brawl Stars opens again after the change. Both go back when the bot stops. If the cable comes out first, connect the device again with QuestPilot open, or run `adb shell wm size reset`.

## Telegram and Discord

Both are optional. Add your own bot token in **Settings > Notifications**. The first time, QuestPilot gives your bot its name and picture; if you change them later, they stay yours.

| Command | Telegram | Discord | What it does |
| --- | :---: | :---: | --- |
| `/quests` | ✓ | ✓ | Quests to do, with progress and XP |
| `/status` | ✓ | ✓ | What the bot is doing, Brawl Pass and session |
| `/coach` | ✓ | ✓ | Coach suggestions, with buttons to apply or undo them |
| `/screenshot` | ✓ | ✓ | The game right now |
| `/brawlers` | ✓ | ✓ | Your brawler list and its goals |
| `/add`, `/remove`, `/sort`, `/pushall` | ✓ | ✓ | Change the list, like `/add shelly 750` or `/add shelly 5 streak`. While the bot plays, it counts from the next lobby |
| `/mode` | ✓ | ✓ | Game mode for trophies: buttons on Telegram, a list on Discord, or text like `/mode brawl ball` and `/mode auto` |
| `/history` | ✓ | ✓ | The last matches |
| `/start`, `/pause`, `/stop` | ✓ | ✓ | Control the bot |
| `/restart_brawl_stars` | | ✓ | Close and reopen the game |

Telegram answers only the chat you configured. On Discord, set your user ID too: without it, anyone who can see the bot can use its commands.

> [!CAUTION]
> Tokens and the API key are saved in `cfg/webhook_config.toml`. Never commit or share that file once you have filled it in.

## Privacy

Matches, statistics, settings and what QuestPilot reads about your PC stay on your computer. QuestPilot connects to:

- **GitHub**: looks for new versions, which you can turn off in the settings, and downloads the ball model and the updates you install.
- **PylaAI**: version check, announcements, brawler data and an anonymous daily user count, which you can turn off in the settings.
- **BrawlPick** and **BrawlAPI**: public win rates, attack ratings and shot speeds, read once a week. This can be turned off too.
- **Brawl Stars API**: only if you add your player tag and API key, and only when you press the buttons on the Brawlers page or send `/pushall`.
- **Telegram** and **Discord**: only if you configure them.

## Project structure

```text
main.py            starts everything and runs the main loop
setup.py           installs the requirements
cfg/               settings
images/            pictures the bot looks for on the screen, and brawler portraits
models/            detection models and the learned aim
playstyles/        play styles, editable without touching the bot
docs/              reference of the functions a play style can use
tools/             scripts for developers
questpilot/
  match/           playing: movement, attacks, senses, screens of the game, trophies
  goals/           what to play for: quests, brawler choice, game modes, coach, list
  vision/          running the detection models
  device/          emulator: screen, touch, scrcpy, speed test, settings for the PC, screen size of a tablet
  chat/            Telegram and Discord bots, commands and messages
  webui/           web interface and its window
```

Built with OpenCV, ONNX Runtime, RapidOCR, scrcpy, Flask and pywebview.

## Credits

QuestPilot is a modified version of [PylaAI](https://github.com/PylaAI/PylaAI) v0.8.23 and would not exist without it. It is not made or supported by the PylaAI team, so please do not ask them for help with QuestPilot: ask on the [QuestPilot Discord](https://discord.gg/9R7T4YqW3D).

- **PylaAI developers**: ivanyordanovgt (original author), AngelFireLA (main developer), awarzu
- **PylaAI contributors**: Maayan080, simonrejzek, bocchi-the-cat, Ariko842, Nauwk07, aetherwtff, fazelukario, k00shi, mydd7, Elpo55
- **Detection models**: [AngelFireLA](https://github.com/AngelFireLA/BrawlStarsBotMaking)

**Changes from PylaAI**: quest reading and selection, goal-based play, ball play, aiming, dodging, coach, online statistics, new interface and new Telegram and Discord commands. The Showdown trophy tables, the reading of the Showdown place, the emotes and the play style check come from PylaAI v0.8.24.

## License

[CC BY-NC 4.0](LICENSE), the same as PylaAI. You may share and adapt it with credit, but not sell it or make money from it.

QuestPilot is free and complete. The [Ko-fi](https://ko-fi.com/rubbs3d) link in the interface is an optional way to support the work of its author and unlocks nothing.
