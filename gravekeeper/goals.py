# goals.py - community goals: the whole server fills one bar together. /goal and the card
#
# a server can have several goals at once, and each one's ID is on its card. the cards are checked once a minute
# and only edited when something on them changed. saving is in goal_store.py

from contextlib import suppress
from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import tasks

from gravekeeper.codes import clean_code

COLOR = discord.Color.gold()

MAX_SUGGESTIONS = 25  # discord's limit


def percent(points, target):
    # rounded down, so 99.96% doesn't show up as 100%
    return f"{points * 1000 // target / 10:.1f}%"


def status(goal):
    if goal.reached:
        return "We did it! Goal reached."
    if goal.stopped_early:
        return "Staff stopped this goal early."
    if goal.finished_at is not None:
        return "Time's up. We didn't reach it this time."
    return "All the XP you earn helps the whole server."


def total_line(goal, points):
    return f"{percent(points, goal.target)} ({points:,} / {goal.target:,} XP)"


def reward_section(goal):
    return [f"**Reward**\n{discord.utils.escape_markdown(goal.reward)}"] if goal.reward else []


def top_section(top):
    if not top:
        return []
    lines = [f"{place}. <@{user_id}>: {earned:,}" for place, (user_id, earned) in enumerate(top, start=1)]
    return ["\n".join(["**Most XP toward the goal**", *lines])]


def make_card(sections):
    # one card with a line between each section
    card = discord.ui.Container(accent_colour=COLOR)
    for number, text in enumerate(sections):
        if number:
            card.add_item(discord.ui.Separator())
        card.add_item(discord.ui.TextDisplay(text))
    return discord.ui.LayoutView(timeout=None).add_item(card)


def goal_card(goal, points, top, bar):
    footer = f"-# ID: {goal.code}"
    if goal.finished_at is None:
        footer += " • Updates every minute"
    return make_card([
        "# Community Goal",
        status(goal),
        *reward_section(goal),
        f"**Progress**\n{bar}\n{total_line(goal, points)}",
        *top_section(top),
        f"**Starts:** <t:{int(goal.starts_at)}:f>\n**Ends:** <t:{int(goal.ends_at)}:f>",
        footer,
    ])


def result_card(goal, top):
    # the new post that goes up when a goal ends
    return make_card([
        "# Community Goal Results",
        status(goal),
        f"**Final total**\n{total_line(goal, goal.final_points)}",
        *(reward_section(goal) if goal.reached else []),
        *top_section(top),
        f"-# ID: {goal.code}",
    ])


def channel_problem(interaction):
    # the reason a goal can't live in this channel, or None if it's all good
    allowed = interaction.app_permissions
    in_thread = isinstance(interaction.channel, discord.Thread)
    can_send = allowed.send_messages_in_threads if in_thread else allowed.send_messages
    if allowed.view_channel and can_send:
        return None
    return (
        "I need to see this channel and send messages in it, so I can update the card and post the result. "
        "Let me in, or use another channel."
    )


class GoalKeeper:
    # keeps the cards up to date and finishes goals
    def __init__(self, client):
        self.client = client
        self.goals = client.goals
        # {goal id: what its card says right now}, so we don't edit it for nothing
        self.shown = {}

    def start(self):
        self.loop.start()

    def stop(self):
        self.loop.cancel()

    @tasks.loop(minutes=1)
    async def loop(self):
        await self.check_all(discord.utils.utcnow())

    @loop.before_loop
    async def wait_for_discord(self):
        await self.client.wait_until_ready()

    async def check_all(self, now):
        for goal in self.goals.to_check(now):
            if goal.finished_at is None and (
                self.goals.progress(goal) >= goal.target or now.timestamp() >= goal.ends_at
            ):
                await self.finish(goal, now)
            else:
                await self.update_card(goal)

    async def finish(self, goal, now):
        # returns the finished goal and whether its result got posted, or None if something else finished it first
        finished = self.goals.finish(goal, now)
        if finished is None:
            return None
        posted = await self.post_result(finished)
        await self.update_card(finished)
        return finished, posted

    async def post_result(self, goal):
        if goal.channel_id is None:
            return False
        channel = self.client.get_partial_messageable(goal.channel_id, guild_id=goal.guild_id)
        try:
            await channel.send(
                view=result_card(goal, self.goals.top(goal)), allowed_mentions=discord.AllowedMentions.none()
            )
        except discord.HTTPException as error:
            print(f"couldn't post the result of goal {goal.code}: {error}")
            return False
        return True

    async def update_card(self, goal):
        points = self.goals.progress(goal)
        top = self.goals.top(goal)
        bar = self.client.bars.draw(points, goal.target)
        showing = (goal.message_id, points, top, status(goal), bar)
        if goal.message_id is None or self.shown.get(goal.id) == showing:
            return
        channel = self.client.get_partial_messageable(goal.channel_id, guild_id=goal.guild_id)
        try:
            await channel.get_partial_message(goal.message_id).edit(
                view=goal_card(goal, points, top, bar), allowed_mentions=discord.AllowedMentions.none()
            )
        except discord.NotFound:
            pass  # someone deleted the card. /goal post puts up a new one
        except discord.HTTPException as error:
            print(f"couldn't update the card of goal {goal.code}: {error}")
            return
        self.shown[goal.id] = showing


class GoalCommands(app_commands.Group):
    def __init__(self):
        super().__init__(
            name="goal",
            description="Run a community goal (needs Manage Server)",
            guild_only=True,
            default_permissions=discord.Permissions(manage_guild=True),
        )

    @app_commands.command(description="Start a goal the whole server works on together")
    @app_commands.describe(
        target="How much XP the server needs to earn",
        days="How long it runs",
        reward="What everyone gets if you reach it, in your own words. Staff hand it out",
    )
    async def start(
        self,
        interaction: discord.Interaction,
        target: app_commands.Range[int, 1, 10_000_000],
        days: app_commands.Range[int, 1, 90],
        reward: app_commands.Range[str, 0, 200] = "",
    ):
        if await self.refuse_channel(interaction):
            return
        starts_at = interaction.created_at
        goal = interaction.client.goals.create(
            interaction.guild_id, target, reward.strip(),
            starts_at, starts_at + timedelta(days=days), interaction.user.id,
        )
        await self.send_card(interaction, goal)

    @app_commands.command(description="Post a goal's card again, in this channel")
    @app_commands.rename(code="id")
    @app_commands.describe(code="The ID at the bottom of the goal's card")
    async def post(self, interaction: discord.Interaction, code: str):
        goal = interaction.client.goals.find(interaction.guild_id, clean_code(code))
        if goal is None:
            await interaction.response.send_message("Couldn't find that goal.", ephemeral=True)
            return
        if await self.refuse_channel(interaction):
            return
        await self.send_card(interaction, goal)

    @app_commands.command(description="Stop a goal early and post its result")
    @app_commands.rename(code="id")
    @app_commands.describe(code="The ID at the bottom of the goal's card")
    async def end(self, interaction: discord.Interaction, code: str):
        goal = interaction.client.goals.find(interaction.guild_id, clean_code(code))
        if goal is None:
            await interaction.response.send_message("Couldn't find that goal.", ephemeral=True)
            return
        # posting the result can be slow, and discord only waits 3 seconds
        await interaction.response.defer(ephemeral=True)
        ended = await interaction.client.goal_keeper.finish(goal, interaction.created_at)
        if ended is None:
            reply = f"Goal {goal.code} is already over."
        else:
            finished, posted = ended
            reply = f"Goal {goal.code} is over. " + (
                f"The result is in <#{finished.channel_id}>." if posted
                else "I couldn't post the result. Use /goal post to put its card in a channel I can post in."
            )
        await interaction.followup.send(reply, ephemeral=True)

    @post.autocomplete("code")
    async def suggest_goals(self, interaction: discord.Interaction, current: str):
        return self.suggestions(interaction, current, only_open=False)

    @end.autocomplete("code")
    async def suggest_open_goals(self, interaction: discord.Interaction, current: str):
        return self.suggestions(interaction, current, only_open=True)

    def suggestions(self, interaction, current, only_open):
        # fills in the list under id, so nobody has to go look for the card
        goals = interaction.client.goals
        return [
            app_commands.Choice(name=f"{goal.code}: {total_line(goal, goals.progress(goal))}", value=goal.code)
            for goal in goals.newest(interaction.guild_id, only_open, MAX_SUGGESTIONS)
            if clean_code(current) in goal.code
        ]

    async def refuse_channel(self, interaction):
        problem = channel_problem(interaction)
        if problem:
            await interaction.response.send_message(problem, ephemeral=True)
        return problem is not None

    async def send_card(self, interaction, goal):
        goals = interaction.client.goals
        points = goals.progress(goal)
        await interaction.response.send_message(
            view=goal_card(goal, points, goals.top(goal), interaction.client.bars.draw(points, goal.target)),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        message = await interaction.original_response()
        goals.set_post(goal.id, interaction.channel_id, message.id)
        if goal.message_id:
            # take the old card down, or it'd sit there looking current
            old_channel = interaction.client.get_partial_messageable(goal.channel_id, guild_id=goal.guild_id)
            with suppress(discord.HTTPException):
                await old_channel.get_partial_message(goal.message_id).delete()
