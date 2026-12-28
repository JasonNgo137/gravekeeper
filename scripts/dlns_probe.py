# dlns_probe.py - figure out if DLNS games are even in the deadlock api
#
# python3 scripts/dlns_probe.py match 12345678         -> does the api have this match? heroes/items/kda?
# python3 scripts/dlns_probe.py hunt <pro name or id>   -> find private lobby games in a pro's history (= DLNS candidates)
#
# only uses the python standard library so no pip install needed

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

BASE = "https://api.deadlock-api.com"
EASTERN = ZoneInfo("America/New_York")
STEAM64_OFFSET = 76561197960265728

# match_mode numbers -> names (order from the api's ActiveMatchMode enum)
MODES = ["Invalid", "Unranked", "PrivateLobby", "CoopBot", "Ranked", "ServerTest", "Tutorial", "HeroLabs", "NewPlayerPlacement"]


def get(path, **params):
    params = {k: v for k, v in params.items() if v is not None}
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"User-Agent": "Gravekeeper dlns probe"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="ignore")[:200]
        print(f"  api said {e.code} for {path}: {body}")
        return None


def hero_names():
    heroes = get("/v1/assets/heroes") or []
    return {h["id"]: h["name"] for h in heroes}


def when(ts):
    return datetime.fromtimestamp(ts, EASTERN).strftime("%a %Y-%m-%d %I:%M %p ET")


# ---------- match test ----------

def probe_match(match_id):
    heroes = hero_names()

    # try normal first, then tell the api its a custom lobby
    data = None
    for custom in (None, "true"):
        print(f"trying match {match_id}" + (" with is_custom=true" if custom else "") + "...")
        data = get(f"/v1/matches/{match_id}/metadata", is_custom=custom)
        if data:
            break

    if not data:
        print("\n💀 nothing came back. DLNS lobbies might not be in the api, or the id is wrong")
        return

    info = data.get("match_info", data)  # not 100% sure on nesting so handle both
    players = info.get("players", [])
    print(f"\n✅ got it! {len(players)} players")
    if info.get("start_time"):
        print("played:", when(info["start_time"]))
    print("duration:", info.get("duration_s"), "s | winning team:", info.get("winning_team"),
          "| match_mode:", info.get("match_mode"))

    for p in players:
        items = p.get("items", [])
        print(f"  team {p.get('team')} | {heroes.get(p.get('hero_id'), p.get('hero_id')):<18} "
              f"| acct {p.get('account_id')} | {p.get('kills')}/{p.get('deaths')}/{p.get('assists')} "
              f"| nw {p.get('net_worth')} | {len(items)} item events")

    # save the whole thing so you can look at the real shape
    out = f"match_{match_id}.json"
    with open(out, "w") as f:
        json.dump(data, f, indent=2)
    print(f"\nfull response saved to {out}, check it to see the exact fields")

    if players and not any(p.get("items") for p in players):
        print("heads up: no item data, so builds might be off the table")


# ---------- hunt for dlns games ----------

def resolve(who):
    if who.isdigit():
        n = int(who)
        return n - STEAM64_OFFSET if n > STEAM64_OFFSET else n
    found = get("/v1/players/steam-search", search_query=who, limit=5) or []
    if not found:
        sys.exit(f"couldn't find anyone called {who}")
    for f in found:
        print(f"  match: {f['personaname']} ({f['account_id']})")
    print(f"using the first one. if thats wrong, rerun with their id\n")
    return found[0]["account_id"]


def hunt(who):
    acc = resolve(who)
    heroes = hero_names()
    hist = get(f"/v1/players/{acc}/match-history")
    if hist is None:
        return
    print(f"{len(hist)} games in history")

    modes = {}
    for m in hist:
        name = MODES[m["match_mode"]] if 0 <= m["match_mode"] < len(MODES) else m["match_mode"]
        modes[name] = modes.get(name, 0) + 1
    print("by mode:", modes)

    lobbies = [m for m in hist if m["match_mode"] == 2]
    if not lobbies:
        print("\n💀 no private lobby games in their history, so this route won't find DLNS ids")
        return

    print(f"\n{len(lobbies)} private lobby games (★ = wednesday, likely DLNS):")
    for m in sorted(lobbies, key=lambda m: m["start_time"], reverse=True)[:40]:
        wed = "★" if datetime.fromtimestamp(m["start_time"], EASTERN).weekday() == 2 else " "
        res = "W" if m["match_result"] == m["player_team"] else "L"  # pretty sure match_result = winning team, double check vs liquipedia
        print(f" {wed} {m['match_id']} | {when(m['start_time'])} | "
              f"{heroes.get(m['hero_id'], m['hero_id'])} | {res} | {m['match_duration_s'] // 60}min")
    print("\nnext: line the ★ dates up with liquipedia's show dates, then run `match <id>` on one")


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] not in ("match", "hunt"):
        sys.exit(__doc__ or "usage: python3 scripts/dlns_probe.py match <id>  |  python3 scripts/dlns_probe.py hunt <name or id>")
    if sys.argv[1] == "match":
        probe_match(sys.argv[2])
    else:
        hunt(" ".join(sys.argv[2:]))
