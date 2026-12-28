# test_staff_board.py - checks the staff totals, and that they never end up somewhere public
#
# python3 -m unittest

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from gravekeeper.points import POINTS, PointsStore
from gravekeeper.staff_board import MEMBERS_SHOWN, MemberTotals, StaffBoard, board_card, board_text, staffboard

GUILD = 1
MOD = 30
ALICE, BOB = 10, 20
NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)
EVERYONE = object()
BOT = object()


class FakeChannel:
    # remembers its messages like discord would
    def __init__(self, channel_id, public=False, bot_allowed=True):
        self.id = channel_id
        self.name = self.mention = f"#{channel_id}"
        self.guild = SimpleNamespace(id=GUILD, default_role=EVERYONE)
        self.public = public
        self.bot_allowed = bot_allowed
        self.messages = {}
        self.edits = 0

    def permissions_for(self, who):
        allowed = self.public if who is EVERYONE else self.bot_allowed
        return discord.Permissions(view_channel=allowed, send_messages=allowed)

    async def send(self, view, allowed_mentions):
        message_id = self.id * 100 + len(self.messages)
        self.messages[message_id] = view
        return SimpleNamespace(id=message_id)

    def get_partial_message(self, message_id):
        async def edit(view, allowed_mentions):
            if message_id not in self.messages:
                raise discord.NotFound(Mock(status=404, reason="Not Found"), "unknown")
            self.messages[message_id] = view
            self.edits += 1

        async def delete():
            del self.messages[message_id]

        return SimpleNamespace(edit=edit, delete=delete)

    def text(self):
        [view] = self.messages.values()
        return "\n".join(item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay))


class StaffBoardTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.points = PointsStore(":memory:")
        self.addCleanup(self.points.close)
        self.staff, self.other = FakeChannel(5), FakeChannel(6)
        channels = {5: self.staff, 6: self.other}
        self.client = SimpleNamespace(
            points=self.points, get_channel=channels.get,
            get_partial_messageable=lambda channel_id, guild_id: channels[channel_id],
        )
        self.board = self.client.staff_board = StaffBoard(self.client)

    def give(self, user_id, amount, when=NOW):
        with self.points.db:
            self.points.earn(GUILD, user_id, amount, "messages", when.timestamp())

    async def run_command(self, channel=None):
        click = SimpleNamespace(
            client=self.client, guild_id=GUILD, guild=SimpleNamespace(me=BOT), created_at=NOW, response=AsyncMock()
        )
        await staffboard.callback(click, channel)
        return click.response.send_message.call_args.args[0]

    async def test_spending_everything_still_shows(self):
        self.give(ALICE, 400, NOW - timedelta(days=30))
        self.give(ALICE, 100)
        self.give(BOB, 200)
        with self.points.db:
            self.points.spend(GUILD, ALICE, 500, "shop 1", NOW.timestamp())
        # points from a mod are only for spending
        self.points.adjust(POINTS, GUILD, BOB, 50, MOD, "test", NOW)
        await self.run_command(self.staff)
        text = self.staff.text()
        self.assertIn("1. <@10>: 100 XP this week, 500 XP all time, 500 points spent, 0 left", text)
        self.assertIn("2. <@20>: 200 XP this week, 200 XP all time, 0 points spent, 250 left", text)

    async def test_public_channels_are_refused(self):
        self.staff.public = True
        self.assertIn("Everyone can see", await self.run_command(self.staff))
        self.assertEqual((self.staff.messages, self.board.store.boards()), ({}, []))

    async def test_channels_the_bot_cant_use_are_refused(self):
        self.staff.bot_allowed = False
        self.assertIn("not allowed", await self.run_command(self.staff))
        self.assertEqual(self.board.store.boards(), [])

    async def test_comes_down_if_the_channel_goes_public(self):
        await self.run_command(self.staff)
        self.staff.public = True
        with patch("builtins.print"):
            await self.board.update_all(NOW)
        self.assertEqual((self.staff.messages, self.board.store.boards()), ({}, []))

    async def test_only_edits_when_something_changed(self):
        await self.run_command(self.staff)
        await self.board.update_all(NOW)
        self.assertEqual(self.staff.edits, 0)
        self.give(ALICE, 10)
        await self.board.update_all(NOW)
        await self.board.update_all(NOW)
        self.assertEqual(self.staff.edits, 1)
        self.assertIn("10 XP all time", self.staff.text())

    async def test_a_deleted_message_comes_back(self):
        await self.run_command(self.staff)
        self.staff.messages.clear()
        self.give(ALICE, 10)
        await self.board.update_all(NOW)
        self.assertIn("10 XP all time", self.staff.text())

    async def test_moving_it_and_turning_it_off(self):
        await self.run_command(self.staff)
        await self.run_command(self.other)
        self.assertEqual((len(self.staff.messages), len(self.other.messages)), (0, 1))
        await self.run_command()
        self.assertEqual((self.other.messages, self.board.store.boards()), ({}, []))

    def test_a_full_list_fits(self):
        # discord allows 4000 characters on a card
        text = board_text([MemberTotals(10**18, 10**7, 10**9, 10**8, 10**8)] * MEMBERS_SHOWN)
        self.assertLess(len(text), 3900)
        board_card(text).to_components()


if __name__ == "__main__":
    unittest.main()
