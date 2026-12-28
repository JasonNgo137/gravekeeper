# test_server_reset.py - goes through /reset everyone with a fake discord, mostly trying to get past the steps
#
# python3 -m unittest

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from gravekeeper.points import PointsStore
from gravekeeper.rank_ups import RankStore
from gravekeeper.server_reset import start_server_reset

SERVER = SimpleNamespace(id=1, name="Night Shift", owner_id=1)
OWNER, ADMIN, OTHER_ADMIN, MEMBER = (SimpleNamespace(id=id, mention=f"<@{id}>") for id in (1, 2, 3, 4))
NOW = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)


class ServerResetTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.points = PointsStore(":memory:")
        self.addCleanup(self.points.close)
        self.client = SimpleNamespace(points=self.points, ranks=RankStore(self.points))
        with self.points.db:
            for user_id in (10, 20):
                self.points.earn(SERVER.id, user_id, 50, "event 1", NOW.timestamp())

    def click(self, user):
        return SimpleNamespace(
            client=self.client, guild=SERVER, guild_id=SERVER.id, user=user, created_at=NOW,
            permissions=discord.Permissions(administrator=user is not MEMBER, manage_guild=True),
            response=AsyncMock(), followup=AsyncMock(), edit_original_response=AsyncMock(),
        )

    async def warning(self, user):
        click = self.click(user)
        await start_server_reset(click, "new season")
        return click.response.send_message.call_args

    async def type_name(self, user, name, view=None):
        view = view or (await self.warning(user)).kwargs["view"]
        click = self.click(user)
        await view.proceed.callback(click)
        form = click.response.send_modal.call_args.args[0]
        form.answer._value = name
        click = self.click(user)
        await form.on_submit(click)
        return click

    async def approval(self):
        click = await self.type_name(ADMIN, "Night Shift")
        return click.followup.send.call_args.kwargs["view"]

    async def press(self, view, button, user):
        # the same order discord.py does it in
        click = self.click(user)
        if await view.interaction_check(click):
            await getattr(view, button).callback(click)
        return click.response

    def was_reset(self):
        return self.points.members_with_points(SERVER.id) == []

    async def test_managers_who_arent_administrators_cant_start(self):
        sent = await self.warning(MEMBER)
        self.assertIn("Nothing was reset", sent.args[0])
        self.assertNotIn("view", sent.kwargs)

    async def test_wrong_name(self):
        click = await self.type_name(OWNER, "night shift")
        self.assertIn("Nothing was reset", click.response.edit_message.call_args.kwargs["content"])
        self.assertFalse(self.was_reset())

    async def test_owner_doesnt_need_a_second_person(self):
        click = await self.type_name(OWNER, " Night Shift ")
        self.assertIn("0 points: 2.", click.response.edit_message.call_args.kwargs["content"])
        self.assertTrue(self.was_reset())

    async def test_a_different_administrator_has_to_approve(self):
        view = await self.approval()
        self.assertFalse(self.was_reset())
        for user in (MEMBER, ADMIN):
            response = await self.press(view, "approve", user)
            response.send_message.assert_awaited_once()
            self.assertFalse(self.was_reset())
        await self.press(view, "approve", OTHER_ADMIN)
        self.assertTrue(self.was_reset())
        saved = self.points.db.execute("SELECT DISTINCT reset_by, reason FROM resets").fetchall()
        self.assertEqual(saved, [(ADMIN.id, "new season (approved by 3)")])

    async def test_cancelling_at_either_step(self):
        view = (await self.warning(ADMIN)).kwargs["view"]
        await self.press(view, "cancel", ADMIN)
        view = await self.approval()
        response = await self.press(view, "cancel", ADMIN)
        self.assertIn("Nothing was reset", response.edit_message.call_args.kwargs["content"])
        self.assertTrue(view.is_finished())
        self.assertFalse(self.was_reset())

    async def test_waiting_too_long(self):
        view = await self.approval()
        await view.on_timeout()
        self.assertIn("Nothing was reset", view.message.edit.call_args.kwargs["content"])

        # the form was still open when the warning ran out
        view = (await self.warning(OWNER)).kwargs["view"]
        view.stop()
        await self.type_name(OWNER, "Night Shift", view)
        self.assertFalse(self.was_reset())


if __name__ == "__main__":
    unittest.main()
