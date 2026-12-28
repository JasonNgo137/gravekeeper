# test_steam_link.py - runs /linksteam against a pretend discord and tries to link accounts that shouldn't work
#
# python3 -m unittest

import asyncio
import base64
import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import aiohttp
from aiohttp import web

from gravekeeper import discord_login
from gravekeeper import steam_link
from gravekeeper.points import PointsStore

GUILD = 1
ALICE = 10
BOB = 20
ACCOUNT = 1871021649
STEAM = {"type": "steam", "id": str(ACCOUNT + steam_link.STEAM64_OFFSET), "verified": True}


def port_of(runner):
    return runner.addresses[0][1]


class LinkSteamTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = PointsStore(":memory:")
        self.addCleanup(self.store.close)
        self.signed_in_as = ALICE
        self.connections = [STEAM]
        self.challenge = None

        app = web.Application()
        app.router.add_post("/oauth2/token", self.token)
        app.router.add_get("/users/@me", self.user)
        app.router.add_get("/users/@me/connections", self.user_connections)
        pretend_discord = web.AppRunner(app)
        await pretend_discord.setup()
        self.addAsyncCleanup(pretend_discord.cleanup)
        await web.TCPSite(pretend_discord, "127.0.0.1", 0).start()
        patcher = patch.object(discord_login, "API", f"http://127.0.0.1:{port_of(pretend_discord)}")
        patcher.start()
        self.addCleanup(patcher.stop)

        self.linker = steam_link.SteamLinker(self.store, "http://localhost:8080")
        app = web.Application()
        app.add_routes(self.linker.routes)
        self.site = web.AppRunner(app)
        await self.site.setup()
        self.addAsyncCleanup(self.site.cleanup)
        # port 0 means any free one
        await web.TCPSite(self.site, "127.0.0.1", 0).start()

    async def token(self, request):
        form = await request.post()
        digest = hashlib.sha256(form["code_verifier"].encode()).digest()
        right_verifier = base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == self.challenge
        if form["code"] != "good" or not right_verifier:
            return web.json_response({"error": "invalid_grant"}, status=400)
        return web.json_response({"access_token": "token"})

    async def user(self, request):
        return web.json_response({"id": str(self.signed_in_as)})

    async def user_connections(self, request):
        return web.json_response(self.connections)

    async def click_connect(self, user_id=ALICE):
        # runs /linksteam, returns the interaction and what discord would send back
        interaction = SimpleNamespace(
            client=SimpleNamespace(application_id=10**19), guild_id=GUILD, user=SimpleNamespace(id=user_id),
            response=AsyncMock(), edit_original_response=AsyncMock(),
        )
        waiting = asyncio.ensure_future(self.linker.begin(interaction))
        self.addCleanup(waiting.cancel)
        await asyncio.sleep(0)
        url = interaction.response.send_message.call_args.kwargs["view"].children[0].url
        # discord caps button links at 512 characters
        self.assertLessEqual(len(url), 512)
        fields = parse_qs(urlsplit(url).query)
        self.assertEqual(fields["redirect_uri"], ["http://localhost:8080/linked"])
        self.challenge = fields["code_challenge"][0]
        return interaction, fields["state"][0]

    async def visit(self, **query):
        # opens the bot's page and returns what it says
        url = f"http://127.0.0.1:{port_of(self.site)}/linked"
        async with aiohttp.ClientSession() as session, session.get(url, params=query) as response:
            return await response.text()

    async def link(self, user_id=ALICE, **query):
        interaction, state = await self.click_connect(user_id)
        page = await self.visit(state=state, **(query or {"code": "good"}))
        message = interaction.edit_original_response.call_args.kwargs["content"]
        self.assertIn(message, page)
        return message

    async def test_links_after_they_say_yes(self):
        self.assertIn("Steam linked", await self.link())
        self.assertEqual(self.store.linked_account(GUILD, ALICE), ACCOUNT)

    async def test_nothing_gets_linked_without_proof(self):
        self.assertIn("said no", await self.link(error="access_denied"))
        with patch("builtins.print"):
            self.assertIn("didn't accept", await self.link(code="made-up"))
        self.signed_in_as = BOB
        self.assertIn("different Discord", await self.link())
        self.signed_in_as = ALICE
        for connections in ([], [{**STEAM, "verified": False}], [{**STEAM, "revoked": True}], [{**STEAM, "type": "xbox"}]):
            self.connections = connections
            self.assertIn("no Steam", await self.link())
        self.assertIsNone(self.store.linked_account(GUILD, ALICE))

    async def test_a_link_works_once_and_strangers_get_nowhere(self):
        _, state = await self.click_connect()
        self.assertIn("old or was already used", await self.visit(state="guess", code="good"))
        self.assertIn("Steam linked", await self.visit(state=state, code="good"))
        self.assertIn("old or was already used", await self.visit(state=state, code="good"))

    async def test_links_expire(self):
        with patch.object(steam_link, "EXPIRES_AFTER", 0.01):
            interaction, state = await self.click_connect()
            await asyncio.sleep(0.05)
        self.assertIn("expired", interaction.edit_original_response.call_args.kwargs["content"])
        self.assertIn("old or was already used", await self.visit(state=state, code="good"))

    async def test_an_account_can_only_be_linked_once(self):
        await self.link()
        self.signed_in_as = BOB
        self.assertIn("already linked", await self.link(BOB))


if __name__ == "__main__":
    unittest.main()
