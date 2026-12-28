# staff_board.py - everyone's real totals, kept up to date in one message in a private staff channel
#
# the public only sees weekly and monthly xp. this also shows the points people spent, so nobody can look
# poorer than they are by emptying their balance in the shop

from contextlib import suppress
from typing import NamedTuple, Optional

import discord
from discord import app_commands
from discord.ext import tasks

from gravekeeper.points import period_start

UPDATE_EVERY = 5  # minutes
MEMBERS_SHOWN = 20
COLOR = discord.Color.gold()

SCHEMA = """
-- where the staff totals are. no row means it's off
CREATE TABLE IF NOT EXISTS staff_boards (
    guild_id INTEGER PRIMARY KEY,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL
);
"""


class Board(NamedTuple):
    guild_id: int
    channel_id: int
    message_id: int


class MemberTotals(NamedTuple):
    user_id: int
    this_week: int
    earned: int
    spent: int
    left: int


class StaffBoardStore:
    def __init__(self, points):
        self.points = points
        self.db = points.db
        self.db.executescript(SCHEMA)

    def boards(self):
        return [Board(*row) for row in self.db.execute("SELECT guild_id, channel_id, message_id FROM staff_boards")]

    def board(self, guild_id):
        return next((board for board in self.boards() if board.guild_id == guild_id), None)

    def save(self, board):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO staff_boards VALUES (?, ?, ?)", board)

    def remove(self, guild_id):
        with self.db:
            self.db.execute("DELETE FROM staff_boards WHERE guild_id = ?", (guild_id,))

    def totals(self, guild_id, now):
        # whoever earned the most ever comes first
        rows = self.db.execute(
            """
            SELECT user_id, SUM(CASE WHEN created_at >= ? THEN amount ELSE 0 END), SUM(amount) AS earned
            FROM earned_ledger WHERE guild_id = ?
            GROUP BY user_id
            HAVING earned > 0
            ORDER BY earned DESC, user_id
            LIMIT ?
            """,
            (period_start("week", now).timestamp(), guild_id, MEMBERS_SHOWN),
        ).fetchall()
        return [
            MemberTotals(
                user_id, this_week, earned,
                spent=self.points.spent(guild_id, user_id), left=self.points.balance(guild_id, user_id),
            )
            for user_id, this_week, earned in rows
        ]


def board_text(totals):
    return "\n".join(
        f"{place}. <@{member.user_id}>: {member.this_week:,} XP this week, {member.earned:,} XP all time, "
        f"{member.spent:,} points spent, {member.left:,} left"
        for place, member in enumerate(totals, start=1)
    ) or "No XP earned yet."


def board_card(text):
    card = discord.ui.Container(
        discord.ui.TextDisplay("### Member totals"),
        discord.ui.TextDisplay(text),
        discord.ui.TextDisplay(f"-# Staff only. Updates every {UPDATE_EVERY} minutes"),
        accent_colour=COLOR,
    )
    return discord.ui.LayoutView(timeout=None).add_item(card)


def everyone_can_see(channel):
    return channel.permissions_for(channel.guild.default_role).view_channel


class StaffBoard:
    def __init__(self, client):
        self.client = client
        self.store = StaffBoardStore(client.points)
        # {message id: what it says right now}, so we don't edit it for nothing
        self.shown = {}

    def start(self):
        self.loop.start()

    def stop(self):
        self.loop.cancel()

    @tasks.loop(minutes=UPDATE_EVERY)
    async def loop(self):
        await self.update_all(discord.utils.utcnow())

    @loop.before_loop
    async def wait_for_discord(self):
        await self.client.wait_until_ready()

    async def update_all(self, now):
        for board in self.store.boards():
            channel = self.client.get_channel(board.channel_id)
            if channel is None:
                continue
            try:
                if everyone_can_see(channel):
                    # someone opened the channel up, so the totals have to go
                    print(f"everyone can see #{channel.name} now, so I took the staff totals down")
                    await self.take_down(board.guild_id)
                else:
                    await self.update(board, channel, now)
            except discord.HTTPException as error:
                print(f"couldn't update the staff totals in {board.guild_id}: {error}")

    async def update(self, board, channel, now):
        text = board_text(self.store.totals(board.guild_id, now))
        if self.shown.get(board.message_id) == text:
            return
        try:
            await channel.get_partial_message(board.message_id).edit(
                view=board_card(text), allowed_mentions=discord.AllowedMentions.none()
            )
        except discord.NotFound:
            # someone deleted it. /staffboard with no channel is how to turn it off
            await self.post(channel, now)
        else:
            self.shown[board.message_id] = text

    async def post(self, channel, now):
        text = board_text(self.store.totals(channel.guild.id, now))
        message = await channel.send(view=board_card(text), allowed_mentions=discord.AllowedMentions.none())
        self.store.save(Board(channel.guild.id, channel.id, message.id))
        self.shown[message.id] = text

    async def take_down(self, guild_id):
        board = self.store.board(guild_id)
        if board is None:
            return
        self.store.remove(guild_id)
        await self.delete_message(board)

    async def delete_message(self, board):
        channel = self.client.get_partial_messageable(board.channel_id, guild_id=board.guild_id)
        with suppress(discord.HTTPException):
            await channel.get_partial_message(board.message_id).delete()


@app_commands.command(description="Keep a list of members' XP and points in a private channel (needs Manage Server)")
@app_commands.describe(channel="A private staff channel. Leave empty to turn it off")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def staffboard(interaction: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    board = interaction.client.staff_board
    if channel is None:
        await interaction.response.send_message("The staff totals are off.", ephemeral=True)
        await board.take_down(interaction.guild_id)
        return
    if everyone_can_see(channel):
        await interaction.response.send_message(
            f"Everyone can see {channel.mention}. Pick a private channel, or make that one private first.",
            ephemeral=True,
        )
        return
    allowed = channel.permissions_for(interaction.guild.me)
    if not (allowed.view_channel and allowed.send_messages):
        await interaction.response.send_message(
            f"I'm not allowed in {channel.mention}. Add me to it in the channel's permissions, "
            "with View Channel and Send Messages.",
            ephemeral=True,
        )
        return
    old = board.store.board(interaction.guild_id)
    await board.post(channel, interaction.created_at)
    if old:
        await board.delete_message(old)
    await interaction.response.send_message(
        f"Member totals are in {channel.mention} now. Everyone who can see that channel can see them.", ephemeral=True
    )
