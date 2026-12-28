# test_event_log.py - checks the event forms, who gets paid, and fixing events after, no discord needed
#
# python3 -m unittest

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from gravekeeper.activity import ActivityLog
from gravekeeper.event_log import (
    ChangeView, LogEventPanel, delete_event, eventchannel, open_edit, open_form, parse_amount, problem_with,
    suggest_events, summary
)
from gravekeeper.event_store import EventDraft, EventStore
from gravekeeper.points import XP, PointsStore

GUILD = 1
LOGGER = 98
STAFF = 99
EVENTS_CHANNEL = 5
NOW = datetime(2026, 12, 23, 21, 0, tzinfo=timezone.utc)


def member(user_id, bot=False):
    # a real discord type, because forms check that when they get filled in
    user = discord.Object(user_id, type=discord.User)
    user.bot = bot
    return user


ALICE, BOB, CAROL = member(10), member(20), member(30)
LOGGER_MEMBER, STAFF_MEMBER = member(LOGGER), member(STAFF)


def make_draft(**changes):
    return EventDraft(**{"title": "Watch party", "xp": 30, "points": 30, "participants": [ALICE, BOB], **changes})


class ProblemTest(unittest.TestCase):
    def test_good_events(self):
        self.assertIsNone(problem_with(make_draft()))
        self.assertIsNone(problem_with(make_draft(xp=0)))
        self.assertIsNone(problem_with(make_draft(points=0)))

    def test_events_that_need_fixing(self):
        self.assertIn("title", problem_with(make_draft(title="")))
        self.assertIn("whole number", problem_with(make_draft(xp=None, points=None)))
        self.assertIn("both be 0", problem_with(make_draft(xp=0, points=0)))
        self.assertIn("Bots", problem_with(make_draft(hosts=[member(5, bot=True)])))

    def test_amounts(self):
        self.assertEqual([parse_amount(text) for text in ("0", " 75 ", "1000")], [0, 75, 1000])
        for text in ("", "-5", "1001", "2.5", "lots", "²"):
            self.assertIsNone(parse_amount(text), text)


class SummaryTest(unittest.TestCase):
    def test_hosts_amounts_and_id(self):
        text = summary(make_draft(hosts=[ALICE, CAROL], xp=75, points=50), LOGGER, "K7M2QP")
        self.assertIn("**Hosted by** <@30>", text)
        self.assertIn("**Participants**\n- <@10> `Host`\n- <@20>", text)
        self.assertIn("75 XP and 50 points each for 3 people", text)
        self.assertTrue(text.endswith("\n-# logged by <@98> • ID: K7M2QP"))

    def test_longest_post_fits_in_a_discord_message(self):
        people = [member(10**19 + i) for i in range(30)]
        for hosts in (people[:5], people[25:]):
            draft = make_draft(title="*" * 80, hosts=hosts, participants=people[:25], description="*" * 200,
                               xp=1000, points=1000)
            self.assertLessEqual(len(summary(draft, 10**19, "K7M2QPXY")), 2000)


class StoreCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.points = PointsStore(":memory:")
        self.addCleanup(self.points.close)
        self.events = EventStore(self.points)

    def add(self, draft, now=NOW):
        return self.events.add(GUILD, draft, LOGGER, now)

    def totals(self):
        return dict(self.points.leaderboard(GUILD, NOW - timedelta(days=1)))


class DuplicateTest(StoreCase):
    def find(self, minutes, **changes):
        return self.events.find_duplicate(GUILD, make_draft(**changes), NOW + timedelta(minutes=minutes))

    def test_same_person_within_the_hour_is_a_repeat(self):
        event_id = self.add(make_draft())
        self.assertEqual(self.find(59, title="Other", participants=[BOB, CAROL]).id, event_id)
        self.assertIsNone(self.find(1, participants=[CAROL]))

    def test_hosting_two_events_in_a_row_is_not_a_repeat(self):
        self.add(make_draft(hosts=[CAROL]))
        self.assertIsNone(self.find(1, participants=[member(40)], hosts=[CAROL]))

    def test_a_different_event_later_is_not_a_repeat(self):
        self.add(make_draft())
        self.assertIsNone(self.find(61, title="Community night"))

    def test_same_title_is_a_repeat_for_a_day(self):
        event_id = self.add(make_draft())
        self.assertEqual(self.find(23 * 60, title="WATCH PARTY").id, event_id)
        self.assertIsNone(self.find(25 * 60))

    def test_deleted_events_and_other_servers_dont_count(self):
        event_id = self.add(make_draft())
        self.assertIsNone(self.events.find_duplicate(2, make_draft(), NOW))
        self.events.delete(GUILD, event_id, STAFF)
        self.assertIsNone(self.find(1))


class FixTest(StoreCase):
    def test_people_added_get_points_and_people_removed_lose_them(self):
        event_id = self.add(make_draft(hosts=[ALICE]))
        self.assertTrue(self.events.update(GUILD, event_id, make_draft(participants=[BOB, CAROL]), STAFF))
        self.assertEqual(self.totals(), {BOB.id: 30, CAROL.id: 30})
        self.assertEqual(self.events.get(GUILD, event_id).draft.everyone(), [BOB.id, CAROL.id])

    def test_changing_the_amount_changes_what_everyone_got(self):
        event_id = self.add(make_draft())
        self.events.update(GUILD, event_id, make_draft(xp=75, points=50, participants=[ALICE, CAROL]), STAFF)
        self.assertEqual(self.totals(), {ALICE.id: 75, CAROL.id: 75})
        self.assertEqual(self.points.balance(GUILD, ALICE.id), 50)
        self.events.delete(GUILD, event_id, STAFF)
        self.assertEqual(self.totals(), {})
        self.assertEqual(self.points.balance(GUILD, ALICE.id), 0)

    def test_an_event_can_give_only_one_kind(self):
        event_id = self.add(make_draft(points=0))
        self.assertEqual((self.points.total(GUILD, ALICE.id), self.points.balance(GUILD, ALICE.id)), (30, 0))
        self.events.update(GUILD, event_id, make_draft(xp=0, points=20), STAFF)
        self.assertEqual((self.points.total(GUILD, ALICE.id), self.points.balance(GUILD, ALICE.id)), (0, 20))

    def test_the_staff_log_keeps_xp_and_points_apart(self):
        event_id = self.add(make_draft(points=20))
        self.events.update(GUILD, event_id, make_draft(points=50), STAFF)
        log = ActivityLog(self.points)
        self.assertEqual({total.kind: total.points for total in log.totals(GUILD, ALICE.id)},
                         {"events": 30, "event points": 50})
        code = self.events.get(GUILD, event_id).code
        titles = {entry.title for entry in log.entries(GUILD, ALICE.id)}
        self.assertEqual(titles, {f"Watch party ({code})"})

    def test_an_event_can_only_be_deleted_once(self):
        event_id = self.add(make_draft())
        self.assertFalse(self.events.delete(2, event_id, STAFF))
        self.assertTrue(self.events.delete(GUILD, event_id, STAFF))
        self.assertFalse(self.events.delete(GUILD, event_id, STAFF))
        self.assertFalse(self.events.update(GUILD, event_id, make_draft(), STAFF))
        self.assertEqual(self.points.total(GUILD, ALICE.id), 0)

    def test_deleting_after_a_reset_doesnt_go_negative(self):
        event_id = self.add(make_draft())
        self.points.reset(GUILD, [ALICE.id], STAFF, "test", NOW)
        self.events.update(GUILD, event_id, make_draft(xp=75), STAFF)
        self.events.delete(GUILD, event_id, STAFF)
        self.assertEqual(self.points.total(GUILD, ALICE.id), 0)

    def test_an_old_events_points_come_off_its_own_week(self):
        event_id = self.add(make_draft(), now=NOW - timedelta(days=14))
        self.points.adjust(XP, GUILD, ALICE.id, 5, STAFF, "this week", NOW)
        self.events.delete(GUILD, event_id, STAFF)
        self.assertEqual(self.totals(), {ALICE.id: 5})


class OldEventsTest(unittest.TestCase):
    # events from when there were teams, and one ledger row paid both xp and points
    def setUp(self):
        self.points = PointsStore(":memory:")
        self.addCleanup(self.points.close)
        db = self.points.db
        db.executescript("""
            DROP TABLE IF EXISTS community_events;
            CREATE TABLE community_events (
                id INTEGER PRIMARY KEY, guild_id INTEGER NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL,
                winner INTEGER NOT NULL, points INTEGER NOT NULL, logged_by INTEGER NOT NULL,
                logged_at REAL NOT NULL, channel_id INTEGER, message_id INTEGER, deleted_by INTEGER
            );
            CREATE TABLE event_attendance (
                event_id INTEGER NOT NULL, user_id INTEGER NOT NULL, hosted INTEGER NOT NULL,
                played INTEGER NOT NULL, team_two INTEGER NOT NULL, ledger_id INTEGER NOT NULL,
                PRIMARY KEY (event_id, user_id)
            );
        """)
        with db:
            db.execute("INSERT INTO community_events VALUES (4, ?, 'Old one', 'hi', 2, 30, ?, ?, 5, 6, NULL)",
                       (GUILD, LOGGER, NOW.timestamp()))
            for user in (ALICE, BOB):
                ledger_id = self.points.earn(GUILD, user.id, 30, "event 4", NOW.timestamp())
                db.execute("INSERT INTO event_attendance VALUES (4, ?, 0, 1, ?, ?)",
                           (user.id, user is BOB, ledger_id))
        self.events = EventStore(self.points)

    def both(self, user):
        return self.points.total(GUILD, user.id), self.points.balance(GUILD, user.id)

    def test_it_still_opens_and_keeps_its_id(self):
        event = self.events.get(GUILD, 4)
        self.assertEqual((event.draft.title, event.draft.xp, event.draft.points), ("Old one", 30, 30))
        self.assertEqual((event.draft.everyone(), event.message_id), ([ALICE.id, BOB.id], 6))
        self.assertEqual(EventStore(self.points).get(GUILD, 4).code, event.code)

    def test_editing_and_deleting(self):
        self.assertEqual(self.both(BOB), (30, 30))
        self.events.update(GUILD, 4, make_draft(xp=35, points=20, participants=[ALICE]), STAFF)
        self.assertEqual((self.both(ALICE), self.both(BOB)), ((35, 20), (0, 0)))
        self.events.delete(GUILD, 4, STAFF)
        self.assertEqual(self.both(ALICE), (0, 0))

    def test_deleting_without_an_edit(self):
        self.events.delete(GUILD, 4, STAFF)
        self.assertEqual((self.both(ALICE), self.both(BOB)), ((0, 0), (0, 0)))


class FlowTest(StoreCase):
    def setUp(self):
        super().setUp()
        self.events.set_channel(GUILD, EVENTS_CHANNEL)
        self.channel = MagicMock()
        self.channel.send = AsyncMock(return_value=SimpleNamespace(id=6))
        self.old_post = self.channel.get_partial_message.return_value
        self.old_post.edit, self.old_post.delete = AsyncMock(), AsyncMock()

    def click(self, user=LOGGER_MEMBER, manage_events=True):
        get_channel = MagicMock(return_value=self.channel)
        return SimpleNamespace(
            client=SimpleNamespace(points=self.points, events=self.events, get_partial_messageable=get_channel),
            guild_id=GUILD, channel_id=77, user=user, created_at=NOW,
            permissions=SimpleNamespace(manage_events=manage_events), response=AsyncMock(),
            followup=AsyncMock(), edit_original_response=AsyncMock(),
        )

    async def submit(self, form, title="Watch party", people=(ALICE, BOB), xp="30", points="30", about="",
                     user=STAFF_MEMBER):
        form.event_title._value, form.description._value = title, about
        form.participants._values, form.xp._value, form.points._value = list(people), xp, points
        click = self.click(user)
        await form.on_submit(click)
        return click

    async def log(self, **typed):
        # someone runs /logevent and submits the form
        click = self.click()
        await open_form(click)
        return await self.submit(click.response.send_modal.call_args.args[0], user=LOGGER_MEMBER, **typed)

    async def open_edit(self):
        # what /editevent opens for the only event there is
        click = self.click(STAFF_MEMBER)
        await open_edit(click, f" {self.events.get(GUILD, 1).code.lower()}")
        return click.response.send_modal.call_args.args[0]

    def reply(self, click):
        return click.edit_original_response.call_args.kwargs["content"]

    async def test_submitting_the_form_posts_it_right_away(self):
        click = await self.log(xp="75", points="50", about="week 3")
        click.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        text = self.channel.send.call_args.args[0]
        self.assertIn("week 3", text)
        self.assertIn("75 XP and 50 points each for 3 people", text)
        self.assertEqual(self.totals(), {ALICE.id: 75, BOB.id: 75, LOGGER: 75})
        self.assertEqual(self.points.balance(GUILD, ALICE.id), 50)

    async def test_a_mistake_keeps_what_the_mod_typed(self):
        click = await self.log(title="Movie night", xp="lots", about="week 3")
        self.assertIn("Not posted yet", click.response.send_message.call_args.args[0])
        self.assertEqual(self.totals(), {})

        again = self.click()
        await click.response.send_message.call_args.kwargs["view"].edit.callback(again)
        form = again.response.send_modal.call_args.args[0]
        self.assertEqual((form.event_title.default, form.xp.default, form.points.default, form.description.default),
                         ("Movie night", "lots", "30", "week 3"))
        self.assertEqual([user.id for user in form.participants.default_values], [ALICE.id, BOB.id])
        await self.submit(form)
        self.channel.send.assert_awaited_once()
        self.assertEqual(self.totals(), {ALICE.id: 30, BOB.id: 30, LOGGER: 30})

    async def test_button_is_mods_only(self):
        panel, mod, other = LogEventPanel(), self.click(), self.click(manage_events=False)
        await panel.log_event.callback(mod)
        await panel.log_event.callback(other)
        mod.response.send_modal.assert_awaited_once()
        other.response.send_modal.assert_not_called()

    async def test_the_form_starts_at_the_usual_amount(self):
        self.points.set_event_points(GUILD, 40)
        click = self.click()
        await open_form(click)
        form = click.response.send_modal.call_args.args[0]
        self.assertEqual((form.xp.default, form.points.default), ("40", "40"))

    async def test_no_events_channel_means_no_form(self):
        click = self.click()
        click.guild_id = 2
        await open_form(click)
        click.response.send_modal.assert_not_called()
        self.assertIn("/eventchannel", click.response.send_message.call_args.args[0])

    async def test_it_goes_in_the_events_channel_and_the_mod_gets_the_id(self):
        click = await self.log()
        click.client.get_partial_messageable.assert_called_with(EVENTS_CHANNEL, guild_id=GUILD)
        code = self.events.get(GUILD, 1).code
        self.assertIn(f"ID: {code}", self.channel.send.call_args.args[0])
        self.assertIn(f"Event {code} is logged", self.reply(click))
        self.assertIn(f"/editevent {code}", self.reply(click))

    async def test_a_failed_post_can_be_retried_without_paying_twice(self):
        self.channel.send.side_effect = discord.Forbidden(SimpleNamespace(status=403, reason=""), "no access")
        click = await self.log()
        self.assertIn("couldn't post it", self.reply(click))
        self.channel.send.side_effect = None
        await self.submit(await self.open_edit())
        self.assertEqual(self.events.get(GUILD, 1).message_id, 6)
        self.assertEqual(self.totals(), {ALICE.id: 30, BOB.id: 30, LOGGER: 30})

    async def test_editing_an_event_whose_post_was_deleted_posts_it_again(self):
        await self.log()
        self.old_post.edit.side_effect = discord.NotFound(SimpleNamespace(status=404, reason=""), "gone")
        await self.submit(await self.open_edit())
        self.assertEqual(self.channel.send.await_count, 2)

    async def test_picking_a_channel(self):
        for can_send, everyone_sees, reply in (
            (False, True, "not allowed"), (True, True, "will be posted"), (True, False, "Not everyone can see")
        ):
            me, everyone = object(), object()
            channel = SimpleNamespace(id=8, mention="<#8>", permissions_for=lambda who: SimpleNamespace(
                view_channel=who is me or everyone_sees, send_messages=can_send
            ))
            click = self.click()
            click.guild = SimpleNamespace(me=me, default_role=everyone)
            await eventchannel.callback(click, channel)
            self.assertIn(reply, click.response.send_message.call_args.args[0])
            self.assertEqual(self.events.channel(GUILD), 8 if can_send else EVENTS_CHANNEL)

    async def test_a_repeat_asks_before_posting(self):
        await self.log()
        late = await self.log(title="Other", people=[BOB, CAROL])
        self.channel.send.assert_awaited_once()
        text = late.response.send_message.call_args.args[0]
        self.assertIn("already logged by <@98>", text)
        self.assertIn("channels/1/5/6", text)
        self.assertIn("In both: <@20>\n", text)
        self.assertEqual(self.totals(), {ALICE.id: 30, BOB.id: 30, LOGGER: 30})

        # they looked, and it really is a different event. a double click still pays once
        view = late.response.send_message.call_args.kwargs["view"]
        await view.post.callback(self.click())
        await view.post.callback(self.click())
        self.assertEqual(self.totals(), {BOB.id: 60, LOGGER: 60, ALICE.id: 30, CAROL.id: 30})

    async def test_another_repeat_while_reading_the_warning_asks_again(self):
        await self.log()
        late = await self.log(title="Other", people=[BOB, CAROL])
        self.events.add(GUILD, make_draft(title="Third", participants=[CAROL]), STAFF, NOW + timedelta(minutes=1))
        click = self.click()
        await late.response.send_message.call_args.kwargs["view"].post.callback(click)
        self.assertIn("Third", click.response.edit_message.call_args.kwargs["content"])
        self.assertEqual(self.totals(), {ALICE.id: 30, BOB.id: 30, CAROL.id: 30, LOGGER: 30})

    async def test_submitting_an_edit_saves_it_right_away(self):
        await self.log()
        form = await self.open_edit()
        self.assertEqual([user.id for user in form.participants.default_values], [ALICE.id, BOB.id])
        click = await self.submit(form, people=[ALICE, CAROL], xp="35", points="20")
        click.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        self.assertIn("35 XP and 20 points", self.reply(click))
        text = self.old_post.edit.call_args.kwargs["content"]
        self.assertIn("- <@10>\n- <@30>", text)
        # still hosted by whoever logged it, not by the mod who edited it
        self.assertIn("**Hosted by** <@98>", text)
        self.assertIn("logged by <@98>", text)
        self.assertEqual(self.totals(), {ALICE.id: 35, CAROL.id: 35, LOGGER: 35})
        self.assertEqual(self.points.balance(GUILD, ALICE.id), 20)

    async def test_editing_an_older_event_keeps_all_its_hosts(self):
        self.events.add(GUILD, make_draft(hosts=[ALICE, CAROL]), LOGGER, NOW)
        await self.submit(await self.open_edit(), title="Movie night", points="20")
        draft = self.events.get(GUILD, 1).draft
        self.assertEqual([host.id for host in draft.hosts], [ALICE.id, CAROL.id])
        self.assertEqual(self.totals(), {ALICE.id: 30, BOB.id: 30, CAROL.id: 30})
        self.assertEqual(self.points.balance(GUILD, CAROL.id), 20)

    async def test_an_edit_with_a_mistake_isnt_saved_until_its_fixed(self):
        await self.log()
        click = await self.submit(await self.open_edit(), title="Movie night", points="")
        self.assertIn("Not saved yet", click.response.send_message.call_args.args[0])
        self.assertEqual(self.totals(), {ALICE.id: 30, BOB.id: 30, LOGGER: 30})

        again = self.click(STAFF_MEMBER)
        await click.response.send_message.call_args.kwargs["view"].edit.callback(again)
        form = again.response.send_modal.call_args.args[0]
        self.assertEqual(form.event_title.default, "Movie night")
        await self.submit(form, title="Movie night", xp="50")
        self.assertEqual(self.totals(), {ALICE.id: 50, BOB.id: 50, LOGGER: 50})

    async def test_the_edit_button_opens_the_newest_version(self):
        click, opened = await self.log(), self.click(STAFF_MEMBER)
        # another mod changes it while this message is open
        self.events.update(GUILD, 1, make_draft(xp=50, description="week 3"), STAFF)
        await click.edit_original_response.call_args.kwargs["view"].edit.callback(opened)
        form = opened.response.send_modal.call_args.args[0]
        self.assertEqual((form.xp.default, form.points.default, form.description.default), ("50", "30", "week 3"))

    async def test_editing_a_deleted_event(self):
        await self.log()
        form, view, click = await self.open_edit(), ChangeView(self.events.get(GUILD, 1)), self.click(STAFF_MEMBER)
        self.events.delete(GUILD, 1, STAFF)
        self.assertIn("deleted", self.reply(await self.submit(form)))
        await view.edit.callback(click)
        click.response.send_modal.assert_not_called()
        self.assertEqual(self.totals(), {})

    async def test_suggestions_find_events_by_title_or_id(self):
        await self.log()
        code = self.events.get(GUILD, 1).code
        for typed in ("", "watch", code.lower()):
            self.assertEqual([choice.value for choice in await suggest_events(self.click(), typed)], [code])
        self.assertEqual(await suggest_events(self.click(), "movie"), [])
        self.events.delete(GUILD, 1, STAFF)
        self.assertEqual(await suggest_events(self.click(), ""), [])

    async def test_delete_removes_the_post_and_points(self):
        await self.log()
        await delete_event(self.click(STAFF_MEMBER), self.events.get(GUILD, 1).code)
        self.old_post.delete.assert_awaited_once()
        self.assertEqual(self.totals(), {})


if __name__ == "__main__":
    unittest.main()
