# test_points.py - checks the points math without needing discord
#
# python3 -m unittest

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gravekeeper.points import (
    FIRST_MESSAGES, MAX_VOICE_PAYOUTS_A_DAY, POINTS, SHOW_TZ, XP, GameRate, MessageRate, PointsStore, WorkRate,
    period_start,
)

GUILD = 1
ALICE = 10
BOB = 20
MOD = 99
START = datetime(2026, 12, 23, 21, 0, tzinfo=timezone.utc)
LONG_AGO = START - timedelta(days=365)


class PointsStoreTest(unittest.TestCase):
    def setUp(self):
        self.store = PointsStore(":memory:")
        self.addCleanup(self.store.close)

    def send(self, user_id, count, start=START, gap=60, guild_id=GUILD):
        # fake a run of messages, returns how many times they got paid
        return sum(
            self.store.count_message(guild_id, user_id, start + timedelta(seconds=gap * i))
            for i in range(count)
        )

    def get_past_the_first_ones(self, user_id):
        # new members get paid sooner once, so most tests want that out of the way
        self.assertEqual(self.send(user_id, FIRST_MESSAGES, LONG_AGO), 1)

    def test_first_messages_pay_sooner_but_only_once(self):
        # typed fast, so the cooldown can't be in the way
        self.assertEqual(self.send(ALICE, 2, gap=1), 0)
        self.assertEqual(self.send(ALICE, 1, START + timedelta(seconds=2)), 1)
        self.assertEqual(self.send(ALICE, 14, START + timedelta(hours=1)), 0)
        self.store.reset(GUILD, [ALICE], MOD, "test", START)
        self.assertEqual(self.send(ALICE, 3, START + timedelta(hours=3), gap=1), 1)
        self.assertEqual(self.send(ALICE, 3, START + timedelta(hours=4), gap=1), 0)

    def test_first_messages_dont_pay_the_inviter(self):
        self.store.add_invite(GUILD, BOB, ALICE)
        self.get_past_the_first_ones(BOB)
        self.assertEqual(self.store.total(GUILD, ALICE), 0)
        self.send(BOB, 15)
        self.assertEqual(self.store.total(GUILD, ALICE), 30)

    def test_default_is_15_messages_to_get_paid(self):
        self.get_past_the_first_ones(ALICE)
        self.assertEqual(self.send(ALICE, 14), 0)
        self.assertEqual(self.send(ALICE, 1, START + timedelta(hours=3)), 1)

    def test_spam_inside_the_cooldown_doesnt_count(self):
        self.get_past_the_first_ones(ALICE)
        self.store.set_message_rate(GUILD, MessageRate(2, 60))
        self.assertEqual(self.send(ALICE, 60, gap=1), 0)
        self.assertEqual(self.send(ALICE, 1, START + timedelta(seconds=60)), 1)

    def test_lowering_the_rate_pays_once_not_a_pile(self):
        self.get_past_the_first_ones(ALICE)
        self.send(ALICE, 14)
        self.store.set_message_rate(GUILD, MessageRate(1, 0))
        self.send(ALICE, 1, START + timedelta(hours=3))
        self.assertEqual(self.store.leaderboard(GUILD, START), [(ALICE, 10)])

    def test_leaderboard_order_ties_and_limit(self):
        self.store.set_message_rate(GUILD, MessageRate(1, 0))
        self.send(BOB, 2)
        self.send(ALICE, 2)
        self.send(30, 3)
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [(30, 30), (BOB, 20), (ALICE, 20)])
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO, limit=1), [(30, 30)])

    def test_leaderboard_skips_points_from_before_the_period(self):
        self.store.set_message_rate(GUILD, MessageRate(1, 0))
        self.send(ALICE, 1, START - timedelta(days=7))
        self.send(BOB, 1)
        self.assertEqual(self.store.leaderboard(GUILD, period_start("week", START)), [(BOB, 10)])

    def test_servers_dont_share_points_or_rates(self):
        self.store.set_message_rate(GUILD, MessageRate(1, 0))
        self.assertEqual(self.send(ALICE, 1), 1)
        self.assertEqual(self.send(ALICE, 1, guild_id=2), 0)
        self.assertEqual(self.store.leaderboard(2, LONG_AGO), [])

    def test_a_match_only_pays_once_per_server(self):
        both = {111: ALICE, 222: BOB}
        self.assertEqual(self.store.log_game(GUILD, 555, ALICE, both, 3, START), [ALICE, BOB])
        self.assertEqual(self.store.log_game(GUILD, 555, BOB, both, 3, START), [])
        self.assertEqual(self.store.log_game(2, 555, ALICE, {111: ALICE}, 3, START), [ALICE])
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [(ALICE, 3), (BOB, 3)])

    def test_late_players_get_the_same_points_once(self):
        self.store.log_game(GUILD, 555, ALICE, {111: ALICE}, 3, START)
        self.assertEqual(self.store.log_game(GUILD, 555, BOB, {111: ALICE, 222: BOB}, 99, START), [BOB])
        # swapping steam accounts after getting paid doesn't pay again
        self.assertEqual(self.store.log_game(GUILD, 555, BOB, {111: BOB, 222: 30, 333: ALICE}, 3, START), [])
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [(ALICE, 3), (BOB, 3)])
        self.assertEqual(self.store.game(GUILD, 555).logged_by, ALICE)

    def test_steam_links_are_one_to_one_until_unlinked(self):
        self.assertTrue(self.store.link_steam(GUILD, ALICE, 111))
        self.assertFalse(self.store.link_steam(GUILD, ALICE, 222))
        self.assertFalse(self.store.link_steam(GUILD, BOB, 111))
        self.assertEqual(self.store.linked_members(GUILD, [111, 222]), {111: ALICE})
        self.assertTrue(self.store.unlink_steam(GUILD, ALICE))
        self.assertFalse(self.store.unlink_steam(GUILD, ALICE))
        self.assertTrue(self.store.link_steam(GUILD, BOB, 111))

    def test_game_rate_defaults_and_changes(self):
        self.assertEqual(self.store.game_rate(GUILD), (30, 10))
        self.store.set_game_rate(GUILD, GameRate(5, 2))
        self.assertEqual(self.store.game_rate(GUILD), (5, 2))

    def test_inviter_is_paid_once_when_the_friend_gets_active(self):
        self.store.set_message_rate(GUILD, MessageRate(2, 0))
        self.assertTrue(self.store.add_invite(GUILD, BOB, ALICE))
        self.assertFalse(self.store.add_invite(GUILD, BOB, 30))
        self.send(BOB, 1)
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [])
        self.send(BOB, 3)
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [(ALICE, 30), (BOB, 20)])

    def test_a_logged_game_pays_the_inviter_too(self):
        self.store.set_invite_points(GUILD, 5)
        self.store.add_invite(GUILD, BOB, ALICE)
        self.store.log_game(GUILD, 555, BOB, {222: BOB}, 3, START)
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [(ALICE, 5), (BOB, 3)])

    def test_invite_points_dont_pay_the_inviters_inviter(self):
        self.store.set_message_rate(GUILD, MessageRate(1, 0))
        self.send(BOB, 1, LONG_AGO)
        self.store.add_invite(GUILD, ALICE, 30)
        self.store.add_invite(GUILD, BOB, ALICE)
        self.send(BOB, 1)
        self.assertEqual(self.store.leaderboard(GUILD, START), [(ALICE, 30), (BOB, 10)])

    def test_rejoining_doesnt_make_an_old_member_new(self):
        self.store.set_message_rate(GUILD, MessageRate(1, 0))
        self.send(ALICE, 1)
        self.assertTrue(self.store.was_active_before(GUILD, ALICE, START + timedelta(days=1)))
        self.assertFalse(self.store.was_active_before(GUILD, ALICE, START - timedelta(days=1)))

    def test_mods_can_add_and_take_away_points(self):
        self.store.add_invite(GUILD, BOB, ALICE)
        self.store.adjust(XP, GUILD, BOB, 5, MOD, "bot was down", START)
        self.store.adjust(XP, GUILD, BOB, -2, MOD, "gave too many", START)
        # a fix isn't activity, so it doesn't pay the inviter
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [(BOB, 3)])
        self.store.adjust(XP, GUILD, BOB, -3, MOD, "test points", START)
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [])

    def test_reset_clears_one_member_and_new_points_still_count(self):
        self.store.adjust(XP, GUILD, ALICE, 50, MOD, "old", START - timedelta(days=30))
        self.store.adjust(XP, GUILD, BOB, 4, MOD, "test", START)
        self.store.adjust(XP, 2, ALICE, 7, MOD, "other server", START)
        self.store.reset(GUILD, [ALICE], MOD, "cheating", START)
        self.assertEqual(self.store.total(GUILD, ALICE), 0)
        self.store.adjust(XP, GUILD, ALICE, 1, MOD, "fresh start", START)
        self.assertEqual(self.store.leaderboard(GUILD, period_start("week", START)), [(BOB, 4), (ALICE, 1)])
        self.assertEqual(self.store.total(2, ALICE), 7)

    def test_reset_everyone(self):
        self.store.adjust(XP, GUILD, ALICE, 5, MOD, "test", START)
        self.store.adjust(XP, GUILD, BOB, 5, MOD, "test", START)
        self.store.reset(GUILD, self.store.members_with_points(GUILD), MOD, "launch day", START)
        self.assertEqual(self.store.members_with_points(GUILD), [])
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [])

    def test_xp_and_points_are_changed_separately(self):
        self.store.work(GUILD, ALICE, START)
        self.store.adjust(XP, GUILD, ALICE, 100, MOD, "promotion", START)
        self.store.adjust(POINTS, GUILD, ALICE, 7, MOD, "gift", START)
        self.assertEqual(self.store.total(GUILD, ALICE), 102)
        self.assertEqual(self.store.balance(GUILD, ALICE), 9)
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [(ALICE, 102)])

    def test_undo_takes_a_change_off_the_day_it_was_made(self):
        last_week = START - timedelta(days=7)
        self.store.adjust(XP, GUILD, ALICE, 500, MOD, "too many", last_week)
        self.store.work(GUILD, ALICE, START)
        self.assertEqual(self.store.undo_adjust(XP, GUILD, ALICE, MOD).amount, 500)
        self.assertEqual(self.store.total(GUILD, ALICE), 2)
        self.assertEqual(self.store.leaderboard(GUILD, period_start("week", START)), [(ALICE, 2)])
        # the mistake and the undo both stay on record
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0], 3)

    def test_undo_goes_back_one_change_at_a_time(self):
        self.store.adjust(POINTS, GUILD, ALICE, 10, MOD, "first", START)
        self.store.adjust(POINTS, GUILD, ALICE, -4, MOD, "second", START)
        self.store.adjust(XP, GUILD, ALICE, 50, MOD, "not points", START)
        balances = []
        while self.store.undo_adjust(POINTS, GUILD, ALICE, MOD):
            balances.append(self.store.balance(GUILD, ALICE))
        self.assertEqual(balances, [10, 0])
        self.assertEqual(self.store.total(GUILD, ALICE), 50)

    def test_undo_skips_what_a_reset_already_wiped(self):
        self.store.adjust(XP, GUILD, ALICE, 10, MOD, "old", START)
        self.store.reset(GUILD, [ALICE], MOD, "new season", START)
        self.assertIsNone(self.store.undo_adjust(XP, GUILD, ALICE, MOD))

    def test_undoing_points_they_already_spent(self):
        self.store.adjust(POINTS, GUILD, ALICE, 100, MOD, "oops", START)
        with self.store.db:
            self.store.spend(GUILD, ALICE, 60, "shop 1", START.timestamp())
        self.store.undo_adjust(POINTS, GUILD, ALICE, MOD)
        self.assertEqual(self.store.balance(GUILD, ALICE), -60)
        self.assertEqual(self.store.spent(GUILD, ALICE), 60)
        self.assertEqual(self.store.total(GUILD, ALICE), 0)

    def test_voice_pays_until_the_daily_limit(self):
        for _ in range(MAX_VOICE_PAYOUTS_A_DAY):
            self.assertTrue(self.store.pay_voice(GUILD, ALICE, START))
        self.assertFalse(self.store.pay_voice(GUILD, ALICE, START))
        self.assertTrue(self.store.pay_voice(GUILD, BOB, START))
        self.assertTrue(self.store.pay_voice(GUILD, ALICE, START + timedelta(days=1)))
        self.assertEqual(self.store.total(GUILD, ALICE), 5 * MAX_VOICE_PAYOUTS_A_DAY + 5)

    def test_voice_can_be_turned_off(self):
        self.store.set_voice_points(GUILD, 0)
        self.assertFalse(self.store.pay_voice(GUILD, ALICE, START))
        self.assertEqual(self.store.members_with_points(GUILD), [])

    def test_work_has_a_wait_and_a_daily_limit(self):
        midnight = period_start("day", START)
        for turn in range(5):
            amount, ready_at = self.store.work(GUILD, ALICE, midnight + timedelta(hours=2 * turn))
            self.assertEqual(amount, 2)
        # that's 10, so the next one is tomorrow
        self.assertEqual(ready_at, midnight + timedelta(days=1))
        self.assertEqual(self.store.work(GUILD, ALICE, midnight + timedelta(hours=12)), (0, ready_at))
        self.assertEqual(self.store.work(GUILD, ALICE, ready_at)[0], 2)
        self.assertEqual(self.store.work(GUILD, ALICE, ready_at + timedelta(hours=1)),
                         (0, ready_at + timedelta(hours=2)))

    def test_work_never_goes_over_the_limit(self):
        self.store.set_work_rate(GUILD, WorkRate(4, 1, 6))
        amounts = [self.store.work(GUILD, ALICE, START + timedelta(hours=turn))[0] for turn in range(3)]
        self.assertEqual(amounts, [4, 2, 0])

    def test_work_doesnt_pay_the_inviter(self):
        self.store.add_invite(GUILD, BOB, ALICE)
        self.store.work(GUILD, BOB, START)
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [(BOB, 2)])

    def test_spending_leaves_the_leaderboard_alone(self):
        with self.store.db:
            self.store.earn(GUILD, ALICE, 50, "event 1", START.timestamp())
            self.assertIsNone(self.store.spend(GUILD, ALICE, 51, "shop 1", START.timestamp()))
            bought = self.store.spend(GUILD, ALICE, 30, "shop 1", START.timestamp())
        self.assertEqual(self.store.balance(GUILD, ALICE), 20)
        self.assertEqual(self.store.total(GUILD, ALICE), 50)
        self.assertEqual(self.store.leaderboard(GUILD, LONG_AGO), [(ALICE, 50)])
        with self.store.db:
            self.store.take_back(bought, "shop 1 refunded")
        self.assertEqual(self.store.balance(GUILD, ALICE), 50)
        self.assertEqual(self.store.total(GUILD, ALICE), 50)


class BiggerPointsTest(unittest.TestCase):
    def test_old_points_and_rates_grow_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "old.db")
            # just the parts of an old database that matter here
            old = sqlite3.connect(path)
            old.executescript(f"""
                CREATE TABLE ledger (id INTEGER PRIMARY KEY, guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
                    amount INTEGER NOT NULL, reason TEXT NOT NULL, created_at REAL NOT NULL);
                INSERT INTO ledger VALUES (1, {GUILD}, {ALICE}, 3, 'game 555', 0), (2, {GUILD}, {ALICE}, -1, 'fix', 0);
                CREATE TABLE message_rates (guild_id INTEGER PRIMARY KEY, messages_per_point INTEGER NOT NULL,
                    cooldown_seconds INTEGER NOT NULL);
                INSERT INTO message_rates VALUES ({GUILD}, 20, 30);
                CREATE TABLE game_rates (guild_id INTEGER PRIMARY KEY, normal INTEGER NOT NULL,
                    street_brawl INTEGER NOT NULL);
                INSERT INTO game_rates VALUES ({GUILD}, 4, 2);
                CREATE TABLE community_events (id INTEGER PRIMARY KEY, points INTEGER NOT NULL);
                INSERT INTO community_events VALUES (1, 3);
            """)
            old.close()
            # opening it a second time is like restarting the bot
            for _ in range(2):
                store = PointsStore(path)
                self.assertEqual(store.total(GUILD, ALICE), 20)
                self.assertEqual(store.message_rate(GUILD), (20, 30))
                self.assertEqual(store.game_rate(GUILD), (40, 20))
                self.assertEqual(store.db.execute("SELECT points FROM community_events").fetchone(), (30,))
                store.close()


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
