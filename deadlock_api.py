# deadlock_api.py - everything that talks to api.deadlock-api.com
#
# turns their giant json into the few fields we care about, so nobody else has to know its shape

import asyncio
from datetime import datetime, timezone
from typing import NamedTuple, Tuple

import aiohttp

BASE = "https://api.deadlock-api.com"
TIMEOUT = aiohttp.ClientTimeout(total=20)


class ApiError(Exception):
    """The api is down, busy, or sent something weird. Worth trying again later."""


class Player(NamedTuple):
    account_id: int
    team: int
    hero_id: int
    kills: int
    deaths: int
    assists: int
    # to other players, not creeps
    damage: int
    # stopped fighting well before the end. reconnecting and playing on is fine
    left_early: bool


class Match(NamedTuple):
    match_id: int
    game_mode: int
    match_mode: int
    started_at: datetime
    duration_s: int
    winning_team: int
    players: Tuple[Player, ...]


def left_early(data, duration_s):
    # the api only says if someone abandoned, not if they came back. so check if they fought in the last fifth
    if not data["abandon_match_time_s"]:
        return False
    # stats are running totals, saved every few minutes
    stats = data["stats"]
    before = [snapshot for snapshot in stats if snapshot["time_stamp_s"] < duration_s * 0.8]
    return stats[-1]["player_damage"] == (before[-1]["player_damage"] if before else 0)


def parse_player(data, duration_s):
    return Player(
        account_id=data["account_id"],
        team=data["team"],
        hero_id=data["hero_id"],
        kills=data["kills"],
        deaths=data["deaths"],
        assists=data["assists"],
        damage=data["stats"][-1]["player_damage"],
        left_early=left_early(data, duration_s),
    )


def parse_match(data):
    try:
        info = data["match_info"]
        return Match(
            match_id=info["match_id"],
            game_mode=info["game_mode"],
            match_mode=info["match_mode"],
            started_at=datetime.fromtimestamp(info["start_time"], timezone.utc),
            duration_s=info["duration_s"],
            winning_team=info["winning_team"],
            players=tuple(parse_player(player, info["duration_s"]) for player in info["players"]),
        )
    except (KeyError, IndexError, TypeError) as error:
        raise ApiError("match data is missing something") from error


class DeadlockApi:
    def __init__(self):
        self._session = None
        self._heroes = {}

    async def _get(self, path, **params):
        # None means the api doesn't have it, ApiError means we couldn't find out
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=TIMEOUT)
        try:
            async with self._session.get(BASE + path, params=params) as response:
                if response.status == 404:
                    return None
                response.raise_for_status()
                return await response.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
            raise ApiError(f"couldn't get {path}") from error

    async def close(self):
        if self._session is not None:
            await self._session.close()

    async def match(self, match_id):
        data = await self._get(f"/v1/matches/{match_id}/metadata")
        return parse_match(data) if data else None

    async def hero_names(self):
        # heroes barely ever change, so asking once per run is plenty
        if not self._heroes:
            heroes = await self._get("/v1/assets/heroes") or []
            self._heroes = {hero["id"]: hero["name"] for hero in heroes}
        return self._heroes
