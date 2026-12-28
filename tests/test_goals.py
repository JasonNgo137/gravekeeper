# test_goals.py - checks what counts toward a goal, when it ends, and the card, no discord needed
#
# python3 -m unittest

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from gravekeeper.bars import ProgressBars
from gravekeeper.goal_store import GoalStore
from gravekeeper.goals import GoalCommands, GoalKeeper, goal_card, percent, result_card
from gravekeeper.points import POINTS, XP, PointsStore

GUILD = 1
MOD = 99
ALICE, BOB = 10, 20
NOW = datetime(2026, 12, 23, 21, 0, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


def forbidden():
    return discord.Forbidden(SimpleNamespace(status=403, reason="no"), "no")


def card_text(view):
    return "\n".join(item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay))


class GoalCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.points = PointsStore(":memory:")
        self.addCleanup(self.points.close)
        self.goals = GoalStore(self.points)

    def start(self, target=100, starts_at=NOW, days=7, reward=""):
        goal = self.goals.create(GUILD, target, reward, starts_at, starts_at + days * DAY, MOD)
        self.goals.set_post(goal.id, 5, 6)
        return self.goals.get(goal.id)

    def earn(self, user_id, amount, when, reason="messages"):
        with self.points.db:
            return self.points.earn(GUILD, user_id, amount, reason, when.timestamp())


class CountingTest(GoalCase):
    def test_only_points_earned_while_it_runs(self):
        goal = self.start(days=1)
        self.earn(ALICE, 1, NOW - HOUR)
        self.earn(ALICE, 10, NOW)
        self.earn(BOB, 20, NOW + HOUR)
        self.earn(BOB, 100, NOW + DAY)
        self.assertEqual(self.goals.progress(goal), 30)

    def test_every_way_of_earning_counts(self):
        goal = self.start()
        for reason in ("messages", "voice", "game 123", "event 4", "invited 20", "work"):
            self.earn(ALICE, 10, NOW + HOUR, reason)
        self.assertEqual(self.goals.progress(goal), 60)

    def test_points_resets_and_the_shop_dont_move_it(self):
        goal = self.start()
        self.earn(ALICE, 30, NOW + HOUR)
        self.earn(ALICE, -20, NOW + HOUR, "shop 1")
        self.points.adjust(POINTS, GUILD, ALICE, 700, MOD, "oops", NOW + HOUR)
        self.points.reset(GUILD, [ALICE], MOD, "new season", NOW + HOUR)
        self.assertEqual(self.goals.progress(goal), 30)

    def test_xp_changed_by_staff_moves_it(self):
        goal = self.start()
        self.points.adjust(XP, GUILD, ALICE, 50, MOD, "helped out", NOW + HOUR)
        self.points.adjust(XP, GUILD, BOB, 20, MOD, "helped out", NOW + HOUR)
        self.assertEqual(self.goals.top(goal), [(ALICE, 50), (BOB, 20)])
        self.points.undo_adjust(XP, GUILD, ALICE, MOD)
        self.assertEqual(self.goals.progress(goal), 20)

    def test_never_goes_below_zero(self):
        goal = self.start()
        self.points.adjust(XP, GUILD, ALICE, -50, MOD, "cheating", NOW + HOUR)
        self.assertEqual(self.goals.progress(goal), 0)

    def test_a_deleted_event_comes_back_off(self):
        goal = self.start()
        ledger_id = self.earn(ALICE, 30, NOW + HOUR, "event 4")
        with self.points.db:
            self.points.take_back(ledger_id, "event 4 deleted by 99")
        self.assertEqual(self.goals.progress(goal), 0)

    def test_several_at_once_each_count_the_same_xp(self):
        first, second = self.start(100), self.start(200, starts_at=NOW + HOUR)
        self.earn(ALICE, 10, NOW)
        self.earn(ALICE, 20, NOW + HOUR)
        self.assertEqual((self.goals.progress(first), self.goals.progress(second)), (30, 20))
        self.goals.finish(first, NOW + HOUR)
        self.assertIsNone(self.goals.finish(first, NOW + HOUR))
        self.assertEqual(self.goals.newest(GUILD, True, 25), [second])

    def test_another_servers_goal_cant_be_found(self):
        self.assertIsNone(self.goals.find(GUILD + 1, self.start().code))

    def test_a_database_from_when_there_was_one_goal_at_a_time(self):
        self.points.db.execute(
            "CREATE UNIQUE INDEX one_open_goal ON community_goals (guild_id) WHERE finished_at IS NULL"
        )
        self.goals = GoalStore(self.points)
        self.start()
        self.start()


class TopTest(GoalCase):
    def test_five_best_first_and_ties_go_to_whoever_got_there_first(self):
        goal = self.start(1000)
        for user_id, amount in ((1, 10), (2, 40), (3, 20), (4, 20), (5, 30), (6, 5)):
            self.earn(user_id, amount, NOW + HOUR)
        self.assertEqual(self.goals.top(goal), [(2, 40), (5, 30), (3, 20), (4, 20), (1, 10)])

    def test_only_points_for_the_goal(self):
        goal = self.start()
        self.earn(ALICE, 500, NOW - HOUR)
        self.earn(BOB, 10, NOW + HOUR)
        self.points.adjust(POINTS, GUILD, ALICE, 500, MOD, "oops", NOW + HOUR)
        self.assertEqual(self.goals.top(goal), [(BOB, 10)])

    def test_final_standings_dont_change(self):
        goal = self.start()
        self.earn(ALICE, 100, NOW + HOUR)
        finished = self.goals.finish(goal, NOW + 2 * HOUR)
        self.earn(BOB, 500, NOW + 3 * HOUR)
        self.assertEqual(self.goals.top(finished), [(ALICE, 100)])


class CardTest(GoalCase):
    def test_percent_only_says_100_at_the_target(self):
        self.assertEqual(percent(99_999, 100_000), "99.9%")

    def test_card_says_what_it_needs_to(self):
        goal = self.start(25_000, reward="A *shoutout*")
        text = card_text(goal_card(goal, 2220, [], "BAR"))
        self.assertIn("**Progress**\nBAR\n", text)
        self.assertIn("8.8% (2,220 / 25,000 XP)", text)
        self.assertIn("A \\*shoutout\\*", text)
        self.assertIn(f"<t:{int(NOW.timestamp())}:f>", text)
        self.assertIn(f"ID: {goal.code}", text)

    def test_card_lists_who_did_the_most(self):
        text = card_text(goal_card(self.start(), 50, [(ALICE, 30), (BOB, 20)], ""))
        self.assertIn("1. <@10>: 30\n2. <@20>: 20", text)
        self.assertNotIn("Most XP", card_text(goal_card(self.goals.get(1), 0, [], "")))

    def test_no_reward_means_no_reward_section(self):
        self.assertNotIn("Reward", card_text(goal_card(self.start(), 0, [], "")))

    def test_result_only_mentions_the_reward_if_they_reached_it(self):
        for earned, shown in ((50, False), (60, True)):
            goal = self.start(reward="Shoutout")
            self.earn(ALICE, earned, NOW)
            text = card_text(result_card(self.goals.finish(goal, NOW + HOUR), []))
            self.assertEqual("Shoutout" in text, shown)


class KeeperCase(GoalCase):
    def setUp(self):
        super().setUp()
        self.card = SimpleNamespace(edit=AsyncMock(), delete=AsyncMock())
        self.channel = SimpleNamespace(send=AsyncMock(), get_partial_message=lambda message_id: self.card)
        self.client = SimpleNamespace(
            goals=self.goals, points=self.points, bars=ProgressBars(None),
            get_partial_messageable=lambda channel_id, guild_id: self.channel,
        )
        self.keeper = self.client.goal_keeper = GoalKeeper(self.client)

    def shown(self):
        return card_text(self.card.edit.call_args.kwargs["view"])

    def result(self):
        self.channel.send.assert_awaited_once()
        return card_text(self.channel.send.call_args.kwargs["view"])


class KeeperTest(KeeperCase):
    async def test_card_only_changes_when_something_did(self):
        self.start()
        await self.keeper.check_all(NOW)
        await self.keeper.check_all(NOW + HOUR)
        self.assertEqual(self.card.edit.await_count, 1)
        self.earn(ALICE, 10, NOW + HOUR)
        await self.keeper.check_all(NOW + 2 * HOUR)
        self.assertEqual(self.card.edit.await_count, 2)
        self.assertIn("10.0%", self.shown())

    async def test_failed_edit_is_tried_again(self):
        self.start()
        self.card.edit.side_effect = [forbidden(), None]
        await self.keeper.check_all(NOW)
        await self.keeper.check_all(NOW)
        self.assertEqual(self.card.edit.await_count, 2)

    async def test_reaching_it_finishes_once(self):
        goal = self.start()
        self.earn(ALICE, 120, NOW + HOUR)
        await self.keeper.check_all(NOW + 2 * HOUR)
        self.earn(ALICE, 50, NOW + 3 * HOUR)
        await self.keeper.check_all(NOW + 4 * HOUR)
        self.assertTrue(self.goals.get(goal.id).reached)
        self.assertIn("120 / 100", self.shown())
        self.assertIn("120 / 100", self.result())
        self.assertIn("1. <@10>: 120", self.result())

    async def test_running_out_of_time(self):
        goal = self.start()
        self.earn(ALICE, 99, NOW + HOUR)
        await self.keeper.check_all(NOW + 7 * DAY)
        self.assertFalse(self.goals.get(goal.id).reached)
        self.assertIn("didn't reach it", self.shown())
        self.assertIn("didn't reach it", self.result())
        self.assertIn("99.0%", self.result())

    async def test_one_goal_ending_leaves_the_others_going(self):
        small, big = self.start(10), self.start(1000)
        self.earn(ALICE, 10, NOW)
        await self.keeper.check_all(NOW + HOUR)
        self.assertIn(f"ID: {small.code}", self.result())
        self.assertIsNone(self.goals.get(big.id).finished_at)


class CommandTest(KeeperCase):
    def run_command(self, name, message_id=7, can_send=True, **options):
        self.click = SimpleNamespace(
            client=self.client, guild_id=GUILD, channel_id=5, channel=None, created_at=NOW,
            user=SimpleNamespace(id=MOD), response=AsyncMock(), followup=AsyncMock(),
            app_permissions=discord.Permissions(view_channel=True, send_messages=can_send),
            original_response=AsyncMock(return_value=SimpleNamespace(id=message_id)),
        )
        group = GoalCommands()
        return group.get_command(name).callback(group, self.click, **options)

    def goal(self, place=0):
        # in the order they were started
        return self.goals.newest(GUILD, False, 25)[::-1][place]

    def reply(self):
        return self.click.followup.send.call_args.args[0]

    async def test_start_posts_a_card_for_each_goal(self):
        await self.run_command("start", target=100, days=7)
        goal = self.goal()
        self.assertEqual((goal.channel_id, goal.message_id, goal.ends_at - goal.starts_at), (5, 7, 7 * 86400))
        self.assertIn("0.0%", card_text(self.click.response.send_message.call_args.kwargs["view"]))
        await self.run_command("start", message_id=8, target=5, days=1)
        self.assertEqual((self.goal(0).message_id, self.goal(1).message_id), (7, 8))

    async def test_wont_start_where_it_cant_post(self):
        await self.run_command("start", can_send=False, target=100, days=7)
        self.assertIn("another channel", self.click.response.send_message.call_args.args[0])
        self.assertEqual(self.goals.newest(GUILD, False, 25), [])

    async def test_posting_again_replaces_the_old_card(self):
        await self.run_command("start", target=100, days=7)
        await self.run_command("post", message_id=8, code=self.goal().code)
        self.assertEqual(self.goal().message_id, 8)
        self.card.delete.assert_awaited_once()

    async def test_end_only_stops_that_one_and_posts_the_result(self):
        await self.run_command("start", target=100, days=7)
        await self.run_command("start", target=100, days=7)
        await self.run_command("end", code=f" {self.goal().code.lower()} ")
        self.assertIn("stopped this goal early", self.result())
        self.assertIn("The result is in <#5>", self.reply())
        self.assertIsNone(self.goal(1).finished_at)
        await self.run_command("end", code=self.goal().code)
        self.assertIn("already over", self.reply())
        await self.run_command("end", code="NOPE")
        self.assertIn("Couldn't find", self.click.response.send_message.call_args.args[0])

    async def test_end_says_so_if_the_result_couldnt_be_posted(self):
        self.start()
        self.channel.send.side_effect = forbidden()
        await self.run_command("end", code=self.goal().code)
        self.assertIn("couldn't post", self.reply())

    async def test_suggestions(self):
        over, going = self.goals.finish(self.start(), NOW), self.start()
        click = SimpleNamespace(client=self.client, guild_id=GUILD)
        commands = GoalCommands()
        [suggestion] = await commands.suggest_open_goals(click, "")
        self.assertEqual((suggestion.value, suggestion.name), (going.code, f"{going.code}: 0.0% (0 / 100 XP)"))
        everything = await commands.suggest_goals(click, "")
        self.assertEqual([choice.value for choice in everything], [going.code, over.code])
        [typed] = await commands.suggest_goals(click, over.code.lower())
        self.assertEqual(typed.value, over.code)


if __name__ == "__main__":
    unittest.main()
