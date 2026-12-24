# mod_points.py - /points, where mods fix points by hand when something goes wrong
#
# nothing here edits or deletes old ledger rows, so every fix stays on record with who did it and why

import discord
from discord import app_commands

Amount = app_commands.Range[int, 1, 10_000]
Reason = app_commands.Range[str, 1, 200]


class ModPoints(app_commands.Group):
    def __init__(self):
        super().__init__(
            name="points",
            description="Fix members' points (needs Manage Server)",
            guild_only=True,
            default_permissions=discord.Permissions(manage_guild=True),
        )

    async def interaction_check(self, interaction):
        # every subcommand that takes a member comes through here first
        member = interaction.namespace.member
        if member is not None and member.bot:
            await interaction.response.send_message("Bots don't have points.", ephemeral=True)
            return False
        return True

    @app_commands.command(description="Give a member points")
    @app_commands.describe(member="Who gets them", amount="How many", reason="Why, for the record")
    async def add(self, interaction: discord.Interaction, member: discord.User, amount: Amount, reason: Reason):
        store = interaction.client.points
        store.adjust(interaction.guild_id, member.id, amount, interaction.user.id, reason, interaction.created_at)
        await self.show_total(interaction, member)

    @app_commands.command(description="Take points away from a member")
    @app_commands.describe(member="Who loses them", amount="How many", reason="Why, for the record")
    async def remove(self, interaction: discord.Interaction, member: discord.User, amount: Amount, reason: Reason):
        store = interaction.client.points
        total = store.total(interaction.guild_id, member.id)
        if amount > total:
            await interaction.response.send_message(f"{member.mention} only has {total}.", ephemeral=True)
            return
        store.adjust(interaction.guild_id, member.id, -amount, interaction.user.id, reason, interaction.created_at)
        await self.show_total(interaction, member)

    @app_commands.command(name="set", description="Change a member's points to an exact number")
    @app_commands.describe(member="Whose points", total="What they should have", reason="Why, for the record")
    async def set_total(
        self,
        interaction: discord.Interaction,
        member: discord.User,
        total: app_commands.Range[int, 0, 1_000_000],
        reason: Reason,
    ):
        store = interaction.client.points
        store.set_total(interaction.guild_id, member.id, total, interaction.user.id, reason, interaction.created_at)
        await self.show_total(interaction, member)

    @app_commands.command(description="Put one member back to 0")
    @app_commands.describe(member="Whose points", reason="Why, for the record")
    async def reset(self, interaction: discord.Interaction, member: discord.User, reason: Reason):
        store = interaction.client.points
        store.reset(interaction.guild_id, [member.id], interaction.user.id, reason, interaction.created_at)
        await self.show_total(interaction, member)

    @app_commands.command(description="Put the whole server back to 0")
    @app_commands.describe(confirm="Type RESET to confirm", reason="Why, for the record")
    async def resetall(self, interaction: discord.Interaction, confirm: str, reason: Reason):
        if confirm != "RESET":
            await interaction.response.send_message("Nothing changed. Type RESET to confirm.", ephemeral=True)
            return
        store = interaction.client.points
        members = store.members_with_points(interaction.guild_id)
        store.reset(interaction.guild_id, members, interaction.user.id, reason, interaction.created_at)
        await interaction.response.send_message(f"Members reset to 0: {len(members)}.", ephemeral=True)

    async def show_total(self, interaction, member):
        total = interaction.client.points.total(interaction.guild_id, member.id)
        await interaction.response.send_message(f"{member.mention} now has {total}.", ephemeral=True)
