# ranks.py - the ladder members climb, going by all the points they've ever earned
#
# the ranks live in ranks.json, like [{"name": "Newcomer", "points": 0}, {"name": "Regular", "points": 100}].
# it's read fresh for every page, so changes show up without restarting the bot

import json
from pathlib import Path
from typing import NamedTuple, Optional

RANKS_FILE = Path(__file__).with_name("ranks.json")


class Rank(NamedTuple):
    name: str
    points: int


class Progress(NamedTuple):
    rank: Optional[Rank]
    next_rank: Optional[Rank]
    # how far from this rank to the next, 0 to 100
    percent: int
    points_left: int


def load_ranks(path=RANKS_FILE):
    # lowest first. a typo in the file shouldn't take the website down, so that just means no ranks
    try:
        ranks = [Rank(str(rank["name"]), int(rank["points"])) for rank in json.loads(path.read_text("utf-8"))]
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"couldn't read {path.name}: {error!r}")
        return []
    return sorted(ranks, key=lambda rank: rank.points)


def progress(ranks, total):
    # a deleted event can leave someone below 0, and that counts as 0 here
    total = max(total, 0)
    rank = next((rank for rank in reversed(ranks) if rank.points <= total), None)
    next_rank = next((rank for rank in ranks if rank.points > total), None)
    if next_rank is None:
        return Progress(rank, None, 100, 0)
    start = rank.points if rank else 0
    percent = (total - start) * 100 // (next_rank.points - start)
    return Progress(rank, next_rank, percent, next_rank.points - total)
