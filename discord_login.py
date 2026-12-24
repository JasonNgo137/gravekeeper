# discord_login.py - signs people in with discord, for /linksteam and the staff pages on the website
#
# we send you to discord, you say yes, and discord sends your browser back with a one-time code.
# the verifier proves to discord that we're the ones who asked, so no client secret is needed

import base64
import hashlib
from urllib.parse import urlencode

import aiohttp

AUTHORIZE_PAGE = "https://discord.com/oauth2/authorize"
API = "https://discord.com/api/v10"

# discord wants bots to say who they are
HEADERS = {"User-Agent": "DiscordBot (https://github.com/JasonNgo137/gravekeeper, 1.0)"}
TIMEOUT = aiohttp.ClientTimeout(total=20)


class LoginRefused(Exception):
    """Discord didn't accept the code."""


class DiscordLogin:
    def __init__(self, redirect, scope):
        # has to match a redirect in the developer portal (OAuth2 page) letter for letter
        self.redirect = redirect
        self.scope = scope

    def authorize_url(self, client_id, state, verifier):
        digest = hashlib.sha256(verifier.encode()).digest()
        return f"{AUTHORIZE_PAGE}?" + urlencode({
            "response_type": "code",
            "client_id": client_id,
            "scope": self.scope,
            "redirect_uri": self.redirect,
            "state": state,
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        })

    async def read(self, client_id, code, verifier, *paths):
        # swaps the code for a token, reads these api paths with it, then forgets the token
        async with aiohttp.ClientSession(headers=HEADERS, timeout=TIMEOUT) as session:
            token = await self._trade_code(session, client_id, code, verifier)
            answers = []
            for path in paths:
                async with session.get(API + path, headers={"Authorization": f"Bearer {token}"}) as response:
                    response.raise_for_status()
                    answers.append(await response.json())
            return answers

    async def _trade_code(self, session, client_id, code, verifier):
        async with session.post(f"{API}/oauth2/token", data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": self.redirect,
            "code_verifier": verifier,
        }) as response:
            if response.status in (400, 401):
                print(f"discord turned down a login ({response.status}): {await response.text()}")
                raise LoginRefused
            response.raise_for_status()
            return (await response.json())["access_token"]
