# rank_ups.py - a post in the channel mods picked when someone reaches a new rank
#
# these are ranks for being active in the server, nothing to do with anyone's real deadlock rank.
# xp comes from all over the bot, so instead of hooking into each place this looks at the ledger
# every couple of seconds, and only checks the totals when there's something new in it

from typing import NamedTuple, Optional

import discord
from discord import app_commands
from discord.ext import tasks

from gravekeeper.ranks import load_ranks, progress

CHECK_EVERY = 2  # seconds

SCHEMA = """
-- where rank ups get posted. no row means it's off
CREATE TABLE IF NOT EXISTS rank_channels (
    guild_id INTEGER PRIMARY KEY,
    channel_id INTEGER NOT NULL
);

-- the most xp each member has ever had, so getting back to an old rank isn't news
CREATE TABLE IF NOT EXISTS best_totals (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    total INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

-- every rank up post, so the ones a mod's mistake caused can be deleted
CREATE TABLE IF NOT EXISTS rank_posts (
    message_id INTEGER PRIMARY KEY,
    channel_id INTEGER NOT NULL,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    rank_points INTEGER NOT NULL,
    posted_at REAL NOT NULL
);
"""


class RankUp(NamedTuple):
    guild_id: int
    channel_id: int
    user_id: int
    rank: str
    rank_points: int


class RankStore:
    def __init__(self, points):
        self.points = points
        self.db = points.db
        self.db.executescript(SCHEMA)

    def set_channel(self, guild_id, channel_id):
        # no channel turns it off
        with self.db:
            self.db.execute("DELETE FROM rank_channels WHERE guild_id = ?", (guild_id,))
            if channel_id is None:
                return
            self.db.execute("INSERT INTO rank_channels VALUES (?, ?)", (guild_id, channel_id))
            # start from where everyone is now, or turning it on would announce the whole server
            self.db.execute("DELETE FROM best_totals WHERE guild_id = ?", (guild_id,))
            self.db.executemany(
                "INSERT INTO best_totals VALUES (?, ?, ?)",
                [(guild_id, user_id, total) for user_id, total, _ in self._new_bests(guild_id)],
            )

    def newest_row(self):
        return self.db.execute("SELECT MAX(id) FROM ledger").fetchone()[0]

    def take_rank_ups(self, ranks):
        # everyone who reached a new rank since last time. someone who jumped a few only gets the highest.
        # it's saved before it's posted, so a crash means a missed post and not the same one over and over
        rank_ups = []
        with self.db:
            for guild_id, channel_id in self.db.execute("SELECT guild_id, channel_id FROM rank_channels").fetchall():
                for user_id, total, best in self._new_bests(guild_id):
                    self.db.execute("INSERT OR REPLACE INTO best_totals VALUES (?, ?, ?)", (guild_id, user_id, total))
                    rank = progress(ranks, total).rank
                    # everyone starts at a rank that needs 0 points, so that one's not an achievement
                    if rank and rank.points > max(best, 0):
                        rank_ups.append(RankUp(guild_id, channel_id, user_id, rank.name, rank.points))
        return rank_ups

    def save_post(self, rank_up, message):
        with self.db:
            self.db.execute(
                "INSERT INTO rank_posts VALUES (?, ?, ?, ?, ?, ?)",
                (message.id, rank_up.channel_id, rank_up.guild_id, rank_up.user_id, rank_up.rank_points,
                 message.created_at.timestamp()),
            )

    def undo(self, guild_id, user_id, change):
        # call it after a mod's /xp add was undone. forgets the ranks it gave, so really reaching them gets posted.
        # returns (channel_id, message_id) for the posts that were wrong
        total = self.points.total(guild_id, user_id)
        with self.db:
            # a best that's even higher is from before the mistake, so that one stays
            self.db.execute(
                "UPDATE best_totals SET total = ? WHERE guild_id = ? AND user_id = ? AND total BETWEEN ? AND ?",
                (total, guild_id, user_id, total, total + change.amount),
            )
            wrong = "guild_id = ? AND user_id = ? AND rank_points > ? AND posted_at >= ?"
            values = (guild_id, user_id, total, change.created_at)
            posts = self.db.execute(f"SELECT channel_id, message_id FROM rank_posts WHERE {wrong}", values).fetchall()
            self.db.execute(f"DELETE FROM rank_posts WHERE {wrong}", values)
        return posts

    def forget(self, guild_id, user_ids):
        # call it after a reset. they're starting over, so every rank is news again
        with self.db:
            self.db.executemany(
                "DELETE FROM best_totals WHERE guild_id = ? AND user_id = ?",
                [(guild_id, user_id) for user_id in user_ids],
            )

    def _new_bests(self, guild_id):
        # (user_id, total, their best before) for everyone who has more xp than ever
        return self.db.execute(
            """
            SELECT user_id, SUM(amount) AS now, COALESCE(best_totals.total, 0) AS best
            FROM earned_ledger LEFT JOIN best_totals USING (guild_id, user_id)
            WHERE guild_id = ?
            GROUP BY user_id
            HAVING now > best
            """,
            (guild_id,),
        ).fetchall()


class RankAnnouncer:
    def __init__(self, client):
        self.client = client
        self.last_row = None  # the newest ledger row last time we checked

    def start(self):
        self.loop.start()

    def stop(self):
        self.loop.cancel()

    @tasks.loop(seconds=CHECK_EVERY)
    async def loop(self):
        await self.announce()

    @loop.before_loop
    async def wait_for_discord(self):
        await self.client.wait_until_ready()

    async def announce(self):
        newest = self.client.ranks.newest_row()
        if newest == self.last_row:
            return
        self.last_row = newest
        for rank_up in self.client.ranks.take_rank_ups(load_ranks()):
            channel = self.client.get_partial_messageable(rank_up.channel_id, guild_id=rank_up.guild_id)
            try:
                message = await channel.send(
                    f"<@{rank_up.user_id}> reached the server rank **{rank_up.rank}** by being active. "
                    "See yours with /profile."
                )
            except discord.HTTPException as error:
                # the channel might be gone. the other posts should still go out
                print(f"couldn't post a rank up: {error}")
            else:
                self.client.ranks.save_post(rank_up, message)

    async def undo(self, guild_id, user_id, change):
        for channel_id, message_id in self.client.ranks.undo(guild_id, user_id, change):
            channel = self.client.get_partial_messageable(channel_id, guild_id=guild_id)
            try:
                await channel.get_partial_message(message_id).delete()
            except discord.HTTPException as error:
                # someone might have deleted it already
                print(f"couldn't delete a rank up post: {error}")


@app_commands.command(description="Post when someone reaches a new server rank (needs Manage Server)")
@app_commands.describe(channel="Where to post them. Leave empty to turn it off")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def rankchannel(interaction: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    if channel:
        allowed = channel.permissions_for(interaction.guild.me)
        if not (allowed.view_channel and allowed.send_messages):
            await interaction.response.send_message(f"I'm not allowed to post in {channel.mention}.", ephemeral=True)
            return
    interaction.client.ranks.set_channel(interaction.guild_id, channel.id if channel else None)
    await interaction.response.send_message(
        f"New ranks will be posted in {channel.mention} within seconds. Ranks people already have won't be."
        if channel else "Rank posts are off.",
        ephemeral=True,
    )
