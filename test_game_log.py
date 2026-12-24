# test_game_log.py - checks which games count and what the form does, no discord or internet needed
#
# python3 -m unittest

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from deadlock_api import ApiError, Match, Player, parse_match
from game_log import LogGameForm, parse_account_id, parse_match_id, problem_with, summary
from points import PointsStore

GUILD = 1
ALICE = 10
BOB = 20
NOW = datetime(2026, 12, 23, 21, 0, tzinfo=timezone.utc)


def make_match(size=12, **changes):
    # accounts are 1 through size, first half on team 0
    players = tuple(Player(i + 1, 0 if i < size // 2 else 1, 1, 5, 2, 7) for i in range(size))
    match = Match(555, 1, 1, NOW - timedelta(hours=1), 1800, 1, players)
    return match._replace(**changes)


class ParseTest(unittest.TestCase):
    def test_account_ids_and_links(self):
        for text in (
            "1871021649",
            " 76561199831287377 ",
            "https://steamcommunity.com/profiles/76561199831287377/",
            "https://statlocker.gg/profile/1871021649",
        ):
            self.assertEqual(parse_account_id(text), 1871021649, text)
        for text in ("", "0", "jason", "https://steamcommunity.com/id/12345", "99999999999"):
            self.assertIsNone(parse_account_id(text), text)

    def test_match_ids(self):
        self.assertEqual(parse_match_id(" 155691241 "), 155691241)
        for text in ("", "-5", "12/../34", "abc", "9" * 20):
            self.assertIsNone(parse_match_id(text), text)

    def test_match_data_with_missing_fields_is_an_api_error(self):
        with self.assertRaises(ApiError):
            parse_match({"match_info": {"match_id": 1}})


class ProblemTest(unittest.TestCase):
    def test_real_games_count(self):
        self.assertIsNone(problem_with(make_match(), 1, NOW))
        self.assertIsNone(problem_with(make_match(8, game_mode=4), 1, NOW))
        self.assertIsNone(problem_with(make_match(match_mode=2), 1, NOW))

    def test_games_that_dont_count(self):
        self.assertIn("bots", problem_with(make_match(match_mode=3), 1, NOW))
        self.assertIn("wasn't in", problem_with(make_match(), 99, NOW))
        self.assertIn("full lobby", problem_with(make_match(2, match_mode=2), 1, NOW))
        self.assertIn("too old", problem_with(make_match(started_at=NOW - timedelta(days=8)), 1, NOW))


class SummaryTest(unittest.TestCase):
    def test_longest_summary_fits_in_a_discord_message(self):
        members = {i: 10**18 + i for i in range(1, 13)}
        text = summary(make_match(), {1: "A Long Hero Name"}, members, 10**18 + 1, 1000, "*" * 100, "*" * 300)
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

    async def submit(self, match_id="555"):
        form = LogGameForm()
        form.match_id._value = match_id
        interaction = SimpleNamespace(
            client=SimpleNamespace(api=self.api, points=self.store),
            guild_id=GUILD, user=SimpleNamespace(id=ALICE), created_at=NOW,
            response=AsyncMock(), followup=AsyncMock(), edit_original_response=AsyncMock(),
        )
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
        self.assertEqual(self.totals(), {ALICE: 3, BOB: 3})

    async def test_street_brawl_pays_its_own_rate(self):
        self.api.match.return_value = make_match(8, game_mode=4)
        await self.submit()
        self.assertEqual(self.totals(), {ALICE: 1, BOB: 1})

    async def test_nobody_gets_paid_when_the_api_fails(self):
        self.api.hero_names.side_effect = ApiError
        failed = await self.submit()
        self.assertIn("try again later", failed.edit_original_response.call_args.kwargs["content"])
        self.assertEqual(self.totals(), {})
        self.api.hero_names.side_effect = None
        await self.submit()
        self.assertEqual(self.totals(), {ALICE: 3, BOB: 3})


if __name__ == "__main__":
    unittest.main()
