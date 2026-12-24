# Gravekeeper

A community-driven Discord bot for the Deadlock Night Shift (DLNS) hackathon. Members earn points by chatting and playing Deadlock, and compete on a weekly and monthly leaderboard.

**Status:** in progress. Everything under Commands is built. Player stats, match predictions and Twitch and YouTube chat points are still ideas.

## How points work

| Activity | Default points |
| --- | --- |
| 15 messages, counting at most 1 per minute | 1 |
| Normal Deadlock game | 3 |
| Street Brawl | 1 |

To log a game, a player enters its match ID. The bot looks the match up in the [Deadlock API](https://deadlock-api.com), posts a summary, and gives points to everyone in the match who linked their Steam account.

A game only counts if:

- the person logging it played in it
- it had a full lobby and wasn't against bots
- it was played in the last 7 days
- nobody in the server has logged it already

The bot counts messages but never reads what's in them. Linking a Steam account doesn't prove you own it, so mods can remove a link.

## Commands

| Command | What it does | Who can use it |
| --- | --- | --- |
| `/ping` | Checks that the bot is awake | Everyone |
| `/leaderboard` | Shows the top 10 for this week or month | Everyone |
| `/linksteam` | Links your Steam account | Everyone |
| `/loggame` | Opens the form to log a game | Everyone |
| `/gamepanel` | Posts a "Log a game" button in the channel | Manage Server |
| `/gamerate` | Sets the points for each type of game | Manage Server |
| `/messagerate` | Sets how many messages earn a point | Manage Server |
| `/unlinksteam` | Removes a member's Steam link | Manage Server |

## Run it yourself

You need Python 3.9 or newer.

1. Create an app in the [Discord Developer Portal](https://discord.com/developers/applications) and copy its bot token.
2. Invite it to your server with the `bot` and `applications.commands` scopes.
3. Download the code and install what it needs:

```
git clone https://github.com/JasonNgo137/gravekeeper.git
cd gravekeeper
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp env.example .env
```

4. Open `.env` and fill in your bot token and server ID.
5. Start the bot:

```
python3 bot.py
```

Points are saved in `gravekeeper.db`, a SQLite file the bot creates the first time it runs.

## Tests

The tests don't need Discord or the internet.

```
python3 -m unittest
```

## What's in here

| File | What it's for |
| --- | --- |
| `bot.py` | Starts the bot and holds the commands |
| `points.py` | Points, leaderboard and Steam links |
| `game_log.py` | The game form, the rules for what counts, and the summary |
| `deadlock_api.py` | Match, player and hero lookups |
| `dlns_probe.py` | A separate script for finding matches in the Deadlock API |

## Credits

Match data comes from the community-run [Deadlock API](https://deadlock-api.com). This is a fan project and isn't affiliated with or endorsed by Valve.
