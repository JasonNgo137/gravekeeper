# points.py - who earned what, and who's on top
#
# everything someone earns is one row in the ledger, so weekly and monthly totals are just a date filter.
# each row pays the same xp and points. xp is for ranks and the leaderboard, points are money for the shop

import sqlite3
from datetime import datetime, timedelta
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

-- games from before this don't count. no row means any date is fine
CREATE TABLE IF NOT EXISTS earliest_games (
    guild_id INTEGER PRIMARY KEY,
    started_at REAL NOT NULL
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

-- 0 points means /work is off
CREATE TABLE IF NOT EXISTS work_rates (
    guild_id INTEGER PRIMARY KEY,
    points INTEGER NOT NULL,
    hours INTEGER NOT NULL,
    daily_limit INTEGER NOT NULL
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

-- mod changes that were taken back with /xp undo or /points undo, so none of them can be undone twice
CREATE TABLE IF NOT EXISTS undone_changes (
    ledger_id INTEGER PRIMARY KEY
);

-- the views are made again on every start, so a change here reaches databases that already exist
DROP VIEW IF EXISTS spendable_ledger;
DROP VIEW IF EXISTS earned_ledger;
DROP VIEW IF EXISTS active_ledger;

-- only the rows that still count. a reset skips everything before it instead of deleting it
CREATE VIEW active_ledger AS
SELECT * FROM ledger
WHERE id > (
    SELECT COALESCE(MAX(last_ledger_id), 0) FROM resets
    WHERE resets.guild_id = ledger.guild_id AND resets.user_id = ledger.user_id
);

-- xp, which decides ranks and the leaderboard. shopping and /points changes don't touch it.
-- events pay xp and points in separate rows, so each view skips the other's
CREATE VIEW earned_ledger AS
SELECT * FROM active_ledger
WHERE reason NOT LIKE 'shop %' AND reason NOT LIKE 'points %' AND reason NOT LIKE 'event % points%';

-- points, the money for the shop. /xp changes don't touch it
CREATE VIEW spendable_ledger AS
SELECT * FROM active_ledger WHERE reason NOT LIKE 'xp %' AND reason NOT LIKE 'event % xp%';
"""

# what a mod can change by hand. the row's reason starts with it, and that's how the views tell them apart
XP = "xp"
POINTS = "points"

# points for bringing a friend, same as a normal game
DEFAULT_INVITE_POINTS = 30

# points for showing up to a community event, also the same as a normal game
DEFAULT_EVENT_POINTS = 30

# what you get each time you've sent enough messages, same as a street brawl
MESSAGE_POINTS = 10
# the first time only takes a few, and no waiting, so new people reach a rank right away and notice ranks exist
FIRST_MESSAGES = 3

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


class WorkRate(NamedTuple):
    # a small thank you for dropping by, so it stays well under what a game pays
    points: int = 2
    hours: int = 2
    daily_limit: int = 10


class ModChange(NamedTuple):
    ledger_id: int
    amount: int
    reason: str
    created_at: float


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
        first_time = not self._was_paid_for_messages(guild_id, user_id)
        if row and now - row[1] < rate.cooldown_seconds and not first_time:
            return False

        counted = (row[0] if row else 0) + 1
        earned = counted >= (min(FIRST_MESSAGES, rate.messages_needed) if first_time else rate.messages_needed)
        # one transaction, so a crash can't pay the points and keep the progress too
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO message_progress VALUES (?, ?, ?, ?)",
                (guild_id, user_id, 0 if earned else counted, now),
            )
            if earned and first_time:
                # not earn(), or a fake account could pay its inviter with three messages
                self._add_to_ledger(guild_id, user_id, MESSAGE_POINTS, "messages", now)
            elif earned:
                self.earn(guild_id, user_id, MESSAGE_POINTS, "messages", now)
        return earned

    def _was_paid_for_messages(self, guild_id, user_id):
        # looks at the whole ledger, so a reset doesn't make someone new again
        return self.db.execute(
            "SELECT 1 FROM ledger WHERE guild_id = ? AND user_id = ? AND reason = 'messages' LIMIT 1",
            (guild_id, user_id),
        ).fetchone() is not None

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

    def work_rate(self, guild_id):
        row = self.db.execute(
            "SELECT points, hours, daily_limit FROM work_rates WHERE guild_id = ?", (guild_id,)
        ).fetchone()
        return WorkRate(*row) if row else WorkRate()

    def set_work_rate(self, guild_id, rate):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO work_rates VALUES (?, ?, ?, ?)", (guild_id, *rate))

    def work(self, guild_id, user_id, now):
        # (points they got, when they can go again). 0 points means it's too soon
        rate = self.work_rate(guild_id)
        earned_today, ready_at = self._work_status(guild_id, user_id, rate, now)
        if now < ready_at:
            return 0, ready_at
        amount = min(rate.points, rate.daily_limit - earned_today)
        with self.db:
            # not earn(), or a fake account could pay its inviter with a single command
            self._add_to_ledger(guild_id, user_id, amount, "work", now.timestamp())
        return amount, self._work_status(guild_id, user_id, rate, now)[1]

    def _work_status(self, guild_id, user_id, rate, now):
        # (points from /work today, when they can use it again)
        today = period_start("day", now)
        last, earned_today = self.db.execute(
            """
            SELECT COALESCE(MAX(created_at), 0), COALESCE(SUM(CASE WHEN created_at >= ? THEN amount END), 0)
            FROM ledger WHERE guild_id = ? AND user_id = ? AND reason = 'work'
            """,
            (today.timestamp(), guild_id, user_id),
        ).fetchone()
        ready_at = datetime.fromtimestamp(last, SHOW_TZ) + timedelta(hours=rate.hours)
        if earned_today >= rate.daily_limit:
            ready_at = max(ready_at, today + timedelta(days=1))
        return earned_today, ready_at

    def game_rate(self, guild_id):
        row = self.db.execute(
            "SELECT normal, street_brawl FROM game_rates WHERE guild_id = ?", (guild_id,)
        ).fetchone()
        return GameRate(*row) if row else GameRate()

    def set_game_rate(self, guild_id, rate):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO game_rates (guild_id, normal, street_brawl) VALUES (?, ?, ?)",
                (guild_id, *rate),
            )

    def earliest_game(self, guild_id):
        row = self.db.execute("SELECT started_at FROM earliest_games WHERE guild_id = ?", (guild_id,)).fetchone()
        return datetime.fromtimestamp(row[0], SHOW_TZ) if row else None

    def set_earliest_game(self, guild_id, started_at):
        # None goes back to any date
        with self.db:
            self.db.execute("DELETE FROM earliest_games WHERE guild_id = ?", (guild_id,))
            if started_at:
                self.db.execute("INSERT INTO earliest_games VALUES (?, ?)", (guild_id, started_at.timestamp()))

    def link_steam(self, guild_id, user_id, account_id):
        # False if this member already has a link, or someone else has that account
        try:
            with self.db:
                self.db.execute(
                    "INSERT INTO steam_links (guild_id, user_id, account_id) VALUES (?, ?, ?)",
                    (guild_id, user_id, account_id),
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

    def spend(self, guild_id, user_id, amount, reason, timestamp):
        # call it inside a transaction. returns the ledger row, for take_back, or None if they can't afford it
        if not reason.startswith("shop "):
            raise ValueError("spending needs a reason that starts with 'shop ', or it would lower their xp")
        if amount > self.balance(guild_id, user_id):
            return None
        return self._add_to_ledger(guild_id, user_id, -amount, reason, timestamp)

    def total(self, guild_id, user_id):
        # their xp
        return self._sum("earned_ledger", guild_id, user_id)

    def balance(self, guild_id, user_id):
        # the points they have left to spend
        return self._sum("spendable_ledger", guild_id, user_id)

    def spent(self, guild_id, user_id):
        # what they paid in the shop, minus refunds
        return -self.db.execute(
            """
            SELECT COALESCE(SUM(amount), 0) FROM active_ledger
            WHERE guild_id = ? AND user_id = ? AND reason LIKE 'shop %'
            """,
            (guild_id, user_id),
        ).fetchone()[0]

    def _sum(self, view, guild_id, user_id):
        return self.db.execute(
            f"SELECT COALESCE(SUM(amount), 0) FROM {view} WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ).fetchone()[0]

    def members_with_points(self, guild_id):
        rows = self.db.execute("SELECT DISTINCT user_id FROM active_ledger WHERE guild_id = ?", (guild_id,))
        return [user_id for (user_id,) in rows]

    def adjust(self, kind, guild_id, user_id, amount, mod_id, reason, now):
        # a mod changing someone's xp or points by hand
        with self.db:
            self._add_to_ledger(guild_id, user_id, amount, f"{kind} changed by {mod_id}: {reason}", now.timestamp())

    def undo_adjust(self, kind, guild_id, user_id, mod_id):
        # takes back the newest change that still counts. returns it, or None if there's nothing left to undo.
        # points can go below 0 if they already spent them
        with self.db:
            row = self.db.execute(
                """
                SELECT id, amount, reason, created_at FROM active_ledger
                WHERE guild_id = ? AND user_id = ? AND reason LIKE ?
                AND id NOT IN (SELECT ledger_id FROM undone_changes)
                ORDER BY id DESC LIMIT 1
                """,
                (guild_id, user_id, f"{kind} changed by %"),
            ).fetchone()
            if row is None:
                return None
            change = ModChange(*row)
            self.db.execute("INSERT INTO undone_changes VALUES (?)", (change.ledger_id,))
            self.take_back(change.ledger_id, f"{kind} undone by {mod_id}: {change.reason}")
        return change

    def reset(self, guild_id, user_ids, mod_id, reason, now):
        with self.db:
            for user_id in user_ids:
                self._add_reset(guild_id, user_id, mod_id, reason, now.timestamp())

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
            FROM earned_ledger
            WHERE guild_id = ? AND created_at >= ?
            GROUP BY user_id
            HAVING total > 0
            ORDER BY total DESC, MAX(id)
            LIMIT ?
            """,
            (guild_id, since.timestamp(), limit),
        ).fetchall()
