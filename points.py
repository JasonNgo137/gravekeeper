# points.py - who earned what, and who's on top
#
# every point is its own row in the ledger, so weekly and monthly totals are just a date filter

import sqlite3
import time
from datetime import timedelta
from typing import NamedTuple, Optional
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
    messages_needed INTEGER NOT NULL,
    cooldown_seconds INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS steam_links (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    account_id INTEGER NOT NULL,
    linked_at REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id),
    UNIQUE (guild_id, account_id)
);

CREATE TABLE IF NOT EXISTS games (
    guild_id INTEGER NOT NULL,
    match_id INTEGER NOT NULL,
    logged_by INTEGER NOT NULL,
    logged_at REAL NOT NULL,
    points INTEGER NOT NULL,
    notes TEXT NOT NULL,
    channel_id INTEGER,
    message_id INTEGER,
    PRIMARY KEY (guild_id, match_id)
);

-- who got paid for a game. both rules matter, or switching steam accounts could pay twice
CREATE TABLE IF NOT EXISTS game_players (
    guild_id INTEGER NOT NULL,
    match_id INTEGER NOT NULL,
    account_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, match_id, account_id),
    UNIQUE (guild_id, match_id, user_id)
);

-- where games the bot finds by itself get posted. no row means it's off
CREATE TABLE IF NOT EXISTS auto_log (
    guild_id INTEGER PRIMARY KEY,
    channel_id INTEGER NOT NULL,
    since REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS game_rates (
    guild_id INTEGER PRIMARY KEY,
    normal INTEGER NOT NULL,
    street_brawl INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS event_rates (
    guild_id INTEGER PRIMARY KEY,
    points INTEGER NOT NULL
);

-- 0 points means voice is off
CREATE TABLE IF NOT EXISTS voice_rates (
    guild_id INTEGER PRIMARY KEY,
    points INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS invites (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    invited_by INTEGER NOT NULL,
    paid INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS invite_rates (
    guild_id INTEGER PRIMARY KEY,
    points INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS resets (
    id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    last_ledger_id INTEGER NOT NULL,
    reset_by INTEGER NOT NULL,
    reason TEXT NOT NULL,
    created_at REAL NOT NULL
);

-- only the rows that still count. a reset skips everything before it instead of deleting it
CREATE VIEW IF NOT EXISTS active_ledger AS
SELECT * FROM ledger
WHERE id > (
    SELECT COALESCE(MAX(last_ledger_id), 0) FROM resets
    WHERE resets.guild_id = ledger.guild_id AND resets.user_id = ledger.user_id
);
"""

# points for bringing a friend, same as a normal game
DEFAULT_INVITE_POINTS = 30

# points for showing up to a community event, also the same as a normal game
DEFAULT_EVENT_POINTS = 30

# what you get each time you've sent enough messages, same as a street brawl
MESSAGE_POINTS = 10

# for every 15 minutes in voice. half of what chatting pays, since you can do it while playing
DEFAULT_VOICE_POINTS = 5
# voice stops paying after 4 hours a day, so leaving discord open all night isn't a strategy
MAX_VOICE_PAYOUTS_A_DAY = 16


class MessageRate(NamedTuple):
    # a street brawl is about 15 min, so 15 active minutes of chat pays the same
    messages_needed: int = 15
    cooldown_seconds: int = 60


class GameRate(NamedTuple):
    normal: int = 30
    street_brawl: int = 10


class LoggedGame(NamedTuple):
    logged_by: int
    points: int
    notes: str
    channel_id: Optional[int]
    message_id: Optional[int]


def period_start(period, now):
    # when the current day, week (monday) or month began. now needs a timezone on it
    midnight = now.astimezone(SHOW_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "day":
        return midnight
    if period == "week":
        return midnight - timedelta(days=midnight.weekday())
    if period == "month":
        return midnight.replace(day=1)
    raise ValueError(f"unknown period: {period}")


class PointsStore:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)
        # games used to have a title. drop it from databases made before that changed
        if "title" in {column[1] for column in self.db.execute("PRAGMA table_info(games)")}:
            self.db.execute("ALTER TABLE games DROP COLUMN title")
        # and links didn't save when they were made
        if "linked_at" not in {column[1] for column in self.db.execute("PRAGMA table_info(steam_links)")}:
            self.db.execute("ALTER TABLE steam_links ADD COLUMN linked_at REAL NOT NULL DEFAULT 0")
        if self.db.execute("PRAGMA user_version").fetchone()[0] < 1:
            self._make_points_bigger()

    def _make_points_bigger(self):
        # a brawl used to pay 1 and now pays 10. bring old points and saved rates along so nobody loses ground.
        # user_version is saved in the same transaction, so this can't half finish or run twice
        tables = {name for (name,) in self.db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        with self.db:
            self.db.execute("BEGIN")
            self.db.execute("UPDATE ledger SET amount = amount * 10")
            self.db.execute("UPDATE game_rates SET normal = normal * 10, street_brawl = street_brawl * 10")
            for table in ("games", "event_rates", "invite_rates", "community_events"):
                # community_events belongs to event_store.py and might not be there yet
                if table in tables:
                    self.db.execute(f"UPDATE {table} SET points = points * 10")
            if "messages_per_point" in {column[1] for column in self.db.execute("PRAGMA table_info(message_rates)")}:
                self.db.execute("ALTER TABLE message_rates RENAME COLUMN messages_per_point TO messages_needed")
            self.db.execute("PRAGMA user_version = 1")

    def close(self):
        self.db.close()

    def message_rate(self, guild_id):
        row = self.db.execute(
            "SELECT messages_needed, cooldown_seconds FROM message_rates WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        return MessageRate(*row) if row else MessageRate()

    def set_message_rate(self, guild_id, rate):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO message_rates VALUES (?, ?, ?)", (guild_id, *rate))

    def count_message(self, guild_id, user_id, sent_at):
        # returns True if this message was the one that earned points
        rate = self.message_rate(guild_id)
        row = self.db.execute(
            "SELECT counted, last_counted_at FROM message_progress WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()
        now = sent_at.timestamp()
        if row and now - row[1] < rate.cooldown_seconds:
            return False

        counted = (row[0] if row else 0) + 1
        earned = counted >= rate.messages_needed
        # one transaction, so a crash can't pay the points and keep the progress too
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO message_progress VALUES (?, ?, ?, ?)",
                (guild_id, user_id, 0 if earned else counted, now),
            )
            if earned:
                self.earn(guild_id, user_id, MESSAGE_POINTS, "messages", now)
        return earned

    def voice_points(self, guild_id):
        row = self.db.execute("SELECT points FROM voice_rates WHERE guild_id = ?", (guild_id,)).fetchone()
        return row[0] if row else DEFAULT_VOICE_POINTS

    def set_voice_points(self, guild_id, points):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO voice_rates VALUES (?, ?)", (guild_id, points))

    def pay_voice(self, guild_id, user_id, now):
        # False if voice is off or they hit today's limit
        amount = self.voice_points(guild_id)
        paid_today = self.db.execute(
            "SELECT COUNT(*) FROM ledger WHERE guild_id = ? AND user_id = ? AND reason = 'voice' AND created_at >= ?",
            (guild_id, user_id, period_start("day", now).timestamp()),
        ).fetchone()[0]
        if amount == 0 or paid_today >= MAX_VOICE_PAYOUTS_A_DAY:
            return False
        with self.db:
            self.earn(guild_id, user_id, amount, "voice", now.timestamp())
        return True

    def game_rate(self, guild_id):
        row = self.db.execute(
            "SELECT normal, street_brawl FROM game_rates WHERE guild_id = ?", (guild_id,)
        ).fetchone()
        return GameRate(*row) if row else GameRate()

    def set_game_rate(self, guild_id, rate):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO game_rates VALUES (?, ?, ?)", (guild_id, *rate))

    def link_steam(self, guild_id, user_id, account_id, linked_at=None):
        # False if this member already has a link, or someone else has that account
        try:
            with self.db:
                self.db.execute(
                    "INSERT INTO steam_links (guild_id, user_id, account_id, linked_at) VALUES (?, ?, ?, ?)",
                    (guild_id, user_id, account_id, linked_at.timestamp() if linked_at else time.time()),
                )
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

    def links(self, guild_id):
        # {account_id: when it was linked} for the whole server
        return dict(self.db.execute("SELECT account_id, linked_at FROM steam_links WHERE guild_id = ?", (guild_id,)))

    def auto_log_channels(self):
        # (guild_id, channel_id, when it was turned on) for every server that has it on
        return self.db.execute("SELECT guild_id, channel_id, since FROM auto_log").fetchall()

    def set_auto_log(self, guild_id, channel_id, since):
        # no channel turns it off
        with self.db:
            self.db.execute("DELETE FROM auto_log WHERE guild_id = ?", (guild_id,))
            if channel_id:
                self.db.execute("INSERT INTO auto_log VALUES (?, ?, ?)", (guild_id, channel_id, since.timestamp()))

    def linked_members(self, guild_id, account_ids):
        # {account_id: user_id} for whichever of these accounts are linked
        marks = ", ".join("?" * len(account_ids))
        return dict(self.db.execute(
            f"SELECT account_id, user_id FROM steam_links WHERE guild_id = ? AND account_id IN ({marks})",
            (guild_id, *account_ids),
        ))

    def game(self, guild_id, match_id):
        row = self.db.execute(
            """
            SELECT logged_by, points, notes, channel_id, message_id
            FROM games WHERE guild_id = ? AND match_id = ?
            """,
            (guild_id, match_id),
        ).fetchone()
        return LoggedGame(*row) if row else None

    def game_members(self, guild_id, match_id):
        # {account_id: user_id} for everyone who got paid for this game
        return dict(self.db.execute(
            "SELECT account_id, user_id FROM game_players WHERE guild_id = ? AND match_id = ?", (guild_id, match_id)
        ))

    def log_game(self, guild_id, match_id, logged_by, members, amount, logged_at, notes=""):
        # members is {account_id: user_id}. if the game is already logged, this pays whoever got missed.
        # returns the ids of everyone it paid, and it's all one transaction, so nobody gets paid twice
        now = logged_at.timestamp()
        paid = []
        with self.db:
            self.db.execute(
                """
                INSERT OR IGNORE INTO games (guild_id, match_id, logged_by, logged_at, points, notes)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (guild_id, match_id, logged_by, now, amount, notes),
            )
            # late players get what everyone else got, even if the rate changed since
            amount = self.game(guild_id, match_id).points
            for account_id, user_id in members.items():
                added = self.db.execute(
                    "INSERT OR IGNORE INTO game_players VALUES (?, ?, ?, ?)", (guild_id, match_id, account_id, user_id)
                )
                if added.rowcount:
                    self.earn(guild_id, user_id, amount, f"game {match_id}", now)
                    paid.append(user_id)
        return paid

    def set_game_post(self, guild_id, match_id, channel_id, message_id):
        with self.db:
            self.db.execute(
                "UPDATE games SET channel_id = ?, message_id = ? WHERE guild_id = ? AND match_id = ?",
                (channel_id, message_id, guild_id, match_id),
            )

    def event_points(self, guild_id):
        row = self.db.execute("SELECT points FROM event_rates WHERE guild_id = ?", (guild_id,)).fetchone()
        return row[0] if row else DEFAULT_EVENT_POINTS

    def set_event_points(self, guild_id, points):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO event_rates VALUES (?, ?)", (guild_id, points))

    def invite_points(self, guild_id):
        row = self.db.execute("SELECT points FROM invite_rates WHERE guild_id = ?", (guild_id,)).fetchone()
        return row[0] if row else DEFAULT_INVITE_POINTS

    def set_invite_points(self, guild_id, points):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO invite_rates VALUES (?, ?)", (guild_id, points))

    def was_active_before(self, guild_id, user_id, joined_at):
        # catches old members who leave and come back to look new
        return self.db.execute(
            "SELECT 1 FROM ledger WHERE guild_id = ? AND user_id = ? AND created_at < ?",
            (guild_id, user_id, joined_at.timestamp()),
        ).fetchone() is not None

    def add_invite(self, guild_id, user_id, invited_by):
        # False if this member already said who invited them
        try:
            with self.db:
                self.db.execute(
                    "INSERT INTO invites (guild_id, user_id, invited_by) VALUES (?, ?, ?)",
                    (guild_id, user_id, invited_by),
                )
        except sqlite3.IntegrityError:
            return False
        return True

    def earn(self, guild_id, user_id, amount, reason, timestamp):
        # points someone earned by being active. if someone invited them, the first one also pays the inviter.
        # call it inside a transaction. returns the ledger row, for take_back
        ledger_id = self._add_to_ledger(guild_id, user_id, amount, reason, timestamp)
        invite = self.db.execute(
            "SELECT invited_by FROM invites WHERE guild_id = ? AND user_id = ? AND NOT paid", (guild_id, user_id)
        ).fetchone()
        if invite:
            self.db.execute("UPDATE invites SET paid = 1 WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
            self._add_to_ledger(guild_id, invite[0], self.invite_points(guild_id), f"invited {user_id}", timestamp)
        return ledger_id

    def take_back(self, ledger_id, reason):
        # cancels out one ledger row, dated the same so it comes off the right week. call it inside a transaction.
        # False if a reset already wiped it, because taking it again would eat into newer points
        row = self.db.execute(
            "SELECT guild_id, user_id, amount, created_at FROM active_ledger WHERE id = ?", (ledger_id,)
        ).fetchone()
        if row is None:
            return False
        guild_id, user_id, amount, created_at = row
        self._add_to_ledger(guild_id, user_id, -amount, reason, created_at)
        return True

    def _add_to_ledger(self, guild_id, user_id, amount, reason, timestamp):
        return self.db.execute(
            "INSERT INTO ledger (guild_id, user_id, amount, reason, created_at) VALUES (?, ?, ?, ?, ?)",
            (guild_id, user_id, amount, reason, timestamp),
        ).lastrowid

    def total(self, guild_id, user_id):
        return self.db.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM active_ledger WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()[0]

    def members_with_points(self, guild_id):
        rows = self.db.execute("SELECT DISTINCT user_id FROM active_ledger WHERE guild_id = ?", (guild_id,))
        return [user_id for (user_id,) in rows]

    def adjust(self, guild_id, user_id, amount, mod_id, reason, now):
        with self.db:
            self._add_to_ledger(guild_id, user_id, amount, f"adjusted by {mod_id}: {reason}", now.timestamp())

    def reset(self, guild_id, user_ids, mod_id, reason, now):
        with self.db:
            for user_id in user_ids:
                self._add_reset(guild_id, user_id, mod_id, reason, now.timestamp())

    def set_total(self, guild_id, user_id, total, mod_id, reason, now):
        # reset then add, so the week, month and overall totals all agree
        with self.db:
            self._add_reset(guild_id, user_id, mod_id, reason, now.timestamp())
            if total:
                self._add_to_ledger(guild_id, user_id, total, f"set by {mod_id}: {reason}", now.timestamp())

    def _add_reset(self, guild_id, user_id, mod_id, reason, timestamp):
        self.db.execute(
            """
            INSERT INTO resets (guild_id, user_id, last_ledger_id, reset_by, reason, created_at)
            VALUES (?, ?, (SELECT COALESCE(MAX(id), 0) FROM ledger), ?, ?, ?)
            """,
            (guild_id, user_id, mod_id, reason, timestamp),
        )

    def leaderboard(self, guild_id, since, limit=10):
        # (user_id, total) pairs, best first. on a tie, whoever got there first wins
        return self.db.execute(
            """
            SELECT user_id, SUM(amount) AS total
            FROM active_ledger
            WHERE guild_id = ? AND created_at >= ?
            GROUP BY user_id
            HAVING total > 0
            ORDER BY total DESC, MAX(id)
            LIMIT ?
            """,
            (guild_id, since.timestamp(), limit),
        ).fetchall()
