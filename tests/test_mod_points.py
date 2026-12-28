# test_mod_points.py - runs the mod commands with a fake discord and checks what they say and do
#
# python3 -m unittest

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from gravekeeper.mod_points import ModChanges, Resets
from gravekeeper.points import POINTS, XP, PointsStore
from gravekeeper.rank_ups import RankStore
from gravekeeper.ranks import Rank

GUILD = 1
ALICE = SimpleNamespace(id=10, mention="<@10>", bot=False)
MOD = SimpleNamespace(id=30)
NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)


class ModCommandsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.points = PointsStore(":memory:")
        self.addCleanup(self.points.close)
        self.ranks = RankStore(self.points)
        self.client = SimpleNamespace(
            points=self.points, ranks=self.ranks, rank_announcer=SimpleNamespace(undo=AsyncMock())
        )
        self.xp = ModChanges(XP, "xp")
        self.money = ModChanges(POINTS, "points")

    async def run_command(self, group, name, *options):
        click = SimpleNamespace(
            client=self.client, guild_id=GUILD, user=MOD, created_at=NOW, response=AsyncMock()
        )
        await group.get_command(name).callback(group, click, *options)
        return click.response.send_message.call_args.args[0]

    def both(self):
        return self.points.total(GUILD, ALICE.id), self.points.balance(GUILD, ALICE.id)

    async def test_each_group_only_changes_its_own(self):
        self.assertEqual(await self.run_command(self.xp, "add", ALICE, 50, "why"), "<@10> now has 50 XP.")
        await self.run_command(self.money, "set", ALICE, 20, "why")
        await self.run_command(self.money, "remove", ALICE, 5, "why")
        self.assertEqual(self.both(), (50, 15))

    async def test_cant_remove_more_than_they_have(self):
        await self.run_command(self.money, "add", ALICE, 5, "why")
        self.assertIn("only has 0 XP", await self.run_command(self.xp, "remove", ALICE, 1, "why"))
        self.assertEqual(self.both(), (0, 5))

    async def test_undo_a_wrong_set(self):
        await self.run_command(self.xp, "add", ALICE, 50, "why")
        await self.run_command(self.xp, "set", ALICE, 5000, "one zero too many")
        reply = await self.run_command(self.xp, "undo", ALICE)
        self.assertEqual(reply, "Undid +4950 XP. <@10> now has 50.")
        self.client.rank_announcer.undo.assert_awaited_once()

    async def test_undo_with_nothing_to_undo(self):
        await self.run_command(self.xp, "add", ALICE, 50, "why")
        self.assertIn("no points change", await self.run_command(self.money, "undo", ALICE))
        self.assertEqual(self.both(), (50, 0))

    async def test_undoing_spent_points_says_so(self):
        await self.run_command(self.money, "add", ALICE, 100, "why")
        with self.points.db:
            self.points.spend(GUILD, ALICE.id, 60, "shop 1", NOW.timestamp())
        self.assertIn("already spent", await self.run_command(self.money, "undo", ALICE))
        self.client.rank_announcer.undo.assert_not_awaited()

    async def test_reset_clears_both(self):
        await self.run_command(self.xp, "add", ALICE, 50, "why")
        await self.run_command(self.money, "add", ALICE, 50, "why")
        self.assertIn("50 XP to 0", await self.run_command(Resets(), "member", ALICE, "why"))
        self.assertEqual(self.both(), (0, 0))

    async def test_ranks_are_announced_again_after_a_reset(self):
        self.ranks.set_channel(GUILD, 5)
        for _ in range(2):
            await self.run_command(self.xp, "add", ALICE, 100, "why")
            self.assertEqual(len(self.ranks.take_rank_ups([Rank("Low", 50)])), 1)
            await self.run_command(Resets(), "member", ALICE, "why")
            self.assertEqual(self.ranks.take_rank_ups([Rank("Low", 50)]), [])


if __name__ == "__main__":
    unittest.main()
