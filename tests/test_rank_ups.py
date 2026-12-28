# test_rank_ups.py - ranks people up every way there is and checks who gets announced
#
# python3 -m unittest

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from gravekeeper import rank_ups
from gravekeeper.points import XP, PointsStore
from gravekeeper.rank_ups import RankAnnouncer, RankStore
from gravekeeper.ranks import Rank

GUILD = 1
CHANNEL = 5
ALICE = 10
BOB = 20
MOD = 30
NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)
RANKS = [Rank("Start", 0), Rank("Low", 50), Rank("Mid", 100), Rank("High", 200)]


class RankUpsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.points = PointsStore(":memory:")
        self.addCleanup(self.points.close)
        self.store = RankStore(self.points)

    def give(self, user_id, amount):
        self.points.adjust(XP, GUILD, user_id, amount, MOD, "test", NOW)

    def new_ranks(self):
        return [(rank_up.user_id, rank_up.rank) for rank_up in self.store.take_rank_ups(RANKS)]

    def test_off_until_a_channel_is_picked(self):
        self.give(ALICE, 60)
        self.assertEqual(self.new_ranks(), [])

    def test_ranks_people_already_have_are_not_announced(self):
        self.give(ALICE, 60)
        self.store.set_channel(GUILD, CHANNEL)
        self.assertEqual(self.new_ranks(), [])
        self.give(ALICE, 40)
        self.assertEqual(self.new_ranks(), [(ALICE, "Mid")])
        self.assertEqual(self.new_ranks(), [])

    def test_only_the_highest_rank_and_never_the_first(self):
        self.store.set_channel(GUILD, CHANNEL)
        self.give(ALICE, 250)
        self.give(BOB, 10)
        self.assertEqual(self.new_ranks(), [(ALICE, "High")])

    def test_going_down_and_back_up_is_quiet(self):
        self.store.set_channel(GUILD, CHANNEL)
        self.give(ALICE, 100)
        self.assertEqual(self.new_ranks(), [(ALICE, "Mid")])
        self.give(ALICE, -60)
        self.assertEqual(self.new_ranks(), [])
        self.points.reset(GUILD, [ALICE], MOD, "test", NOW)
        self.give(ALICE, 120)
        self.assertEqual(self.new_ranks(), [])
        self.give(ALICE, 80)
        self.assertEqual(self.new_ranks(), [(ALICE, "High")])

    def test_every_way_of_earning_counts(self):
        self.store.set_channel(GUILD, CHANNEL)
        self.give(ALICE, 49)
        self.give(BOB, 49)
        self.assertEqual(self.new_ranks(), [])
        self.points.work(GUILD, ALICE, NOW)
        self.points.log_game(GUILD, 777, BOB, {1: BOB}, 30, NOW)
        self.assertCountEqual(self.new_ranks(), [(ALICE, "Low"), (BOB, "Low")])

    def test_shopping_changes_nothing(self):
        self.store.set_channel(GUILD, CHANNEL)
        self.give(ALICE, 100)
        self.new_ranks()
        with self.points.db:
            self.points.spend(GUILD, ALICE, 90, "shop 1", NOW.timestamp())
        self.assertEqual(self.new_ranks(), [])
        self.give(ALICE, 5)
        self.assertEqual(self.new_ranks(), [])

    def undo(self, user_id):
        change = self.points.undo_adjust(XP, GUILD, user_id, MOD)
        return self.store.undo(GUILD, user_id, change)

    def post(self, message_id, at=NOW):
        for rank_up in self.store.take_rank_ups(RANKS):
            self.store.save_post(rank_up, SimpleNamespace(id=message_id, created_at=at))

    def test_undoing_a_mistake_forgets_the_rank_and_its_post(self):
        self.store.set_channel(GUILD, CHANNEL)
        self.give(ALICE, 60)
        self.post(1)
        self.give(ALICE, 500)
        self.post(2)
        self.assertEqual(self.undo(ALICE), [(CHANNEL, 2)])
        self.assertEqual(self.new_ranks(), [])
        self.give(ALICE, 40)
        self.assertEqual(self.new_ranks(), [(ALICE, "Mid")])

    def test_undo_leaves_ranks_from_before_the_mistake(self):
        self.store.set_channel(GUILD, CHANNEL)
        self.give(ALICE, 200)
        self.post(1, NOW - timedelta(days=1))
        self.points.reset(GUILD, [ALICE], MOD, "test", NOW)
        self.give(ALICE, 10)
        self.assertEqual(self.undo(ALICE), [])
        self.give(ALICE, 200)
        self.assertEqual(self.new_ranks(), [])

    async def test_undo_deletes_the_post(self):
        self.store.set_channel(GUILD, CHANNEL)
        self.give(ALICE, 60)
        self.post(1)
        message = SimpleNamespace(delete=AsyncMock())
        channel = SimpleNamespace(get_partial_message=Mock(return_value=message))
        client = SimpleNamespace(ranks=self.store, get_partial_messageable=Mock(return_value=channel))
        change = self.points.undo_adjust(XP, GUILD, ALICE, MOD)
        await RankAnnouncer(client).undo(GUILD, ALICE, change)
        channel.get_partial_message.assert_called_once_with(1)
        message.delete.assert_awaited_once()

    def test_turning_it_off_and_on_starts_fresh(self):
        self.store.set_channel(GUILD, CHANNEL)
        self.store.set_channel(GUILD, None)
        self.give(ALICE, 100)
        self.assertEqual(self.new_ranks(), [])
        self.store.set_channel(GUILD, CHANNEL)
        self.assertEqual(self.new_ranks(), [])

    async def test_one_failed_post_does_not_stop_the_rest(self):
        self.store.set_channel(GUILD, CHANNEL)
        self.give(ALICE, 60)
        self.give(BOB, 60)
        problem = discord.Forbidden(Mock(status=403, reason="Forbidden"), "no")
        channel = SimpleNamespace(send=AsyncMock(side_effect=[problem, SimpleNamespace(id=1, created_at=NOW)]))
        client = SimpleNamespace(ranks=self.store, get_partial_messageable=Mock(return_value=channel))
        with patch.object(rank_ups, "load_ranks", return_value=RANKS), patch("builtins.print"):
            await RankAnnouncer(client).announce()
        self.assertEqual(channel.send.await_count, 2)
        self.assertIn("**Low**", channel.send.call_args.args[0])

    async def test_only_checks_when_something_was_earned(self):
        self.store.set_channel(GUILD, CHANNEL)
        channel = SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(id=1, created_at=NOW)))
        client = SimpleNamespace(ranks=self.store, get_partial_messageable=Mock(return_value=channel))
        announcer = RankAnnouncer(client)
        self.give(ALICE, 10)
        with patch.object(rank_ups, "load_ranks", return_value=RANKS) as checked:
            await announcer.announce()
            await announcer.announce()
            self.assertEqual(checked.call_count, 1)
            self.give(ALICE, 60)
            await announcer.announce()
        self.assertEqual(checked.call_count, 2)
        channel.send.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
