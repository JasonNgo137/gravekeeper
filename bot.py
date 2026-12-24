# bot.py - the gravekeeper himself. commands live here, the points math is in points.py, game logging is in game_log.py,
# finding games by itself is in auto_log.py, event logging is in event_log.py and event_store.py,
# voice points are in voice.py, the web pages are in website.py, the /help menu is in help_menu.py
#
# python3 bot.py   (with the venv on and .env filled in)

import os
import sys
from datetime import timedelta
from pathlib import Path
from typing import Literal, Optional

import discord
from discord import app_commands
from dotenv import load_dotenv

import event_log
from auto_log import CHECK_EVERY, AutoLogger
from deadlock_api import DeadlockApi
from event_store import EventStore
from game_log import LogGamePanel, open_form
from help_menu import help_command
from mod_points import ModPoints
from points import MESSAGE_POINTS, GameRate, MessageRate, PointsStore, period_start
from steam_link import SteamLinker
from voice import MINUTES_TO_EARN, VoicePoints
from website import Website

DB_PATH = Path(__file__).with_name("gravekeeper.db")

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
        self.api = DeadlockApi()
        self.steam = SteamLinker(points, web_url)
        self.auto_logger = AutoLogger(self)
        self.voice_points = VoicePoints(self)
        self.website = Website(self, guild_id, web_url, port)
        self.website.app.add_routes(self.steam.routes)
        for command in (
            ping, leaderboard, messagerate, linksteam, unlinksteam, loggame, gamepanel, gamerate,
            invitedby, inviterate, logevent, eventpanel, editevent, deleteevent, eventrate, autolog,
            voicerate, ModPoints(), help_command
        ):
            self.tree.add_command(command)

    async def setup_hook(self):
        try:
            await self.website.start()
        except OSError:
            sys.exit(f"port {self.website.port} is busy. is the bot already running in another window?")
        self.add_view(LogGamePanel())
        self.add_view(event_log.LogEventPanel())
        # syncing to one server is instant, global sync can be slow
        self.tree.copy_global_to(guild=self.guild)
        try:
            synced = await self.tree.sync(guild=self.guild)
        except discord.Forbidden:
            sys.exit("discord won't let me add commands there. is GUILD_ID right, and is the bot invited to that server?")
        # /help needs these to link to commands
        self.command_ids = {command.name: command.id for command in synced}
        print(f"synced {len(synced)} command(s) to the test server")
        self.auto_logger.start()
        self.voice_points.start()

    async def close(self):
        self.auto_logger.stop()
        self.voice_points.stop()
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


@app_commands.command(description="See who earned the most points")
@app_commands.describe(period="This week (default) or this month")
@app_commands.guild_only()
async def leaderboard(interaction: discord.Interaction, period: Literal["week", "month"] = "week"):
    since = period_start(period, interaction.created_at)
    rows = interaction.client.points.leaderboard(interaction.guild_id, since)
    if not rows:
        await interaction.response.send_message(f"No points earned this {period} yet.")
        return
    lines = [f"Top members this {period}"]
    for place, (user_id, total) in enumerate(rows, start=1):
        lines.append(f"{place}. <@{user_id}>: {total} {'point' if total == 1 else 'points'}")
    # mentions show up as names, but nobody gets pinged
    await interaction.response.send_message("\n".join(lines), allowed_mentions=discord.AllowedMentions.none())


@app_commands.command(description=f"Set how many messages earn {MESSAGE_POINTS} points (needs Manage Server)")
@app_commands.describe(
    messages=f"Messages needed for {MESSAGE_POINTS} points",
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
        f"Messages needed for {MESSAGE_POINTS} points: {messages}. Cooldown: {cooldown} seconds.", ephemeral=True
    )


@app_commands.command(description="Set how many points voice chat earns (needs Manage Server)")
@app_commands.describe(points=f"Points for every {MINUTES_TO_EARN} minutes in voice. 0 turns it off")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def voicerate(interaction: discord.Interaction, points: app_commands.Range[int, 0, 1000]):
    interaction.client.points.set_voice_points(interaction.guild_id, points)
    await interaction.response.send_message(
        f"Points per {MINUTES_TO_EARN} minutes in voice: {points}." if points else "Voice points are off.",
        ephemeral=True,
    )


@app_commands.command(description="Link your Steam so your games can earn points")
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


@app_commands.command(description="Log a Deadlock game for points")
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


@app_commands.command(description="Log linked members' games automatically (needs Manage Server)")
@app_commands.describe(channel="Where to post them. Leave empty to turn it off")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def autolog(interaction: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    if channel:
        allowed = channel.permissions_for(interaction.guild.me)
        if not (allowed.view_channel and allowed.send_messages):
            await interaction.response.send_message(f"I'm not allowed to post in {channel.mention}.", ephemeral=True)
            return
    interaction.client.points.set_auto_log(
        interaction.guild_id, channel.id if channel else None, interaction.created_at
    )
    await interaction.response.send_message(
        f"New games from linked members will be posted in {channel.mention}. I check every {CHECK_EVERY} minutes, "
        "but a game can take hours to show up. Anyone in a hurry can use /loggame."
        if channel else "Automatic game logging is off.",
        ephemeral=True,
    )


@app_commands.command(description="Set how many points a game earns (needs Manage Server)")
@app_commands.describe(normal="Points for a normal game", street_brawl="Points for a Street Brawl")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def gamerate(
    interaction: discord.Interaction,
    normal: app_commands.Range[int, 1, 1000],
    street_brawl: app_commands.Range[int, 1, 1000],
):
    interaction.client.points.set_game_rate(interaction.guild_id, GameRate(normal, street_brawl))
    await interaction.response.send_message(
        f"Points per normal game: {normal}. Points per Street Brawl: {street_brawl}.", ephemeral=True
    )


@app_commands.command(description="Log a community event so everyone there gets points (needs Manage Events)")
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


@app_commands.command(description="Change a logged event, points included (needs Manage Events)")
@app_commands.describe(event_id="The number at the bottom of the event's post")
@app_commands.guild_only()
@app_commands.default_permissions(manage_events=True)
async def editevent(interaction: discord.Interaction, event_id: app_commands.Range[int, 1]):
    await event_log.open_edit(interaction, event_id)


@app_commands.command(description="Delete a logged event and take its points back (needs Manage Events)")
@app_commands.describe(event_id="The number at the bottom of the event's post")
@app_commands.guild_only()
@app_commands.default_permissions(manage_events=True)
async def deleteevent(interaction: discord.Interaction, event_id: app_commands.Range[int, 1]):
    await event_log.delete_event(interaction, event_id)


@app_commands.command(description="Set how many points an event earns (needs Manage Server)")
@app_commands.describe(points="Points for each person who was there")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def eventrate(interaction: discord.Interaction, points: app_commands.Range[int, 1, 1000]):
    interaction.client.points.set_event_points(interaction.guild_id, points)
    await interaction.response.send_message(f"Points per event: {points}.", ephemeral=True)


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


@app_commands.command(description="New here? Say who invited you so they get points")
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
        f"Saved. {friend.mention} gets their invite points the next time you earn a point.", ephemeral=True
    )


@app_commands.command(description="Set how many points an invite earns (needs Manage Server)")
@app_commands.describe(points="Points for inviting a friend who becomes active")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def inviterate(interaction: discord.Interaction, points: app_commands.Range[int, 1, 1000]):
    interaction.client.points.set_invite_points(interaction.guild_id, points)
    await interaction.response.send_message(f"Points per invited friend: {points}.", ephemeral=True)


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
