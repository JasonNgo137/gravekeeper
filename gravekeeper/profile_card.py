# profile_card.py - /profile, a card with someone's rank, how far the next one is and what they earned xp for
#
# xp is everything someone earned and decides their rank. points are what they have left to spend in the shop

from contextlib import suppress
from datetime import timedelta
from typing import Optional

import discord
from discord import app_commands

from gravekeeper.activity import ActivityLog
from gravekeeper.points import period_start
from gravekeeper.ranks import load_ranks, progress

COLOR = discord.Color.gold()
MENU_TIMEOUT = 600  # seconds without a click. discord stops letting us edit the card after 15 minutes

# how many days back each choice in the menu looks
PERIODS = {
    "Last day": 1,
    "Last week": 7,
    "Last month": 30,
    "Last 3 months": 90,
    "Last 6 months": 180,
    "All time": None,
}
DEFAULT_PERIOD = "Last week"
# looking back further than this gives away someone's total, and only they and staff get to see that
PUBLIC_PERIODS = ("Last day", "Last week", "Last month")


def weekly_place(points, guild_id, user_id, now):
    # their spot on /leaderboard, or None if they have no xp this week
    rows = points.leaderboard(guild_id, period_start("week", now), limit=-1)
    return next((place for place, (member_id, _) in enumerate(rows, start=1) if member_id == user_id), None)


def intro(member, rank, next_rank):
    lines = [f"### {discord.utils.escape_markdown(member.display_name)}"]
    if rank and next_rank:
        lines.append(f"{member.mention} is ranked **{rank.name}**, working toward **{next_rank.name}**.")
    elif rank:
        lines.append(f"{member.mention} is ranked **{rank.name}**, the highest rank there is.")
    elif next_rank:
        lines.append(f"{member.mention} is working toward **{next_rank.name}**.")
    else:
        lines.append(member.mention)
    return "\n".join(lines)


def standing(points, bars, guild_id, member, next_rank, now, private):
    total = points.total(guild_id, member.id)
    lines = []
    if next_rank:
        # a mod can take someone below 0
        bar = bars.draw(max(total, 0), next_rank.points)
        lines.append(f"**Next rank**\n{bar}" + (f" {total:,}/{next_rank.points:,} XP" if private else ""))
    elif private:
        lines.append(f"**XP earned:** {total:,}")
    if private:
        lines.append(f"**Points to spend:** {points.balance(guild_id, member.id):,}")
    place = weekly_place(points, guild_id, member.id, now)
    if place:
        lines.append(f"**This week's leaderboard:** #{place}")
    return "\n".join(lines) or "No XP this week."


def sources(bars, earned):
    # one bar per way of earning, compared to everything they earned in that time
    gained = sum(source.points for source in earned if source.points > 0)
    lines = []
    for source in earned:
        lines.append(f"**{source.kind[0].upper()}{source.kind[1:]}**")
        # staff can take xp away, and there's no bar for that
        bar = f"{bars.draw(source.points, gained)} " if source.points > 0 else ""
        lines.append(f"{bar}{source.points:,} XP")
    return "\n".join(lines) or "No XP in this time."


class PeriodMenu(discord.ui.Select):
    def __init__(self, periods, chosen):
        super().__init__(options=[discord.SelectOption(label=name, default=name == chosen) for name in periods])

    async def callback(self, interaction: discord.Interaction):
        await self.view.show(interaction, self.values[0])


class ProfileView(discord.ui.LayoutView):
    def __init__(self, interaction, member, private):
        super().__init__(timeout=MENU_TIMEOUT)
        self.interaction = interaction
        self.member = member
        self.private = private
        self.period = DEFAULT_PERIOD
        self.build()

    def build(self, menu=True):
        self.clear_items()
        self.add_item(self.card())
        if menu:
            periods = PERIODS if self.private else PUBLIC_PERIODS
            self.add_item(discord.ui.ActionRow(PeriodMenu(periods, self.period)))

    def card(self):
        points = self.interaction.client.points
        bars = self.interaction.client.bars
        guild_id = self.interaction.guild_id
        now = self.interaction.created_at
        days = PERIODS[self.period]
        since = (now - timedelta(days=days)).timestamp() if days else 0
        earned = ActivityLog(points).earned(guild_id, self.member.id, since)
        rank, next_rank, _, _ = progress(load_ranks(), points.total(guild_id, self.member.id))
        return discord.ui.Container(
            discord.ui.Section(
                intro(self.member, rank, next_rank), accessory=discord.ui.Thumbnail(self.member.display_avatar.url)
            ),
            discord.ui.Separator(),
            discord.ui.TextDisplay(standing(points, bars, guild_id, self.member, next_rank, now, self.private)),
            discord.ui.Separator(),
            discord.ui.TextDisplay(sources(bars, earned)),
            discord.ui.Separator(),
            discord.ui.TextDisplay(f"{self.period}: {sum(source.points for source in earned):,} XP"),
            accent_colour=COLOR,
        )

    async def show(self, interaction, period):
        self.interaction = interaction
        self.period = period
        self.build()
        await interaction.response.edit_message(view=self, allowed_mentions=discord.AllowedMentions.none())

    async def interaction_check(self, interaction):
        # on a shared card, only whoever opened it can switch it around
        if interaction.user.id == self.interaction.user.id:
            return True
        await interaction.response.send_message("Run /profile to open your own.", ephemeral=True)
        return False

    async def on_timeout(self):
        # take the dead menu away, unless the card is already gone
        self.build(menu=False)
        with suppress(discord.HTTPException):
            await self.interaction.edit_original_response(view=self)


@app_commands.command(description="See your rank, your XP and your points to spend")
@app_commands.describe(
    member="Whose profile to see. Leave empty for yours",
    share="Post it for everyone to see. Otherwise only you can",
)
@app_commands.guild_only()
async def profile(interaction: discord.Interaction, member: Optional[discord.Member] = None, share: bool = False):
    member = member or interaction.user
    if member.bot:
        await interaction.response.send_message("Bots don't earn XP.", ephemeral=True)
        return
    # someone's total and what they have left to spend are only for them. staff have /staffboard
    view = ProfileView(interaction, member, private=member.id == interaction.user.id and not share)
    await interaction.response.send_message(
        view=view, ephemeral=not share, allowed_mentions=discord.AllowedMentions.none()
    )
