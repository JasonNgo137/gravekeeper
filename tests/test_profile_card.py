# test_profile_card.py - opens profiles and checks the numbers, and who gets to see what
#
# python3 -m unittest

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from gravekeeper import profile_card
from gravekeeper.bars import PIECES, STEPS, ProgressBars, piece_name
from gravekeeper.points import XP, PointsStore
from gravekeeper.ranks import Rank

GUILD = 1
MOD = 30
NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)
RANKS = [Rank("Start", 0), Rank("Low", 50), Rank("Mid", 150)]


def member(user_id, name, bot=False):
    return SimpleNamespace(
        id=user_id, display_name=name, mention=f"<@{user_id}>", bot=bot,
        display_avatar=SimpleNamespace(url="https://a.b/c"),
    )


ALICE = member(10, "Al_ice_")
BOB = member(20, "Bob")


def text_of(view):
    return "\n".join(item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay))


def menu_of(view):
    return next((item for item in view.walk_children() if isinstance(item, discord.ui.Select)), None)


class ProfileTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.points = PointsStore(":memory:")
        self.addCleanup(self.points.close)
        patcher = patch.object(profile_card, "load_ranks", side_effect=lambda: self.ranks)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ranks = RANKS
        self.bars = ProgressBars(None)

    def give(self, person, amount, when=NOW):
        self.points.adjust(XP, GUILD, person.id, amount, MOD, "test", when)

    def interaction(self, user=ALICE):
        return SimpleNamespace(
            client=SimpleNamespace(points=self.points, bars=self.bars), guild_id=GUILD, user=user, created_at=NOW,
            response=AsyncMock(), edit_original_response=AsyncMock(),
        )

    async def open(self, *args, **options):
        # returns the card and whether only they can see it
        interaction = self.interaction()
        await profile_card.profile.callback(interaction, *args, **options)
        sent = interaction.response.send_message.call_args.kwargs
        # nobody should get pinged by a card
        self.assertFalse(sent["allowed_mentions"].users)
        sent["view"].to_components()
        return sent["view"], sent["ephemeral"]

    async def test_your_own_profile(self):
        self.give(BOB, 500)
        self.give(ALICE, 40, NOW - timedelta(days=30))
        self.points.log_game(GUILD, 777, ALICE.id, {1: ALICE.id}, 30, NOW)
        self.points.work(GUILD, ALICE.id, NOW)
        with self.points.db:
            self.points.spend(GUILD, ALICE.id, 20, "shop 1", NOW.timestamp())
        view, private = await self.open()
        text = text_of(view)
        self.assertTrue(private)
        self.assertIn(r"### Al\_ice\_", text)
        self.assertIn("ranked **Low**, working toward **Mid**", text)
        self.assertIn(" 72/150 XP", text)
        self.assertIn("**Points to spend:** 12", text)
        self.assertIn("leaderboard:** #2", text)
        self.assertIn("**Games**\n" + "🟦" * 9 + "⬛ 30 XP", text)
        self.assertIn("**Work**", text)
        self.assertNotIn("Staff XP", text)
        self.assertIn("Last week: 32 XP", text)

    async def test_picking_another_period(self):
        self.give(ALICE, 40, NOW - timedelta(days=20))
        view, _ = await self.open()
        self.assertIn("No XP in this time.", text_of(view))
        click = self.interaction()
        await view.show(click, "Last month")
        click.response.edit_message.assert_awaited_once()
        self.assertIn("Last month: 40 XP", text_of(view))
        self.assertEqual([option.label for option in menu_of(view).options if option.default], ["Last month"])

    async def test_only_the_person_who_opened_it_can_use_the_menu(self):
        view, _ = await self.open(share=True)
        self.assertTrue(await view.interaction_check(self.interaction(ALICE)))
        self.assertFalse(await view.interaction_check(self.interaction(BOB)))

    async def test_the_menu_goes_away_when_it_stops_working(self):
        view, _ = await self.open()
        self.assertIsNotNone(menu_of(view))
        await view.on_timeout()
        self.assertIsNone(menu_of(view))
        view.interaction.edit_original_response.assert_awaited_once()

    async def test_totals_and_spendable_points_stay_private(self):
        self.give(ALICE, 60)
        self.give(BOB, 60)
        view, private = await self.open(share=True)
        self.assertFalse(private)
        looking_at_bob, _ = await self.open(BOB)
        for card in (view, looking_at_bob):
            self.assertIn("**Next rank**\n🟦", text_of(card))
            self.assertNotIn("/150", text_of(card))
            self.assertNotIn("to spend", text_of(card))
            self.assertNotIn("All time", [option.label for option in menu_of(card).options])
        self.ranks = []
        self.assertNotIn("XP earned", text_of((await self.open(BOB))[0]))

    async def test_top_rank_no_ranks_and_less_than_nothing(self):
        self.give(ALICE, -30)
        text = text_of((await self.open())[0])
        self.assertIn("⬛" * 10 + " -30/50 XP", text)
        self.assertIn("**Staff XP**\n-30 XP", text)
        self.give(ALICE, 1000)
        text = text_of((await self.open())[0])
        self.assertIn("the highest rank there is", text)
        self.assertIn("**XP earned:** 970", text)
        self.ranks = []
        self.assertIn("**XP earned:** 970", text_of((await self.open())[0]))

    async def test_every_bar_fits_on_one_card(self):
        # discord allows 4000 characters on a card, and an emoji takes about 33
        names = [piece_name(place, fill) for place in range(PIECES) for fill in range(STEPS + 1)]
        self.bars.emoji = {name: f"<:{name}:{10 ** 19}>" for name in names}
        with self.points.db:
            for reason in ("messages", "voice", "work", "game 1", "event 1", "invited 20"):
                self.points.earn(GUILD, ALICE.id, 10, reason, NOW.timestamp())
        self.give(ALICE, 10)
        text = text_of((await self.open())[0])
        self.assertEqual(text.count("_l"), 8)
        self.assertLess(len(text), 4000)

    async def test_bots_have_no_profile(self):
        interaction = self.interaction()
        await profile_card.profile.callback(interaction, member(1, "Bot", bot=True))
        self.assertEqual(interaction.response.send_message.call_args.args[0], "Bots don't earn XP.")


if __name__ == "__main__":
    unittest.main()
