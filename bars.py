# bars.py - the progress bars on /profile and the goal card
#
# discord cards can't draw a bar, so ours is small emoji in a row. the bot draws the pieces and uploads them to
# itself the first time it starts. they belong to the bot, so they don't use up the server's emoji slots

import asyncio
import math
import struct
import zlib

import aiohttp
import discord

PIECES = 8  # emoji per bar
STEPS = 5  # how many times each piece can fill up a bit more

# the color is part of the emoji's name, so changing it here uploads a new set on the next start
FILLED = 0x5865F2
# see-through gray, so it works on light and dark mode
EMPTY = (128, 128, 128, 80)

SIZE = 128  # pixels. discord shows them at about 22
THICKNESS = 40


def png(rows):
    # the smallest png file that works: a header, the pixels, the end
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0)  # 8 bits each of red, green, blue and alpha
    pixels = b"".join(b"\0" + bytes(row) for row in rows)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


def draw_piece(place, fill):
    # one square out of a long bar with round ends. fill is how many steps of it are colored in
    left = place * SIZE
    radius = THICKNESS / 2
    rows = []
    for y in range(SIZE):
        row = []
        for x in range(SIZE):
            across = left + x + 0.5
            # how far this pixel is from the line through the middle of the bar
            nearest = min(max(across, radius), PIECES * SIZE - radius)
            distance = math.hypot(across - nearest, y + 0.5 - SIZE / 2)
            inside = min(max(radius - distance + 0.5, 0), 1)  # in between on the edge, so it looks smooth
            red, green, blue, alpha = (*FILLED.to_bytes(3, "big"), 255) if x < SIZE * fill / STEPS else EMPTY
            row += (red, green, blue, round(alpha * inside))
        rows.append(row)
    return png(rows)


def piece_name(place, fill):
    # everything between the two ends looks the same
    part = {0: "l", PIECES - 1: "r"}.get(place, "m")
    return f"{FILLED:06x}_{part}{fill}"


def filled_steps(points, target, steps):
    # only looks full once it really is
    return min(points * steps // target, steps)


def text_bar(points, target):
    # for when the pieces aren't there. squares are all the same width, unlike █ and ░
    filled = filled_steps(points, target, 10)
    return "🟦" * filled + "⬛" * (10 - filled)


class ProgressBars:
    def __init__(self, client):
        self.client = client
        self.emoji = {}  # {piece name: how to write it in a message}, empty until all of them are uploaded
        self.loading = None

    def start(self):
        # in the background, the first upload takes a bit
        self.loading = asyncio.create_task(self.load())

    def stop(self):
        if self.loading:
            self.loading.cancel()

    async def load(self):
        try:
            emoji = {emoji.name: str(emoji) for emoji in await self.client.fetch_application_emojis()}
            for place in (0, 1, PIECES - 1):
                for fill in range(STEPS + 1):
                    name = piece_name(place, fill)
                    if name not in emoji:
                        image = draw_piece(place, fill)
                        emoji[name] = str(await self.client.create_application_emoji(name=name, image=image))
        except (discord.HTTPException, aiohttp.ClientError, asyncio.TimeoutError) as error:
            print(f"couldn't get the progress bar emoji, using squares until the next restart: {error}")
            return
        self.emoji = emoji

    def draw(self, points, target):
        if not self.emoji:
            return text_bar(points, target)
        filled = filled_steps(points, target, PIECES * STEPS)
        fills = (min(max(filled - place * STEPS, 0), STEPS) for place in range(PIECES))
        return "".join(self.emoji[piece_name(place, fill)] for place, fill in enumerate(fills))
