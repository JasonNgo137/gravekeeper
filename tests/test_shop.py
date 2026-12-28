# test_shop.py - checks buying, refunds and what mods can sell, no discord needed
#
# python3 -m unittest

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from gravekeeper.points import POINTS, PointsStore
from gravekeeper.shop import (
    STARTER_ITEMS, AnswerForm, ConfirmView, RequestButton, ShopItems, ShopMenu, new_item_problem, shop_card,
    shop_command,
)
from gravekeeper.shop_store import MAX_ITEMS, ShopItem, ShopStore, show_week_start

GUILD = 1
ALICE = 10
MOD = 99
CHANNEL = 5
NOW = datetime(2026, 12, 23, 21, 0, tzinfo=timezone.utc)

SHOUTOUT = ShopItem("Shoutout", "On the show", 30)
TEAM = ShopItem("Team message", "Read out", 40, question="What is it?", per_show=1)
ROLE = ShopItem("Regular", "A role", 50, role_id=7)


def discord_error():
    return discord.Forbidden(SimpleNamespace(status=403, reason="no"), "no")


class FakeRole(SimpleNamespace):
    # a real role would need a real server, so this only has what the shop looks at
    def __lt__(self, position):
        return self.position < position


def make_role(position=1, **permissions):
    return FakeRole(
        id=7, mention="<@&7>", position=position, permissions=discord.Permissions(**permissions), managed=False,
        is_default=lambda: False, is_assignable=lambda: position < 10,
        guild=SimpleNamespace(me=SimpleNamespace(guild_permissions=discord.Permissions(manage_roles=True))),
    )


class ShopCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.points = PointsStore(":memory:")
        self.addCleanup(self.points.close)
        self.shop = ShopStore(self.points)
        self.shop.set_channel(GUILD, CHANNEL)
        self.shop.add_item(GUILD, SHOUTOUT)
        self.shop.add_item(GUILD, ROLE)
        with self.points.db:
            self.points.earn(GUILD, ALICE, 100, "event 1", NOW.timestamp())

    def balance(self):
        return self.points.balance(GUILD, ALICE)

    def click(self, user_id=ALICE, **permissions):
        role = make_role()
        guild = SimpleNamespace(id=GUILD, name="Test", owner_id=1, get_role=lambda role_id: role)
        user = SimpleNamespace(
            id=user_id, mention=f"<@{user_id}>", guild=guild, get_role=lambda role_id: None, add_roles=AsyncMock()
        )
        channel = SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(id=6)))
        client = SimpleNamespace(
            shop=self.shop, points=self.points, create_dm=AsyncMock(),
            get_partial_messageable=MagicMock(return_value=channel),
        )
        return SimpleNamespace(
            client=client, channel=channel, guild=guild, guild_id=GUILD, user=user, created_at=NOW,
            permissions=discord.Permissions(**permissions), response=AsyncMock(), edit_original_response=AsyncMock(),
            message=SimpleNamespace(content="request"),
        )


class StoreTest(ShopCase):
    def test_spending_never_lowers_the_leaderboard(self):
        self.shop.buy(GUILD, ALICE, SHOUTOUT, NOW)
        self.assertEqual(self.balance(), 70)
        self.assertEqual(self.points.total(GUILD, ALICE), 100)
        self.assertEqual(self.points.leaderboard(GUILD, NOW - timedelta(days=1)), [(ALICE, 100)])

    def test_cant_spend_more_than_you_have(self):
        self.assertIsNone(self.shop.buy(GUILD, ALICE, SHOUTOUT._replace(price=101), NOW))
        self.assertEqual(self.balance(), 100)

    def test_a_purchase_is_only_handled_once(self):
        purchase = self.shop.buy(GUILD, ALICE, SHOUTOUT, NOW)
        self.assertIsNotNone(self.shop.approve(purchase.id, MOD))
        self.assertIsNone(self.shop.approve(purchase.id, MOD))
        self.assertIsNotNone(self.shop.refund(purchase.id, MOD))
        self.assertIsNone(self.shop.refund(purchase.id, MOD))
        self.assertIsNone(self.shop.approve(purchase.id, MOD))
        self.assertEqual(self.balance(), 100)
        self.assertEqual(self.points.total(GUILD, ALICE), 100)

    def test_refund_after_a_reset_gives_nothing(self):
        purchase = self.shop.buy(GUILD, ALICE, SHOUTOUT, NOW)
        self.points.reset(GUILD, [ALICE], MOD, "test", NOW)
        self.shop.refund(purchase.id, MOD)
        self.assertEqual(self.balance(), 0)

    def test_restart_refunds_only_what_mods_never_saw(self):
        self.shop.buy(GUILD, ALICE, ROLE, NOW)
        posted = self.shop.buy(GUILD, ALICE, SHOUTOUT, NOW)
        self.shop.set_request(posted.id, 6)
        ShopStore(self.points)
        self.assertEqual(self.balance(), 70)
        self.assertTrue(self.shop.is_waiting(GUILD, ALICE, "Shoutout"))

    def test_item_names_ignore_case(self):
        self.assertTrue(self.shop.set_price(GUILD, "shoutout", 5))
        self.assertEqual(self.shop.item(GUILD, "SHOUTOUT").price, 5)
        self.assertTrue(self.shop.remove_item(GUILD, "shoutout"))
        self.assertFalse(self.shop.remove_item(GUILD, "shoutout"))


    def test_a_show_week_runs_thursday_to_wednesday(self):
        # NOW is a wednesday, 4pm eastern
        self.assertEqual(show_week_start(NOW).date().isoformat(), "2026-12-17")
        self.assertEqual(show_week_start(NOW + timedelta(days=1)).date().isoformat(), "2026-12-24")

    def test_limit_counts_one_show_and_skips_refunds(self):
        purchase = self.shop.buy(GUILD, ALICE, TEAM, NOW, "gl")
        self.assertEqual(self.shop.left(GUILD, TEAM, NOW), 0)
        self.assertEqual(self.shop.left(GUILD, TEAM, NOW + timedelta(days=1)), 1)
        self.shop.refund(purchase.id, MOD)
        self.assertEqual(self.shop.left(GUILD, TEAM, NOW), 1)
        self.assertIsNone(self.shop.left(GUILD, SHOUTOUT, NOW))

    def test_stock_goes_down_and_comes_back_with_a_refund(self):
        self.shop.set_stock(GUILD, "Shoutout", 1)
        purchase = self.shop.buy(GUILD, ALICE, SHOUTOUT, NOW)
        self.assertEqual(self.shop.item(GUILD, "Shoutout").stock, 0)
        self.shop.refund(purchase.id, MOD)
        self.assertEqual(self.shop.item(GUILD, "Shoutout").stock, 1)
        self.shop.buy(GUILD, ALICE, ROLE, NOW)
        self.assertIsNone(self.shop.item(GUILD, "Regular").stock)

    def test_the_list_only_has_approved_answers_from_this_show(self):
        old, first, repeat, waiting = (
            self.shop.buy(GUILD, ALICE, SHOUTOUT._replace(price=1), when, answer)
            for when, answer in ((NOW - timedelta(days=7), "old"), (NOW, "corn"), (NOW, "corn"), (NOW, "no"))
        )
        for purchase in (old, first, repeat):
            self.shop.approve(purchase.id, MOD)
        self.assertEqual(self.shop.approved_answers(GUILD, "shoutout", NOW), ["corn"])


class BuyTest(ShopCase):
    async def buy(self, item, click=None):
        click = click or self.click()
        await ConfirmView(item).buy.callback(click)
        return click

    async def test_role_is_given_right_away(self):
        click = await self.buy(ROLE)
        self.assertEqual(click.user.add_roles.call_args.args[0].id, 7)
        self.assertFalse(self.shop.is_waiting(GUILD, ALICE, "Regular"))
        self.assertEqual(self.balance(), 50)

    async def test_failed_role_or_request_is_refunded(self):
        role, request = self.click(), self.click()
        role.user.add_roles.side_effect = discord_error()
        request.channel.send.side_effect = discord_error()
        for item, click in ((ROLE, role), (SHOUTOUT, request)):
            await self.buy(item, click)
            self.assertIn("got your points back", click.edit_original_response.call_args.kwargs["content"])
        self.assertEqual(self.balance(), 100)

    async def test_double_click_pays_once(self):
        view, first, second = ConfirmView(SHOUTOUT), self.click(), self.click()
        await view.buy.callback(first)
        await view.buy.callback(second)
        first.channel.send.assert_awaited_once()
        second.channel.send.assert_not_called()
        self.assertEqual(self.balance(), 70)

    async def test_two_open_shops_cant_buy_the_same_thing_twice(self):
        await self.buy(SHOUTOUT)
        late = await self.buy(SHOUTOUT)
        self.assertIn("already bought", late.response.edit_message.call_args.kwargs["content"])
        self.assertEqual(self.balance(), 70)

    async def test_an_item_with_a_question_pays_when_the_form_is_sent(self):
        self.shop.add_item(GUILD, TEAM)
        click = await self.buy(TEAM)
        self.assertEqual(self.balance(), 100)
        form = click.response.send_modal.call_args.args[0]
        form.answer._value = " good *luck* "
        await form.on_submit(click)
        self.assertIn("> good \\*luck\\*", click.channel.send.call_args.args[0])
        self.assertEqual(self.balance(), 60)

        late, form = self.click(user_id=20), AnswerForm(TEAM)
        self.points.adjust(POINTS, GUILD, 20, 100, MOD, "test", NOW)
        form.answer._value = "me too"
        await form.on_submit(late)
        self.assertIn("sold out", late.response.edit_message.call_args.kwargs["content"])
        self.assertEqual(self.points.balance(GUILD, 20), 100)

    async def test_the_last_one_only_sells_once(self):
        # both of these had the shop open while there was still one left
        self.shop.set_stock(GUILD, "Shoutout", 1)
        shown = self.shop.item(GUILD, "Shoutout")
        self.points.adjust(POINTS, GUILD, 20, 100, MOD, "test", NOW)
        await self.buy(shown)
        late = await self.buy(shown, self.click(user_id=20))
        self.assertIn("sold out", late.response.edit_message.call_args.kwargs["content"])
        self.assertEqual(self.points.balance(GUILD, 20), 100)

    async def test_a_changed_price_stops_the_purchase(self):
        self.shop.set_price(GUILD, "Shoutout", 90)
        await self.buy(SHOUTOUT)
        self.assertEqual(self.balance(), 100)

    async def test_picking_something_too_expensive_says_how_much_is_missing(self):
        pricey = ShopItem("Trophy", "Big", 130)
        self.shop.add_item(GUILD, pricey)
        menu, click = ShopMenu([pricey]), self.click()
        menu.pick._values = ["Trophy"]
        await menu.pick.callback(click)
        self.assertIn("30 points more", click.response.send_message.call_args.args[0])

    async def test_a_full_shop_fits_in_one_card(self):
        for number in range(MAX_ITEMS - 2):
            self.shop.add_item(GUILD, ShopItem(f"{number:050}", "d" * 100, 1_000_000, 9 * 10**18, None, 100, 1000))
        self.assertLessEqual(len(shop_card(self.shop, GUILD, ALICE, NOW)), 6000)
        click = self.click()
        await shop_command.callback(click)
        self.assertEqual(len(click.response.send_message.call_args.kwargs["view"].pick.options), MAX_ITEMS)


class RequestTest(ShopCase):
    async def test_only_mods_can_refund_and_only_once(self):
        purchase = self.shop.buy(GUILD, ALICE, SHOUTOUT, NOW)
        member, mod, late = self.click(), self.click(MOD, manage_guild=True), self.click(MOD, manage_guild=True)
        for click in (member, mod, late):
            await RequestButton("refund", purchase.id).callback(click)
        self.assertIn("Only mods", member.response.send_message.call_args.args[0])
        self.assertIn("Refunded by <@99>", mod.response.edit_message.call_args.kwargs["content"])
        self.assertIn("already handled", late.response.send_message.call_args.args[0])
        self.assertEqual(self.balance(), 100)

    async def test_closed_dms_are_fine(self):
        purchase = self.shop.buy(GUILD, ALICE, SHOUTOUT, NOW)
        mod = self.click(MOD, manage_guild=True)
        mod.client.create_dm.side_effect = discord_error()
        await RequestButton("approve", purchase.id).callback(mod)
        self.assertIn("Approved by", mod.response.edit_message.call_args.kwargs["content"])


class StarterTest(ShopCase):
    async def test_starter_adds_whats_missing(self):
        first, again = self.click(MOD), self.click(MOD)
        self.shop.add_item(GUILD, STARTER_ITEMS[0])
        await ShopItems().starter.callback(ShopItems(), first)
        await ShopItems().starter.callback(ShopItems(), again)
        self.assertEqual(len(self.shop.items(GUILD)), 2 + len(STARTER_ITEMS))
        self.assertIn("already", again.response.send_message.call_args.args[0])

    async def test_the_approved_list_can_be_copied(self):
        for answer in ("CornKing", "a" * 2000):
            purchase = self.shop.buy(GUILD, ALICE, SHOUTOUT, NOW, answer)
            self.shop.approve(purchase.id, MOD)
            click = self.click(MOD)
            await ShopItems().approved.callback(ShopItems(), click, "Shoutout")
            if answer == "CornKing":
                self.assertEqual(click.response.send_message.call_args.args[0], "```\nCornKing\n```")
        self.assertIn("file", click.response.send_message.call_args.kwargs)


class NewItemTest(ShopCase):
    def problem(self, role=None, name="New", top=5, **permissions):
        click = self.click(MOD, **permissions)
        click.user.top_role = top
        return new_item_problem(click, name, role)

    def test_a_role_the_mod_could_give_out(self):
        self.assertIsNone(self.problem(make_role(), manage_roles=True))

    def test_mods_cant_sell_roles_above_them(self):
        self.assertIn("could give out yourself", self.problem(make_role()))
        self.assertIn("could give out yourself", self.problem(make_role(position=6), manage_roles=True))

    def test_mod_roles_and_roles_above_the_bot_cant_be_sold(self):
        self.assertIn("mod permissions", self.problem(make_role(ban_members=True), manage_roles=True))
        self.assertIn("Drag my role", self.problem(make_role(position=10), top=20, manage_roles=True))

    def test_other_items_need_somewhere_to_post_requests(self):
        self.assertIsNone(self.problem())
        self.assertIn("already an item", self.problem(name="shoutout"))
        self.points.db.execute("DELETE FROM shop_channels")
        self.assertIn("/shopitems channel", self.problem())


if __name__ == "__main__":
    unittest.main()
