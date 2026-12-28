# test_help_menu.py - checks who sees which commands in /help and what the buttons do, no discord needed
#
# python3 -m unittest

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
from discord import app_commands

from gravekeeper.help_menu import HelpMenu, commands_by_topic, help_command
from gravekeeper.mod_points import mod_commands

MEMBER = discord.Permissions(send_messages=True)
MOD = discord.Permissions(send_messages=True, manage_guild=True)


def make_command(name, **permissions):
    async def callback(interaction: discord.Interaction):
        pass

    command = app_commands.Command(name=name, description=f"About {name}", callback=callback)
    command.default_permissions = discord.Permissions(**permissions) if permissions else None
    return command


class HelpTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tree = app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
        for command in (
            make_command("leaderboard"), make_command("logevent", manage_events=True),
            make_command("brandnew"), *mod_commands(), help_command,
        ):
            self.tree.add_command(command)

    def click(self, permissions=MOD):
        ids = {command.name: number for number, command in enumerate(self.tree.get_commands(), start=1)}
        client = SimpleNamespace(tree=self.tree, command_ids=ids)
        return SimpleNamespace(
            client=client, permissions=permissions, response=AsyncMock(), edit_original_response=AsyncMock()
        )

    def names(self, permissions):
        topics = commands_by_topic(self.tree, permissions)
        return {topic: [command.qualified_name for command in commands] for topic, commands in topics.items()}

    def test_members_only_see_what_they_can_use(self):
        self.assertEqual(self.names(MEMBER), {"XP and points": ["leaderboard"], "Other": ["brandnew", "help"]})

    def test_mods_see_their_commands_too(self):
        names = self.names(MOD)
        self.assertIn("points undo", names["XP and points"])
        self.assertNotIn("Events", names)  # needs Manage Events, which this mod doesn't have
        self.assertEqual(self.names(discord.Permissions.all())["Events"], ["logevent"])

    async def test_first_page_lists_every_command_as_a_link(self):
        click = self.click()
        await help_command.callback(click)
        sent = click.response.send_message.call_args.kwargs
        self.assertTrue(sent["ephemeral"])
        points = sent["embeds"][0]
        self.assertIn(f"</leaderboard:{click.client.command_ids['leaderboard']}>", points.description)
        self.assertIn(f"</points add:{click.client.command_ids['points']}>", points.description)

    async def test_topic_button_shows_what_each_command_does(self):
        menu = HelpMenu(self.click())
        button = next(button for button in menu.children if button.topic == "XP and points")
        click = self.click()
        await button.callback(click)
        [card] = click.response.edit_message.call_args.kwargs["embeds"]
        self.assertEqual(card.title, "XP and points")
        self.assertIn("About leaderboard", card.description)
        self.assertEqual([b.topic for b in menu.children if b.disabled], ["XP and points"])

        await menu.on_timeout()
        click.edit_original_response.assert_awaited_once_with(view=None)


if __name__ == "__main__":
    unittest.main()
