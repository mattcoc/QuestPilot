import asyncio
import time
from io import BytesIO

from discord import app_commands
import discord
from PIL import Image
from questpilot.chat.bot_profile import set_discord
from questpilot.chat import commands as remote
from questpilot.goals.coach import apply_suggestion, report
from questpilot.chat.messages import COMMANDS, STATES, brawlers_message, coach_page, help_message, mode_label, quests_message, status_message
from questpilot.chat.i18n import tr
from questpilot.goals.game_modes import MODES, NOT_PLAYED, mode_name
from questpilot.goals.quests import load_snapshot, quests_wanted
from questpilot.utils import load_toml_as_dict
from questpilot.device.window_controller import WindowController
TIMEOUT = 300
COMMANDS = {
    **COMMANDS,
    "restart_brawl_stars": "Close and reopen Brawl Stars",
    "help": "This list",
}


class DiscordBot:
    def __init__(self, runtime_manager, data_service):
        self.runtime_manager = runtime_manager
        self.data_service = data_service
        self.window_controller: WindowController = None
        self.started = False
        self.commands_synced = False

        intents = discord.Intents.default()
        intents.message_content = True
        intents.messages = True
        intents.guilds = True
        self.client = discord.Client(intents=intents)
        self.tree = app_commands.CommandTree(self.client)
        self.presence_task = None
        self.register_events()
        self.register_commands()

    def set_window_controller(self, window_controller):
        self.window_controller = window_controller

    @staticmethod
    def _extract_discord_id(value):
        digits = "".join(ch for ch in str(value or "").strip() if ch.isdigit())
        if not digits:
            return None
        try:
            return int(digits)
        except ValueError:
            return None

    def get_authorized_user_id(self):
        config = load_toml_as_dict("cfg/webhook_config.toml", cache=False)
        return self._extract_discord_id(config.get("discord_id", ""))

    def get_configured_guild_id(self):
        guild_id = str(load_toml_as_dict("cfg/webhook_config.toml", cache=False).get("discord_guild_id", "")).strip()
        if not guild_id:
            return None

        try:
            return int(guild_id)
        except ValueError:
            print(f"Invalid discord_guild_id in cfg/webhook_config.toml: {guild_id}")
            return None

    def get_configured_guild(self):
        guild_id = self.get_configured_guild_id()
        if not guild_id:
            return None

        return discord.Object(id=guild_id)

    async def require_authorized_user(self, interaction: discord.Interaction) -> bool:
        authorized_id = self.get_authorized_user_id()
        if authorized_id is None:
            return True

        if interaction.user.id == authorized_id:
            return True

        await interaction.response.send_message(
            tr("Only the owner of this QuestPilot can use its commands."),
            ephemeral=True
        )
        return False

    async def sync_commands(self):
        guild = self.get_configured_guild()
        if guild:
            self.tree.copy_global_to(guild=guild)
            commands = await self.tree.sync(guild=guild)
            return len(commands), "guild"

        commands = await self.tree.sync()
        return len(commands), "global"

    def register_events(self):
        @self.client.event
        async def on_ready():
            print(f"Discord bot logged in as {self.client.user}")
            if not self.commands_synced:
                configured_guild_id = self.get_configured_guild_id()
                if configured_guild_id:
                    guild = discord.Object(id=configured_guild_id)
                    self.tree.copy_global_to(guild=guild)
                    await self.tree.sync(guild=guild)
                    print(f"Discord slash commands synced to guild {configured_guild_id}.")
                else:
                    await self.tree.sync()
                    print("Discord slash commands synced globally.")
                self.commands_synced = True
                await set_discord(self.client.user)
            if self.presence_task is None or self.presence_task.done():
                self.presence_task = asyncio.create_task(self.watch_presence())

    def current_presence(self):
        """What Discord shows under the bot name: the same state as the interface."""
        runtime = self.runtime_manager.get_status()
        state = runtime.get("state") or "idle"
        queue = self.data_service.get_queue_data()
        snapshot = load_snapshot() if quests_wanted() else None
        name = None
        mode = None
        started = runtime.get("session_started_at")
        if snapshot and started and snapshot.get("updated_at", 0) >= started:
            name = snapshot.get("playing")
            mode = snapshot.get("mode")
        elif queue:
            name = queue[0].get("brawler")
        playing = f"{str(name).title()}" + (f" · {mode}" if mode else "") if name else ""
        labels = {
            "running": playing or "Running",
            "pausing": "Pausing after this match",
            "paused": "Paused",
            "waiting": "On a break",
            "stopping": "Stopping",
            "error": "Stopped by an error",
            "idle": "Stopped",
        }
        status = {
            "running": discord.Status.online,
            "pausing": discord.Status.online,
            "paused": discord.Status.idle,
            "waiting": discord.Status.idle,
            "stopping": discord.Status.dnd,
            "error": discord.Status.dnd,
            "idle": discord.Status.idle,
        }.get(state, discord.Status.online)
        kind = discord.ActivityType.playing if state == "running" else discord.ActivityType.watching
        return status, discord.Activity(type=kind, name=tr(labels.get(state, state))[:128])

    async def watch_presence(self):
        last = None
        while not self.client.is_closed():
            try:
                status, activity = self.current_presence()
                current = (status, activity.type, activity.name)
                if current != last:
                    await self.client.change_presence(status=status, activity=activity)
                    last = current
            except Exception as error:
                print(f"Discord status not updated: {type(error).__name__}")
            await asyncio.sleep(5)

    async def reply(self, interaction, message):
        if isinstance(message, str):
            await interaction.response.send_message(tr(message), ephemeral=True)
        else:
            await interaction.response.send_message(embed=discord.Embed.from_dict(message.embed()), ephemeral=True)

    def coach_view(self, page=0, focus=None):
        """The buttons under /coach. Discord lets a private answer be edited for 15 minutes."""
        view = discord.ui.View(timeout=840)
        message, buttons = coach_page(report(), page, focus)

        def add(text, key, on):
            button = discord.ui.Button(label=text[:80], style=discord.ButtonStyle.primary if on else discord.ButtonStyle.secondary)

            async def pressed(interaction):
                if not await self.require_authorized_user(interaction):
                    return
                if on is None:
                    updated = self.coach_view(page=key)
                else:
                    try:
                        apply_suggestion(key, on)
                    except ValueError:
                        await interaction.response.send_message(tr("This suggestion is no longer available."), ephemeral=True)
                        return
                    updated = self.coach_view(focus=key)
                await interaction.response.edit_message(**updated)

            button.callback = pressed
            view.add_item(button)

        for item in buttons:
            add(*item)
        return {"embed": discord.Embed.from_dict(message.embed()), "view": view}

    async def follow(self, interaction, waiting, wanted, text):
        """Tell the user when the state they asked for is reached."""
        user_id = self.get_authorized_user_id()
        mention = f"<@{user_id}> " if user_id else ""
        start_time = time.time()
        while time.time() - start_time < TIMEOUT:
            state = self.runtime_manager.get_status().get("state")
            if state == wanted:
                await interaction.followup.send(mention + tr(text), ephemeral=True)
                return
            if state != waiting:
                await interaction.followup.send(f"{mention}{tr(STATES.get(state, state))}.", ephemeral=True)
                return
            await asyncio.sleep(1)

    def register_commands(self):
        def command(name, description):
            def register(run):
                async def guarded(interaction: discord.Interaction):
                    if await self.require_authorized_user(interaction):
                        await run(interaction)
                self.tree.command(name=name, description=description)(guarded)
                return run
            return register

        @command("quests", COMMANDS["quests"])
        async def quests(interaction):
            await self.reply(interaction, quests_message(load_snapshot(), self.runtime_manager.get_status()["session_started_at"], quests_wanted()))

        @command("status", COMMANDS["status"])
        async def status(interaction):
            session = self.data_service.get_match_history_payload()["session_summary"]
            await self.reply(interaction, status_message(
                self.runtime_manager.get_status(), session, load_snapshot(), self.data_service.get_queue_data(), quests_wanted()))

        @command("coach", COMMANDS["coach"])
        async def coach(interaction):
            await interaction.response.send_message(**self.coach_view(), ephemeral=True)

        @command("screenshot", COMMANDS["screenshot"])
        async def screenshot(interaction):
            frame = self.window_controller.screenshot() if self.window_controller else None
            if frame is None:
                await self.reply(interaction, "QuestPilot is not running, so there is no game screen to show.")
                return
            image = BytesIO()
            Image.fromarray(frame).save(image, format="PNG")
            image.seek(0)
            await interaction.response.send_message(
                tr("Brawl Stars at {time}", time=time.strftime("%H:%M:%S")),
                files=[discord.File(image, filename="screenshot.png")], ephemeral=True)

        @command("brawlers", COMMANDS["brawlers"])
        async def brawlers(interaction):
            await self.reply(interaction, brawlers_message(self.data_service.get_queue_data(), quests_wanted()))

        names = {mode: mode_name(mode) for mode in MODES if mode not in NOT_PLAYED}

        async def act(interaction, name, text=""):
            if not await self.require_authorized_user(interaction):
                return
            await interaction.response.defer(ephemeral=True)
            message = await asyncio.to_thread(remote.run, self, name, text)
            await interaction.followup.send(embed=discord.Embed.from_dict(message.embed()), ephemeral=True)

        @self.tree.command(name="add", description="Add a brawler to the list or change its goal")
        @app_commands.describe(brawler="Name of the brawler", goal="Number to reach", kind="What the number counts")
        @app_commands.choices(kind=[app_commands.Choice(name=name, value=name) for name in ("trophies", "wins", "streak")])
        async def add(interaction: discord.Interaction, brawler: str, goal: int, kind: str = "trophies"):
            await act(interaction, "add", f"{brawler} {goal} {kind}")

        @self.tree.command(name="remove", description=COMMANDS["remove"])
        async def remove(interaction: discord.Interaction, brawler: str):
            await act(interaction, "remove", brawler)

        @self.tree.command(name="sort", description="Put the list in order of trophies")
        async def sort(interaction: discord.Interaction, highest_first: bool = False):
            await act(interaction, "sort", "high" if highest_first else "")

        @self.tree.command(name="pushall", description="Add every brawler you own below a goal")
        async def pushall(interaction: discord.Interaction, goal: int = None):
            await act(interaction, "pushall", goal or "")

        @self.tree.command(name="mode", description="Choose the game mode for trophies")
        @app_commands.describe(choice="Leave it empty to see the current one")
        @app_commands.choices(choice=[app_commands.Choice(name=mode_label(value, names), value=value) for value in ("auto", "lobby", *names)])
        async def mode(interaction: discord.Interaction, choice: str = ""):
            await act(interaction, "mode", choice)

        @self.tree.command(name="history", description=COMMANDS["history"])
        async def history(interaction: discord.Interaction):
            await act(interaction, "history")

        @self.tree.command(name="start", description=COMMANDS["start"])
        async def start(interaction: discord.Interaction):
            await act(interaction, "start")

        @self.tree.command(name="pause", description=COMMANDS["pause"])
        async def pause(interaction: discord.Interaction):
            await act(interaction, "pause")
            await self.follow(interaction, "pausing", "paused", "QuestPilot is paused in the lobby. Use `/start` to go on.")

        @self.tree.command(name="stop", description=COMMANDS["stop"])
        async def stop(interaction: discord.Interaction):
            await act(interaction, "stop")
            await self.follow(interaction, "stopping", "idle", "QuestPilot has stopped.")

        @command("restart_brawl_stars", COMMANDS["restart_brawl_stars"])
        async def restart_brawl_stars(interaction):
            if not self.window_controller or not self.runtime_manager.get_status().get("is_running"):
                await self.reply(interaction, "QuestPilot is not running.")
                return
            await self.reply(interaction, "Restarting Brawl Stars. QuestPilot goes on by itself when the game is back.")
            await asyncio.to_thread(self.window_controller.restart_brawl_stars)

        @command("help", COMMANDS["help"])
        async def help_command(interaction):
            await self.reply(interaction, help_message(COMMANDS))

    def run_bot(self):
        discord_bot_token = str(load_toml_as_dict("cfg/webhook_config.toml").get("discord_bot_token", "")).strip()
        if not discord_bot_token:
            print("Discord bot token is not configured. Skipping Discord bot startup.")
            return
        if self.started:
            return

        self.started = True
        try:
            self.client.run(discord_bot_token)
        finally:
            self.started = False
