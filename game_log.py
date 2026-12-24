# game_log.py - the "log a game" button, its form, and the summary that gets posted
#
# people only type a match id. teams, heroes and the winner come from the deadlock api, so nobody can make up a game

import re
from datetime import timedelta

import discord

from deadlock_api import ApiError

NORMAL = 1
STREET_BRAWL = 4
MODE_NAMES = {NORMAL: "Normal", STREET_BRAWL: "Street Brawl"}
FULL_LOBBY = {NORMAL: 12, STREET_BRAWL: 8}

# unranked, private lobby, ranked, new player placement. leaves out bot games, tutorials and test modes
REAL_MATCH_MODES = {1, 2, 4, 8}

# stops someone from linking steam and cashing in years of old games
MAX_AGE = timedelta(days=7)

CANT_GET_MATCH = (
    "Couldn't get that match right now. Check the ID, and if the game just ended, "
    "try again later because new games can take a while to show up."
)

STEAM64_OFFSET = 76561197960265728
MAX_ACCOUNT_ID = 2**32 - 1


def parse_match_id(text):
    text = text.strip()
    return int(text) if re.fullmatch(r"[0-9]{1,18}", text) else None


def parse_account_id(text):
    # takes a steam id, or a link that ends in one like steamcommunity.com/profiles/7656...
    found = re.search(r"(?:^|/profiles?/)([0-9]{1,17})/?$", text.strip())
    if not found:
        return None
    number = int(found.group(1))
    account_id = number - STEAM64_OFFSET if number > STEAM64_OFFSET else number
    return account_id if 0 < account_id <= MAX_ACCOUNT_ID else None


def problem_with(match, account_id, now):
    # the reason this game can't earn points, or None if it's all good
    if match.game_mode not in MODE_NAMES or match.match_mode not in REAL_MATCH_MODES:
        return "Only normal games and Street Brawl count, and not against bots."
    if account_id not in {player.account_id for player in match.players}:
        return "Your linked Steam account wasn't in that match."
    if sum(player.account_id > 0 for player in match.players) < FULL_LOBBY[match.game_mode]:
        return "That match didn't have a full lobby, so it doesn't count."
    if now - match.started_at > MAX_AGE:
        return f"That match is too old. Games have to be logged within {MAX_AGE.days} days."
    return None


def summary(match, heroes, members, logger_id, points, title="", notes=""):
    # members is {account_id: discord user id} for everyone in the match who linked their steam
    lines = [f"## {discord.utils.escape_markdown(title) or 'Deadlock game'}"]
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
    lines.append(f"{points} {'point' if points == 1 else 'points'} each for {len(members)} linked "
                 f"{'player' if len(members) == 1 else 'players'}")
    lines.append(f"-# {MODE_NAMES[match.game_mode]} • {match.duration_s // 60} min • `{match.match_id}`")
    return "\n".join(lines)


async def open_form(interaction):
    # the button and /loggame both land here
    if interaction.client.points.linked_account(interaction.guild_id, interaction.user.id) is None:
        await interaction.response.send_message("Link your Steam account first with /linksteam.", ephemeral=True)
        return
    await interaction.response.send_modal(LogGameForm())


class LogGameForm(discord.ui.Modal, title="Log a game"):
    match_id = discord.ui.TextInput(label="Match ID", placeholder="155691241", max_length=20)
    game_title = discord.ui.TextInput(label="Title", required=False, max_length=100)
    notes = discord.ui.TextInput(
        label="Notes", required=False, max_length=300, style=discord.TextStyle.paragraph
    )

    async def on_submit(self, interaction):
        # the api can take longer than the 3 seconds discord gives us
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            problem, post = await self.log(interaction)
        except ApiError:
            problem, post = CANT_GET_MATCH, None
        if problem:
            await interaction.edit_original_response(content=problem)
            return
        await interaction.edit_original_response(content="Game logged.")
        await interaction.followup.send(post, allowed_mentions=discord.AllowedMentions.none())

    async def log(self, interaction):
        # returns (problem, None) or (None, the summary to post)
        api, points = interaction.client.api, interaction.client.points
        guild_id, user_id = interaction.guild_id, interaction.user.id

        match_id = parse_match_id(self.match_id.value)
        if match_id is None:
            return "A match ID is just numbers, like 155691241.", None
        if points.is_game_logged(guild_id, match_id):
            return "That match was already logged.", None

        match = await api.match(match_id)
        if match is None:
            return "Couldn't find that match. Check the ID, or try again later if you just finished it.", None
        problem = problem_with(match, points.linked_account(guild_id, user_id), interaction.created_at)
        if problem:
            return problem, None
        # get everything that can fail before paying anyone
        heroes = await api.hero_names()

        rate = points.game_rate(guild_id)
        amount = rate.street_brawl if match.game_mode == STREET_BRAWL else rate.normal
        members = points.linked_members(guild_id, [player.account_id for player in match.players])
        if not points.log_game(guild_id, match_id, user_id, members.values(), amount, interaction.created_at):
            return "That match was already logged.", None
        return None, summary(
            match, heroes, members, user_id, amount, self.game_title.value.strip(), self.notes.value.strip()
        )


class LogGamePanel(discord.ui.View):
    # no timeout plus a fixed custom_id means old buttons still work after a restart
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Log a game", style=discord.ButtonStyle.primary, custom_id="gravekeeper:log_game")
    async def log_game(self, interaction, button):
        await open_form(interaction)
