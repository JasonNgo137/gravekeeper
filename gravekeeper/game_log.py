# game_log.py - the "log a game" button, its form, and the summary that gets posted
#
# people only type a match id. teams, heroes and the winner come from the deadlock api, so nobody can make up a game

import re
from datetime import timedelta

import discord

from gravekeeper.deadlock_api import ApiError

NORMAL = 1
STREET_BRAWL = 4
GAME_TYPES = {NORMAL: "Normal/Ranked", STREET_BRAWL: "Street Brawl"}
FULL_LOBBY = {NORMAL: 12, STREET_BRAWL: 8}

# unranked, ranked, new player placement. leaves out bot games, tutorials and test modes
MATCHMADE = {1, 4, 8}
# custom lobbies are easy to farm with friends or spare accounts, so mods log those as events instead
CUSTOM_LOBBY = 2

# the shortest a game can be, in minutes. only about 1 in 1,000 real ones end sooner
MIN_MINUTES = {NORMAL: 10, STREET_BRAWL: 5}

# less damage to players than this per minute means someone just stood there.
# a bad game is fine, even people who go 0 and 10 almost always do more
IDLE_DAMAGE = 50

# stops someone from linking steam and cashing in years of old games
MAX_AGE = timedelta(days=7)

CANT_GET_MATCH = (
    "Couldn't get that match right now. Check the ID, and if the game just ended, "
    "try again later because new games can take a while to show up."
)

ALREADY_PAID = "That match is already logged and you got your points for it, so there's nothing else to do."


def parse_match_id(text):
    text = text.strip()
    return int(text) if re.fullmatch(r"[0-9]{1,18}", text) else None


def is_idle(match, player):
    return player.damage * 60 < IDLE_DAMAGE * match.duration_s


def problem_with(match, account_id, now, earliest=None):
    # the reason this game can't earn points, or None if it's all good
    if match.match_mode == CUSTOM_LOBBY:
        return "Custom lobby games don't count here. If it was part of an event, a mod can log it with /logevent."
    if match.game_mode not in GAME_TYPES or match.match_mode not in MATCHMADE:
        return "Only normal games and Street Brawl count, and not against bots."
    player = next((player for player in match.players if player.account_id == account_id), None)
    if player is None:
        return "Your linked Steam account wasn't in that match."
    # bots have 0 for an account
    if sum(player.account_id > 0 for player in match.players) < FULL_LOBBY[match.game_mode]:
        return "That match didn't have a full lobby, so it doesn't count."
    if now - match.started_at > MAX_AGE:
        return f"That match is too old. Games have to be logged within {MAX_AGE.days} days."
    if earliest and match.started_at < earliest:
        return f"Only games that started after {discord.utils.format_dt(earliest)} count here."
    if match.duration_s < MIN_MINUTES[match.game_mode] * 60:
        return f"That match was too short. It has to last at least {MIN_MINUTES[match.game_mode]} minutes."
    if player.left_early or is_idle(match, player):
        return "You left that match early or barely fought anyone, so it doesn't count for you."
    return None


def summary(match, heroes, members, logger_id, points, notes=""):
    # members is {account_id: discord user id} for everyone in the match who linked their steam
    lines = ["## Deadlock game"]
    if notes:
        lines.append(discord.utils.escape_markdown(notes))
    for team in (0, 1):
        lines.append(f"\n**Team {team + 1}**")
        for player in match.players:
            if player.team != team:
                continue
            hero = heroes.get(player.hero_id, f"Hero {player.hero_id}")
            line = f"{hero} {player.kills}/{player.deaths}/{player.assists}"
            user_id = members.get(player.account_id)
            if user_id:
                line = f"<@{user_id}> {line}"
            if user_id == logger_id:
                line += " `Logged by`"
            lines.append(f"- {line}")
    lines.append(f"\n**Winner: Team {match.winning_team + 1}**")
    lines.append(f"{points} XP and points each for {len(members)} linked "
                 f"{'player' if len(members) == 1 else 'players'}")
    lines.append(f"-# {GAME_TYPES[match.game_mode]} • {match.duration_s // 60} min • `{match.match_id}`")
    return "\n".join(lines)


async def record_game(client, guild_id, match, logged_by, now, notes=""):
    # pays every linked player who hasn't been paid for this match yet. returns (who got paid, the post)
    points = client.points
    # this can fail, so it goes before paying anyone
    heroes = await client.api.hero_names()
    rate = points.game_rate(guild_id)
    paid = points.log_game(
        guild_id, match.match_id, logged_by,
        points.linked_members(guild_id, [
            player.account_id for player in match.players if not player.left_early and not is_idle(match, player)
        ]),
        rate.street_brawl if match.game_mode == STREET_BRAWL else rate.normal,
        now, notes,
    )
    game = points.game(guild_id, match.match_id)
    members = points.game_members(guild_id, match.match_id)
    return paid, summary(match, heroes, members, game.logged_by, game.points, game.notes)


async def open_form(interaction):
    # the button and /loggame both land here
    if interaction.client.points.linked_account(interaction.guild_id, interaction.user.id) is None:
        await interaction.response.send_message("Link your Steam account first with /linksteam.", ephemeral=True)
        return
    await interaction.response.send_modal(LogGameForm())


class LogGameForm(discord.ui.Modal, title="Log a game"):
    # laid out like the event form
    def __init__(self):
        super().__init__()
        self.match_id = discord.ui.TextInput(placeholder="155691241", max_length=20)
        self.game_type = discord.ui.Select(required=True, options=[
            discord.SelectOption(label=label, value=str(mode)) for mode, label in GAME_TYPES.items()
        ])
        self.notes = discord.ui.TextInput(required=False, max_length=300, style=discord.TextStyle.paragraph)
        self.add_item(discord.ui.Label(text="Match ID", component=self.match_id))
        self.add_item(discord.ui.Label(text="Game type", component=self.game_type))
        self.add_item(discord.ui.Label(
            text="Notes (optional)", description="You can leave this empty", component=self.notes
        ))

    async def on_submit(self, interaction):
        # the api can take longer than the 3 seconds discord gives us
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            reply, post = await self.log(interaction)
        except ApiError:
            reply, post = CANT_GET_MATCH, None
        await interaction.edit_original_response(content=reply)
        if post:
            await publish(interaction, parse_match_id(self.match_id.value), post)

    async def log(self, interaction):
        # returns (what to tell them, the public post), or None for the post if it doesn't need to change
        api, points = interaction.client.api, interaction.client.points
        guild_id, user_id = interaction.guild_id, interaction.user.id

        match_id = parse_match_id(self.match_id.value)
        if match_id is None:
            return "A match ID is just numbers, like 155691241.", None
        account_id = points.linked_account(guild_id, user_id)
        if account_id in points.game_members(guild_id, match_id):
            return ALREADY_PAID, None

        match = await api.match(match_id)
        if match is None:
            return "Couldn't find that match. Check the ID, or try again later if you just finished it.", None
        problem = problem_with(match, account_id, interaction.created_at, points.earliest_game(guild_id))
        if problem:
            return problem, None
        # someone from either team might have logged it already. then this pays whoever linked their steam since
        was_logged = points.game(guild_id, match_id) is not None
        paid, post = await record_game(
            interaction.client, guild_id, match, user_id, interaction.created_at, self.notes.value.strip()
        )
        if not paid:
            return ALREADY_PAID, None
        if user_id not in paid:
            return ALREADY_PAID, post
        if was_logged:
            return "That match was already logged, so you were added to it and got your points.", post
        # the real match decides the points, so picking the wrong type can't pay extra
        if int(self.game_type.values[0]) != match.game_mode:
            return f"Game logged. It was really {GAME_TYPES[match.game_mode]}, so that's what it paid.", post
        return "Game logged.", post


async def publish(interaction, match_id, post):
    # puts up the summary, or updates the one that's already there
    points = interaction.client.points
    game = points.game(interaction.guild_id, match_id)
    if game.message_id is None:
        message = await interaction.followup.send(post, allowed_mentions=discord.AllowedMentions.none(), wait=True)
        points.set_game_post(interaction.guild_id, match_id, interaction.channel_id, message.id)
        return
    channel = interaction.client.get_partial_messageable(game.channel_id, guild_id=interaction.guild_id)
    try:
        await channel.get_partial_message(game.message_id).edit(
            content=post, allowed_mentions=discord.AllowedMentions.none()
        )
    except discord.HTTPException:
        await interaction.followup.send("I couldn't update the game's post, but the points are right.", ephemeral=True)


class LogGamePanel(discord.ui.View):
    # no timeout plus a fixed custom_id means old buttons still work after a restart
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Log a game", style=discord.ButtonStyle.primary, custom_id="gravekeeper:log_game")
    async def log_game(self, interaction, button):
        await open_form(interaction)
