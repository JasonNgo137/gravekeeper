# bot.py - the gravekeeper himself. commands live here, the points math is in points.py, game logging is in game_log.py,
# event logging is in event_log.py and event_store.py,
# community goals are in goals.py and goal_store.py,
# the shop is in shop.py and shop_store.py,
# ranks are in ranks.py and rank_ups.py, the /profile card is in profile_card.py,
# the progress bars are in bars.py, the private staff totals are in staff_board.py,
# voice points are in voice.py, the web pages are in website.py, the /help menu is in help_menu.py.
# all of those are in the gravekeeper folder
#
# python3 bot.py   (with the venv on and .env filled in)

import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal, Optional

import discord
from discord import app_commands
from dotenv import load_dotenv

from gravekeeper import event_log
from gravekeeper.bars import ProgressBars
from gravekeeper.deadlock_api import DeadlockApi
from gravekeeper.event_store import EventStore
from gravekeeper.game_log import MAX_AGE, LogGamePanel, open_form
from gravekeeper.goal_store import GoalStore
from gravekeeper.goals import GoalCommands, GoalKeeper
from gravekeeper.help_menu import help_command
from gravekeeper.mod_points import mod_commands
from gravekeeper.points import MESSAGE_POINTS, SHOW_TZ, GameRate, MessageRate, PointsStore, WorkRate, period_start
from gravekeeper.profile_card import profile
from gravekeeper.rank_ups import RankAnnouncer, RankStore, rankchannel
from gravekeeper.shop import RequestButton, ShopItems, shop_command
from gravekeeper.shop_store import ShopStore
from gravekeeper.staff_board import StaffBoard, staffboard
from gravekeeper.steam_link import SteamLinker
from gravekeeper.voice import MINUTES_TO_EARN, VoicePoints
from gravekeeper.website import Website

# railway wipes the bot's own folder on every deploy, so over there the file goes on its volume.
# railway sets this by itself. on a normal computer it's empty and the file sits next to bot.py
DB_PATH = Path(os.getenv("RAILWAY_VOLUME_MOUNT_PATH") or Path(__file__).parent) / "gravekeeper.db"

# how long a new member has to say who invited them
INVITE_WINDOW = timedelta(days=7)


def load_config():
    # grab the secrets from .env and bail early if something's missing
    load_dotenv()
    token = os.getenv("DISCORD_TOKEN", "").strip()
    guild_id = os.getenv("GUILD_ID", "").strip()
    if not token:
        sys.exit("DISCORD_TOKEN is missing, check your .env")
    if not (guild_id.isascii() and guild_id.isdigit()):
        sys.exit("GUILD_ID is missing or isn't a number, check your .env")
    # the website's address, also where /linksteam sends people back to.
    # the default only works on this computer, which is fine for testing
    web_url = os.getenv("WEB_URL", "").strip().rstrip("/") or "http://localhost:8080"
    port = int(os.getenv("PORT") or 8080)
    return token, int(guild_id), web_url, port


class Gravekeeper(discord.Client):
    def __init__(self, guild_id, points, web_url, port):
        # default intents are enough, we count messages but never read what's in them
        super().__init__(intents=discord.Intents.default())
        self.guild = discord.Object(id=guild_id)
        self.tree = app_commands.CommandTree(self)
        self.points = points
        self.events = EventStore(points)
        self.shop = ShopStore(points)
        self.api = DeadlockApi()
        self.steam = SteamLinker(points, web_url)
        self.voice_points = VoicePoints(self)
        self.ranks = RankStore(points)
        self.rank_announcer = RankAnnouncer(self)
        self.bars = ProgressBars(self)
        self.staff_board = StaffBoard(self)
        self.goals = GoalStore(points)
        self.goal_keeper = GoalKeeper(self)
        self.website = Website(self, guild_id, web_url, port)
        self.website.app.add_routes(self.steam.routes)
        for command in (
            ping, leaderboard, messagerate, linksteam, unlinksteam, loggame, gamepanel, gamerate,
            invitedby, inviterate, logevent, eventpanel, editevent, deleteevent, eventrate, gamesfrom,
            voicerate, work, workrate, profile, rankchannel, staffboard, *mod_commands(), shop_command, ShopItems(),
            GoalCommands(), event_log.eventchannel, help_command
        ):
            self.tree.add_command(command)

    async def setup_hook(self):
        try:
            await self.website.start()
        except OSError:
            sys.exit(f"port {self.website.port} is busy. is the bot already running in another window?")
        self.add_view(LogGamePanel())
        self.add_view(event_log.LogEventPanel())
        self.add_dynamic_items(RequestButton)
        # syncing to one server is instant, global sync can be slow
        self.tree.copy_global_to(guild=self.guild)
        try:
            synced = await self.tree.sync(guild=self.guild)
        except discord.Forbidden:
            sys.exit("discord won't let me add commands there. is GUILD_ID right, and is the bot invited to that server?")
        # /help needs these to link to commands
        self.command_ids = {command.name: command.id for command in synced}
        print(f"synced {len(synced)} command(s) to the test server")
        self.bars.start()
        self.voice_points.start()
        self.rank_announcer.start()
        self.goal_keeper.start()
        self.staff_board.start()

    async def close(self):
        self.bars.stop()
        self.voice_points.stop()
        self.rank_announcer.stop()
        self.goal_keeper.stop()
        self.staff_board.stop()
        await self.website.close()
        await self.api.close()
        await super().close()

    async def on_ready(self):
        print(f"{self.user} is on watch, leaderboard at {self.website.web_url}")

    async def on_message(self, message):
        # skip DMs, bots, webhooks, and discord's own "so-and-so joined" messages
        if message.guild is None or message.author.bot or message.webhook_id or message.is_system():
            return
        self.points.count_message(message.guild.id, message.author.id, message.created_at)


@app_commands.command(description="Check if the Gravekeeper is awake")
async def ping(interaction: discord.Interaction):
    ms = round(interaction.client.latency * 1000)
    await interaction.response.send_message(f"The lantern still burns. The Gravekeeper heard you in {ms}ms.")


@app_commands.command(description="See who earned the most XP")
@app_commands.describe(period="This week (default) or this month")
@app_commands.guild_only()
async def leaderboard(interaction: discord.Interaction, period: Literal["week", "month"] = "week"):
    since = period_start(period, interaction.created_at)
    rows = interaction.client.points.leaderboard(interaction.guild_id, since)
    if not rows:
        await interaction.response.send_message(f"No XP earned this {period} yet.")
        return
    lines = [f"Top members this {period}"]
    for place, (user_id, total) in enumerate(rows, start=1):
        lines.append(f"{place}. <@{user_id}>: {total} XP")
    # mentions show up as names, but nobody gets pinged
    await interaction.response.send_message("\n".join(lines), allowed_mentions=discord.AllowedMentions.none())


@app_commands.command(description=f"Set how many messages earn {MESSAGE_POINTS} XP and points (needs Manage Server)")
@app_commands.describe(
    messages=f"Messages needed for {MESSAGE_POINTS} XP and points",
    cooldown="Seconds before the same person's next message counts",
)
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def messagerate(
    interaction: discord.Interaction,
    messages: app_commands.Range[int, 1, 10_000],
    cooldown: app_commands.Range[int, 0, 3600] = MessageRate().cooldown_seconds,
):
    interaction.client.points.set_message_rate(interaction.guild_id, MessageRate(messages, cooldown))
    await interaction.response.send_message(
        f"Messages needed for {MESSAGE_POINTS} XP and points: {messages}. Cooldown: {cooldown} seconds.", ephemeral=True
    )


@app_commands.command(description="Set how much XP and points voice chat earns (needs Manage Server)")
@app_commands.describe(points=f"XP and points for every {MINUTES_TO_EARN} minutes in voice. 0 turns it off")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def voicerate(interaction: discord.Interaction, points: app_commands.Range[int, 0, 1000]):
    interaction.client.points.set_voice_points(interaction.guild_id, points)
    await interaction.response.send_message(
        f"XP and points per {MINUTES_TO_EARN} minutes in voice: {points}." if points else "Voice points are off.",
        ephemeral=True,
    )


@app_commands.command(description="Get a bit of XP and points just for stopping by")
@app_commands.guild_only()
async def work(interaction: discord.Interaction):
    points = interaction.client.points
    if points.work_rate(interaction.guild_id).points == 0:
        await interaction.response.send_message("/work is turned off here.", ephemeral=True)
        return
    amount, ready_at = points.work(interaction.guild_id, interaction.user.id, interaction.created_at)
    # discord shows this as "in 2 hours", in everyone's own time zone
    again = discord.utils.format_dt(ready_at, "R")
    if amount == 0:
        await interaction.response.send_message(f"You can work again {again}.", ephemeral=True)
        return
    await interaction.response.send_message(
        f"You earned {amount} XP and points. You can work again {again}."
    )


@app_commands.command(description="Set what /work pays and how often (needs Manage Server)")
@app_commands.describe(
    points="XP and points each time. 0 turns it off",
    hours="Hours before someone can use it again",
    daily_limit="The most a person can get from it in a day",
)
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def workrate(
    interaction: discord.Interaction,
    points: app_commands.Range[int, 0, 1000],
    hours: app_commands.Range[int, 1, 24] = WorkRate().hours,
    daily_limit: app_commands.Range[int, 1, 10_000] = WorkRate().daily_limit,
):
    interaction.client.points.set_work_rate(interaction.guild_id, WorkRate(points, hours, daily_limit))
    await interaction.response.send_message(
        f"XP and points per /work: {points}, every {hours} hours, up to {daily_limit} a day." if points
        else "/work is off.",
        ephemeral=True,
    )


@app_commands.command(description="Link your Steam so your games can earn XP and points")
@app_commands.guild_only()
async def linksteam(interaction: discord.Interaction):
    if interaction.client.points.linked_account(interaction.guild_id, interaction.user.id) is not None:
        await interaction.response.send_message(
            "You already linked a Steam account. A mod can undo it with /unlinksteam.", ephemeral=True
        )
        return
    await interaction.client.steam.begin(interaction)


@app_commands.command(description="Remove a member's Steam link (needs Manage Server)")
@app_commands.describe(member="Whose link to remove")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def unlinksteam(interaction: discord.Interaction, member: discord.User):
    # mods only, so people can't hop between accounts to collect points
    removed = interaction.client.points.unlink_steam(interaction.guild_id, member.id)
    await interaction.response.send_message(
        f"Unlinked {member.mention}." if removed else f"{member.mention} has no linked account.", ephemeral=True
    )


@app_commands.command(description="Log a Deadlock game for XP and points")
@app_commands.guild_only()
async def loggame(interaction: discord.Interaction):
    await open_form(interaction)


@app_commands.command(description="Post the Log a game button in this channel (needs Manage Server)")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def gamepanel(interaction: discord.Interaction):
    await interaction.response.send_message(
        "Click the button to log a Deadlock game. You need the match ID, and your Steam linked with /linksteam.",
        view=LogGamePanel(),
    )


@app_commands.command(description="Only count games from a date on (needs Manage Server)")
@app_commands.describe(date="Like 2027-01-01, midnight Eastern time. Leave empty to allow any date")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def gamesfrom(interaction: discord.Interaction, date: Optional[str] = None):
    try:
        earliest = datetime.strptime(date.strip(), "%Y-%m-%d").replace(tzinfo=SHOW_TZ) if date else None
    except ValueError:
        await interaction.response.send_message("Type the date as year-month-day, like 2027-01-01.", ephemeral=True)
        return
    interaction.client.points.set_earliest_game(interaction.guild_id, earliest)
    await interaction.response.send_message(
        f"Only games that start after {discord.utils.format_dt(earliest)} count now." if earliest
        else f"Games from any date count, as long as they're under {MAX_AGE.days} days old.",
        ephemeral=True,
    )


@app_commands.command(description="Set how much XP and points a game earns (needs Manage Server)")
@app_commands.describe(normal="XP and points for a normal game", street_brawl="XP and points for a Street Brawl")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def gamerate(
    interaction: discord.Interaction,
    normal: app_commands.Range[int, 1, 1000],
    street_brawl: app_commands.Range[int, 1, 1000],
):
    interaction.client.points.set_game_rate(interaction.guild_id, GameRate(normal, street_brawl))
    await interaction.response.send_message(
        f"XP and points per normal game: {normal}. Per Street Brawl: {street_brawl}.", ephemeral=True
    )


@app_commands.command(description="Log a community event so everyone there gets XP and points (needs Manage Events)")
@app_commands.guild_only()
@app_commands.default_permissions(manage_events=True)
async def logevent(interaction: discord.Interaction):
    await event_log.open_form(interaction)


@app_commands.command(description="Post the Log an event button in this channel (needs Manage Server)")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def eventpanel(interaction: discord.Interaction):
    await interaction.response.send_message(
        "Mods can click the button to log a community event.", view=event_log.LogEventPanel()
    )


@app_commands.command(description="Change a logged event, XP and points included (needs Manage Events)")
@app_commands.rename(code="id")
@app_commands.describe(code="The ID at the bottom of its post")
@app_commands.autocomplete(code=event_log.suggest_events)
@app_commands.guild_only()
@app_commands.default_permissions(manage_events=True)
async def editevent(interaction: discord.Interaction, code: str):
    await event_log.open_edit(interaction, code)


@app_commands.command(description="Delete a logged event and take its XP and points back (needs Manage Events)")
@app_commands.rename(code="id")
@app_commands.describe(code="The ID at the bottom of its post")
@app_commands.autocomplete(code=event_log.suggest_events)
@app_commands.guild_only()
@app_commands.default_permissions(manage_events=True)
async def deleteevent(interaction: discord.Interaction, code: str):
    await event_log.delete_event(interaction, code)


@app_commands.command(description="Set the usual XP and points for an event (needs Manage Server)")
@app_commands.describe(points="XP and points for each person who was there")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def eventrate(interaction: discord.Interaction, points: app_commands.Range[int, 1, 1000]):
    interaction.client.points.set_event_points(interaction.guild_id, points)
    await interaction.response.send_message(f"XP and points per event: {points}.", ephemeral=True)


def invite_problem(points, member, friend, now):
    # the reason this invite can't count, or None if it's all good
    if friend.bot or friend.id == member.id:
        return "Pick the friend who invited you."
    if now - member.joined_at > INVITE_WINDOW or points.was_active_before(member.guild.id, member.id, member.joined_at):
        return f"Only new members can use this, within {INVITE_WINDOW.days} days of joining."
    # also stops two new friends from claiming each other
    if friend.joined_at >= member.joined_at:
        return "They joined after you did, so they can't have invited you."
    return None


@app_commands.command(description="New here? Say who invited you so they get XP and points")
@app_commands.describe(friend="The member who invited you")
@app_commands.guild_only()
async def invitedby(interaction: discord.Interaction, friend: discord.Member):
    points = interaction.client.points
    problem = invite_problem(points, interaction.user, friend, interaction.created_at)
    if problem is None and not points.add_invite(interaction.guild_id, interaction.user.id, friend.id):
        problem = "You already said who invited you."
    if problem:
        await interaction.response.send_message(problem, ephemeral=True)
        return
    await interaction.response.send_message(
        f"Saved. {friend.mention} gets their invite XP and points once you've been active for a bit.", ephemeral=True
    )


@app_commands.command(description="Set how much XP and points an invite earns (needs Manage Server)")
@app_commands.describe(points="XP and points for inviting a friend who becomes active")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def inviterate(interaction: discord.Interaction, points: app_commands.Range[int, 1, 1000]):
    interaction.client.points.set_invite_points(interaction.guild_id, points)
    await interaction.response.send_message(f"XP and points per invited friend: {points}.", ephemeral=True)


def main():
    token, guild_id, web_url, port = load_config()
    points = PointsStore(DB_PATH)
    try:
        Gravekeeper(guild_id, points, web_url, port).run(token)
    except discord.LoginFailure:
        sys.exit("discord didn't accept that token, reset it in the developer portal and update .env")
    finally:
        points.close()


if __name__ == "__main__":
    main()
