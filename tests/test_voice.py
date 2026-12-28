# test_voice.py - checks who counts as hanging out in voice, with made up members
#
# python3 -m unittest

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from gravekeeper.points import PointsStore
from gravekeeper.voice import MINUTES_TO_EARN, VoicePoints, people_hanging_out

GUILD = 1
NOW = datetime(2026, 12, 23, 21, 0, tzinfo=timezone.utc)


def member(user_id, bot=False, self_deaf=False, deaf=False):
    return SimpleNamespace(id=user_id, bot=bot, voice=SimpleNamespace(self_deaf=self_deaf, deaf=deaf))


def server(*channels, afk=None):
    # each channel is just a list of who's in it
    rooms = [SimpleNamespace(members=members) for members in channels]
    return SimpleNamespace(
        id=GUILD, voice_channels=rooms, stage_channels=[], afk_channel=None if afk is None else rooms[afk]
    )


def ids(guild):
    return [person.id for person in people_hanging_out(guild)]


class HangingOutTest(unittest.TestCase):
    def test_two_people_together_count(self):
        self.assertEqual(ids(server([member(1), member(2)], [member(3)])), [1, 2])

    def test_bots_and_deafened_people_arent_company(self):
        self.assertEqual(ids(server([member(1), member(2, bot=True)])), [])
        self.assertEqual(ids(server([member(1), member(2, self_deaf=True)])), [])
        self.assertEqual(ids(server([member(1), member(2), member(3, deaf=True)])), [1, 2])

    def test_afk_channel_doesnt_count(self):
        self.assertEqual(ids(server([member(1), member(2)], afk=0)), [])


class VoicePointsTest(unittest.TestCase):
    def test_pays_every_15_minutes(self):
        store = PointsStore(":memory:")
        self.addCleanup(store.close)
        voice = VoicePoints(SimpleNamespace(guilds=[server([member(1), member(2)])], points=store))
        for _ in range(MINUTES_TO_EARN - 1):
            voice.count_minute(NOW)
        self.assertEqual(store.total(GUILD, 1), 0)
        for _ in range(MINUTES_TO_EARN + 1):
            voice.count_minute(NOW)
        self.assertEqual((store.total(GUILD, 1), store.total(GUILD, 2)), (10, 10))


if __name__ == "__main__":
    unittest.main()
