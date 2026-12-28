# test_game_log.py - checks which games count and what the form does, no discord or internet needed
#
# python3 -m unittest

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from gravekeeper.deadlock_api import ApiError, Match, Player, left_early, parse_match
from gravekeeper.game_log import NORMAL, LogGameForm, parse_match_id, problem_with, summary
from gravekeeper.points import PointsStore

GUILD = 1
ALICE = 10
BOB = 20
NOW = datetime(2026, 12, 23, 21, 0, tzinfo=timezone.utc)


def make_match(size=12, **changes):
    # accounts are 1 through size, first half on team 0
    players = tuple(Player(i + 1, 0 if i < size // 2 else 1, 1, 5, 2, 7, 9000, False) for i in range(size))
    match = Match(555, 1, 1, NOW - timedelta(hours=1), 1800, 1, players)
    return match._replace(**changes)


def with_players(match, account_ids, **changes):
    # the same match, but these players are different
    return match._replace(players=tuple(
        player._replace(**changes) if player.account_id in account_ids else player for player in match.players
    ))


class ParseTest(unittest.TestCase):
    def test_match_ids(self):
        self.assertEqual(parse_match_id(" 155691241 "), 155691241)
        for text in ("", "-5", "12/../34", "abc", "9" * 20):
            self.assertIsNone(parse_match_id(text), text)

    def test_match_data_with_missing_fields_is_an_api_error(self):
        with self.assertRaises(ApiError):
            parse_match({"match_info": {"match_id": 1}})


class LeftEarlyTest(unittest.TestCase):
    def left(self, abandoned_at, *damage):
        # a 1000 second game with a snapshot every 200 seconds
        stats = [{"time_stamp_s": (i + 1) * 200, "player_damage": total} for i, total in enumerate(damage)]
        return left_early({"abandon_match_time_s": abandoned_at, "stats": stats}, 1000)

    def test_only_leavers_who_didnt_come_back(self):
        self.assertFalse(self.left(0, 100, 200, 300, 300, 300))
        self.assertTrue(self.left(500, 100, 200, 300, 300, 300))
        self.assertFalse(self.left(500, 100, 200, 300, 300, 900))
        # dropping right at the end still counts as playing it
        self.assertFalse(self.left(950, 100, 200, 300, 400, 500))


class ProblemTest(unittest.TestCase):
    def test_real_games_count(self):
        self.assertIsNone(problem_with(make_match(), 1, NOW))
        self.assertIsNone(problem_with(make_match(8, game_mode=4), 1, NOW))
        self.assertIsNone(problem_with(make_match(match_mode=4), 1, NOW))

    def test_games_that_dont_count(self):
        self.assertIn("bots", problem_with(make_match(match_mode=3), 1, NOW))
        self.assertIn("wasn't in", problem_with(make_match(), 99, NOW))
        self.assertIn("/logevent", problem_with(make_match(match_mode=2), 1, NOW))
        self.assertIn("full lobby", problem_with(make_match(2), 1, NOW))
        self.assertIn("full lobby", problem_with(with_players(make_match(), [12], account_id=0), 1, NOW))
        self.assertIn("too short", problem_with(make_match(duration_s=599), 1, NOW))
        self.assertIn("too short", problem_with(make_match(8, game_mode=4, duration_s=299), 1, NOW))
        self.assertIn("too old", problem_with(make_match(started_at=NOW - timedelta(days=8)), 1, NOW))


    def test_other_people_leaving_doesnt_hurt_whoever_stayed(self):
        left = with_players(make_match(), range(8, 13), damage=0, left_early=True)
        self.assertIsNone(problem_with(left, 1, NOW))

    def test_leavers_and_idle_players_cant_log_it(self):
        self.assertIn("left that match", problem_with(with_players(make_match(), [1], left_early=True), 1, NOW))
        self.assertIn("left that match", problem_with(with_players(make_match(), [1], damage=100), 1, NOW))

    def test_games_from_before_the_earliest_date(self):
        started = make_match().started_at
        self.assertIsNone(problem_with(make_match(), 1, NOW, started))
        self.assertIn("Only games", problem_with(make_match(), 1, NOW, started + timedelta(seconds=1)))


class SummaryTest(unittest.TestCase):
    def test_longest_summary_fits_in_a_discord_message(self):
        members = {i: 10**18 + i for i in range(1, 13)}
        text = summary(make_match(), {1: "A Long Hero Name"}, members, 10**18 + 1, 1000, "*" * 300)
        self.assertLessEqual(len(text), 2000)
        self.assertIn("Winner: Team 2", text)


class LogGameFormTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = PointsStore(":memory:")
        self.addCleanup(self.store.close)
        self.store.link_steam(GUILD, ALICE, 1)
        self.store.link_steam(GUILD, BOB, 7)
        self.api = SimpleNamespace(
            match=AsyncMock(return_value=make_match()), hero_names=AsyncMock(return_value={1: "Infernus"})
        )

    async def submit(self, match_id="555", user_id=ALICE, game_type=NORMAL):
        form = LogGameForm()
        form.match_id._value = match_id
        form.game_type._values = [str(game_type)]
        self.old_post = AsyncMock()
        channel = SimpleNamespace(get_partial_message=lambda message_id: self.old_post)
        interaction = SimpleNamespace(
            client=SimpleNamespace(
                api=self.api, points=self.store, get_partial_messageable=lambda channel_id, guild_id: channel
            ),
            guild_id=GUILD, channel_id=5, user=SimpleNamespace(id=user_id), created_at=NOW,
            response=AsyncMock(), followup=AsyncMock(), edit_original_response=AsyncMock(),
        )
        interaction.followup.send.return_value = SimpleNamespace(id=99)
        await form.on_submit(interaction)
        return interaction

    def totals(self):
        return dict(self.store.leaderboard(GUILD, NOW - timedelta(days=1)))

    async def test_everyone_linked_gets_paid_once(self):
        first = await self.submit()
        self.assertIn("<@20> Infernus 5/2/7", first.followup.send.call_args.args[0])
        second = await self.submit()
        second.followup.send.assert_not_called()
        self.assertIn("already logged", second.edit_original_response.call_args.kwargs["content"])
        self.assertEqual(self.totals(), {ALICE: 30, BOB: 30})

    async def test_the_other_team_logging_it_too_changes_nothing(self):
        await self.submit()
        other_team = await self.submit(user_id=BOB)
        self.assertIn("you got your points", other_team.edit_original_response.call_args.kwargs["content"])
        self.old_post.edit.assert_not_called()
        self.assertEqual(self.totals(), {ALICE: 30, BOB: 30})

    async def test_someone_who_linked_late_joins_the_same_post(self):
        await self.submit()
        self.store.link_steam(GUILD, 30, 8)
        late = await self.submit(user_id=30)
        self.assertIn("you were added", late.edit_original_response.call_args.kwargs["content"])
        late.followup.send.assert_not_called()
        post = self.old_post.edit.call_args.kwargs["content"]
        self.assertIn("<@30> Infernus", post)
        self.assertIn("<@10> Infernus 5/2/7 `Logged by`", post)
        self.assertEqual(self.totals(), {ALICE: 30, BOB: 30, 30: 30})

    async def test_street_brawl_pays_its_own_rate(self):
        self.api.match.return_value = make_match(8, game_mode=4)
        # picking the wrong type gets corrected instead of paying extra
        wrong_pick = await self.submit(game_type=NORMAL)
        self.assertIn("really Street Brawl", wrong_pick.edit_original_response.call_args.kwargs["content"])
        self.assertEqual(self.totals(), {ALICE: 10, BOB: 10})

    async def test_a_leaver_doesnt_get_paid_when_a_teammate_logs_it(self):
        self.api.match.return_value = with_players(make_match(), [7], left_early=True)
        logged = await self.submit()
        self.assertNotIn("<@20>", logged.followup.send.call_args.args[0])
        self.assertEqual(self.totals(), {ALICE: 30})

    async def test_mods_can_pick_the_earliest_date(self):
        self.store.set_earliest_game(GUILD, NOW)
        early = await self.submit()
        self.assertIn("Only games", early.edit_original_response.call_args.kwargs["content"])
        self.store.set_earliest_game(GUILD, None)
        await self.submit()
        self.assertEqual(self.totals(), {ALICE: 30, BOB: 30})

    async def test_nobody_gets_paid_when_the_api_fails(self):
        self.api.hero_names.side_effect = ApiError
        failed = await self.submit()
        self.assertIn("try again later", failed.edit_original_response.call_args.kwargs["content"])
        self.assertEqual(self.totals(), {})
        self.api.hero_names.side_effect = None
        await self.submit()
        self.assertEqual(self.totals(), {ALICE: 30, BOB: 30})


if __name__ == "__main__":
    unittest.main()
