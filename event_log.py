# event_log.py - the "log an event" button, its two forms, and the post that goes up after
#
# for things without a match, like watch parties. nothing can check these, so only mods log them.
# real games go through game_log.py, and saving it all is in event_store.py

import discord

from event_store import NO_WINNER, EventDraft


def problem_with(draft):
    # the reason this event can't be posted yet, or None if it's all good
    if not draft.title:
        return "The event needs a title."
    if any(member.bot for member in draft.hosts + draft.participants):
        return "Bots can't earn points, so take them off the list."
    team_two = [member for member in draft.participants if member.id in draft.team_two]
    if len(team_two) == len(draft.participants):
        return "Everyone is on Team 2. Leave some people off so they're on Team 1."
    if draft.winner != NO_WINNER and not team_two:
        return "Pick who was on Team 2 before picking a winner."
    return None


def repeat_warning(interaction, draft, event):
    title = discord.utils.escape_markdown(event.draft.title)
    if event.message_id:
        title += f" (https://discord.com/channels/{interaction.guild_id}/{event.channel_id}/{event.message_id})"
    both = set(draft.everyone()) & set(event.draft.everyone())
    return (
        f"This looks like event {event.id}, already logged by <@{event.logged_by}>: {title}\n"
        f"In both: {' '.join(f'<@{user_id}>' for user_id in sorted(both))}\n"
        f"If it's the same event, add anyone missing with /editevent {event.id} instead of posting this one."
    )


def find_repeat(interaction, draft):
    # the logged event this one looks like, or None
    return interaction.client.events.find_duplicate(interaction.guild_id, draft, interaction.created_at)


def summary(draft, points, logger_id, event_id=None):
    host_ids = {member.id for member in draft.hosts}
    player_ids = {member.id for member in draft.participants}
    lines = [f"## {discord.utils.escape_markdown(draft.title)}"]
    if draft.description:
        lines.append(discord.utils.escape_markdown(draft.description))

    # hosts who didn't play get their own line, the rest are tagged in the list
    only_hosted = [f"<@{member.id}>" for member in draft.hosts if member.id not in player_ids]
    if only_hosted:
        lines.append(f"\n**Hosted by** {' '.join(only_hosted)}")

    team_one = [member for member in draft.participants if member.id not in draft.team_two]
    team_two = [member for member in draft.participants if member.id in draft.team_two]
    groups = [("Team 1", team_one), ("Team 2", team_two)] if team_two else [("Participants", team_one)]
    for name, members in groups:
        lines.append(f"\n**{name}**")
        for member in members:
            lines.append(f"- <@{member.id}>" + (" `Host`" if member.id in host_ids else ""))

    if draft.winner != NO_WINNER:
        lines.append(f"\n**Winner: Team {draft.winner}**")
    count = len(draft.everyone())
    lines.append(f"\n{points} {'point' if points == 1 else 'points'} each for {count} "
                 f"{'person' if count == 1 else 'people'}")
    details = [f"logged by <@{logger_id}>"]
    if event_id:
        details.append(f"event `{event_id}`")
    lines.append(f"-# {' • '.join(details)}")
    return "\n".join(lines)


async def open_form(interaction):
    await interaction.response.send_modal(EventForm(EventDraft(), first=True))


async def open_edit(interaction, event_id):
    event = interaction.client.events.get(interaction.guild_id, event_id)
    if event is None:
        await interaction.response.send_message("Couldn't find that event.", ephemeral=True)
        return
    await interaction.response.send_modal(EventForm(event.draft, event, first=True))


async def delete_event(interaction, event_id):
    events = interaction.client.events
    event = events.get(interaction.guild_id, event_id)
    if event is None or not events.delete(interaction.guild_id, event_id, interaction.user.id):
        await interaction.response.send_message("Couldn't find that event.", ephemeral=True)
        return
    title = discord.utils.escape_markdown(event.draft.title)
    await interaction.response.send_message(f"Deleted event {event_id}, {title}. Its points were taken back.",
                                            ephemeral=True)
    try:
        await post_of(interaction, event).delete()
    except discord.HTTPException:
        await interaction.followup.send("I couldn't delete its post, so you'll have to.", ephemeral=True)


def post_of(interaction, event):
    channel = interaction.client.get_partial_messageable(event.channel_id, guild_id=interaction.guild_id)
    return channel.get_partial_message(event.message_id)


async def show_draft(interaction, draft, event, first=False):
    # only the mod logging it sees this. it's the preview, or what they need to fix
    problem = problem_with(draft)
    repeat = None
    if problem:
        text = problem
    elif event:
        text = summary(draft, event.points, event.logged_by, event.id)
    else:
        text = summary(draft, interaction.client.points.event_points(interaction.guild_id), interaction.user.id)
        repeat = find_repeat(interaction, draft)
        if repeat:
            text = repeat_warning(interaction, draft, repeat)
    view = DraftView(draft, event, can_post=problem is None, repeat=repeat)
    if first:
        await interaction.response.send_message(text, view=view, ephemeral=True)
    else:
        await interaction.response.edit_message(content=text, view=view)


class EventForm(discord.ui.Modal, title="Event (1/2)"):
    # filled in from the draft, so fixing a typo doesn't mean picking everyone again
    def __init__(self, draft, event=None, first=False):
        super().__init__()
        self.draft = draft
        self.event = event
        self.first = first

        self.hosts = discord.ui.UserSelect(
            required=False, min_values=0, max_values=5, default_values=draft.hosts
        )
        self.event_title = discord.ui.TextInput(max_length=80, default=draft.title)
        self.participants = discord.ui.UserSelect(
            required=True, max_values=25, default_values=draft.participants
        )
        self.add_item(discord.ui.Label(text="Hosts", description="Who ran it", component=self.hosts))
        self.add_item(discord.ui.Label(text="Title", component=self.event_title))
        self.add_item(discord.ui.Label(
            text="Participants", description="Who took part, up to 25", component=self.participants
        ))

    async def on_submit(self, interaction):
        self.draft.hosts = list(self.hosts.values)
        self.draft.title = self.event_title.value.strip()
        self.draft.participants = list(self.participants.values)
        # someone taken off the list can't stay on a team
        self.draft.team_two &= {member.id for member in self.draft.participants}
        await show_draft(interaction, self.draft, self.event, self.first)


class DetailsForm(discord.ui.Modal, title="Event (2/2)"):
    def __init__(self, draft, event=None):
        super().__init__()
        self.draft = draft
        self.event = event
        self.description = discord.ui.TextInput(
            required=False, max_length=200, style=discord.TextStyle.paragraph, default=draft.description
        )
        self.team_two = discord.ui.Select(
            required=False, min_values=0, max_values=len(draft.participants), options=[
                discord.SelectOption(label=member.display_name, value=str(member.id),
                                     default=member.id in draft.team_two)
                for member in draft.participants
            ]
        )
        self.winner = discord.ui.Select(required=False, min_values=0, options=[
            discord.SelectOption(label=f"Team {team}", value=str(team), default=team == draft.winner)
            for team in (1, 2)
        ])
        self.add_item(discord.ui.Label(text="Description", component=self.description))
        self.add_item(discord.ui.Label(
            text="Team 2", description="Everyone you don't pick is on Team 1", component=self.team_two
        ))
        self.add_item(discord.ui.Label(text="Winner", component=self.winner))

    async def on_submit(self, interaction):
        self.draft.description = self.description.value.strip()
        self.draft.team_two = {int(user_id) for user_id in self.team_two.values}
        self.draft.winner = int(self.winner.values[0]) if self.winner.values else NO_WINNER
        await show_draft(interaction, self.draft, self.event)


class DraftView(discord.ui.View):
    # event is the one being edited, or None for a new one. repeat is the logged event this mod was warned about
    def __init__(self, draft, event, can_post, repeat=None):
        super().__init__(timeout=3600)
        self.draft = draft
        self.event = event
        self.repeat = repeat
        self.save.disabled = not can_post
        if event:
            self.save.label = "Save changes"
        elif repeat:
            self.save.label = "It's different, post it"

    @discord.ui.button(label="Post event", style=discord.ButtonStyle.primary)
    async def save(self, interaction, button):
        # a double click can get here twice, and only the first one should pay
        if self.is_finished():
            await interaction.response.defer()
            return
        self.stop()
        if self.event:
            await self.save_edit(interaction)
            return
        repeat = find_repeat(interaction, self.draft)
        if repeat and (self.repeat is None or repeat.id != self.repeat.id):
            # another mod posted it while this preview was open
            await show_draft(interaction, self.draft, None)
            return
        await self.post_new(interaction)

    async def post_new(self, interaction):
        events, amount = interaction.client.events, interaction.client.points.event_points(interaction.guild_id)
        event_id = events.add(interaction.guild_id, self.draft, amount, interaction.user.id, interaction.created_at)
        await interaction.response.edit_message(content="Event logged.", view=None)
        message = await interaction.followup.send(
            summary(self.draft, amount, interaction.user.id, event_id),
            allowed_mentions=discord.AllowedMentions.none(), wait=True,
        )
        events.set_post(event_id, interaction.channel_id, message.id)

    async def save_edit(self, interaction):
        event = self.event
        if not interaction.client.events.update(interaction.guild_id, event.id, self.draft, interaction.user.id):
            await interaction.response.edit_message(content="That event was deleted.", view=None)
            return
        await interaction.response.edit_message(content="Event updated, points too.", view=None)
        try:
            await post_of(interaction, event).edit(
                content=summary(self.draft, event.points, event.logged_by, event.id),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            await interaction.followup.send("I couldn't update its post, but the points are right.", ephemeral=True)

    @discord.ui.button(label="Add details")
    async def details(self, interaction, button):
        await interaction.response.send_modal(DetailsForm(self.draft, self.event))

    @discord.ui.button(label="Edit")
    async def edit(self, interaction, button):
        await interaction.response.send_modal(EventForm(self.draft, self.event))


class LogEventPanel(discord.ui.View):
    # same trick as the game panel, old buttons still work after a restart
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Log an event", style=discord.ButtonStyle.primary, custom_id="gravekeeper:log_event")
    async def log_event(self, interaction, button):
        # everyone can see the button, but logging hands out points
        if not interaction.permissions.manage_events:
            await interaction.response.send_message("Only mods can log events.", ephemeral=True)
            return
        await open_form(interaction)
