# test_event_log.py - checks the event forms, who gets paid, and fixing events after, no discord needed
#
# python3 -m unittest

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from event_log import DetailsForm, DraftView, LogEventPanel, delete_event, open_edit, problem_with, summary
from event_store import EventDraft, EventStore
from points import PointsStore

GUILD = 1
LOGGER = 98
STAFF = 99
NOW = datetime(2026, 12, 23, 21, 0, tzinfo=timezone.utc)


def member(user_id, bot=False):
    return SimpleNamespace(id=user_id, bot=bot, display_name=f"member {user_id}")


ALICE, BOB, CAROL = member(10), member(20), member(30)


def make_draft(**changes):
    return EventDraft(**{"title": "Watch party", "participants": [ALICE, BOB], **changes})


class ProblemTest(unittest.TestCase):
    def test_good_events(self):
        self.assertIsNone(problem_with(make_draft()))
        self.assertIsNone(problem_with(make_draft(team_two={BOB.id}, winner=2)))

    def test_events_that_need_fixing(self):
        self.assertIn("title", problem_with(make_draft(title="")))
        self.assertIn("Bots", problem_with(make_draft(hosts=[member(5, bot=True)])))
        self.assertIn("Everyone is on Team 2", problem_with(make_draft(team_two={ALICE.id, BOB.id})))
        self.assertIn("before picking a winner", problem_with(make_draft(winner=1)))


class SummaryTest(unittest.TestCase):
    def test_teams_hosts_and_winner(self):
        text = summary(make_draft(hosts=[ALICE, CAROL], team_two={BOB.id}, winner=2), 3, LOGGER, 7)
        self.assertIn("**Hosted by** <@30>", text)
        self.assertIn("**Team 1**\n- <@10> `Host`\n\n**Team 2**\n- <@20>", text)
        self.assertIn("Winner: Team 2", text)
        self.assertIn("3 points each for 3 people", text)
        self.assertIn("event `7`", text)

    def test_longest_post_fits_in_a_discord_message(self):
        people = [member(10**19 + i) for i in range(30)]
        for hosts in (people[:5], people[25:]):
            draft = make_draft(title="*" * 80, hosts=hosts, participants=people[:25], description="*" * 200,
                               team_two={people[0].id}, winner=1)
            self.assertLessEqual(len(summary(draft, 1000, 10**19, 10**9)), 2000)


class StoreCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.points = PointsStore(":memory:")
        self.addCleanup(self.points.close)
        self.events = EventStore(self.points)

    def add(self, draft, amount=3, now=NOW):
        return self.events.add(GUILD, draft, amount, LOGGER, now)

    def totals(self):
        return dict(self.points.leaderboard(GUILD, NOW - timedelta(days=1)))


class DuplicateTest(StoreCase):
    def find(self, minutes, **changes):
        return self.events.find_duplicate(GUILD, make_draft(**changes), NOW + timedelta(minutes=minutes))

    def test_same_person_within_the_hour_is_a_repeat(self):
        event_id = self.add(make_draft())
        self.assertEqual(self.find(59, title="Other", participants=[BOB, CAROL]).id, event_id)
        self.assertEqual(self.find(59, title="Other", participants=[CAROL], hosts=[ALICE]).id, event_id)
        self.assertIsNone(self.find(1, participants=[CAROL]))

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
        event_id = self.add(make_draft(hosts=[ALICE], team_two={BOB.id}))
        self.assertTrue(self.events.update(GUILD, event_id, make_draft(participants=[BOB, CAROL]), STAFF))
        self.assertEqual(self.totals(), {BOB.id: 3, CAROL.id: 3})
        self.assertEqual(self.events.get(GUILD, event_id).draft.everyone(), [BOB.id, CAROL.id])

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
        self.events.delete(GUILD, event_id, STAFF)
        self.assertEqual(self.points.total(GUILD, ALICE.id), 0)

    def test_an_old_events_points_come_off_its_own_week(self):
        event_id = self.add(make_draft(), now=NOW - timedelta(days=14))
        self.points.adjust(GUILD, ALICE.id, 5, STAFF, "this week", NOW)
        self.events.delete(GUILD, event_id, STAFF)
        self.assertEqual(self.totals(), {ALICE.id: 5})


class FlowTest(StoreCase):
    def click(self, user_id=LOGGER, manage_events=True):
        return SimpleNamespace(
            client=SimpleNamespace(points=self.points, events=self.events, get_partial_messageable=MagicMock()),
            guild_id=GUILD, channel_id=5, user=SimpleNamespace(id=user_id), created_at=NOW,
            permissions=SimpleNamespace(manage_events=manage_events), response=AsyncMock(),
            followup=SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(id=6))),
        )

    async def post(self, draft):
        click = self.click()
        await DraftView(draft, None, can_post=True).save.callback(click)
        return click

    async def test_double_click_pays_once(self):
        view = DraftView(make_draft(hosts=[ALICE, CAROL]), None, can_post=True)
        first, second = self.click(), self.click()
        await view.save.callback(first)
        await view.save.callback(second)
        first.followup.send.assert_awaited_once()
        second.followup.send.assert_not_called()
        self.assertEqual(self.totals(), {ALICE.id: 30, BOB.id: 30, CAROL.id: 30})

    async def test_button_is_mods_only(self):
        panel, mod, other = LogEventPanel(), self.click(), self.click(manage_events=False)
        await panel.log_event.callback(mod)
        await panel.log_event.callback(other)
        mod.response.send_modal.assert_awaited_once()
        other.response.send_modal.assert_not_called()

    async def test_new_people_get_the_events_own_amount(self):
        self.points.set_event_points(GUILD, 5)
        await self.post(make_draft())
        self.points.set_event_points(GUILD, 1)
        self.events.update(GUILD, 1, make_draft(participants=[ALICE, BOB, CAROL]), STAFF)
        self.assertEqual(self.totals(), {ALICE.id: 5, BOB.id: 5, CAROL.id: 5})

    async def test_two_open_previews_of_one_event_warn_the_second_mod(self):
        await self.post(make_draft())
        late = await self.post(make_draft(title="Other", participants=[BOB, CAROL]))
        late.followup.send.assert_not_called()
        text = late.response.edit_message.call_args.kwargs["content"]
        self.assertIn("already logged by <@98>", text)
        self.assertIn("channels/1/5/6", text)
        self.assertIn("In both: <@20>\n", text)
        self.assertEqual(self.totals(), {ALICE.id: 30, BOB.id: 30})

        # they looked, and it really is a different event
        view = late.response.edit_message.call_args.kwargs["view"]
        await view.save.callback(self.click())
        self.assertEqual(self.totals(), {BOB.id: 60, ALICE.id: 30, CAROL.id: 30})

    async def test_staff_can_add_someone_and_the_post_changes(self):
        await self.post(make_draft(team_two={BOB.id}, winner=2))
        opened = self.click(STAFF)
        await open_edit(opened, 1)
        form = opened.response.send_modal.call_args.args[0]
        self.assertEqual([user.id for user in form.participants.default_values], [ALICE.id, BOB.id])

        form.hosts._values, form.event_title._value = [], "Watch party"
        form.participants._values = [ALICE, BOB, CAROL]
        submitted = self.click(STAFF)
        await form.on_submit(submitted)
        view = submitted.response.send_message.call_args.kwargs["view"]
        self.assertFalse(view.save.disabled)

        saved = self.click(STAFF)
        message = saved.client.get_partial_messageable.return_value.get_partial_message.return_value
        message.edit = AsyncMock()
        await view.save.callback(saved)
        text = message.edit.call_args.kwargs["content"]
        self.assertIn("**Team 1**\n- <@10>\n- <@30>", text)
        self.assertIn("logged by <@98>", text)
        self.assertEqual(self.totals(), {ALICE.id: 30, BOB.id: 30, CAROL.id: 30})

    async def test_delete_removes_the_post_and_points(self):
        await self.post(make_draft())
        click = self.click(STAFF)
        message = click.client.get_partial_messageable.return_value.get_partial_message.return_value
        message.delete = AsyncMock()
        await delete_event(click, 1)
        message.delete.assert_awaited_once()
        self.assertEqual(self.totals(), {})

    async def test_details_update_the_preview(self):
        form = DetailsForm(make_draft())
        form.description._value = ""
        form.team_two._values, form.winner._values = ["20"], ["1"]
        submit = self.click()
        await form.on_submit(submit)
        self.assertIn("Winner: Team 1", submit.response.edit_message.call_args.kwargs["content"])


if __name__ == "__main__":
    unittest.main()
