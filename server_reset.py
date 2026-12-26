# server_reset.py - /reset everyone, with a few steps in the way because it wipes the whole server
#
# an administrator starts it and types the server's name, then a different administrator approves it.
# the server owner doesn't need a second person. closing it, waiting too long or restarting the bot resets nothing

from contextlib import suppress

import discord

WARNING_TIMEOUT = 300  # seconds
APPROVAL_TIMEOUT = 600

NOTHING_RESET = "Nothing was reset."

# a reset doesn't change messages that are already posted, which can look like it didn't work
OLD_CARDS = "Run /profile again to see it. Cards that are already open and old rank posts don't change."


def reset_members(interaction, user_ids, mod_id, reason):
    client = interaction.client
    client.points.reset(interaction.guild_id, user_ids, mod_id, reason, interaction.created_at)
    client.ranks.forget(interaction.guild_id, user_ids)


def reset_server(interaction, mod_id, reason):
    members = interaction.client.points.members_with_points(interaction.guild_id)
    reset_members(interaction, members, mod_id, reason)
    return f"Done. Members back to 0 XP and 0 points: {len(members):,}. {OLD_CARDS}"


async def start_server_reset(interaction, reason):
    if not interaction.permissions.administrator:
        await interaction.response.send_message(
            f"Only administrators can reset the whole server. {NOTHING_RESET}", ephemeral=True
        )
        return
    count = len(interaction.client.points.members_with_points(interaction.guild_id))
    await interaction.response.send_message(
        f"**Nothing is reset yet.** This puts all XP and points back to 0 for {members_text(count)}, "
        "and it can't be undone.",
        view=ResetWarning(interaction, reason, count),
        ephemeral=True,
    )


def members_text(count):
    return f"{count:,} {'member' if count == 1 else 'members'}"


class ResetWarning(discord.ui.View):
    # step 1. only whoever ran the command can see this one
    def __init__(self, interaction, reason, count):
        super().__init__(timeout=WARNING_TIMEOUT)
        self.interaction = interaction
        self.reason = reason
        self.count = count

    @discord.ui.button(label="Continue", style=discord.ButtonStyle.danger)
    async def proceed(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(NameForm(self, interaction.guild.name))

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content=f"Cancelled. {NOTHING_RESET}", view=None)

    async def on_timeout(self):
        with suppress(discord.HTTPException):
            await self.interaction.edit_original_response(content=f"That took too long. {NOTHING_RESET}", view=None)


class NameForm(discord.ui.Modal):
    # step 2
    def __init__(self, warning, server_name):
        super().__init__(title=f"Reset {members_text(warning.count)}?")
        self.warning = warning
        self.server_name = server_name
        self.answer = discord.ui.TextInput(max_length=100)
        self.add_item(discord.ui.Label(
            text="Type the server's name to continue", description=server_name, component=self.answer
        ))

    async def on_submit(self, interaction):
        # the form can stay open longer than the warning behind it
        if self.warning.is_finished():
            await interaction.response.send_message(f"That took too long. {NOTHING_RESET}", ephemeral=True)
            return
        self.warning.stop()
        if self.answer.value.strip() != self.server_name.strip():
            text = f"That isn't the server's name. {NOTHING_RESET} Run /reset everyone to try again."
        elif not interaction.permissions.administrator:
            text = f"You're not an administrator anymore. {NOTHING_RESET}"
        elif interaction.user.id == interaction.guild.owner_id:
            text = reset_server(interaction, interaction.user.id, self.warning.reason)
        else:
            await self.ask_for_approval(interaction)
            return
        await interaction.response.edit_message(content=text, view=None)

    async def ask_for_approval(self, interaction):
        await interaction.response.edit_message(
            content="**Nothing is reset yet.** Another administrator has to approve it in this channel.", view=None
        )
        approval = Approval(interaction.user, self.warning.reason)
        approval.message = await interaction.followup.send(
            f"{interaction.user.mention} wants to reset the whole server: all XP and points go back to 0 for "
            f"{members_text(self.warning.count)}, and it can't be undone.\n"
            f"**Reason:** {discord.utils.escape_markdown(self.warning.reason)}\n"
            f"**Nothing is reset yet.** A different administrator has to approve it within "
            f"{APPROVAL_TIMEOUT // 60} minutes.",
            view=approval,
            allowed_mentions=discord.AllowedMentions.none(),
            wait=True,
        )


class Approval(discord.ui.View):
    # step 3. everyone in the channel can see this one, so every press gets checked
    def __init__(self, asked_by, reason):
        super().__init__(timeout=APPROVAL_TIMEOUT)
        self.asked_by = asked_by
        self.reason = reason
        self.message = None

    async def interaction_check(self, interaction):
        if interaction.permissions.administrator:
            return True
        await interaction.response.send_message("Only administrators can answer this.", ephemeral=True)
        return False

    @discord.ui.button(label="Approve and reset everyone", style=discord.ButtonStyle.danger)
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id == self.asked_by.id:
            await interaction.response.send_message(
                "You asked for this, so a different administrator has to approve it.", ephemeral=True
            )
            return
        await self.finish(interaction, reset_server(
            interaction, self.asked_by.id, f"{self.reason} (approved by {interaction.user.id})"
        ) + f"\nAsked by {self.asked_by.mention}, approved by {interaction.user.mention}.")

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.finish(interaction, f"{interaction.user.mention} cancelled the server reset. {NOTHING_RESET}")

    async def finish(self, interaction, text):
        self.stop()
        await interaction.response.edit_message(
            content=text, view=None, allowed_mentions=discord.AllowedMentions.none()
        )

    async def on_timeout(self):
        with suppress(discord.HTTPException):
            await self.message.edit(content=f"Nobody approved the server reset in time. {NOTHING_RESET}", view=None)
