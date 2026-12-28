# goal_store.py - remembers community goals and how far along they are
#
# points are read straight from the ledger in points.py, so there's no second count to keep in step

from typing import NamedTuple, Optional

from gravekeeper.activity import KIND
from gravekeeper.codes import add_codes, new_code

# what counts toward a goal. /points changes, resets and shop spending don't move it
COUNTED_KINDS = ("messages", "voice", "games", "events", "invites", "work", "staff XP")

# the ledger rows that belong to a goal
COUNTS_FOR_GOAL = f"""
guild_id = ? AND created_at >= ? AND created_at < ? AND {KIND} IN ({", ".join("?" * len(COUNTED_KINDS))})
"""

# how many people the card shows
TOP_PLACES = 5

DAY = 24 * 60 * 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS community_goals (
    id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    target INTEGER NOT NULL,
    reward TEXT NOT NULL,
    starts_at REAL NOT NULL,
    ends_at REAL NOT NULL,
    created_by INTEGER NOT NULL,
    channel_id INTEGER,
    message_id INTEGER,
    finished_at REAL,
    final_points INTEGER
);
-- servers used to be limited to one goal at a time
DROP INDEX IF EXISTS one_open_goal;

-- who did the most, saved when a goal ends so points earned later don't change it
CREATE TABLE IF NOT EXISTS goal_standings (
    goal_id INTEGER NOT NULL,
    place INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    points INTEGER NOT NULL,
    PRIMARY KEY (goal_id, place)
);
"""


class Goal(NamedTuple):
    id: int
    guild_id: int
    target: int
    reward: str
    starts_at: float
    ends_at: float
    created_by: int
    channel_id: Optional[int]
    message_id: Optional[int]
    finished_at: Optional[float]
    final_points: Optional[int]
    code: str  # the ID people see. id is only for the database

    @property
    def reached(self):
        return self.final_points is not None and self.final_points >= self.target

    @property
    def stopped_early(self):
        return self.finished_at is not None and self.finished_at < self.ends_at and not self.reached


class GoalStore:
    def __init__(self, points):
        self.db = points.db
        self.db.executescript(SCHEMA)
        add_codes(self.db, "community_goals")

    def create(self, guild_id, target, reward, starts_at, ends_at, created_by):
        with self.db:
            goal_id = self.db.execute(
                """
                INSERT INTO community_goals (guild_id, target, reward, starts_at, ends_at, created_by, code)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (guild_id, target, reward, starts_at.timestamp(), ends_at.timestamp(), created_by,
                 new_code(self.db, "community_goals")),
            ).lastrowid
        return self.get(goal_id)

    def get(self, goal_id):
        return Goal(*self.db.execute("SELECT * FROM community_goals WHERE id = ?", (goal_id,)).fetchone())

    def find(self, guild_id, code):
        # None if this server has no goal with that ID
        row = self.db.execute(
            "SELECT * FROM community_goals WHERE guild_id = ? AND code = ?", (guild_id, code)
        ).fetchone()
        return Goal(*row) if row else None

    def newest(self, guild_id, only_open, limit):
        rows = self.db.execute(
            """
            SELECT * FROM community_goals WHERE guild_id = ? AND (finished_at IS NULL OR NOT ?)
            ORDER BY id DESC LIMIT ?
            """,
            (guild_id, only_open, limit),
        )
        return [Goal(*row) for row in rows.fetchall()]

    def to_check(self, now):
        # open goals, plus ones from the last day in case discord was down when their card should've changed
        rows = self.db.execute(
            "SELECT * FROM community_goals WHERE finished_at IS NULL OR finished_at > ?", (now.timestamp() - DAY,)
        )
        return [Goal(*row) for row in rows.fetchall()]

    def set_post(self, goal_id, channel_id, message_id):
        with self.db:
            self.db.execute(
                "UPDATE community_goals SET channel_id = ?, message_id = ? WHERE id = ?",
                (channel_id, message_id, goal_id),
            )

    def progress(self, goal):
        # a finished goal keeps the number it finished on
        if goal.final_points is not None:
            return goal.final_points
        total = self.db.execute(
            f"SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE {COUNTS_FOR_GOAL}",
            (goal.guild_id, goal.starts_at, goal.ends_at, *COUNTED_KINDS),
        ).fetchone()[0]
        # staff can take away more xp than was earned since it started
        return max(total, 0)

    def top(self, goal):
        # (user_id, points) for whoever did the most, best first. on a tie, whoever got there first wins
        if goal.finished_at is not None:
            return self.db.execute(
                "SELECT user_id, points FROM goal_standings WHERE goal_id = ? ORDER BY place", (goal.id,)
            ).fetchall()
        return self.db.execute(
            f"""
            SELECT user_id, SUM(amount) AS total FROM ledger WHERE {COUNTS_FOR_GOAL}
            GROUP BY user_id HAVING total > 0
            ORDER BY total DESC, MAX(id) LIMIT ?
            """,
            (goal.guild_id, goal.starts_at, goal.ends_at, *COUNTED_KINDS, TOP_PLACES),
        ).fetchall()

    def finish(self, goal, now):
        # locks in the result. returns the finished goal, or None if something else finished it first
        standings = self.top(goal)
        with self.db:
            changed = self.db.execute(
                "UPDATE community_goals SET finished_at = ?, final_points = ? WHERE id = ? AND finished_at IS NULL",
                (now.timestamp(), self.progress(goal), goal.id),
            )
            if changed.rowcount == 0:
                return None
            self.db.executemany(
                "INSERT INTO goal_standings VALUES (?, ?, ?, ?)",
                [(goal.id, place, user_id, points) for place, (user_id, points) in enumerate(standings, start=1)],
            )
        return self.get(goal.id)
