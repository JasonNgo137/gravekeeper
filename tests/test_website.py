# test_website.py - opens the website like a stranger, a member and a staff member would
#
# python3 -m unittest

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import parse_qs, urlsplit

import aiohttp
import discord

from gravekeeper.activity import PAGE_SIZE, ActivityLog, ServerStats
from gravekeeper.discord_login import DiscordLogin
from gravekeeper.event_store import EventStore
from gravekeeper.points import POINTS, XP, PointsStore
from gravekeeper.ranks import Rank, load_ranks, progress
from gravekeeper.website import Website

GUILD = 1
ALICE = 10**17 + 1
BOB = 10**17 + 2
MOD = 10**17 + 3
GONE = 10**17 + 4
NAMES = {ALICE: "<script>alice</script>", BOB: "Bob", MOD: "Mod"}
NOW = datetime.now(timezone.utc)


def not_found():
    return discord.NotFound(Mock(status=404, reason="Not Found"), "unknown")


async def fetch_member(user_id):
    if user_id not in NAMES:
        raise not_found()
    return SimpleNamespace(
        display_name=NAMES[user_id], guild_permissions=SimpleNamespace(manage_guild=user_id == MOD)
    )


class WebsiteTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = PointsStore(":memory:")
        self.addCleanup(self.store.close)
        EventStore(self.store)
        guild = SimpleNamespace(fetch_member=fetch_member)
        bot = SimpleNamespace(
            points=self.store, application_id=5, get_guild=lambda guild_id: guild,
            fetch_user=AsyncMock(return_value=SimpleNamespace(display_name="Gone")),
        )
        # port 0 means any free one
        self.site = Website(bot, GUILD, "http://localhost:8080", 0)
        await self.site.start()
        self.addAsyncCleanup(self.site.close)
        self.browser = self.new_browser()

    def new_browser(self):
        # unsafe just means it keeps cookies for 127.0.0.1
        browser = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        self.addAsyncCleanup(browser.close)
        return browser

    async def visit(self, path, browser=None):
        # returns (status, page), or (status, where it sends you) for a redirect
        url = f"http://127.0.0.1:{self.site.runner.addresses[0][1]}{path}"
        async with (browser or self.browser).get(url, allow_redirects=False) as response:
            return response.status, response.headers.get("Location") or await response.text()

    async def log_in(self, user_id, member=ALICE):
        _, discord_page = await self.visit(f"/login?member={member}")
        fields = parse_qs(urlsplit(discord_page).query)
        self.assertEqual(fields["redirect_uri"], ["http://localhost:8080/loggedin"])
        self.assertEqual(fields["scope"], ["identify"])
        with patch.object(DiscordLogin, "read", AsyncMock(return_value=[{"id": str(user_id)}])):
            return await self.visit(f"/loggedin?code=good&state={fields['state'][0]}")

    async def test_leaderboard_is_public_and_names_are_escaped(self):
        self.assertIn("No XP earned", (await self.visit("/"))[1])
        self.store.adjust(XP, GUILD, ALICE, 5, MOD, "test", NOW)
        status, page = await self.visit("/?period=month")
        self.assertEqual(status, 200)
        self.assertIn("&lt;script&gt;alice", page)
        self.assertNotIn("<script>", page)
        self.assertIn(f'href="/members/{ALICE}"', page)

    async def test_logs_are_for_staff_only(self):
        self.store.adjust(XP, GUILD, ALICE, 5, MOD, "secret reason", NOW)
        path = f"/members/{ALICE}/log"
        for expected in (401, 403):
            status, page = await self.visit(path)
            self.assertEqual(status, expected)
            self.assertNotIn("secret reason", page)
            await self.log_in(BOB)

        self.assertEqual(await self.log_in(MOD), (302, path))
        status, page = await self.visit(path)
        self.assertEqual(status, 200)
        self.assertIn("xp changed by Mod: secret reason", page)

    async def test_profile_is_public_but_shows_no_log(self):
        self.store.adjust(XP, GUILD, ALICE, 25, MOD, "secret reason", NOW)
        self.store.adjust(XP, GUILD, ALICE, 4321, MOD, "long ago", NOW - timedelta(days=60))
        with patch("gravekeeper.website.load_ranks", return_value=[Rank("Low", 0), Rank("High", 9999)]):
            status, page = await self.visit(f"/members/{ALICE}")
            front = (await self.visit("/"))[1]
        self.assertEqual(status, 200)
        self.assertIn("Rank: Low", page)
        self.assertIn("XP this week: <strong>25<", page)
        # nothing that gives away the total, 4346
        self.assertNotIn("4,3", page)
        self.assertNotIn("High", page)
        self.assertNotIn("secret reason", page)
        self.assertIn("<td>Low</td>", front)
        self.assertEqual((await self.visit(f"/members/{BOB}"))[0], 404)

    async def test_losing_staff_locks_you_out(self):
        self.store.adjust(XP, GUILD, ALICE, 5, MOD, "test", NOW)
        await self.log_in(MOD)
        with patch.dict(NAMES):
            del NAMES[MOD]
            self.assertEqual((await self.visit(f"/members/{ALICE}/log"))[0], 403)

    async def test_logging_out(self):
        await self.log_in(MOD)
        self.assertEqual(len(self.site.sessions), 1)
        await self.browser.post(f"http://127.0.0.1:{self.site.runner.addresses[0][1]}/logout")
        self.assertEqual(self.site.sessions, {})

    async def test_sessions_expire(self):
        with patch("gravekeeper.website.SESSION_SECONDS", -1):
            await self.log_in(MOD)
        self.assertEqual((await self.visit(f"/members/{ALICE}/log"))[0], 401)

    async def test_only_the_browser_that_started_a_login_can_finish_it(self):
        _, discord_page = await self.visit("/login")
        state = parse_qs(urlsplit(discord_page).query)["state"][0]
        with patch.object(DiscordLogin, "read", AsyncMock(return_value=[{"id": str(MOD)}])):
            for browser, path in (
                (self.new_browser(), f"/loggedin?code=good&state={state}"),
                (self.browser, "/loggedin?code=good&state=guess"),
                (self.browser, "/loggedin?code=good"),
                (self.new_browser(), "/loggedin?code=good&state="),
            ):
                self.assertEqual((await self.visit(path, browser))[0], 400)
        self.assertEqual(self.site.sessions, {})

    async def test_login_only_ever_goes_back_to_this_site(self):
        self.assertEqual(await self.log_in(BOB, member="//evil.example"), (302, "/"))

    async def test_odd_addresses(self):
        await self.log_in(MOD)
        for path in (
            f"/members/{BOB}", f"/members/{BOB}/log", "/members/9999999999999999999",
            "/members/9999999999999999999/log", "/members/abc", "/static/../bot.py",
        ):
            self.assertEqual((await self.visit(path))[0], 404)
        self.store.adjust(XP, GUILD, ALICE, 5, MOD, "test", NOW)
        for page in ("0", "-1", "abc", "999", "9" * 5000):
            status, text = await self.visit(f"/members/{ALICE}/log?page={page}&kind=nope")
            self.assertEqual(status, 200)
            self.assertIn("Page 1 of 1", text)

    async def test_people_who_left_still_have_a_name(self):
        self.store.adjust(XP, GUILD, GONE, 5, MOD, "test", NOW)
        self.assertIn("Gone (not in the server)", (await self.visit("/"))[1])

    async def test_shows_who_logged_their_own_games(self):
        self.store.log_game(GUILD, 777, ALICE, {1: ALICE, 2: BOB}, 3, NOW)
        await self.log_in(MOD)
        self.assertIn("(themselves)", (await self.visit(f"/members/{ALICE}/log?kind=games"))[1])
        page = (await self.visit(f"/members/{BOB}/log"))[1]
        self.assertIn("game 777", page)
        self.assertIn("alice", page)
        self.assertNotIn("(themselves)", page)


class ActivityLogTest(unittest.TestCase):
    def setUp(self):
        self.store = PointsStore(":memory:")
        self.addCleanup(self.store.close)
        EventStore(self.store)
        self.log = ActivityLog(self.store)

    def test_resets_stay_in_the_log_in_order(self):
        self.store.adjust(XP, GUILD, ALICE, 5, MOD, "before", NOW)
        self.store.reset(GUILD, [ALICE], MOD, "cheating", NOW)
        self.store.adjust(XP, GUILD, ALICE, 2, MOD, "after", NOW)
        entries = self.log.entries(GUILD, ALICE)
        self.assertEqual([entry.amount for entry in entries], [2, None, 5])
        self.assertEqual([entry.counts for entry in entries], [1, 1, 0])
        self.assertIn("cheating", entries[1].reason)
        self.assertEqual(self.log.totals(GUILD, ALICE), [("staff XP", 2, 2), ("staff changes", 1, 0)])

    def test_staff_xp_and_points_stay_apart(self):
        self.store.adjust(XP, GUILD, ALICE, 5, MOD, "test", NOW)
        self.store.adjust(POINTS, GUILD, ALICE, 90, MOD, "test", NOW)
        self.assertEqual(self.log.totals(GUILD, ALICE), [("staff points", 1, 90), ("staff XP", 1, 5)])
        self.assertEqual(self.log.earned(GUILD, ALICE, 0), [("staff XP", 1, 5)])

    def test_totals_and_filter(self):
        self.store.add_invite(GUILD, BOB, ALICE)
        self.store.log_game(GUILD, 777, BOB, {1: ALICE, 2: BOB}, 3, NOW)
        for minute in range(15):
            self.store.count_message(GUILD, ALICE, NOW + timedelta(minutes=minute))
        totals = {total.kind: total.points for total in self.log.totals(GUILD, ALICE)}
        self.assertEqual(totals, {"games": 3, "invites": 30, "messages": 10})
        self.assertEqual(sum(totals.values()), self.store.total(GUILD, ALICE))
        self.assertEqual([entry.reason for entry in self.log.entries(GUILD, ALICE, "invites")], [f"invited {BOB}"])

    def test_server_stats(self):
        self.assertEqual(self.log.server_stats(GUILD), ServerStats(0, 0, 0, 0))
        self.store.log_game(GUILD, 777, BOB, {1: ALICE, 2: BOB}, 3, NOW)
        self.store.reset(GUILD, [BOB], MOD, "cheating", NOW)
        # spending everything doesn't take away what was earned
        with self.store.db:
            self.store.spend(GUILD, ALICE, 3, "shop 1", NOW.timestamp())
        self.assertEqual(self.log.server_stats(GUILD), ServerStats(1, 3, 1, 0))

    def test_pages(self):
        for number in range(PAGE_SIZE + 1):
            self.store.adjust(XP, GUILD, ALICE, 1, MOD, str(number), NOW)
        self.assertEqual(len(self.log.entries(GUILD, ALICE)), PAGE_SIZE)
        last, = self.log.entries(GUILD, ALICE, page=2)
        self.assertTrue(last.reason.endswith(": 0"))


class RanksTest(unittest.TestCase):
    def test_progress(self):
        ranks = [Rank("Low", 10), Rank("High", 30)]
        self.assertEqual(progress(ranks, 5), (None, ranks[0], 50, 5))
        self.assertEqual(progress(ranks, 10), (ranks[0], ranks[1], 0, 20))
        self.assertEqual(progress(ranks, 99), (ranks[1], None, 100, 0))
        self.assertEqual(progress([], 99), (None, None, 100, 0))
        self.assertEqual(progress([Rank("Start", 0), Rank("Low", 10)], -5), (("Start", 0), ("Low", 10), 0, 10))

    def test_a_broken_file_means_no_ranks(self):
        with tempfile.TemporaryDirectory() as folder, patch("builtins.print"):
            path = Path(folder, "ranks.json")
            self.assertEqual(load_ranks(path), [])
            for text in ("[{", "[1]", "5", '[{"name": "Low"}]'):
                path.write_text(text)
                self.assertEqual(load_ranks(path), [])
            path.write_text('[{"name": "High", "points": 30}, {"name": "Low", "points": 0}]')
            self.assertEqual([rank.name for rank in load_ranks(path)], ["Low", "High"])


if __name__ == "__main__":
    unittest.main()
