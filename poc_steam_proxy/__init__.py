# SPDX-License-Identifier: AGPL-3.0-or-later

import gevent.monkey

gevent.monkey.patch_all()

import asyncio  # noqa
import asyncio_gevent  # noqa
import logging
asyncio.set_event_loop_policy(asyncio_gevent.EventLoopPolicy())

from steam.client import SteamClient  # noqa
from steam.core.cm import CMClient  # noqa
from steam.core.connection import WebSocketConnection  # noqa
from gevent.event import Event  # noqa
from wsproto import ConnectionType, WSConnection  # noqa

import aiohttp.client_exceptions  # noqa
from aiohttp import ClientSession, web  # noqa
import base64  # noqa
from dataclasses import dataclass, field  # noqa
from dotenv import load_dotenv  # noqa
import json  # noqa
import multidict  # noqa
import os  # noqa
import sys  # noqa
import time  # noqa
import datetime  # noqa

# GAME IDs
APPID = (813780, "age2")

# a relic session is renewed every 200s; past this age we treat it as dead
SESSION_MAX_AGE = 300

load_dotenv()


# Steam refuses logins over TCP since 2026-12-15 (ServiceUnavailable or
# TryAnotherCM, anonymous logins too), so connect over WebSocket.
# steam-rv 1.5.3 needs two workarounds for that: disconnect() can wait forever
# for the closing reply, and a closed WebSocket state is reused on reconnect.
class _BoundedEvent(Event):
    def wait(self, timeout=3):
        return super().wait(timeout)


_ws_new_socket = WebSocketConnection._new_socket


def _fresh_ws_socket(self):
    self.ws = WSConnection(ConnectionType.CLIENT)
    self.event_wsdisconnected = _BoundedEvent()
    _ws_new_socket(self)


WebSocketConnection._new_socket = _fresh_ws_socket


def get_package_dir():
    try:
        # get package directory, when run from poetry
        return __path__[0]
    except NameError:
        # get package directory, when run directly
        return os.getcwd()


@dataclass
class AppTicket:
    ticket: str
    last_update: int = field(default_factory=lambda: int(time.time()))


@dataclass
class RelicLinkSession:
    session_id: str
    last_update: int = field(default_factory=lambda: int(time.time()))


class TicketError(BaseException):
    pass


class LoginError(BaseException):
    pass


class RelicLinkProxy:
    def __init__(
        self, account_name, password, api_key_json_path=None, host="https://aoe-api.worldsedgelink.com/"
    ):
        # set up logging
        self.logger = self._setup_logging()

        # set up steam
        self.steam = None
        self.steam_account_name = account_name
        self.steam_password = password

        # set up proxy
        with open(api_key_json_path or os.path.join(get_package_dir(), "api_keys.json")) as api_keys_file:
            self.api_keys = json.load(api_keys_file).values()

        self.webapp = None
        self.app_ticket = None
        self.relic_session = None
        self.http = ClientSession(host)

        # last time we had a valid relic session (or startup), see update_token()
        self.last_healthy = time.time()

    async def steam_login(self):
        self.steam = SteamClient(protocol=CMClient.PROTOCOL_WEBSOCKET)

        result = self.steam.login(
            username=self.steam_account_name,
            password=self.steam_password,
        )

        if not self.steam.user:
            self.logger.error(f"Failed to login to Steam: {result.name} (Error code {result.value})")
            sys.exit(1)

        self.logger.info(f"Logged on as: {self.steam.user.name}")

    async def ensure_steam(self):
        # Steam drops the CM connection every now and then. SteamClient does not
        # log back in by itself, so without this the ticket can't be renewed,
        # the relic session expires and every forwarded request gets a 401.
        if self.steam is not None and self.steam.logged_on and self.steam.user is not None:
            return

        self.logger.warning("[Steam] Not logged on, logging in again")
        if self.steam is not None and self.steam.relogin_available:
            result = self.steam.relogin()
        else:
            self.steam = SteamClient(protocol=CMClient.PROTOCOL_WEBSOCKET)
            result = self.steam.login(
                username=self.steam_account_name,
                password=self.steam_password,
            )

        if not self.steam.logged_on or self.steam.user is None:
            self.logger.warning(f"[Steam] Login failed: {getattr(result, 'name', result)}")
            raise TicketError()

        # force a fresh ticket and relic session for the new steam session
        self.app_ticket = None
        self.relic_session = None
        self.logger.warning(f"[Steam] Logged on again as: {self.steam.user.name}")

    def _setup_logging(self) -> logging.Logger:
        logger = logging.getLogger("RelicLinkProxy")
        logger.setLevel(logging.INFO)

        ch = logging.StreamHandler()
        ch.setLevel(logging.WARNING)

        formatter = logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
        )
        ch.setFormatter(formatter)

        logger.addHandler(ch)

        return logger

    async def get_encoded_ticket(self):
        # if we don't have a ticket or if it's older than 45 minutes, renew it:
        if self.app_ticket is None or time.time() > self.app_ticket.last_update + 2700:
            # get an app ticket from steam, serialize it and base64 encode it
            try:
                if self.steam is not None:
                    self.app_ticket = AppTicket(
                        base64.standard_b64encode(
                            self.steam.get_encrypted_app_ticket(
                                APPID[0], userdata=b"RLINK"
                            ).encrypted_app_ticket.SerializeToString(deterministic=True)
                        ).decode()
                    )
                    self.logger.info("[Relic Login] Refreshed app ticket")
            except AttributeError as exc:
                self.logger.warning("[Relic Login] Could not get encrypted app ticket from steam")
                raise TicketError() from exc

    async def relic_login(self):
        # if we don't have a session or if it's older than 3 minutes renew it:
        if (
            self.relic_session is None
            or time.time() > self.relic_session.last_update + 200
        ):
            try:
                if self.app_ticket is not None and self.steam is not None and self.steam.steam_id is not None and self.steam.user is not None and self.steam.user.name is not None:
                    login_request = await self.http.post(
                        "/game/login/platformlogin",
                        data={
                            "accountType": "STEAM",
                            "activeMatchId": "-1",
                            "alias": str(self.steam.user.name),
                            "appID": str(APPID[0]),
                            "auth": self.app_ticket.ticket,
                            "callNum": "0",
                            "clientLibVersion": "169",
                            "connect_id": "",
                            "country": "US",
                            "installationType": "windows",
                            "language": "en",
                            "lastCallTime": "33072262",
                            "macAddress": "57-4F-4C-4F-4C-4F",
                            "majorVersion": "4.0.0",
                            "minorVersion": "0",
                            "platformUserID": str(self.steam.steam_id.as_64),
                            "startGameToken": "",
                            "syncHash": "[3705476802, 2905248376]",
                            "timeoutOverride": "0",
                            "title": str(APPID[1]),
                        },
                    )

                    content = await login_request.text()

                    if f"/steam/{self.steam.steam_id.as_64}" in content:
                        self.logger.info("[Relic Login] Refreshed session")
                        data = await login_request.json()
                        self.relic_session = RelicLinkSession(data[1])
                    else:
                        self.logger.warning(f"[Relic Login] Relic login failed: {content[:200]}")
                        raise LoginError()
                else:
                    self.logger.warning("[Relic Login] Steam not logged in")
                    raise LoginError(
                        "Some required data is missing. Steam not logged in."
                    )

            except (aiohttp.client_exceptions.ClientError, IndexError) as exc:
                self.logger.warning(f"[Relic Login] Relic login failed: {exc!r}")
                raise LoginError() from exc

    async def update_token(self):
        while True:
            try:
                await self.ensure_steam()
                await self.get_encoded_ticket()
                await self.relic_login()
                await asyncio.sleep(10)
            except (TicketError, LoginError):
                # Wait 5 seconds and try again
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                # Break from loop if we get cancelled
                return
            except Exception:
                # Anything else used to kill this task silently while the web
                # server kept answering with a dead session.
                self.logger.exception("[Token] Unexpected error refreshing session")
                await asyncio.sleep(5)

            if self.relic_session is not None and time.time() < self.relic_session.last_update + SESSION_MAX_AGE:
                self.last_healthy = time.time()
            elif time.time() > self.last_healthy + 900:
                # 15 min without a valid session and we couldn't recover in
                # process: exit so docker (restart: unless-stopped) starts clean.
                self.logger.error("[Token] No valid relic session for 15 min, exiting for a clean restart")
                os._exit(1)

    async def dot(self, _):
        data = {}
        if self.app_ticket is not None:
            data.update(
                {
                    "encrypted_app_token": {
                        "last_update": self.app_ticket.last_update,
                        "utc_string": datetime.datetime.fromtimestamp(
                            self.app_ticket.last_update, tz=datetime.timezone.utc
                        ).isoformat(),
                    }
                }
            )

        if self.relic_session is not None:
            data.update(
                {
                    "relic_session": {
                        "last_update": self.relic_session.last_update,
                        "utc_string": datetime.datetime.fromtimestamp(
                            self.relic_session.last_update, tz=datetime.timezone.utc
                        ).isoformat(),
                    }
                }
            )
        return web.json_response(data=data)

    async def forward_request(self, request):
        api_key = request.headers.get("api_key")
        if api_key not in self.api_keys:
            return web.Response(text="Missing or wrong api key", status=403)

        if self.relic_session is None or time.time() > self.relic_session.last_update + SESSION_MAX_AGE:
            # don't forward with an expired session: relic answers 200 + an
            # HTML 401 page and clients can't tell it apart from real data
            return web.json_response({"error": "no valid relic session"}, status=503)

        endpoint = request.match_info.get("endpoint")
        self.logger.info(f"{request.method} {endpoint}")

        excluded_headers = [
            "content-encoding",
            "content-length",
            "transfer-encoding",
            "connection",
            "api_key",
            "host",
            "user-agent",
        ]
        headers = [
            (name, value)
            for (name, value) in request.headers.items()
            if name.lower() not in excluded_headers
        ]

        if request.method == "GET":
            data = multidict.MultiDict(request.rel_url.query)
            data.update(
                {
                    "callNum": 0,
                    "connect_id": self.relic_session.session_id,
                    "lastCallTime": 33072262,
                    "sessionID": self.relic_session.session_id,
                }
            )

            self.logger.info(f"Request Headers: {str(headers)}")
            self.logger.info(f"Request Data: {str(data)}")
            response = await self.http.get(f"/{endpoint}", params=data, headers=headers)
            self.logger.info(f"Response Headers: {str(response.headers)}")
            return web.Response(text=await response.text())
        elif request.method == "POST":
            data = multidict.MultiDict(await request.post())
            data.update(
                {
                    "callNum": 0,
                    "connect_id": self.relic_session.session_id,
                    "lastCallTime": 33072262,
                    "sessionID": self.relic_session.session_id,
                }
            )

            self.logger.info(f"Request Headers: {str(headers)}")
            self.logger.info(f"Request Data: {str(data)}")
            response = await self.http.post(f"/{endpoint}", data=data, headers=headers)
            self.logger.info(f"Response Headers: {str(response.headers)}")
            return web.Response(text=await response.text())
        else:
            return web.Response(text="Method not allowed", status=405)

    async def run_server(self):
        app = web.Application()
        app.add_routes(
            [
                web.route("*", "/relic", self.dot),
                web.route("*", "/relic/{endpoint:[^{}]+}", self.forward_request),
            ]
        )

        self.webapp = web.AppRunner(app)
        try:
            await self.webapp.setup()
            site = web.TCPSite(self.webapp, "0.0.0.0", 5000)
            await site.start()
            self.logger.info("[aiohttp Server] Site started")

            while True:
                await asyncio.sleep(3600)  # sleep forever
        except asyncio.CancelledError:
            await self.webapp.cleanup()
            return


async def run():
    # Environment
    account_name = os.getenv("STEAM_ACCOUNT_NAME")
    password = os.getenv("STEAM_PASSWORD")  # TODO: Set environment variable
    api_key_json_path = os.getenv("API_KEY_JSON_PATH")

    if not account_name or not password:
        print("Account data missing. Please set your account data in the .env file!")
        sys.exit(1)

    proxy = RelicLinkProxy(account_name, password, api_key_json_path)
    await proxy.steam_login()
    await asyncio.gather(*[proxy.run_server(), proxy.update_token()])


def main():
    try:
        asyncio.run(run())
    except (KeyboardInterrupt, RuntimeError):
        print("Goodbye...")
        return 0


if __name__ == "__main__":
    sys.exit(main())
