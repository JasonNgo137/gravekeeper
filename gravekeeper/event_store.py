# event_store.py - remembers logged events, so doubles get caught and staff can fix them later
#
# points still go through the ledger in points.py. this just keeps track of which rows belong to which event

from dataclasses import dataclass, field
from datetime import timedelta
from typing import NamedTuple, Optional

import discord

from gravekeeper.codes import add_codes, new_code

SCHEMA = """
CREATE TABLE IF NOT EXISTS community_events (
    id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    xp INTEGER NOT NULL,
    points INTEGER NOT NULL,
    logged_by INTEGER NOT NULL,
    logged_at REAL NOT NULL,
    channel_id INTEGER,
    message_id INTEGER,
    deleted_by INTEGER
);

-- the public channel every event gets posted in
CREATE TABLE IF NOT EXISTS event_channels (
    guild_id INTEGER PRIMARY KEY,
    channel_id INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS event_attendance (
    event_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    hosted INTEGER NOT NULL,
    played INTEGER NOT NULL,
    -- the ledger rows that paid them. empty if the event didn't give any of that kind
    xp_ledger_id INTEGER,
    points_ledger_id INTEGER,
    PRIMARY KEY (event_id, user_id)
);
"""

# events used to have teams and a winner, and one ledger row that paid both xp and points.
# for those, both ids are the same row
SET_OLD_TABLES_ASIDE = """
BEGIN;
ALTER TABLE community_events RENAME TO old_events;
ALTER TABLE event_attendance RENAME TO old_attendance;
"""
COPY_OLD_TABLES = """
INSERT INTO community_events
SELECT id, guild_id, title, description, points, points, logged_by, logged_at, channel_id, message_id, deleted_by
FROM old_events;
INSERT INTO event_attendance
SELECT event_id, user_id, hosted, played, ledger_id, ledger_id FROM old_attendance ORDER BY rowid;
DROP TABLE old_events;
DROP TABLE old_attendance;
COMMIT;
"""

# two mods logging the same event usually do it right after it ends
SAME_PEOPLE = timedelta(hours=1)
# if the title matches too, it's probably someone logging it late
SAME_TITLE = timedelta(hours=24)


@dataclass
class EventDraft:
    # what's in the form. hosts and participants are discord members, and the host is whoever logs it.
    # older events can have other hosts, or several
    # xp and points are what each person gets, or None if the mod typed something that isn't a number
    title: str = ""
    xp: Optional[int] = None
    points: Optional[int] = None
    # what they typed in that case, xp and points, so the form can show it again
    typed_amounts: Optional[tuple] = None
    hosts: list = field(default_factory=list)
    participants: list = field(default_factory=list)
    description: str = ""

    def everyone(self):
        # hosts get points too, and someone who hosted and played only counts once
        return list(dict.fromkeys(member.id for member in self.hosts + self.participants))


class LoggedEvent(NamedTuple):
    # code is the id people see, the number is just for us
    id: int
    code: str
    draft: EventDraft
    logged_by: int
    channel_id: Optional[int]
    message_id: Optional[int]


class EventStore:
    def __init__(self, points):
        self.points = points
        self.db = points.db
        if "winner" in {column[1] for column in self.db.execute("PRAGMA table_info(community_events)")}:
            self.db.executescript(SET_OLD_TABLES_ASIDE + SCHEMA + COPY_OLD_TABLES)
        else:
            self.db.executescript(SCHEMA)
        add_codes(self.db, "community_events")

    def channel(self, guild_id):
        row = self.db.execute("SELECT channel_id FROM event_channels WHERE guild_id = ?", (guild_id,)).fetchone()
        return row[0] if row else None

    def set_channel(self, guild_id, channel_id):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO event_channels VALUES (?, ?)", (guild_id, channel_id))

    def find_duplicate(self, guild_id, draft, now):
        # the newest event that looks like this one, or None. only goes by who took part,
        # or a mod who logs two events in a row would get a warning just for hosting both
        people = [member.id for member in draft.participants]
        marks = ", ".join("?" * len(people))
        row = self.db.execute(
            f"""
            SELECT id FROM community_events
            WHERE guild_id = ? AND deleted_by IS NULL
            AND (logged_at > ? OR (logged_at > ? AND title = ? COLLATE NOCASE))
            AND id IN (SELECT event_id FROM event_attendance WHERE played AND user_id IN ({marks}))
            ORDER BY logged_at DESC
            """,
            (guild_id, (now - SAME_PEOPLE).timestamp(), (now - SAME_TITLE).timestamp(),
             draft.title, *people),
        ).fetchone()
        return self.get(guild_id, row[0]) if row else None

    def find(self, guild_id, code):
        row = self.db.execute("SELECT id FROM community_events WHERE code = ?", (code,)).fetchone()
        return self.get(guild_id, row[0]) if row else None

    def newest(self, guild_id, search, limit):
        # (code, title) of the latest events with that in either one
        return self.db.execute(
            """
            SELECT code, title FROM community_events
            WHERE guild_id = ? AND deleted_by IS NULL AND INSTR(UPPER(code || ' ' || title), UPPER(?))
            ORDER BY id DESC LIMIT ?
            """,
            (guild_id, search, limit),
        ).fetchall()

    def get(self, guild_id, event_id):
        row = self.db.execute(
            """
            SELECT code, title, description, xp, points, logged_by, channel_id, message_id
            FROM community_events WHERE guild_id = ? AND id = ? AND deleted_by IS NULL
            """,
            (guild_id, event_id),
        ).fetchone()
        if row is None:
            return None
        code, title, description, xp, points, *rest = row
        draft = EventDraft(title, xp, points, description=description)
        for user_id, hosted, played in self.db.execute(
            "SELECT user_id, hosted, played FROM event_attendance WHERE event_id = ? ORDER BY rowid",
            (event_id,),
        ):
            # just the id is enough for the form to show them as picked
            member = discord.Object(user_id, type=discord.User)
            if hosted:
                draft.hosts.append(member)
            if played:
                draft.participants.append(member)
        return LoggedEvent(event_id, code, draft, *rest)

    def add(self, guild_id, draft, logged_by, now):
        # saves the event and pays everyone, all or nothing
        with self.db:
            event_id = self.db.execute(
                """
                INSERT INTO community_events
                (guild_id, title, description, xp, points, logged_by, logged_at, code)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (guild_id, draft.title, draft.description, draft.xp, draft.points, logged_by, now.timestamp(),
                 new_code(self.db, "community_events")),
            ).lastrowid
            paid = {
                user_id: self._pay(guild_id, user_id, event_id, draft, now.timestamp())
                for user_id in draft.everyone()
            }
            self._save_people(event_id, draft, paid)
        return event_id

    def set_post(self, event_id, channel_id, message_id):
        with self.db:
            self.db.execute(
                "UPDATE community_events SET channel_id = ?, message_id = ? WHERE id = ?",
                (channel_id, message_id, event_id),
            )

    def update(self, guild_id, event_id, draft, mod_id):
        # pays new people, takes it back from removed ones, and swaps everyone's if the xp or points changed.
        # False if the event is gone
        with self.db:
            row = self.db.execute(
                """
                SELECT xp, points, logged_at FROM community_events
                WHERE guild_id = ? AND id = ? AND deleted_by IS NULL
                """,
                (guild_id, event_id),
            ).fetchone()
            if row is None:
                return False
            *old_amounts, logged_at = row
            same_amounts = old_amounts == [draft.xp, draft.points]
            old_paid = self._paid(event_id)
            everyone = draft.everyone()
            why = f"edited by {mod_id}"
            for user_id in old_paid.keys() - set(everyone):
                self._take_back(event_id, old_paid[user_id], why)
            paid = {}
            for user_id in everyone:
                if user_id in old_paid:
                    paid[user_id] = old_paid[user_id]
                    # if they were reset since, there's nothing to swap
                    if same_amounts or not self._take_back(event_id, old_paid[user_id], why):
                        continue
                # dated like the original so it lands in the right week
                paid[user_id] = self._pay(guild_id, user_id, event_id, draft, logged_at)

            self.db.execute(
                "UPDATE community_events SET title = ?, description = ?, xp = ?, points = ? WHERE id = ?",
                (draft.title, draft.description, draft.xp, draft.points, event_id),
            )
            self.db.execute("DELETE FROM event_attendance WHERE event_id = ?", (event_id,))
            self._save_people(event_id, draft, paid)
        return True

    def delete(self, guild_id, event_id, mod_id):
        # takes the xp and points back. the row stays so there's a record of who deleted it
        with self.db:
            deleted = self.db.execute(
                "UPDATE community_events SET deleted_by = ? WHERE guild_id = ? AND id = ? AND deleted_by IS NULL",
                (mod_id, guild_id, event_id),
            )
            if deleted.rowcount == 0:
                return False
            for ledger_ids in self._paid(event_id).values():
                self._take_back(event_id, ledger_ids, f"deleted by {mod_id}")
        return True

    def _pay(self, guild_id, user_id, event_id, draft, timestamp):
        # xp and points get a row each, and the views in points.py tell them apart by the reason.
        # returns the two ledger ids
        return tuple(
            self.points.earn(guild_id, user_id, amount, f"event {event_id} {kind}", timestamp) if amount else None
            for kind, amount in (("xp", draft.xp), ("points", draft.points))
        )

    def _take_back(self, event_id, ledger_ids, why):
        # False if a reset already wiped it
        xp_id, points_id = ledger_ids
        if xp_id == points_id:
            return self.points.take_back(xp_id, f"event {event_id} {why}")
        return all([
            self.points.take_back(ledger_id, f"event {event_id} {kind} {why}")
            for kind, ledger_id in (("xp", xp_id), ("points", points_id)) if ledger_id is not None
        ])

    def _paid(self, event_id):
        # {user_id: the ledger ids that paid them}
        return {
            user_id: tuple(ledger_ids) for user_id, *ledger_ids in self.db.execute(
                "SELECT user_id, xp_ledger_id, points_ledger_id FROM event_attendance WHERE event_id = ?", (event_id,)
            )
        }

    def _save_people(self, event_id, draft, paid):
        hosts = {member.id for member in draft.hosts}
        players = {member.id for member in draft.participants}
        self.db.executemany(
            "INSERT INTO event_attendance VALUES (?, ?, ?, ?, ?, ?)",
            [(event_id, user_id, user_id in hosts, user_id in players, *ledger_ids)
             for user_id, ledger_ids in paid.items()],
        )
