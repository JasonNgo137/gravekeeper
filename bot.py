# bot.py - the gravekeeper himself. commands live here, the points math is in points.py, game logging is in game_log.py
#
# python3 bot.py   (with the venv on and .env filled in)

import os
import sys
from pathlib import Path
from typing import Literal

import discord
from discord import app_commands
from dotenv import load_dotenv

from deadlock_api import ApiError, DeadlockApi
from game_log import LogGamePanel, open_form, parse_account_id
from points import GameRate, MessageRate, PointsStore, period_start

DB_PATH = Path(__file__).with_name("gravekeeper.db")


def load_config():
    # grab the secrets from .env and bail early if something's missing
    load_dotenv()
    token = os.getenv("DISCORD_TOKEN", "").strip()
    guild_id = os.getenv("GUILD_ID", "").strip()
    if not token:
        sys.exit("DISCORD_TOKEN is missing, check your .env")
    if not (guild_id.isascii() and guild_id.isdigit()):
        sys.exit("GUILD_ID is missing or isn't a number, check your .env")
    return token, int(guild_id)


class Gravekeeper(discord.Client):
    def __init__(self, guild_id, points):
        # default intents are enough, we count messages but never read what's in them
        super().__init__(intents=discord.Intents.default())
        self.guild = discord.Object(id=guild_id)
        self.tree = app_commands.CommandTree(self)
        self.points = points
        self.api = DeadlockApi()
        for command in (
            ping, leaderboard, messagerate, linksteam, unlinksteam, loggame, gamepanel, gamerate
        ):
            self.tree.add_command(command)

    async def setup_hook(self):
        self.add_view(LogGamePanel())
        # syncing to one server is instant, global sync can be slow
        self.tree.copy_global_to(guild=self.guild)
        try:
            synced = await self.tree.sync(guild=self.guild)
        except discord.Forbidden:
            sys.exit("discord won't let me add commands there. is GUILD_ID right, and is the bot invited to that server?")
        print(f"synced {len(synced)} command(s) to the test server")

    async def close(self):
        await self.api.close()
        await super().close()

    async def on_ready(self):
        print(f"{self.user} is on watch")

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


@app_commands.command(description="Set how many messages earn a point (needs Manage Server)")
@app_commands.describe(
    messages="Messages needed for 1 point",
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
        f"Messages needed for 1 point: {messages}. Cooldown: {cooldown} seconds.", ephemeral=True
    )


@app_commands.command(description="Link your Steam account so your games can earn points")
@app_commands.describe(account="Your Steam ID, or a profile link that has the number in it")
@app_commands.guild_only()
async def linksteam(interaction: discord.Interaction, account: str):
    account_id = parse_account_id(account)
    if account_id is None:
        await interaction.response.send_message(
            "That doesn't look like a Steam ID. Use the number, or a link like steamcommunity.com/profiles/7656...",
            ephemeral=True,
        )
        return
    await interaction.response.defer(ephemeral=True)
    try:
        name = await interaction.client.api.steam_name(account_id)
    except ApiError:
        await interaction.followup.send("Couldn't check that account right now, try again later.")
        return
    if name is None:
        await interaction.followup.send("Couldn't find a Deadlock player with that Steam ID.")
        return
    if not interaction.client.points.link_steam(interaction.guild_id, interaction.user.id, account_id):
        await interaction.followup.send(
            "Either you already linked an account, or someone else linked that one. A mod can undo a link with /unlinksteam."
        )
        return
    await interaction.followup.send(f"Linked to {discord.utils.escape_markdown(name)}.")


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


def main():
    token, guild_id = load_config()
    points = PointsStore(DB_PATH)
    try:
        Gravekeeper(guild_id, points).run(token)
    except discord.LoginFailure:
        sys.exit("discord didn't accept that token, reset it in the developer portal and update .env")
    finally:
        points.close()


if __name__ == "__main__":
    main()
