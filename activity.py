# activity.py - reads history back out of the ledger: one member's log for staff, and totals for the whole server
#
# only reads, never writes. rows a reset wiped are still in here, marked as not counting

from typing import NamedTuple, Optional

PAGE_SIZE = 50

# what kind of row it is, going by how each part of the bot words its reasons.
# staff changes are resets, and fixes from before xp and points were separate
KIND = """
CASE
    WHEN reason = 'messages' THEN 'messages'
    WHEN reason = 'voice' THEN 'voice'
    WHEN reason = 'work' THEN 'work'
    WHEN reason LIKE 'shop %' THEN 'shop'
    WHEN reason LIKE 'game %' THEN 'games'
    WHEN reason LIKE 'event % points%' THEN 'event points'
    WHEN reason LIKE 'event %' THEN 'events'
    WHEN reason LIKE 'invited %' THEN 'invites'
    WHEN reason LIKE 'xp %' THEN 'staff XP'
    WHEN reason LIKE 'points %' THEN 'staff points'
    ELSE 'staff changes'
END
"""
KINDS = (
    "messages", "voice", "work", "games", "events", "event points", "invites", "shop", "staff XP", "staff points",
    "staff changes"
)

# a reset has no points of its own, so amount is null. it goes right after the last row it wiped
HISTORY = f"""
SELECT id AS position, 0 AS is_reset, created_at, amount, reason, {KIND} AS kind,
    id IN (SELECT id FROM active_ledger) AS counts
FROM ledger WHERE guild_id = :guild AND user_id = :user
UNION ALL
SELECT last_ledger_id, 1, created_at, NULL, 'reset to 0 by ' || reset_by || ': ' || reason, 'staff changes', 1
FROM resets WHERE guild_id = :guild AND user_id = :user
"""


class Entry(NamedTuple):
    created_at: float
    amount: Optional[int]
    reason: str
    kind: str
    counts: bool
    logged_by: Optional[int]
    title: Optional[str]


class KindTotal(NamedTuple):
    kind: str
    entries: int
    points: int


class ServerStats(NamedTuple):
    members: int
    points: int
    games: int
    events: int


class ActivityLog:
    def __init__(self, points):
        self.db = points.db

    def server_stats(self, guild_id):
        # the big numbers on the front page
        return ServerStats(*self.db.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM (
                    SELECT 1 FROM earned_ledger WHERE guild_id = :guild GROUP BY user_id HAVING SUM(amount) > 0
                )),
                (SELECT COALESCE(SUM(amount), 0) FROM earned_ledger WHERE guild_id = :guild),
                (SELECT COUNT(*) FROM games WHERE guild_id = :guild),
                (SELECT COUNT(*) FROM community_events WHERE guild_id = :guild AND deleted_by IS NULL)
            """,
            {"guild": guild_id},
        ).fetchone())

    def totals(self, guild_id, user_id):
        # how much of their score came from where. only what still counts goes in points
        return [KindTotal(*row) for row in self.db.execute(
            f"""
            SELECT kind, COUNT(*), COALESCE(SUM(CASE WHEN counts THEN amount END), 0) AS points
            FROM ({HISTORY}) GROUP BY kind ORDER BY points DESC, kind
            """,
            {"guild": guild_id, "user": user_id},
        )]

    def earned(self, guild_id, user_id, since):
        # the same split for just the points since then, without shop spending or anything that cancels out to 0
        return [KindTotal(*row) for row in self.db.execute(
            f"""
            SELECT {KIND} AS kind, COUNT(*), SUM(amount) AS points
            FROM earned_ledger WHERE guild_id = ? AND user_id = ? AND created_at >= ?
            GROUP BY kind HAVING points != 0 ORDER BY points DESC, kind
            """,
            (guild_id, user_id, since),
        )]

    def entries(self, guild_id, user_id, kind=None, page=1):
        # newest first. games and events also say who logged them, since people can log their own
        return [Entry(*row) for row in self.db.execute(
            f"""
            SELECT history.created_at, amount, reason, kind, counts,
                COALESCE(games.logged_by, events.logged_by), events.title || ' (' || events.code || ')'
            FROM ({HISTORY}) AS history
            LEFT JOIN games ON kind = 'games' AND games.guild_id = :guild
                AND games.match_id = CAST(SUBSTR(reason, 6) AS INTEGER)
            LEFT JOIN community_events AS events ON kind IN ('events', 'event points') AND events.guild_id = :guild
                AND events.id = CAST(SUBSTR(reason, 7) AS INTEGER)
            WHERE :kind IS NULL OR kind = :kind
            ORDER BY position DESC, is_reset DESC, history.created_at DESC
            LIMIT :limit OFFSET :skip
            """,
            {"guild": guild_id, "user": user_id, "kind": kind, "limit": PAGE_SIZE, "skip": (page - 1) * PAGE_SIZE},
        )]
