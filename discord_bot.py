import asyncio
import time
from io import BytesIO

from discord import app_commands
import discord
from PIL import Image
from coach import apply_suggestion, report
from messages import COMMANDS, STATES, brawlers_message, coach_buttons, coach_message, help_message, quests_message, status_message
from quests import load_snapshot
from utils import load_toml_as_dict
from window_controller import WindowController
TIMEOUT = 300
COMMANDS = {
    **COMMANDS,
    "brawlers": "Your brawler list and its goals",
    "start": "Start, or go on after a pause",
    "pause": "Finish the match, then wait in the lobby",
    "stop": "Stop the bot",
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
            "Only the owner of this QuestPilot can use its commands.",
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
            if self.commands_synced:
                return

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

    async def reply(self, interaction, message):
        if isinstance(message, str):
            await interaction.response.send_message(message, ephemeral=True)
        else:
            await interaction.response.send_message(embed=discord.Embed.from_dict(message.embed()), ephemeral=True)

    def coach_view(self, current):
        """The buttons under /coach. Discord lets a private answer be edited for 15 minutes."""
        view = discord.ui.View(timeout=840)

        def add(text, key, on):
            button = discord.ui.Button(label=text[:80], style=discord.ButtonStyle.primary if on else discord.ButtonStyle.secondary)

            async def pressed(interaction):
                if not await self.require_authorized_user(interaction):
                    return
                try:
                    apply_suggestion(key, on)
                except ValueError:
                    pass
                updated = report()
                await interaction.response.edit_message(embed=discord.Embed.from_dict(coach_message(updated).embed()), view=self.coach_view(updated))

            button.callback = pressed
            view.add_item(button)

        for item in coach_buttons(current):
            add(*item)
        return view

    async def follow(self, interaction, waiting, wanted, text):
        """Tell the user when the state they asked for is reached."""
        user_id = self.get_authorized_user_id()
        mention = f"<@{user_id}> " if user_id else ""
        start_time = time.time()
        while time.time() - start_time < TIMEOUT:
            state = self.runtime_manager.get_status().get("state")
            if state == wanted:
                await interaction.followup.send(mention + text, ephemeral=True)
                return
            if state != waiting:
                await interaction.followup.send(f"{mention}{STATES.get(state, state)}.", ephemeral=True)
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
            await self.reply(interaction, quests_message(load_snapshot(), self.runtime_manager.get_status()["session_started_at"]))

        @command("status", COMMANDS["status"])
        async def status(interaction):
            session = self.data_service.get_match_history_payload()["session_summary"]
            await self.reply(interaction, status_message(
                self.runtime_manager.get_status(), session, load_snapshot(), self.data_service.get_queue_data()))

        @command("coach", COMMANDS["coach"])
        async def coach(interaction):
            current = report()
            await interaction.response.send_message(embed=discord.Embed.from_dict(coach_message(current).embed()),
                                                    view=self.coach_view(current), ephemeral=True)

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
                time.strftime("Brawl Stars at %H:%M:%S"), files=[discord.File(image, filename="screenshot.png")], ephemeral=True)

        @command("brawlers", COMMANDS["brawlers"])
        async def brawlers(interaction):
            await self.reply(interaction, brawlers_message(self.data_service.get_queue_data()))

        @command("start", COMMANDS["start"])
        async def start(interaction):
            result = self.runtime_manager.start_current_queue(self)
            if result.get("ok"):
                text = "QuestPilot started. It reads the quests at the first lobby: use `/quests` in a minute."
                await self.reply(interaction, result["message"] if "resumed" in result["message"] else text)
            elif result.get("code") == "EMPTY_QUEUE":
                await self.reply(interaction, "Your brawler list is empty: add at least one in the interface, then start.")
            else:
                await self.reply(interaction, result.get("message", "QuestPilot could not start."))

        @command("pause", COMMANDS["pause"])
        async def pause(interaction):
            state = self.runtime_manager.get_status().get("state")
            if state != "running":
                await self.reply(interaction, f"{STATES.get(state, state)}.")
                return
            self.runtime_manager.pause()
            await self.reply(interaction, "The match in progress is finished first, then QuestPilot waits in the lobby.")
            await self.follow(interaction, "pausing", "paused", "QuestPilot is paused in the lobby. Use `/start` to go on.")

        @command("stop", COMMANDS["stop"])
        async def stop(interaction):
            state = self.runtime_manager.get_status().get("state")
            if state not in ("running", "paused"):
                await self.reply(interaction, f"{STATES.get(state, state)}.")
                return
            self.runtime_manager.stop()
            await self.reply(interaction, "QuestPilot is stopping.")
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
