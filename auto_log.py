# auto_log.py - finds linked members' new games by itself, so nobody has to type a match id
#
# mods turn it on with /autolog. custom lobbies count too, as long as they're full

from datetime import datetime, timezone

import discord
from discord.ext import tasks

from deadlock_api import ApiError
from game_log import AUTO, MAX_AGE, problem_with, record_game

# minutes. games take at least a few to reach the api anyway
CHECK_EVERY = 15


def should_log(match, links, now):
    # someone has to have linked before it started, so linking doesn't dump a week of old games in the channel
    return any(
        links[player.account_id] <= match.started_at.timestamp() and problem_with(match, player.account_id, now) is None
        for player in match.players if player.account_id in links
    )


class AutoLogger:
    def __init__(self, client):
        self.client = client
        # games that will never count, so we don't look them up again every time
        self.skipped = set()

    def start(self):
        self.loop.start()

    def stop(self):
        self.loop.cancel()

    @tasks.loop(minutes=CHECK_EVERY)
    async def loop(self):
        await self.check_all(datetime.now(timezone.utc))

    @loop.before_loop
    async def wait_for_discord(self):
        await self.client.wait_until_ready()

    async def check_all(self, now):
        for guild_id, channel_id, since in self.client.points.auto_log_channels():
            try:
                await self.check_server(guild_id, channel_id, datetime.fromtimestamp(since, timezone.utc), now)
            except ApiError as error:
                # one bad server or a slow api shouldn't stop the rest. the next check tries again
                print(f"auto logging had a problem in {guild_id}: {error}")

    async def check_server(self, guild_id, channel_id, since, now):
        links = self.client.points.links(guild_id)
        # games show up late, so look back the whole week every time
        for match_id in await self.client.api.recent_matches(list(links), max(since, now - MAX_AGE)):
            if (guild_id, match_id) in self.skipped or self.client.points.game(guild_id, match_id):
                continue
            match = await self.client.api.match(match_id)
            if match is None:
                continue
            if not should_log(match, links, now):
                self.skipped.add((guild_id, match_id))
                continue
            paid, post = await record_game(self.client, guild_id, match, AUTO, now)
            if paid:
                await self.post(guild_id, channel_id, match_id, post)

    async def post(self, guild_id, channel_id, match_id, text):
        channel = self.client.get_partial_messageable(channel_id, guild_id=guild_id)
        # silent, so a night of games doesn't mean a night of notifications
        try:
            message = await channel.send(text, silent=True, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as error:
            # the points are already in, so keep going with the other games
            print(f"couldn't post game {match_id}: {error}")
            return
        self.client.points.set_game_post(guild_id, match_id, channel_id, message.id)
