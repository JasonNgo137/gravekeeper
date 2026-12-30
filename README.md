<img width="1280" height="720" alt="e3dacbd1-cff0-47fc-b6ce-1feee348825a" src="https://github.com/user-attachments/assets/651bc9d2-6da3-4c0d-a894-0a108e2162f8" />

# Gravekeeper

Demo: https://youtu.be/jDBQjgSuLiY

Gravekeeper is a Discord bot that gives the Deadlock Night Shift (DLNS) community reasons to talk, play and do things together. Members earn XP and points for chatting, hanging out in voice and posting their Deadlock games, and the whole server can work toward a shared goal.

It was made for the Night Shift Hackathon.

## What the community can do

- **Hang out together.** Chatting in the server earns XP and points. So does sitting in voice chat with other people, joining community events and inviting friends who become active.
- **Post your Deadlock games.** Link your Steam account once with `/linksteam`, then use `/loggame` with a match ID. The bot checks that the match is real, posts a summary for everyone to see, and pays everyone in it who linked their Steam. That includes both teams, so it's worth getting your friends to link too.
- **Reach a goal as a server.** Mods start a community goal, like 10,000 XP in 7 days. What everyone earns fills one progress bar, and the card shows who helped the most. It can come with a reward from the staff.
- **Climb the ranks.** XP moves you up server ranks named after Deadlock's, and the bot can announce each new one. `/profile` shows how far you are from the next rank, and `/leaderboard` shows who earned the most this week or month.
- **Spend your points.** `/shop` has rewards like a shoutout or a message that a team reads out before their game. Spending points never lowers your XP or rank.

**New here?** Send 3 messages to earn your first XP and points, then run `/profile` to see your rank. `/help` shows everything you can use.

The rest of this page has the exact rules, [every command](#commands), and [how to run the bot yourself](#run-it-yourself). Everything described here is built, except what's under [Future ideas](#future-ideas).

## How XP and points work

Everything you do earns the same amount of both, unless a mod picks different amounts for an event. XP is your progress, so spending never lowers it. Points are only for the shop.

| Activity | Default XP and points |
| --- | --- |
| Your first 3 messages, once | 10 |
| 15 messages after that, counting at most 1 per minute | 10 |
| 15 minutes in voice chat | 5 |
| Normal Deadlock game | 30 |
| Street Brawl | 10 |
| Community event logged by a mod | 30, or the XP and points the mod types |
| Inviting a friend who becomes active | 30 |
| `/work`, every 2 hours, up to 10 points a day | 2 |

Voice time only counts with at least one other person there who isn't a bot or deafened. The AFK channel doesn't count, and neither does being deafened yourself. Voice pays for up to 4 hours a day.

To log a game, a player enters its match ID. The bot looks the match up in the [Deadlock API](https://deadlock-api.com), posts a summary, and gives XP and points to everyone in the match who linked their Steam account.

A game only counts if:

- the person logging it played in it
- it was a matchmade game with a full lobby of real accounts, so no custom lobbies or bots
- it lasted at least 10 minutes, or 5 for a Street Brawl
- it was played in the last 7 days

Players who did almost no damage to other players don't get paid. Neither do players who left and weren't fighting in the last fifth of the game, but reconnecting and playing on is fine. Someone else leaving or going idle doesn't change anything for the players who stayed.

Custom lobbies don't count, because they're easy to farm. If one was part of an event, a mod can log the event instead.

Each match is logged once per server, and nobody gets paid for it twice. If someone from either team enters it again, the bot adds any players who linked Steam since then to the same post and gives them their points.

Mods can also pick the earliest date a game can be from with `/gamesfrom`, for example to start a season fresh.

Mods can log community events, like a Night Shift watch party, a community night or custom games. They pick who was there, and can add a description. Whoever logs the event is its host and gets the same XP and points as everyone else. XP and points have their own boxes, which both start at 30 per person, and mods can type other amounts for bigger or smaller events. The event is posted as soon as the form is submitted. The bot can't check these, so only members with Manage Events can log them, and the post shows who did. Every event goes in one public channel, picked with `/eventchannel`, with a short ID at the bottom.

The bot only stops to ask first when it looks like a repeat, which is when someone who took part was also in an event that was logged:

- in the last hour
- in the last 24 hours with the same title

Mods can use that ID to add missing people or change the XP and points with `/editevent`, or remove an event with `/deleteevent`. Everyone's XP and points follow as soon as the form is submitted.

To credit an invite, the new member runs `/invitedby` within 7 days of joining. The inviter gets paid the next time that friend earns points, once per friend. The friend's first 3 messages and `/work` don't count for this, so fake accounts aren't worth it.

Mods can start a community goal with `/goal start`, like 10,000 XP in 7 days. Everyone's XP fills one progress bar, on a card the bot updates every minute. Only XP from while the goal runs counts. That includes XP staff add, remove, set or undo with `/xp`, but `/points` changes, resets and shop spending don't move it. The card also lists the 5 people who earned the most toward the goal. It can show a reward too, which staff hand out if the server reaches the target.

Several goals can run at once, and the same XP counts toward all of them. Each card has a short random ID at the bottom, like `K7M2QPX4`, which `/goal end` and `/goal post` ask for. A goal ends when the server reaches the target, when time runs out, or when staff stop it. The bot then posts the final total and the top 5 in the card's channel.

All-time XP is private, but the public leaderboard always shows the XP people earned, so spending points doesn't hide anyone. Mods can pick a private channel with `/staffboard`, and the bot keeps a list there of the top 20 members: XP this week, XP all time, and points spent and left. It won't post in a channel everyone can see, and takes the list down if the channel is opened up later.

If something goes wrong, mods can fix XP with `/xp` and points with `/points`. Changing one leaves the other alone, so `/xp add` and `/xp remove` also work as a promotion or demotion. Every fix is saved with who did it and why.

If someone got too much by accident, `/xp undo` or `/points undo` takes the last change back like it never happened. It comes off the same day it was given, and a rank post it caused is deleted. If they already spent the points, they go below 0 until they earn them back. `/reset member` puts both back to 0 for one person and can't be undone.

`/reset everyone` does that for the whole server, so it takes more than one click. Only an administrator can start it, and they have to type the server's name. Then a different administrator has to approve it within 10 minutes. The server owner doesn't need a second person. The bot can't check anyone's 2FA code, because Discord doesn't let bots do that.

## The shop

Members spend points with `/shop`. Spending never lowers anyone's place on the leaderboard or their rank, because those go by XP. Points can't be bought with real money or cashed out.

`/shopitems starter` adds the starting rewards: a gamertag on the community list (150 points), a shoutout (500), a message a team reads out before their game (2,500, one per show), and merch (15,000, one in stock). The bot never asks for an address or size, so mods sort out merch with the winner. Mods can change the prices and add their own items with `/shopitems add`. There are two kinds of items:

- **Roles** are given out by the bot right away. The bot needs the Manage Roles permission, and its own role has to sit above the ones it sells. Mods can only sell roles they could give out themselves, and roles with mod permissions can't be sold.
- **Anything else**, like a shoutout, is posted as a request in the channel mods picked with `/shopitems channel`. Items can ask the buyer to type something in, so a mod can approve it before it goes on stream or refund it. The bot messages the buyer either way.

`/shopitems approved` lists what was approved for this show, ready to copy, like all the gamertags. Shows are on Wednesdays, so each list and limit starts over on Thursday, Eastern time.

If the bot can't give out a role or post a request, the member gets their points back.

## Ranks

Members climb server ranks by being active. They use Deadlock's rank names, with steps 1 to 6 in each, but have nothing to do with anyone's rank in the game. The first one only takes 3 messages, so new members find out right away that ranks exist. `/profile` shows someone's rank and how far the next rank is. A menu on the card picks how far back to look at what they earned XP for. Only you can see it unless you choose to share it. Your total XP and points left to spend only show on your own card, and not when you share it.

Mods can pick a channel with `/rankchannel`, and the bot posts there when someone reaches a new rank. Losing XP and earning it back isn't announced again, unless a mod reset them with `/reset`, which starts them over. Turning the posts off and on starts fresh from everyone's current points.

Ranks go by XP, which is everything a member has earned. Spending points in the shop never lowers it. They're set in `gravekeeper/ranks.json`, lowest to highest, where `points` is the XP a rank takes:

```
[
  {"name": "First rank", "points": 0},
  {"name": "Second rank", "points": 100}
]
```

The bars on `/profile` and the goal card are small emoji the bot draws and uploads to itself the first time it starts. To change their color, edit `FILLED` in `gravekeeper/bars.py` and restart the bot.

## The website

The bot also runs a small website, at `http://localhost:8080` unless you host it online. Anyone who can open it sees the leaderboard for this week or month, totals for the whole server, and each member's rank and XP this week and month. It doesn't show anyone's all-time XP.

Each member's page links to their activity log, which is only for staff with Manage Server. They log in with Discord first. The log shows every point change with its time and reason, who logged each game or event, and every fix or reset staff made. It also adds up how many points came from messages, voice, `/work`, games, events, invites, the shop and staff.

## Privacy

The bot counts messages but never reads what's in them. Steam accounts are read from a member's verified Discord connections, so nobody can link one that isn't theirs.

## Commands

| Command | What it does | Who can use it |
| --- | --- | --- |
| `/help` | Shows the commands you can use, sorted by topic | Everyone |
| `/ping` | Checks that the bot is awake | Everyone |
| `/profile` | Shows your points, rank and progress, or someone else's | Everyone |
| `/leaderboard` | Shows the top 10 for this week or month | Everyone |
| `/work` | Gives a few points every couple of hours | Everyone |
| `/linksteam` | Links the Steam account connected to your Discord | Everyone |
| `/loggame` | Opens the form to log a game | Everyone |
| `/invitedby` | Says who invited you, for new members | Everyone |
| `/shop` | Shows what's for sale and lets you buy it | Everyone |
| `/logevent` | Opens the form to log a community event | Manage Events |
| `/editevent` | Changes a logged event and its XP and points | Manage Events |
| `/deleteevent` | Deletes a logged event and takes its XP and points back | Manage Events |
| `/eventchannel` | Picks the channel where events get posted | Manage Server |
| `/eventpanel` | Posts a "Log an event" button in the channel | Manage Server |
| `/eventrate` | Sets the usual XP and points for an event | Manage Server |
| `/gamepanel` | Posts a "Log a game" button in the channel | Manage Server |
| `/rankchannel` | Picks where new ranks get posted, or turns the posts off | Manage Server |
| `/gamerate` | Sets the points for each type of game | Manage Server |
| `/gamesfrom` | Sets the earliest date a game can be from, or allows any date | Manage Server |
| `/goal start` | Starts a community goal and posts its card | Manage Server |
| `/goal post` | Posts a goal's card again in this channel | Manage Server |
| `/goal end` | Stops a goal early and posts its result | Manage Server |
| `/inviterate` | Sets the points for inviting a friend | Manage Server |
| `/messagerate` | Sets how many messages earn 10 XP and points | Manage Server |
| `/xp add`, `/xp remove`, `/xp set` | Changes a member's XP, and so their rank | Manage Server |
| `/points add`, `/points remove`, `/points set` | Changes how many points a member can spend | Manage Server |
| `/xp undo`, `/points undo` | Takes back the last change, like it never happened | Manage Server |
| `/reset member` | Puts one member's XP and points back to 0 | Manage Server |
| `/reset everyone` | Puts the whole server back to 0, after a second administrator approves | Administrator |
| `/shopitems add`, `/shopitems remove` | Puts something in the shop, or takes it out | Manage Server |
| `/shopitems starter` | Adds the starting rewards | Manage Server |
| `/shopitems approved` | Lists what was approved for this show, ready to copy | Manage Server |
| `/shopitems price` | Changes what an item costs | Manage Server |
| `/shopitems stock` | Changes how many of an item are left | Manage Server |
| `/shopitems channel` | Picks where purchases get posted for mods | Manage Server |
| `/voicerate` | Sets the points for 15 minutes in voice, or turns that off | Manage Server |
| `/workrate` | Sets what `/work` pays and how often, or turns it off | Manage Server |
| `/staffboard` | Keeps a list of members' totals in a private channel, or turns that off | Manage Server |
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

To host it on [Railway](https://railway.com), attach a volume so that file survives updates. The bot finds the volume on its own. Set `DISCORD_TOKEN`, `GUILD_ID`, `WEB_URL` and `PORT` as variables there instead of using `.env`.

## Tests

The tests are in `tests/`. They don't need Discord or the internet. Run them from the main folder:

```
python3 -m unittest
```

## What's in here

| File | What it's for |
| --- | --- |
| `bot.py` | Starts the bot and holds the commands |
| `gravekeeper/` | Everything the bot does, listed below |
| `tests/` | The tests |
| `scripts/dlns_probe.py` | A separate script for finding matches in the Deadlock API |

Inside `gravekeeper/`:

| File | What it's for |
| --- | --- |
| `points.py` | Points, leaderboard, invites and Steam links |
| `help_menu.py` | The `/help` menu |
| `mod_points.py` | The `/xp`, `/points` and `/reset` commands mods use to fix mistakes |
| `server_reset.py` | The extra steps `/reset everyone` goes through |
| `game_log.py` | The game form, the rules for what counts, and the summary |
| `voice.py` | Works out who earns points in voice chat |
| `event_log.py` | The community event forms and post |
| `goals.py` | The `/goal` commands and the card |
| `goal_store.py` | Saves goals and adds up their XP |
| `codes.py` | Makes the short random IDs |
| `event_store.py` | Saves events, spots doubles, and handles edits |
| `shop.py` | The shop menu, mod requests and `/shopitems` |
| `shop_store.py` | Saves shop items and purchases, and handles refunds |
| `steam_link.py` | Reads a member's verified Steam account from Discord |
| `website.py` | Serves the web pages and handles staff logins |
| `activity.py` | Reads a member's history for their activity log, and the server's totals |
| `ranks.py`, `ranks.json` | The ranks and how far each member is from the next one |
| `rank_ups.py` | The posts when someone reaches a new rank |
| `bars.py` | The progress bars on `/profile` and the goal card |
| `staff_board.py` | The private list of members' totals for staff |
| `profile_card.py` | The `/profile` card |
| `discord_login.py` | Logs people in with Discord, for the website and `/linksteam` |
| `templates/`, `static/` | The web pages and their styling |
| `deadlock_api.py` | Match, player and hero lookups |

## Future ideas

None of these are built yet. They could be added later:

- **Twitch and YouTube chat:** earn XP and points for chatting on the stream during a show. Members would link their account through Discord, the same way `/linksteam` works, with a limit so spam doesn't pay.
- **`/player`:** a pro player's stats from Night Shift games.
- **`/lastshift`:** a recap of the last show.
- **`/clockin`:** a countdown to the next show.
- **Match predictions:** guess who wins before a match starts.

## Credits

The website uses [Pico CSS](https://picocss.com) 2.1.1 by Pico, under the MIT license. It's in `gravekeeper/static/pico.min.css`, unchanged, with its license beside it. The font is [Poppins](https://github.com/itfoundry/Poppins), under the SIL Open Font License, in `gravekeeper/static/fonts/`.

Match data comes from the community-run [Deadlock API](https://deadlock-api.com). This is a fan project and isn't affiliated with or endorsed by Valve.
