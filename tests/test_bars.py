# test_bars.py - checks how full the bars look, the pictures, and that uploading only happens once
#
# python3 -m unittest

import struct
import unittest
import zlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from gravekeeper.bars import PIECES, SIZE, STEPS, ProgressBars, draw_piece, text_bar


def fake_client(uploaded=()):
    async def create(name, image):
        emoji = discord.PartialEmoji(name=name, id=1000 + len(client.uploaded))
        client.uploaded.append(emoji)
        return emoji

    client = SimpleNamespace(uploaded=list(uploaded), create_application_emoji=AsyncMock(side_effect=create))
    client.fetch_application_emojis = AsyncMock(side_effect=lambda: list(client.uploaded))
    return client


def alpha_at(image, x, y):
    # our png is header (33 bytes), then one chunk of pixels
    length = struct.unpack(">I", image[33:37])[0]
    pixels = zlib.decompress(image[41:41 + length])
    return pixels[y * (SIZE * 4 + 1) + 1 + x * 4 + 3]


class TextBarTest(unittest.TestCase):
    def test_only_full_at_the_target(self):
        self.assertEqual(text_bar(0, 100), "⬛" * 10)
        self.assertEqual(text_bar(99_999, 100_000), "🟦" * 9 + "⬛")
        self.assertEqual(text_bar(250, 100), "🟦" * 10)


class PieceTest(unittest.TestCase):
    def test_only_the_ends_are_round(self):
        top = SIZE // 2 - 19
        self.assertEqual(alpha_at(draw_piece(0, STEPS), 0, top), 0)
        self.assertEqual(alpha_at(draw_piece(PIECES - 1, STEPS), SIZE - 1, top), 0)
        middle = draw_piece(1, STEPS)
        self.assertEqual((alpha_at(middle, 0, top), alpha_at(middle, SIZE - 1, top)), (255, 255))

    def test_partly_filled(self):
        piece = draw_piece(1, 2)
        self.assertEqual(alpha_at(piece, 0, SIZE // 2), 255)
        self.assertEqual(alpha_at(piece, SIZE - 1, SIZE // 2), 80)


class ProgressBarsTest(unittest.IsolatedAsyncioTestCase):
    async def test_uploads_once_and_never_again(self):
        client = fake_client()
        await ProgressBars(client).load()
        self.assertEqual(client.create_application_emoji.await_count, 3 * (STEPS + 1))
        bars = ProgressBars(client)
        await bars.load()
        self.assertEqual(client.create_application_emoji.await_count, 3 * (STEPS + 1))
        self.assertTrue(bars.emoji)

    async def test_fills_from_the_left(self):
        bars = ProgressBars(fake_client())
        await bars.load()

        def fills(points, target):
            return [int(piece.split(":")[1][-1]) for piece in bars.draw(points, target).split("<")[1:]]

        self.assertEqual(fills(0, 100), [0] * PIECES)
        self.assertEqual(fills(50, 100), [STEPS] * 4 + [0] * 4)
        self.assertEqual(fills(99_999, 100_000), [STEPS] * 7 + [STEPS - 1])
        self.assertEqual(fills(250, 100), [STEPS] * PIECES)

    async def test_squares_when_an_upload_fails(self):
        client = fake_client()
        response = SimpleNamespace(status=500, reason="no")
        client.create_application_emoji.side_effect = discord.DiscordServerError(response, "no")
        bars = ProgressBars(client)
        await bars.load()
        self.assertEqual(bars.draw(5, 10), text_bar(5, 10))


if __name__ == "__main__":
    unittest.main()
