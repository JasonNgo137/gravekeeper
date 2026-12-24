# test_points.py - checks the points math without needing discord
#
# python3 -m unittest

import unittest
from datetime import datetime, timedelta, timezone

from points import SHOW_TZ, GameRate, MessageRate, PointsStore, period_start

GUILD = 1
ALICE = 10
BOB = 20
START = datetime(2026, 12, 23, 21, 0, tzinfo=timezone.utc)
LONG_AGO = START - timedelta(days=365)


class PointsStoreTest(unittest.TestCase):
    def setUp(self):
        self.store = PointsStore(":memory:")
        self.addCleanup(self.store.close)

    def send(self, user_id, count, start=START, gap=60, guild_id=GUILD):
        # fake a run of messages, returns how many points they earned
        return sum(
            self.store.count_message(guild_id, user_id, start + timedelta(seconds=gap * i))
            for i in range(count)
        )

    def test_default_is_15_messages_for_a_point(self):
        self.assertEqual(self.send(ALICE, 14), 0)
        self.assertEqual(self.send(ALICE, 1, START + timedelta(hours=3)), 1)

    def test_spam_inside_the_cooldown_doesnt_count(self):
        self.store.set_message_rate(GUILD, MessageRate(2, 60))
        self.assertEqual(self.send(ALICE, 60, gap=1), 0)
        self.assertEqual(self.send(ALICE, 1, START + timedelta(seconds=60)), 1)

    def test_lowering_the_rate_pays_one_point_not_a_pile(self):
        self.send(ALICE, 14)
        self.store.set_message_rate(GUILD, MessageRate(1, 0))
        self.send(ALICE, 1, START + timedelta(hours=3))
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [(ALICE, 1)])

    def test_leaderboard_order_ties_and_limit(self):
        self.store.set_message_rate(GUILD, MessageRate(1, 0))
        self.send(BOB, 2)
        self.send(ALICE, 2)
        self.send(30, 3)
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [(30, 3), (BOB, 2), (ALICE, 2)])
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO, limit=1), [(30, 3)])

    def test_leaderboard_skips_points_from_before_the_period(self):
        self.store.set_message_rate(GUILD, MessageRate(1, 0))
        self.send(ALICE, 1, START - timedelta(days=7))
        self.send(BOB, 1)
        self.assertEqual(self.store.leaderboard(GUILD, period_start("week", START)), [(BOB, 1)])

    def test_servers_dont_share_points_or_rates(self):
        self.store.set_message_rate(GUILD, MessageRate(1, 0))
        self.assertEqual(self.send(ALICE, 1), 1)
        self.assertEqual(self.send(ALICE, 1, guild_id=2), 0)
        self.assertEqual(self.store.leaderboard(2, LONG_AGO), [])

    def test_a_match_only_pays_once_per_server(self):
        self.assertTrue(self.store.log_game(GUILD, 555, ALICE, [ALICE, BOB], 3, START))
        self.assertFalse(self.store.log_game(GUILD, 555, BOB, [ALICE, BOB], 3, START))
        self.assertTrue(self.store.log_game(2, 555, ALICE, [ALICE], 3, START))
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [(ALICE, 3), (BOB, 3)])

    def test_steam_links_are_one_to_one_until_unlinked(self):
        self.assertTrue(self.store.link_steam(GUILD, ALICE, 111))
        self.assertFalse(self.store.link_steam(GUILD, ALICE, 222))
        self.assertFalse(self.store.link_steam(GUILD, BOB, 111))
        self.assertEqual(self.store.linked_members(GUILD, [111, 222]), {111: ALICE})
        self.assertTrue(self.store.unlink_steam(GUILD, ALICE))
        self.assertFalse(self.store.unlink_steam(GUILD, ALICE))
        self.assertTrue(self.store.link_steam(GUILD, BOB, 111))

    def test_game_rate_defaults_and_changes(self):
        self.assertEqual(self.store.game_rate(GUILD), (3, 1))
        self.store.set_game_rate(GUILD, GameRate(5, 2))
        self.assertEqual(self.store.game_rate(GUILD), (5, 2))


class PeriodStartTest(unittest.TestCase):
    def test_week_starts_monday_and_month_on_the_first(self):
        self.assertEqual(period_start("week", START), datetime(2026, 12, 21, tzinfo=SHOW_TZ))
        self.assertEqual(period_start("month", START), datetime(2026, 12, 1, tzinfo=SHOW_TZ))

    def test_uses_eastern_time_not_utc(self):
        # 3am monday in utc is still sunday night eastern
        sunday_night = datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc)
        self.assertEqual(period_start("week", sunday_night), datetime(2026, 12, 14, tzinfo=SHOW_TZ))


if __name__ == "__main__":
    unittest.main()
