# Gravekeeper

A community-driven Discord bot for the Deadlock Night Shift (DLNS) hackathon. Members earn points by chatting and playing Deadlock, and compete on a weekly and monthly leaderboard.

**Status:** in progress. Everything under Commands is built. Player stats, match predictions and Twitch and YouTube chat points are still ideas.

## How points work

| Activity | Default points |
| --- | --- |
| 15 messages, counting at most 1 per minute | 10 |
| 15 minutes in voice chat | 5 |
| Normal Deadlock game | 30 |
| Street Brawl | 10 |
| Community event logged by a mod | 30 |
| Inviting a friend who becomes active | 30 |

Voice time only counts with at least one other person there who isn't a bot or deafened. The AFK channel doesn't count, and neither does being deafened yourself. Voice pays for up to 4 hours a day.

To log a game, a player enters its match ID. The bot looks the match up in the [Deadlock API](https://deadlock-api.com), posts a summary, and gives points to everyone in the match who linked their Steam account.

A game only counts if:

- the person logging it played in it
- it had a full lobby and wasn't against bots
- it was played in the last 7 days

Each match is logged once per server, and nobody gets paid for it twice. If someone from either team enters it again, the bot adds any players who linked Steam since then to the same post and gives them their points.

Mods can also turn on automatic logging with `/autolog`. The bot then checks every 15 minutes for new games from members who linked Steam, posts them in the channel the mods picked and gives out the points. It only counts games that started after both the member linked Steam and logging was turned on. Private lobbies count too if they're full. Games can take a few hours or even days to reach the Deadlock API, and some never do, so `/loggame` still works for anything it misses.

Mods can log community events that don't have a match, like a Night Shift watch party or a community night. They pick the hosts and who was there, and can add teams and a winner. The bot can't check these, so only members with Manage Events can log them, and the post shows who did.

The bot warns a mod before they post a likely repeat, which is when someone in it is also in an event that was logged:

- in the last hour
- in the last 24 hours with the same title

Mods can add missing people with `/editevent` or remove an event with `/deleteevent`, and everyone's points follow.

To credit an invite, the new member runs `/invitedby` within 7 days of joining. The inviter gets paid the next time that friend earns a point, once per friend.

If something goes wrong, mods can fix points with `/points`. Every fix is saved with who did it and why.

## The website

The bot also runs a small website, at `http://localhost:8080` unless you host it online. Anyone who can open it sees the leaderboard for this week or month, totals for the whole server, and each member's rank.

Ranks go by all the points a member has. They're set in `ranks.json`, lowest to highest, and the site leaves ranks out while that file is empty:

```
[
  {"name": "First rank", "points": 0},
  {"name": "Second rank", "points": 100}
]
```

Each member's page links to their activity log, which is only for staff with Manage Server. They log in with Discord first. The log shows every point change with its time and reason, who logged each game or event, and every fix or reset staff made. It also adds up how many points came from messages, voice, games, events, invites and staff.

## Privacy

The bot counts messages but never reads what's in them. Steam accounts are read from a member's verified Discord connections, so nobody can link one that isn't theirs.

## Commands

| Command | What it does | Who can use it |
| --- | --- | --- |
| `/help` | Shows the commands you can use, sorted by topic | Everyone |
| `/ping` | Checks that the bot is awake | Everyone |
| `/leaderboard` | Shows the top 10 for this week or month | Everyone |
| `/linksteam` | Links the Steam account connected to your Discord | Everyone |
| `/loggame` | Opens the form to log a game | Everyone |
| `/invitedby` | Says who invited you, for new members | Everyone |
| `/logevent` | Opens the form to log a community event | Manage Events |
| `/editevent` | Changes a logged event and its points | Manage Events |
| `/deleteevent` | Deletes a logged event and takes its points back | Manage Events |
| `/autolog` | Logs linked members' games automatically in a channel, or turns that off | Manage Server |
| `/eventpanel` | Posts a "Log an event" button in the channel | Manage Server |
| `/eventrate` | Sets the points for an event | Manage Server |
| `/gamepanel` | Posts a "Log a game" button in the channel | Manage Server |
| `/gamerate` | Sets the points for each type of game | Manage Server |
| `/inviterate` | Sets the points for inviting a friend | Manage Server |
| `/messagerate` | Sets how many messages earn 10 points | Manage Server |
| `/points add`, `/points remove` | Gives or takes away a member's points | Manage Server |
| `/points set` | Changes a member's points to an exact number | Manage Server |
| `/points reset`, `/points resetall` | Puts one member, or everyone, back to 0 | Manage Server |
| `/voicerate` | Sets the points for 15 minutes in voice, or turns that off | Manage Server |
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
5. Open the OAuth2 page in the Developer Portal and add two redirects: `http://localhost:8080/linked` for `/linksteam`, and `http://localhost:8080/loggedin` for logging in to the website. These only work for a browser on the same computer as the bot. To let everyone use them, host the bot online, set `WEB_URL` in `.env` to its public address, and add that address plus `/linked` and `/loggedin` as redirects.
6. Start the bot:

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
| `points.py` | Points, leaderboard, invites and Steam links |
| `help_menu.py` | The `/help` menu |
| `mod_points.py` | The `/points` commands mods use to fix mistakes |
| `game_log.py` | The game form, the rules for what counts, and the summary |
| `voice.py` | Works out who earns points in voice chat |
| `auto_log.py` | Finds linked members' new games and logs them |
| `event_log.py` | The community event forms and post |
| `event_store.py` | Saves events, spots doubles, and handles edits |
| `steam_link.py` | Reads a member's verified Steam account from Discord |
| `website.py` | Serves the web pages and handles staff logins |
| `activity.py` | Reads a member's history for their activity log, and the server's totals |
| `ranks.py`, `ranks.json` | The ranks and how far each member is from the next one |
| `discord_login.py` | Logs people in with Discord, for the website and `/linksteam` |
| `templates/`, `static/` | The web pages and their styling |
| `deadlock_api.py` | Match, player and hero lookups |
| `dlns_probe.py` | A separate script for finding matches in the Deadlock API |

## Credits

Match data comes from the community-run [Deadlock API](https://deadlock-api.com). This is a fan project and isn't affiliated with or endorsed by Valve.
