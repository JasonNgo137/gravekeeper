# points.py - who earned what, and who's on top
#
# every point is its own row in the ledger, so weekly and monthly totals are just a date filter

import sqlite3
from datetime import timedelta
from typing import NamedTuple
from zoneinfo import ZoneInfo

# the show runs on eastern time, so weeks and months flip over at midnight eastern
SHOW_TZ = ZoneInfo("America/New_York")

SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    reason TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ledger_by_date ON ledger (guild_id, created_at);

CREATE TABLE IF NOT EXISTS message_progress (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    counted INTEGER NOT NULL,
    last_counted_at REAL NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS message_rates (
    guild_id INTEGER PRIMARY KEY,
    messages_per_point INTEGER NOT NULL,
    cooldown_seconds INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS steam_links (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    account_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id),
    UNIQUE (guild_id, account_id)
);

CREATE TABLE IF NOT EXISTS logged_games (
    guild_id INTEGER NOT NULL,
    match_id INTEGER NOT NULL,
    logged_by INTEGER NOT NULL,
    logged_at REAL NOT NULL,
    PRIMARY KEY (guild_id, match_id)
);

CREATE TABLE IF NOT EXISTS game_rates (
    guild_id INTEGER PRIMARY KEY,
    normal INTEGER NOT NULL,
    street_brawl INTEGER NOT NULL
);
"""


class MessageRate(NamedTuple):
    # a street brawl is about 15 min and pays 1 point, so 15 active minutes of chat does too
    messages_per_point: int = 15
    cooldown_seconds: int = 60


class GameRate(NamedTuple):
    normal: int = 3
    street_brawl: int = 1


def period_start(period, now):
    # when the current week (monday) or month began. now needs a timezone on it
    midnight = now.astimezone(SHOW_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "week":
        return midnight - timedelta(days=midnight.weekday())
    if period == "month":
        return midnight.replace(day=1)
    raise ValueError(f"unknown period: {period}")


class PointsStore:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def message_rate(self, guild_id):
        row = self.db.execute(
            "SELECT messages_per_point, cooldown_seconds FROM message_rates WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        return MessageRate(*row) if row else MessageRate()

    def set_message_rate(self, guild_id, rate):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO message_rates VALUES (?, ?, ?)", (guild_id, *rate))

    def count_message(self, guild_id, user_id, sent_at):
        # returns True if this message was the one that earned a point
        rate = self.message_rate(guild_id)
        row = self.db.execute(
            "SELECT counted, last_counted_at FROM message_progress WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()
        now = sent_at.timestamp()
        if row and now - row[1] < rate.cooldown_seconds:
            return False

        counted = (row[0] if row else 0) + 1
        earned = counted >= rate.messages_per_point
        # one transaction, so a crash can't pay the point and keep the progress too
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO message_progress VALUES (?, ?, ?, ?)",
                (guild_id, user_id, 0 if earned else counted, now),
            )
            if earned:
                self._add_to_ledger(guild_id, user_id, 1, "messages", now)
        return earned

    def game_rate(self, guild_id):
        row = self.db.execute(
            "SELECT normal, street_brawl FROM game_rates WHERE guild_id = ?", (guild_id,)
        ).fetchone()
        return GameRate(*row) if row else GameRate()

    def set_game_rate(self, guild_id, rate):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO game_rates VALUES (?, ?, ?)", (guild_id, *rate))

    def link_steam(self, guild_id, user_id, account_id):
        # False if this member already has a link, or someone else has that account
        try:
            with self.db:
                self.db.execute("INSERT INTO steam_links VALUES (?, ?, ?)", (guild_id, user_id, account_id))
        except sqlite3.IntegrityError:
            return False
        return True

    def unlink_steam(self, guild_id, user_id):
        with self.db:
            deleted = self.db.execute(
                "DELETE FROM steam_links WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
            )
        return deleted.rowcount > 0

    def linked_account(self, guild_id, user_id):
        row = self.db.execute(
            "SELECT account_id FROM steam_links WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ).fetchone()
        return row[0] if row else None

    def linked_members(self, guild_id, account_ids):
        # {account_id: user_id} for whichever of these accounts are linked
        marks = ", ".join("?" * len(account_ids))
        return dict(self.db.execute(
            f"SELECT account_id, user_id FROM steam_links WHERE guild_id = ? AND account_id IN ({marks})",
            (guild_id, *account_ids),
        ))

    def is_game_logged(self, guild_id, match_id):
        return self.db.execute(
            "SELECT 1 FROM logged_games WHERE guild_id = ? AND match_id = ?", (guild_id, match_id)
        ).fetchone() is not None

    def log_game(self, guild_id, match_id, logged_by, user_ids, amount, logged_at):
        # returns False if someone beat them to it. claim and payout are one transaction, so it's all or nothing
        now = logged_at.timestamp()
        try:
            with self.db:
                self.db.execute(
                    "INSERT INTO logged_games VALUES (?, ?, ?, ?)", (guild_id, match_id, logged_by, now)
                )
                for user_id in user_ids:
                    self._add_to_ledger(guild_id, user_id, amount, f"game {match_id}", now)
        except sqlite3.IntegrityError:
            return False
        return True

    def _add_to_ledger(self, guild_id, user_id, amount, reason, timestamp):
        self.db.execute(
            "INSERT INTO ledger (guild_id, user_id, amount, reason, created_at) VALUES (?, ?, ?, ?, ?)",
            (guild_id, user_id, amount, reason, timestamp),
        )

    def leaderboard(self, guild_id, since, limit=10):
        # (user_id, total) pairs, best first. on a tie, whoever got there first wins
        return self.db.execute(
            """
            SELECT user_id, SUM(amount) AS total
            FROM ledger
            WHERE guild_id = ? AND created_at >= ?
            GROUP BY user_id
            ORDER BY total DESC, MAX(id)
            LIMIT ?
            """,
            (guild_id, since.timestamp(), limit),
        ).fetchall()
