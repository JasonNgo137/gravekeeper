# event_store.py - remembers logged events, so doubles get caught and staff can fix them later
#
# points still go through the ledger in points.py. this just keeps track of which rows belong to which event

from dataclasses import dataclass, field
from datetime import timedelta
from typing import NamedTuple, Optional

import discord

SCHEMA = """
CREATE TABLE IF NOT EXISTS community_events (
    id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    winner INTEGER NOT NULL,
    points INTEGER NOT NULL,
    logged_by INTEGER NOT NULL,
    logged_at REAL NOT NULL,
    channel_id INTEGER,
    message_id INTEGER,
    deleted_by INTEGER
);

CREATE TABLE IF NOT EXISTS event_attendance (
    event_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    hosted INTEGER NOT NULL,
    played INTEGER NOT NULL,
    team_two INTEGER NOT NULL,
    ledger_id INTEGER NOT NULL,
    PRIMARY KEY (event_id, user_id)
);
"""

NO_WINNER = 0

# two mods logging the same event usually do it right after it ends
SAME_PEOPLE = timedelta(hours=1)
# if the title matches too, it's probably someone logging it late
SAME_TITLE = timedelta(hours=24)


@dataclass
class EventDraft:
    # what's in the forms. hosts and participants are discord members, team_two is their ids
    title: str = ""
    hosts: list = field(default_factory=list)
    participants: list = field(default_factory=list)
    description: str = ""
    team_two: set = field(default_factory=set)
    winner: int = NO_WINNER

    def everyone(self):
        # hosts get points too, and someone who hosted and played only counts once
        return list(dict.fromkeys(member.id for member in self.hosts + self.participants))


class LoggedEvent(NamedTuple):
    id: int
    draft: EventDraft
    points: int
    logged_by: int
    channel_id: Optional[int]
    message_id: Optional[int]


class EventStore:
    def __init__(self, points):
        self.points = points
        self.db = points.db
        self.db.executescript(SCHEMA)

    def find_duplicate(self, guild_id, draft, now):
        # the newest event that looks like this one, or None
        people = draft.everyone()
        marks = ", ".join("?" * len(people))
        row = self.db.execute(
            f"""
            SELECT id FROM community_events
            WHERE guild_id = ? AND deleted_by IS NULL
            AND (logged_at > ? OR (logged_at > ? AND title = ? COLLATE NOCASE))
            AND id IN (SELECT event_id FROM event_attendance WHERE user_id IN ({marks}))
            ORDER BY logged_at DESC
            """,
            (guild_id, (now - SAME_PEOPLE).timestamp(), (now - SAME_TITLE).timestamp(),
             draft.title, *people),
        ).fetchone()
        return self.get(guild_id, row[0]) if row else None

    def get(self, guild_id, event_id):
        row = self.db.execute(
            """
            SELECT title, description, winner, points, logged_by, channel_id, message_id
            FROM community_events WHERE guild_id = ? AND id = ? AND deleted_by IS NULL
            """,
            (guild_id, event_id),
        ).fetchone()
        if row is None:
            return None
        title, description, winner, *rest = row
        draft = EventDraft(title, description=description, winner=winner)
        for user_id, hosted, played, team_two in self.db.execute(
            "SELECT user_id, hosted, played, team_two FROM event_attendance WHERE event_id = ? ORDER BY rowid",
            (event_id,),
        ):
            # just the id is enough for the form to show them as picked
            member = discord.Object(user_id, type=discord.User)
            if hosted:
                draft.hosts.append(member)
            if played:
                draft.participants.append(member)
            if team_two:
                draft.team_two.add(user_id)
        return LoggedEvent(event_id, draft, *rest)

    def add(self, guild_id, draft, amount, logged_by, now):
        # saves the event and pays everyone, all or nothing
        with self.db:
            event_id = self.db.execute(
                """
                INSERT INTO community_events (guild_id, title, description, winner, points, logged_by, logged_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (guild_id, draft.title, draft.description, draft.winner, amount, logged_by, now.timestamp()),
            ).lastrowid
            ledger_ids = {
                user_id: self.points.earn(guild_id, user_id, amount, f"event {event_id}", now.timestamp())
                for user_id in draft.everyone()
            }
            self._save_people(event_id, draft, ledger_ids)
        return event_id

    def set_post(self, event_id, channel_id, message_id):
        with self.db:
            self.db.execute(
                "UPDATE community_events SET channel_id = ?, message_id = ? WHERE id = ?",
                (channel_id, message_id, event_id),
            )

    def update(self, guild_id, event_id, draft, mod_id):
        # new people get what everyone else got, removed people get theirs taken back. False if the event is gone
        with self.db:
            row = self.db.execute(
                "SELECT points, logged_at FROM community_events WHERE guild_id = ? AND id = ? AND deleted_by IS NULL",
                (guild_id, event_id),
            ).fetchone()
            if row is None:
                return False
            amount, logged_at = row
            old_ids = self._ledger_ids(event_id)
            everyone = draft.everyone()
            for user_id in old_ids.keys() - set(everyone):
                self.points.take_back(old_ids[user_id], f"event {event_id} edited by {mod_id}")
            # dated like the original so it lands in the right week
            new_ids = {
                user_id: old_ids.get(user_id)
                or self.points.earn(guild_id, user_id, amount, f"event {event_id}", logged_at)
                for user_id in everyone
            }

            self.db.execute(
                "UPDATE community_events SET title = ?, description = ?, winner = ? WHERE id = ?",
                (draft.title, draft.description, draft.winner, event_id),
            )
            self.db.execute("DELETE FROM event_attendance WHERE event_id = ?", (event_id,))
            self._save_people(event_id, draft, new_ids)
        return True

    def delete(self, guild_id, event_id, mod_id):
        # takes the points back. the row stays so there's a record of who deleted it
        with self.db:
            deleted = self.db.execute(
                "UPDATE community_events SET deleted_by = ? WHERE guild_id = ? AND id = ? AND deleted_by IS NULL",
                (mod_id, guild_id, event_id),
            )
            if deleted.rowcount == 0:
                return False
            for ledger_id in self._ledger_ids(event_id).values():
                self.points.take_back(ledger_id, f"event {event_id} deleted by {mod_id}")
        return True

    def _ledger_ids(self, event_id):
        # {user_id: the ledger row that paid them}
        return dict(self.db.execute("SELECT user_id, ledger_id FROM event_attendance WHERE event_id = ?", (event_id,)))

    def _save_people(self, event_id, draft, ledger_ids):
        hosts = {member.id for member in draft.hosts}
        players = {member.id for member in draft.participants}
        self.db.executemany(
            "INSERT INTO event_attendance VALUES (?, ?, ?, ?, ?, ?)",
            [(event_id, user_id, user_id in hosts, user_id in players, user_id in draft.team_two, ledger_id)
             for user_id, ledger_id in ledger_ids.items()],
        )
