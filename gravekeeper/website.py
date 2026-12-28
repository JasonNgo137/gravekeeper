# website.py - the leaderboard and everyone's rank in a browser, plus activity logs for staff
#
# the pages are in templates/ and their styling goes in static/style.css. the bot serves it all itself

import asyncio
import re
import secrets
import time
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import aiohttp
import discord
import jinja2
from aiohttp import web

from gravekeeper.activity import KINDS, PAGE_SIZE, ActivityLog
from gravekeeper.discord_login import DiscordLogin, LoginRefused
from gravekeeper.points import SHOW_TZ, period_start
from gravekeeper.ranks import load_ranks, progress

HERE = Path(__file__).parent

LOGIN_COOKIE = "login"
SESSION_COOKIE = "session"
LOGIN_SECONDS = 10 * 60
SESSION_SECONDS = 12 * 60 * 60
NAME_SECONDS = 60 * 60

# discord ids inside a ledger reason, like "invited 123456789012345678"
DISCORD_ID = re.compile(r"\b\d{17,19}\b")
# sqlite can't hold anything bigger
BIGGEST_ID = 2**63 - 1


class Session(NamedTuple):
    user_id: int
    expires: float


class Website:
    def __init__(self, bot, guild_id, web_url, port):
        self.bot = bot
        self.guild_id = guild_id
        self.activity = ActivityLog(bot.points)
        self.web_url = web_url
        self.port = port
        # a localhost page is only for this computer, so don't open it up to the whole wifi
        self.host = "127.0.0.1" if web_url.startswith("http://localhost") else "0.0.0.0"
        self.login = DiscordLogin(f"{web_url}/loggedin", "identify")
        self.sessions = {}
        self.names = {}
        # autoescape matters, or someone could put a script in their nickname
        self.pages = jinja2.Environment(loader=jinja2.FileSystemLoader(HERE / "templates"), autoescape=True)
        self.app = web.Application()
        self.app.add_routes([
            web.get("/", self.leaderboard_page),
            web.get(r"/members/{user_id:\d{17,19}}", self.member_page),
            web.get(r"/members/{user_id:\d{17,19}}/log", self.log_page),
            web.get("/login", self.start_login),
            web.get("/loggedin", self.finish_login),
            web.post("/logout", self.log_out),
            web.static("/static", HERE / "static"),
        ])
        self.runner = web.AppRunner(self.app, access_log=None)

    async def start(self):
        await self.runner.setup()
        await web.TCPSite(self.runner, self.host, self.port).start()

    async def close(self):
        await self.runner.cleanup()

    # pages

    async def leaderboard_page(self, request):
        period = "month" if request.query.get("period") == "month" else "week"
        since = period_start(period, discord.utils.utcnow())
        rows = self.bot.points.leaderboard(self.guild_id, since)
        names = await self.names_of(user_id for user_id, _ in rows)
        ranks = load_ranks()
        members = [{
            "id": user_id,
            "name": names[user_id],
            "xp": total,
            "rank": progress(ranks, self.bot.points.total(self.guild_id, user_id)).rank,
        } for user_id, total in rows]
        return self.render(
            "leaderboard.html", period=period, members=members, ranks=ranks,
            stats=self.activity.server_stats(self.guild_id),
        )

    async def member_page(self, request):
        # everyone can see this one. their all-time total is only for them and staff, so it stays off
        user_id = int(request.match_info["user_id"])
        total = self.bot.points.total(self.guild_id, user_id) if user_id <= BIGGEST_ID else 0
        if total <= 0:
            return self.message("No XP for this member yet.", status=404)
        now = discord.utils.utcnow()
        week, month = (
            sum(source.points for source in self.activity.earned(self.guild_id, user_id, start.timestamp()))
            for start in (period_start("week", now), period_start("month", now))
        )
        return self.render(
            "member.html", member={"id": user_id, "name": await self.name_of(user_id)}, week=week, month=month,
            rank=progress(load_ranks(), total).rank,
        )

    async def log_page(self, request):
        user_id = int(request.match_info["user_id"])
        viewer = self.viewer(request)
        if viewer is None:
            return self.render("login.html", status=401, member_id=user_id)
        if not await self.is_staff(viewer):
            return self.message("Only staff with Manage Server can see activity logs.", status=403)

        totals = self.activity.totals(self.guild_id, user_id) if user_id <= BIGGEST_ID else []
        if not totals:
            return self.message("Nothing logged for this member.", status=404)
        kind = request.query.get("kind")
        if kind not in KINDS:
            kind = None
        count = sum(total.entries for total in totals if kind in (None, total.kind))
        pages = max(1, -(-count // PAGE_SIZE))
        page = min(page_number(request.query.get("page")), pages)
        entries = self.activity.entries(self.guild_id, user_id, kind, page)

        mentioned = {user_id}
        for entry in entries:
            mentioned.update(map(int, DISCORD_ID.findall(entry.reason)))
            if entry.logged_by:
                mentioned.add(entry.logged_by)
        names = await self.names_of(mentioned)
        return self.render(
            "log.html", member={"id": user_id, "name": names[user_id]}, totals=totals, kind=kind,
            xp=self.bot.points.total(self.guild_id, user_id), points=self.bot.points.balance(self.guild_id, user_id),
            page=page, pages=pages,
            entries=[{
                "time": datetime.fromtimestamp(entry.created_at, SHOW_TZ).strftime("%a %b %d %Y, %I:%M:%S %p"),
                "amount": "" if entry.amount is None else f"{entry.amount:+d}",
                "reason": DISCORD_ID.sub(lambda found: names[int(found[0])], entry.reason),
                "title": entry.title,
                "logged_by": names.get(entry.logged_by),
                "logged_own": entry.logged_by == user_id,
                "counts": entry.counts,
            } for entry in entries],
        )

    def render(self, template, status=200, **values):
        page = self.pages.get_template(template).render(values)
        # no-store, so a shared computer doesn't keep a copy of someone's log
        return web.Response(text=page, content_type="text/html", status=status, headers={"Cache-Control": "no-store"})

    def message(self, text, status=200):
        return self.render("message.html", status=status, message=text)

    # logging in

    async def start_login(self, request):
        # the state goes in a cookie too, so only the browser that started a login can finish it
        state, verifier = secrets.token_urlsafe(16), secrets.token_urlsafe(32)
        member = request.query.get("member", "")
        if not re.fullmatch(r"[0-9]{17,19}", member):
            member = ""
        response = web.HTTPFound(self.login.authorize_url(self.bot.application_id, state, verifier))
        self.set_cookie(response, LOGIN_COOKIE, f"{state}.{verifier}.{member}", LOGIN_SECONDS)
        raise response

    async def finish_login(self, request):
        # where discord sends the browser afterwards
        state, _, rest = request.cookies.get(LOGIN_COOKIE, "").partition(".")
        verifier, _, member = rest.partition(".")
        if not state or request.query.get("state") != state:
            return self.message("That login is old or was already used. Go back and try again.", status=400)
        if "code" not in request.query:
            return self.message("You said no, so you're not logged in.")
        try:
            user, = await self.login.read(self.bot.application_id, request.query["code"], verifier, "/users/@me")
        except LoginRefused:
            return self.message("Discord didn't accept that. Go back and try again.", status=400)
        except (aiohttp.ClientError, asyncio.TimeoutError) as error:
            print(f"website login failed: {error!r}")
            return self.message("Couldn't reach Discord. Go back and try again.", status=502)

        now = time.time()
        self.sessions = {key: session for key, session in self.sessions.items() if session.expires > now}
        key = secrets.token_urlsafe(32)
        self.sessions[key] = Session(int(user["id"]), now + SESSION_SECONDS)
        response = web.HTTPFound(f"/members/{member}/log" if member else "/")
        self.set_cookie(response, SESSION_COOKIE, key, SESSION_SECONDS)
        response.del_cookie(LOGIN_COOKIE)
        raise response

    async def log_out(self, request):
        self.sessions.pop(request.cookies.get(SESSION_COOKIE), None)
        response = web.HTTPFound("/")
        response.del_cookie(SESSION_COOKIE)
        raise response

    def set_cookie(self, response, name, value, seconds):
        response.set_cookie(
            name, value, max_age=seconds, httponly=True, samesite="Lax", secure=self.web_url.startswith("https://")
        )

    def viewer(self, request):
        # the discord id of whoever's logged in, or None
        session = self.sessions.get(request.cookies.get(SESSION_COOKIE))
        return session.user_id if session and session.expires > time.time() else None

    async def is_staff(self, user_id):
        # asks discord every time, so losing the role locks you out right away
        guild = self.bot.get_guild(self.guild_id)
        if guild is None:
            return False
        try:
            member = await guild.fetch_member(user_id)
        except discord.HTTPException:
            return False
        return member.guild_permissions.manage_guild

    # names

    async def names_of(self, user_ids):
        # {user_id: name}
        user_ids = list(set(user_ids))
        return dict(zip(user_ids, await asyncio.gather(*map(self.name_of, user_ids))))

    async def name_of(self, user_id):
        name, expires = self.names.get(user_id, (None, 0))
        if expires > time.time():
            return name
        guild = self.bot.get_guild(self.guild_id)
        try:
            try:
                if guild is None:
                    return str(user_id)
                name = (await guild.fetch_member(user_id)).display_name
            except discord.NotFound:
                name = f"{(await self.bot.fetch_user(user_id)).display_name} (not in the server)"
        except discord.HTTPException:
            # better to show the id than no page at all
            return str(user_id)
        self.names[user_id] = (name, time.time() + NAME_SECONDS)
        return name


def page_number(text):
    # anything that isn't a sensible page is page 1
    if text and re.fullmatch(r"[0-9]{1,9}", text):
        return max(1, int(text))
    return 1
