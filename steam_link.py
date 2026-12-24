# steam_link.py - finds out which steam account is really yours, by reading it off your discord profile
#
# discord already made you sign in to steam when you connected it, so a verified connection is proof enough.
# you click Connect, say yes on discord, and discord sends your browser to a tiny page the bot runs itself.
# that visit carries a one-time code, and the bot swaps it for your username and connections

import asyncio
import secrets
from typing import NamedTuple

import aiohttp
import discord
from aiohttp import web

from discord_login import DiscordLogin, LoginRefused

STEAM64_OFFSET = 76561197960265728
EXPIRES_AFTER = 10 * 60


class LinkProblem(Exception):
    """Linking stopped. The message is what the member gets told."""


class PendingLink(NamedTuple):
    # someone who clicked Connect and hasn't come back yet
    interaction: discord.Interaction
    verifier: str


class SteamLinker:
    def __init__(self, points, web_url):
        self.points = points
        self.login = DiscordLogin(f"{web_url}/linked", "identify connections")
        self.pending = {}
        # the website serves this one along with its own pages
        self.routes = [web.get("/linked", self.linked_page)]

    async def begin(self, interaction):
        # state is how we know whose visit it is when they come back
        state, verifier = secrets.token_urlsafe(16), secrets.token_urlsafe(32)
        self.pending[state] = PendingLink(interaction, verifier)
        button = discord.ui.View(timeout=None)
        button.add_item(discord.ui.Button(
            label="Connect", url=self.login.authorize_url(interaction.client.application_id, state, verifier)
        ))
        await interaction.response.send_message(
            "Click **Connect** and authorize Gravekeeper on Discord. This message updates when you're done.\n"
            "The bot sees your username and connected accounts, and only saves your Steam ID.\n"
            "If this server logs games automatically, your new games will be posted here too.",
            view=button, ephemeral=True,
        )
        await asyncio.sleep(EXPIRES_AFTER)
        if self.pending.pop(state, None):
            await interaction.edit_original_response(
                content="That link expired. Run /linksteam to get a new one.", view=None
            )

    async def linked_page(self, request):
        # where discord sends the browser afterwards
        pending = self.pending.pop(request.query.get("state"), None)
        if pending is None:
            return web.Response(text="This link is old or was already used. Go back to Discord and run /linksteam again.")
        try:
            await self.link(pending, request.query.get("code"))
            result = "Steam linked. You can log games now with /loggame."
        except LinkProblem as problem:
            result = str(problem)
        except (aiohttp.ClientError, asyncio.TimeoutError) as error:
            print(f"steam link failed: {error!r}")
            result = "Couldn't reach Discord. Run /linksteam to try again."
        await pending.interaction.edit_original_response(content=result, view=None)
        return web.Response(text=f"{result}\n\nYou can close this page and go back to Discord.")

    async def link(self, pending, code):
        if code is None:
            raise LinkProblem("You said no, so nothing was linked.")
        interaction = pending.interaction
        try:
            user, connections = await self.login.read(
                interaction.client.application_id, code, pending.verifier, "/users/@me", "/users/@me/connections"
            )
        except LoginRefused:
            raise LinkProblem("Discord didn't accept that. Run /linksteam to try again.")
        # links can be passed around, so make sure the person who said yes is the one who asked
        if int(user["id"]) != interaction.user.id:
            raise LinkProblem("You authorized with a different Discord account. Switch to this one and try again.")
        account_id = steam_account(connections)
        if account_id is None:
            raise LinkProblem("Your Discord has no Steam connected. Add it in User Settings > Connections, then try again.")
        if not self.points.link_steam(interaction.guild_id, interaction.user.id, account_id):
            raise LinkProblem("You or someone else already linked that. A mod can undo a link with /unlinksteam.")


def steam_account(connections):
    # verified is the part that proves they signed in to steam
    for connection in connections:
        if connection["type"] == "steam" and connection["verified"] and not connection.get("revoked"):
            return int(connection["id"]) - STEAM64_OFFSET
    return None
