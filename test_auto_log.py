# test_auto_log.py - checks which games the bot picks up by itself, no discord or internet needed
#
# python3 -m unittest

import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from auto_log import AutoLogger
from deadlock_api import ApiError
from game_log import AUTO
from points import PointsStore
from test_game_log import ALICE, BOB, GUILD, NOW, make_match

CHANNEL = 5
YESTERDAY = NOW - timedelta(days=1)


class AutoLogTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = PointsStore(":memory:")
        self.addCleanup(self.store.close)
        self.store.set_auto_log(GUILD, CHANNEL, YESTERDAY)
        self.store.link_steam(GUILD, ALICE, 1, YESTERDAY)
        self.store.link_steam(GUILD, BOB, 7, YESTERDAY)
        self.api = SimpleNamespace(
            recent_matches=AsyncMock(return_value=[555]), match=AsyncMock(return_value=make_match()),
            hero_names=AsyncMock(return_value={1: "Infernus"}),
        )
        self.channel = SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(id=99)))
        self.logger = AutoLogger(SimpleNamespace(
            points=self.store, api=self.api, get_partial_messageable=lambda channel_id, guild_id: self.channel
        ))

    def totals(self):
        return dict(self.store.leaderboard(GUILD, NOW - timedelta(days=1)))

    async def test_posts_and_pays_a_new_game_once(self):
        await self.logger.check_all(NOW)
        await self.logger.check_all(NOW)
        self.channel.send.assert_called_once()
        post = self.channel.send.call_args.args[0]
        self.assertIn("<@10> lost as Infernus 5/2/7", post)
        self.assertIn("<@20> won as Infernus 5/2/7", post)
        self.assertEqual(self.totals(), {ALICE: 30, BOB: 30})
        self.assertEqual(self.store.game(GUILD, 555)[0], AUTO)
        self.assertEqual(self.store.game(GUILD, 555).message_id, 99)

    async def test_skips_games_someone_already_logged(self):
        self.store.log_game(GUILD, 555, ALICE, {1: ALICE, 7: BOB}, 3, NOW)
        await self.logger.check_all(NOW)
        self.channel.send.assert_not_called()
        self.assertEqual(self.totals(), {ALICE: 3, BOB: 3})

    async def test_skips_games_from_before_anyone_linked(self):
        for user_id, account_id in ((ALICE, 1), (BOB, 7)):
            self.store.unlink_steam(GUILD, user_id)
            self.store.link_steam(GUILD, user_id, account_id, NOW)
        await self.logger.check_all(NOW)
        await self.logger.check_all(NOW)
        self.channel.send.assert_not_called()
        # and it doesn't keep looking it up
        self.api.match.assert_called_once()

    async def test_only_looks_since_it_was_turned_on_and_a_week_back(self):
        await self.logger.check_all(NOW)
        self.assertEqual(self.api.recent_matches.call_args.args, ([1, 7], YESTERDAY))
        self.store.set_auto_log(GUILD, CHANNEL, NOW - timedelta(days=30))
        await self.logger.check_all(NOW)
        self.assertEqual(self.api.recent_matches.call_args.args[1], NOW - timedelta(days=7))

    async def test_off_means_off(self):
        self.store.set_auto_log(GUILD, None, NOW)
        await self.logger.check_all(NOW)
        self.api.recent_matches.assert_not_called()

    async def test_still_pays_if_it_cant_post(self):
        self.channel.send.side_effect = discord.HTTPException(SimpleNamespace(status=403, reason="Forbidden"), "no")
        with patch("builtins.print"):
            await self.logger.check_all(NOW)
        self.assertEqual(self.totals(), {ALICE: 30, BOB: 30})
        self.assertIsNone(self.store.game(GUILD, 555).message_id)

    async def test_a_broken_api_doesnt_stop_later_checks(self):
        self.api.recent_matches.side_effect = ApiError("down")
        with patch("builtins.print"):
            await self.logger.check_all(NOW)
        self.api.recent_matches.side_effect = None
        await self.logger.check_all(NOW)
        self.channel.send.assert_called_once()


if __name__ == "__main__":
    unittest.main()
