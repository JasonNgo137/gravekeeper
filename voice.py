# voice.py - points for hanging out in voice chat
#
# looks at who's in voice once a minute, and pays after every 15 minutes someone was really there

from collections import Counter

import discord
from discord.ext import tasks

MINUTES_TO_EARN = 15


def people_hanging_out(guild):
    # leaves out bots, anyone deafened, the AFK channel, and anyone sitting alone
    people = []
    for channel in guild.voice_channels + guild.stage_channels:
        if channel == guild.afk_channel:
            continue
        listening = [
            member for member in channel.members
            if not member.bot and member.voice and not (member.voice.self_deaf or member.voice.deaf)
        ]
        if len(listening) >= 2:
            people += listening
    return people


class VoicePoints:
    def __init__(self, client):
        self.client = client
        # minutes since their last voice points. a restart loses these, but that's 14 minutes at most
        self.minutes = Counter()

    def start(self):
        self.loop.start()

    def stop(self):
        self.loop.cancel()

    @tasks.loop(minutes=1)
    async def loop(self):
        self.count_minute(discord.utils.utcnow())

    @loop.before_loop
    async def wait_for_discord(self):
        await self.client.wait_until_ready()

    def count_minute(self, now):
        for guild in self.client.guilds:
            for member in people_hanging_out(guild):
                key = (guild.id, member.id)
                self.minutes[key] += 1
                if self.minutes[key] >= MINUTES_TO_EARN:
                    del self.minutes[key]
                    self.client.points.pay_voice(guild.id, member.id, now)
