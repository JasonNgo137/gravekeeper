# help_menu.py - the /help menu. it reads the commands off the bot itself, so new ones show up without touching this file

from contextlib import suppress

import discord
from discord import app_commands

MENU_TIMEOUT = 600  # seconds without a click. discord stops letting us edit the menu after 15 minutes

# which button each command sits under. anything not listed goes under Other
TOPICS = {
    "XP and points": ("profile", "leaderboard", "work", "invitedby", "xp", "points", "reset", "staffboard"),
    "Games": ("linksteam", "loggame", "gamepanel", "unlinksteam"),
    "Events": ("logevent", "editevent", "deleteevent", "eventpanel", "eventchannel"),
    "Community goal": ("goal",),
    "Shop": ("shop", "shopitems"),
    "Point settings": (
        "messagerate", "voicerate", "workrate", "gamerate", "gamesfrom", "eventrate", "inviterate", "rankchannel"
    ),
}
OTHER = "Other"

# the stripe down the side of each topic's card
COLORS = {
    "XP and points": discord.Color.gold(),
    "Games": discord.Color.green(),
    "Events": discord.Color.purple(),
    "Community goal": discord.Color.orange(),
    "Shop": discord.Color.teal(),
    "Point settings": discord.Color.blue(),
    OTHER: discord.Color.light_grey(),
}


def commands_by_topic(tree, permissions):
    # {topic: [commands]}, leaving out what this member isn't allowed to use
    topics = {topic: [] for topic in (*TOPICS, OTHER)}
    for command in tree.get_commands(type=discord.AppCommandType.chat_input):
        needed = command.default_permissions
        if needed and not permissions.is_superset(needed):
            continue
        topic = next((topic for topic, names in TOPICS.items() if command.name in names), OTHER)
        # a group like /points can't be run, only the commands inside it can
        topics[topic] += command.walk_commands() if isinstance(command, app_commands.Group) else [command]
    return {topic: commands for topic, commands in topics.items() if commands}


def mention(command, command_ids):
    # discord turns this into a link that fills in the command for you
    root = command.root_parent or command
    return f"</{command.qualified_name}:{command_ids[root.name]}>"


class TopicButton(discord.ui.Button):
    def __init__(self, label, topic):
        super().__init__(label=label)
        self.topic = topic

    async def callback(self, interaction: discord.Interaction):
        await self.view.show(interaction, self.topic)


class HelpMenu(discord.ui.View):
    def __init__(self, interaction):
        super().__init__(timeout=MENU_TIMEOUT)
        self.interaction = interaction
        self.command_ids = interaction.client.command_ids
        self.topics = commands_by_topic(interaction.client.tree, interaction.permissions)
        self.add_item(TopicButton("All commands", None))
        for topic in self.topics:
            self.add_item(TopicButton(topic, topic))
        self.select(None)

    def select(self, topic):
        self.topic = topic
        for button in self.children:
            button.disabled = button.topic == topic
            button.style = discord.ButtonStyle.primary if button.disabled else discord.ButtonStyle.secondary

    def cards(self):
        if self.topic:
            lines = [f"{mention(c, self.command_ids)}\n{c.description}" for c in self.topics[self.topic]]
            return [discord.Embed(title=self.topic, description="\n\n".join(lines), color=COLORS[self.topic])]
        # the first page is one small card per topic, with just the commands
        return [
            discord.Embed(
                title=topic, description=" ".join(mention(c, self.command_ids) for c in commands), color=COLORS[topic]
            )
            for topic, commands in self.topics.items()
        ]

    async def show(self, interaction, topic):
        self.interaction = interaction
        self.select(topic)
        await interaction.response.edit_message(embeds=self.cards(), view=self)

    async def on_timeout(self):
        # take the dead buttons away, unless the menu is already gone
        with suppress(discord.HTTPException):
            await self.interaction.edit_original_response(view=None)


@app_commands.command(name="help", description="See all the commands you can use")
@app_commands.guild_only()
async def help_command(interaction: discord.Interaction):
    menu = HelpMenu(interaction)
    await interaction.response.send_message(embeds=menu.cards(), view=menu, ephemeral=True)
