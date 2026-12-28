# mod_points.py - /xp and /points, where mods fix one member by hand, and /reset, which puts both back to 0
#
# nothing here edits or deletes old ledger rows, so every fix stays on record with who did it and why

import discord
from discord import app_commands

from gravekeeper.points import POINTS, XP
from gravekeeper.server_reset import OLD_CARDS, reset_members, start_server_reset

Amount = app_commands.Range[int, 1, 100_000]
Reason = app_commands.Range[str, 1, 200]


class ModChanges(app_commands.Group):
    # /xp and /points work the same way, so this is both of them
    def __init__(self, kind, description):
        super().__init__(
            name=kind,
            description=description,
            guild_only=True,
            default_permissions=discord.Permissions(manage_guild=True),
        )
        self.kind = kind
        self.label = "XP" if kind == XP else "points"

    async def interaction_check(self, interaction):
        # every command in here comes through this first
        if interaction.namespace.member.bot:
            await interaction.response.send_message(f"Bots don't have {self.label}.", ephemeral=True)
            return False
        return True

    @app_commands.command(description="Give a member more")
    @app_commands.describe(member="Who gets it", amount="How many", reason="Why, for the record")
    async def add(self, interaction: discord.Interaction, member: discord.User, amount: Amount, reason: Reason):
        await self.change(interaction, member, amount, reason)

    @app_commands.command(description="Take some away from a member")
    @app_commands.describe(member="Who loses it", amount="How many", reason="Why, for the record")
    async def remove(self, interaction: discord.Interaction, member: discord.User, amount: Amount, reason: Reason):
        current = self.current(interaction, member)
        if amount > current:
            await interaction.response.send_message(
                f"{member.mention} only has {current} {self.label}.", ephemeral=True
            )
            return
        await self.change(interaction, member, -amount, reason)

    @app_commands.command(name="set", description="Change what a member has to an exact number")
    @app_commands.describe(member="Who to change", total="What they should have", reason="Why, for the record")
    async def set_total(
        self,
        interaction: discord.Interaction,
        member: discord.User,
        total: app_commands.Range[int, 0, 1_000_000],
        reason: Reason,
    ):
        # saved as the difference, so it can be undone like any other change
        await self.change(interaction, member, total - self.current(interaction, member), reason)

    @app_commands.command(description="Undo the last add, remove or set for a member, like it never happened")
    @app_commands.describe(member="Whose last change to undo")
    async def undo(self, interaction: discord.Interaction, member: discord.User):
        client = interaction.client
        change = client.points.undo_adjust(self.kind, interaction.guild_id, member.id, interaction.user.id)
        if change is None:
            await interaction.response.send_message(
                f"There's no {self.label} change to undo for {member.mention}.", ephemeral=True
            )
            return
        current = self.current(interaction, member)
        reply = f"Undid {change.amount:+} {self.label}. {member.mention} now has {current}."
        if current < 0:
            reply += " They already spent some of it, so they're below 0 until they earn it back."
        await interaction.response.send_message(reply, ephemeral=True)
        # after the reply, since deleting posts can be slow and discord only waits 3 seconds
        if self.kind == XP and change.amount > 0:
            await client.rank_announcer.undo(interaction.guild_id, member.id, change)

    def current(self, interaction, member):
        store = interaction.client.points
        count = store.total if self.kind == XP else store.balance
        return count(interaction.guild_id, member.id)

    async def change(self, interaction, member, amount, reason):
        if amount:
            interaction.client.points.adjust(
                self.kind, interaction.guild_id, member.id, amount, interaction.user.id, reason, interaction.created_at
            )
        await interaction.response.send_message(
            f"{member.mention} now has {self.current(interaction, member)} {self.label}.", ephemeral=True
        )


class Resets(app_commands.Group):
    def __init__(self):
        super().__init__(
            name="reset",
            description="Put XP and points back to 0 (needs Manage Server)",
            guild_only=True,
            default_permissions=discord.Permissions(manage_guild=True),
        )

    @app_commands.command(description="Put one member's XP and points back to 0. This can't be undone")
    @app_commands.describe(member="Who to reset", reason="Why, for the record")
    async def member(self, interaction: discord.Interaction, member: discord.User, reason: Reason):
        before = interaction.client.points.total(interaction.guild_id, member.id)
        reset_members(interaction, [member.id], interaction.user.id, reason)
        await interaction.response.send_message(
            f"Done. {member.mention} went from {before:,} XP to 0, and has 0 points. {OLD_CARDS}", ephemeral=True
        )

    @app_commands.command(description="Put the whole server's XP and points back to 0 (administrators only)")
    @app_commands.describe(reason="Why, for the record")
    async def everyone(self, interaction: discord.Interaction, reason: Reason):
        await start_server_reset(interaction, reason)


def mod_commands():
    return (
        ModChanges(XP, "Fix members' XP, which decides ranks (needs Manage Server)"),
        ModChanges(POINTS, "Fix members' points, the money for the shop (needs Manage Server)"),
        Resets(),
    )
