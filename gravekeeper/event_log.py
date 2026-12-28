# event_log.py - the "log an event" button, its form, and the post that goes up after
#
# for things without a match, like watch parties. nothing can check these, so only mods log them.
# real games go through game_log.py, and saving it all is in event_store.py

import discord
from discord import app_commands

from gravekeeper.codes import clean_code
from gravekeeper.event_store import EventDraft

MAX_AMOUNT = 1000

# the most discord shows under a command option, and the longest one can be
MAX_SUGGESTIONS = 25
MAX_SUGGESTION_LENGTH = 100


def parse_amount(text):
    # None if it's not a whole number we allow
    text = text.strip()
    if not (text.isascii() and text.isdigit()):
        return None
    return int(text) if int(text) <= MAX_AMOUNT else None


def problem_with(draft):
    # the reason this event can't be posted yet, or None if it's all good
    if not draft.title:
        return "The event needs a title."
    if draft.xp is None or draft.points is None:
        return (
            f"XP and points have to be whole numbers from 0 to {MAX_AMOUNT}. "
            "Click Edit to fix it, everything else you filled in is still there."
        )
    if draft.xp == draft.points == 0:
        return "XP and points can't both be 0. Click Edit to fix it."
    # people from an event that's already saved are just ids, and they were checked back then
    if any(getattr(member, "bot", False) for member in draft.hosts + draft.participants):
        return "Bots can't earn points, so take them off the list."
    return None


def repeat_warning(interaction, draft, event):
    title = discord.utils.escape_markdown(event.draft.title)
    if event.message_id:
        title += f" (https://discord.com/channels/{interaction.guild_id}/{event.channel_id}/{event.message_id})"
    both = {member.id for member in draft.participants} & {member.id for member in event.draft.participants}
    return (
        f"This looks like event {event.code}, already logged by <@{event.logged_by}>: {title}\n"
        f"In both: {' '.join(f'<@{user_id}>' for user_id in sorted(both))}\n"
        f"If it's the same event, add anyone missing with /editevent {event.code} instead of posting this one."
    )


def find_repeat(interaction, draft):
    # the logged event this one looks like, or None
    return interaction.client.events.find_duplicate(interaction.guild_id, draft, interaction.created_at)


def summary(draft, logger_id, code):
    host_ids = {member.id for member in draft.hosts}
    player_ids = {member.id for member in draft.participants}
    lines = [f"## {discord.utils.escape_markdown(draft.title)}"]
    if draft.description:
        lines.append(discord.utils.escape_markdown(draft.description))

    # hosts who didn't play get their own line, the rest are tagged in the list
    only_hosted = [f"<@{member.id}>" for member in draft.hosts if member.id not in player_ids]
    if only_hosted:
        lines.append(f"\n**Hosted by** {' '.join(only_hosted)}")

    lines.append("\n**Participants**")
    for member in draft.participants:
        lines.append(f"- <@{member.id}>" + (" `Host`" if member.id in host_ids else ""))

    count = len(draft.everyone())
    lines.append(f"\n{draft.xp} XP and {draft.points} points each for {count} "
                 f"{'person' if count == 1 else 'people'}")
    lines.append(f"-# logged by <@{logger_id}> • ID: {code}")
    return "\n".join(lines)


async def open_form(interaction):
    if interaction.client.events.channel(interaction.guild_id) is None:
        await interaction.response.send_message(
            "Events don't have a channel yet. Someone with Manage Server has to pick one with /eventchannel.",
            ephemeral=True,
        )
        return
    # both start at the usual amount, and mods can type over them for bigger or smaller events
    usual = interaction.client.points.event_points(interaction.guild_id)
    draft = EventDraft(xp=usual, points=usual, hosts=[interaction.user])
    await interaction.response.send_modal(EventForm(draft, first=True))


async def open_edit(interaction, code):
    event = interaction.client.events.find(interaction.guild_id, clean_code(code))
    if event is None:
        await interaction.response.send_message("Couldn't find that event.", ephemeral=True)
        return
    await interaction.response.send_modal(EventForm(event.draft, event, first=True))


async def suggest_events(interaction, current):
    # fills in the list under id, so nobody has to go look for the post
    return [
        app_commands.Choice(name=f"{code}: {title}"[:MAX_SUGGESTION_LENGTH], value=code)
        for code, title in interaction.client.events.newest(interaction.guild_id, current.strip(), MAX_SUGGESTIONS)
    ]


async def delete_event(interaction, code):
    events = interaction.client.events
    event = events.find(interaction.guild_id, clean_code(code))
    if event is None or not events.delete(interaction.guild_id, event.id, interaction.user.id):
        await interaction.response.send_message("Couldn't find that event.", ephemeral=True)
        return
    title = discord.utils.escape_markdown(event.draft.title)
    await interaction.response.send_message(f"Deleted event {event.code}, {title}. Its XP and points were taken back.",
                                            ephemeral=True)
    if event.message_id is None:
        return
    try:
        await post_of(interaction, event).delete()
    except discord.HTTPException:
        await interaction.followup.send("I couldn't delete its post, so you'll have to.", ephemeral=True)


async def publish(interaction, event_id):
    # puts the event in the events channel, or updates the post it already has. False if discord won't let us
    events = interaction.client.events
    event = events.get(interaction.guild_id, event_id)
    text = summary(event.draft, event.logged_by, event.code)
    quiet = discord.AllowedMentions.none()
    try:
        if event.message_id:
            try:
                await post_of(interaction, event).edit(content=text, allowed_mentions=quiet)
                return True
            except discord.NotFound:
                pass  # someone deleted the post, so it gets a new one
        channel_id = events.channel(interaction.guild_id)
        channel = interaction.client.get_partial_messageable(channel_id, guild_id=interaction.guild_id)
        message = await channel.send(text, allowed_mentions=quiet)
    except discord.HTTPException as error:
        print(f"couldn't post event {event.code}: {error}")
        return False
    events.set_post(event_id, channel_id, message.id)
    return True


def post_of(interaction, event):
    channel = interaction.client.get_partial_messageable(event.channel_id, guild_id=interaction.guild_id)
    return channel.get_partial_message(event.message_id)


async def form_done(interaction, draft, event, first):
    # posts or saves right away, unless something's wrong or it looks like a repeat
    problem = problem_with(draft)
    if problem:
        not_done = "Not saved yet" if event else "Not posted yet"
        await show(interaction, f"**{not_done}.** {problem}", ChangeView(event, draft), first)
    elif event:
        await save_changes(interaction, draft, event, first)
    else:
        repeat = find_repeat(interaction, draft)
        if repeat:
            await show_repeat(interaction, draft, repeat, first)
        else:
            await post_new(interaction, draft, first)


async def show_repeat(interaction, draft, repeat, first=False):
    text = f"**Not posted yet.** {repeat_warning(interaction, draft, repeat)}"
    await show(interaction, text, RepeatView(draft, repeat), first)


async def show(interaction, text, view, first):
    # a form opened by a command has no message yet, the rest change the one they came from
    if first:
        await interaction.response.send_message(text, view=view, ephemeral=True)
    else:
        await interaction.response.edit_message(content=text, view=view)


async def say_working(interaction, first):
    # posting can be slow, and discord only waits 3 seconds
    if first:
        await interaction.response.defer(ephemeral=True, thinking=True)
    else:
        await interaction.response.defer()


async def post_new(interaction, draft, first=False):
    events = interaction.client.events
    # saved before anything else, so two mods submitting at once can't both get past the repeat check
    event_id = events.add(interaction.guild_id, draft, interaction.user.id, interaction.created_at)
    await say_working(interaction, first)
    event = events.get(interaction.guild_id, event_id)
    text = f"Event {event.code} is logged. Everyone got {draft.xp} XP and {draft.points} points."
    text += await post_and_say_where(interaction, event_id)
    text += f"\nChange it with /editevent {event.code}, or remove it with /deleteevent {event.code}."
    await interaction.edit_original_response(content=text, view=ChangeView(event))


async def save_changes(interaction, draft, event, first):
    await say_working(interaction, first)
    if not interaction.client.events.update(interaction.guild_id, event.id, draft, interaction.user.id):
        await interaction.edit_original_response(content="That event was deleted.", view=None)
        return
    text = (
        f"Saved. Event {event.code} gives {draft.xp} XP and {draft.points} points each now. "
        "A /profile that's already open won't change, so run it again to see the new numbers."
    )
    text += await post_and_say_where(interaction, event.id)
    await interaction.edit_original_response(content=text, view=ChangeView(event))


async def post_and_say_where(interaction, event_id):
    # the end of the reply to the mod
    if await publish(interaction, event_id):
        event = interaction.client.events.get(interaction.guild_id, event_id)
        return f" See it in <#{event.channel_id}>."
    channel_id = interaction.client.events.channel(interaction.guild_id)
    return (
        f" But I couldn't post it in <#{channel_id}>. Check that I can send messages there, "
        "then click Edit and submit it again."
    )


class EventForm(discord.ui.Modal, title="Event"):
    # filled in from the draft, so fixing a typo doesn't mean picking everyone again
    def __init__(self, draft, event=None, first=False):
        super().__init__()
        self.draft = draft
        self.event = event
        self.first = first

        xp, points = draft.typed_amounts or (str(draft.xp), str(draft.points))
        self.event_title = discord.ui.TextInput(max_length=80, default=draft.title)
        self.description = discord.ui.TextInput(
            required=False, max_length=200, style=discord.TextStyle.paragraph, default=draft.description
        )
        self.participants = discord.ui.UserSelect(
            required=True, max_values=25, default_values=draft.participants
        )
        self.xp = discord.ui.TextInput(max_length=4, default=xp)
        self.points = discord.ui.TextInput(max_length=4, default=points)
        # 5 is the most discord allows in a form, so there's no box for the host
        self.add_item(discord.ui.Label(text="Title", component=self.event_title))
        self.add_item(discord.ui.Label(
            text="Description (optional)", description="You can leave this empty", component=self.description
        ))
        self.add_item(discord.ui.Label(
            text="Participants", description="Up to 25. Whoever logs the event is the host and gets the same",
            component=self.participants,
        ))
        self.add_item(discord.ui.Label(
            text="XP", description=f"For rank, how much each person gets, 0 to {MAX_AMOUNT}", component=self.xp
        ))
        self.add_item(discord.ui.Label(
            text="Points", description=f"For the shop, how much each person gets, 0 to {MAX_AMOUNT}",
            component=self.points,
        ))

    async def on_submit(self, interaction):
        self.draft.title = self.event_title.value.strip()
        self.draft.description = self.description.value.strip()
        self.draft.participants = list(self.participants.values)
        self.draft.xp = parse_amount(self.xp.value)
        self.draft.points = parse_amount(self.points.value)
        self.draft.typed_amounts = (self.xp.value, self.points.value)
        await form_done(interaction, self.draft, self.event, self.first)


class RepeatView(discord.ui.View):
    # under the warning that a new event looks like one that's already logged
    def __init__(self, draft, repeat):
        super().__init__(timeout=3600)
        self.draft = draft
        self.repeat = repeat

    @discord.ui.button(label="It's different, post it", style=discord.ButtonStyle.primary)
    async def post(self, interaction, button):
        # a double click can get here twice, and only the first one should pay
        if self.is_finished():
            await interaction.response.defer()
            return
        self.stop()
        repeat = find_repeat(interaction, self.draft)
        if repeat and repeat.id != self.repeat.id:
            # yet another one got posted while they were reading
            await show_repeat(interaction, self.draft, repeat)
            return
        await post_new(interaction, self.draft)

    @discord.ui.button(label="Edit")
    async def edit(self, interaction, button):
        await interaction.response.send_modal(EventForm(self.draft))


class ChangeView(discord.ui.View):
    # opens the form again. event is None if it isn't logged yet, and draft is what the mod typed if it wasn't saved
    def __init__(self, event, draft=None):
        super().__init__(timeout=3600)
        self.event = event
        self.draft = draft

    @discord.ui.button(label="Edit", style=discord.ButtonStyle.primary)
    async def edit(self, interaction, button):
        if self.event is None:
            await interaction.response.send_modal(EventForm(self.draft))
            return
        # looked up again, since another mod could've changed it after this message went up
        event = interaction.client.events.get(interaction.guild_id, self.event.id)
        if event is None:
            await interaction.response.edit_message(content="That event was deleted.", view=None)
            return
        await interaction.response.send_modal(EventForm(self.draft or event.draft, event))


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


@app_commands.command(description="Pick the public channel where events get posted (needs Manage Server)")
@app_commands.describe(channel="Where everyone can read them")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def eventchannel(interaction: discord.Interaction, channel: discord.TextChannel):
    allowed = channel.permissions_for(interaction.guild.me)
    if not (allowed.view_channel and allowed.send_messages):
        await interaction.response.send_message(f"I'm not allowed to post in {channel.mention}.", ephemeral=True)
        return
    interaction.client.events.set_channel(interaction.guild_id, channel.id)
    text = f"Events will be posted in {channel.mention}."
    if not channel.permissions_for(interaction.guild.default_role).view_channel:
        text += " Not everyone can see that channel, so open it up if events should be public."
    await interaction.response.send_message(text, ephemeral=True)
