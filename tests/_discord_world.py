"""A Discord made of discord.py itself, for tests/test_messengers_real_discord.py.

The messengers service's DiscordBot runs as it does on a PC, on a real discord.Client of the discord.py it imports.
Only the two ends that would leave the PC are replaced, each at the narrowest point discord.py has:

- The gateway. Client.start() logs in and Client.connect() runs as written; the websocket it opens
  (discord.gateway.DiscordWebSocket) is a FakeGateway, which hands discord.py's own parsers (ConnectionState.parsers,
  what DiscordWebSocket.received_message calls) the events Discord would send, in Discord's documented shapes:
  READY, one GUILD_CREATE per server (roles, channels with their permission overwrites, active threads, her own
  member), then whatever a test sends (MESSAGE_CREATE, MESSAGE_UPDATE, MESSAGE_DELETE, CHANNEL_UPDATE,
  THREAD_UPDATE, THREAD_LIST_SYNC, ...). Without the Message Content Intent a server message that is not hers and
  does not mention her arrives with no text, as Discord sends it. A connection that drops resumes, or, once Discord
  has let her session go (DiscordWorld.resumable), is told INVALID_SESSION and identifies again with a new READY;
  Discord can also ask for a reconnect (op 7). Every object the service sees is the one discord.py builds: Message,
  Member or User, TextChannel, Thread, DMChannel, PartialMessageable, MessageReference, Permissions computed from
  the roles and overwrites. A refused privileged intent is the close code Discord sends (4014), which
  Client.connect turns into PrivilegedIntentsRequired.
- The HTTP session under discord.http.HTTPClient. HTTPClient.request runs as written (the headers, the JSON body,
  the rate limit buckets read from the X-RateLimit headers, the handling of 429 and its retries, a status turned
  into Forbidden, NotFound or HTTPException); the aiohttp session it sends through is a FakeSession, which records
  each request and answers it as Discord's API does, from the same world: the user for a login (401 for any other
  token), a created message, 204 for typing, a user or a channel for a fetch, every answer with its bucket's
  X-RateLimit headers and a 429 past the bucket, and Discord's own refusals: 403 50001 or 50013 from the channel's
  permissions as Discord computes them (DiscordWorld.permissions, written from Discord's documentation, not from
  discord.py; a timeout leaves View Channel and Read Message History only), 403 160002 for a reply without Read
  Message History, 403 50007 for a DM that is closed, 400 50035 for a reply to a deleted message or a message
  over 2000 characters, 404 10003 or 10013; and any refusal a test asks for (DiscordWorld.fail: a 429 with
  retry_after, a 503, ...).

Nothing reaches the network: NetworkGuard refuses and records any name lookup or connection that is not to this
PC's loopback, and any to one of OpenAmika's own ports; a test checks at its end that nothing was refused.
"""
from __future__ import annotations

import asyncio
import copy
import dataclasses
import datetime
import hashlib
import itertools
import json
import re
import socket
import time
import types
from unittest import mock

import aiohttp
import discord
import discord.client
import discord.http
from multidict import CIMultiDict

API = discord.http.Route.BASE                 # https://discord.com/api/v10, what every Route of discord.py starts with
DISCORD_EPOCH_MS = 1_420_070_400_000

# Discord's permission bits (developer documentation, "Permissions"), so that the world decides by itself what
# Discord would refuse, and a test can hold discord.py's Permissions against it.
ADMINISTRATOR = 1 << 3
ADD_REACTIONS = 1 << 6
VIEW_CHANNEL = 1 << 10
SEND_MESSAGES = 1 << 11
EMBED_LINKS = 1 << 14
ATTACH_FILES = 1 << 15
READ_MESSAGE_HISTORY = 1 << 16
MENTION_EVERYONE = 1 << 17
CONNECT = 1 << 20
SPEAK = 1 << 21
USE_APPLICATION_COMMANDS = 1 << 31
SEND_MESSAGES_IN_THREADS = 1 << 38
ALL = (1 << 53) - 1
EVERYONE = (VIEW_CHANNEL | SEND_MESSAGES | SEND_MESSAGES_IN_THREADS | READ_MESSAGE_HISTORY | ADD_REACTIONS
            | EMBED_LINKS | ATTACH_FILES | CONNECT | SPEAK | USE_APPLICATION_COMMANDS)   # @everyone on a new server

# Discord's channel types
TEXT, DM, VOICE, CATEGORY, NEWS = 0, 1, 2, 4, 5
NEWS_THREAD, PUBLIC_THREAD, PRIVATE_THREAD, STAGE, FORUM, MEDIA = 10, 11, 12, 13, 15, 16
THREADS = (NEWS_THREAD, PUBLIC_THREAD, PRIVATE_THREAD)
POSTS_ONLY = (FORUM, MEDIA)        # channels whose every message is in one of their posts (threads)
# Discord's message types the tests send
DEFAULT, PIN, JOIN, BOOST, REPLY = 0, 6, 7, 8, 19

REASONS = {200: "OK", 204: "No Content", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found",
           429: "Too Many Requests", 500: "Internal Server Error", 503: "Service Unavailable"}
MISSING_ACCESS = {"message": "Missing Access", "code": 50001}
MISSING_PERMISSIONS = {"message": "Missing Permissions", "code": 50013}
CANNOT_DM = {"message": "Cannot send messages to this user", "code": 50007}
UNKNOWN_CHANNEL = {"message": "Unknown Channel", "code": 10003}
UNKNOWN_USER = {"message": "Unknown User", "code": 10013}
UNAUTHORIZED = {"message": "401: Unauthorized", "code": 0}
NO_HISTORY = {"message": "Cannot reply without permission to read message history", "code": 160002}   # a 403
RATE_LIMITED_HEADERS = {"Via": "1.1 google", "Retry-After": "1", "X-RateLimit-Scope": "user"}

READY_WAIT_S = 0.05     # discord.py waits guild_ready_timeout (2 s) after the last GUILD_CREATE; here all come at once

_ids = itertools.count(1)


def snowflake() -> str:
    """A new id as Discord makes one: milliseconds since 2015 in the high bits, 18 or 19 digits, as a string."""
    return str(((1_765_000_000_000 - DISCORD_EPOCH_MS) << 22) + (next(_ids) << 12))


def stamp(seconds=0.0) -> str:
    return (datetime.datetime(2026, 12, 13, 10, 0, tzinfo=datetime.timezone.utc)
            + datetime.timedelta(seconds=seconds)).isoformat()


def invalid_form(field, code, message):
    """Discord's 400 for a body it will not take: code 50035 and the field the error is in."""
    errors = {}
    level = errors
    for key in field.split("."):
        level = level.setdefault(key, {})
    level["_errors"] = [{"code": code, "message": message}]
    return {"message": "Invalid Form Body", "code": 50035, "errors": errors}


def unknown_reference():
    return invalid_form("message_reference", "MESSAGE_REFERENCE_UNKNOWN_MESSAGE", "Unknown message")


def wire(data):
    """What arrives over a socket: a fresh copy, as JSON makes it (discord.py's parsers change what they are given)."""
    return json.loads(json.dumps(data))


def as_referenced(message):
    """A message as Discord puts it in referenced_message: a message object, without the member and guild_id that
    only MESSAGE_CREATE and MESSAGE_UPDATE add (discord.py makes its author a User, or the Member its cache holds of
    that account: her own), and without a reference of its own."""
    return {k: v for k, v in message.items() if k not in ("referenced_message", "member", "guild_id")}


# ───────────────────────────── the network guard ─────────────────────────────
OWN_PORTS = frozenset({5201, 5202, 5215, 53000, 8002, 8011, 8014, 11434, 11435})   # OpenAmika's services on a PC
LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})


class NetworkGuard:
    """While started: a name lookup of anything but loopback, and a connection anywhere but to a loopback port that is
    not one of OpenAmika's own, is refused at once (an AssertionError where it was tried) and recorded in `refused`.
    The service catches most errors and logs them, so the test looks at `refused` at its end."""

    def __init__(self):
        self.refused = []

    def _refuse(self, what):
        self.refused.append(what)
        raise AssertionError(f"a test tried the network: {what}")

    def allowed(self, host, port=None):
        return str(host) in LOOPBACK and (port is None or int(port) not in OWN_PORTS)

    def start(self, case):
        guard = self
        real_connect = aiohttp.BaseConnector.connect
        real_create = asyncio.base_events.BaseEventLoop.create_connection
        real_getaddrinfo = socket.getaddrinfo
        real_socket_connect = socket.socket.connect

        async def connect(connector, req, traces, timeout):
            if not guard.allowed(req.url.host, req.url.port):
                guard._refuse(f"aiohttp {req.method} {req.url}")
            return await real_connect(connector, req, traces, timeout)

        async def create_connection(loop, protocol_factory, host=None, port=None, **kwargs):
            if host is not None and not guard.allowed(host, port):
                guard._refuse(f"connection to {host}:{port}")
            return await real_create(loop, protocol_factory, host, port, **kwargs)

        def getaddrinfo(host, *args, **kwargs):
            if host is not None and str(host) not in LOOPBACK:
                guard._refuse(f"name lookup of {host}")
            return real_getaddrinfo(host, *args, **kwargs)

        def socket_connect(sock, address):
            if isinstance(address, tuple) and not guard.allowed(address[0], address[1]):
                guard._refuse(f"socket connect to {address}")
            return real_socket_connect(sock, address)

        for target, name, value in ((aiohttp.BaseConnector, "connect", connect),
                                    (asyncio.base_events.BaseEventLoop, "create_connection", create_connection),
                                    (socket, "getaddrinfo", getaddrinfo), (socket.socket, "connect", socket_connect)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            case.addCleanup(patcher.stop)


# ───────────────────────────── the gateway ─────────────────────────────
@dataclasses.dataclass
class Dispatch:
    """One gateway event on its way to discord.py (op 0), one of Discord's other opcodes (7 RECONNECT, 9
    INVALID_SESSION with data true when the session can be resumed), or the close of the connection (close_code;
    ours: her client closed it, else Discord did)."""
    name: str = ""
    data: dict = None
    seq: int = 0
    close_code: int = None
    ours: bool = False
    op: int = 0
    handled: asyncio.Event = dataclasses.field(default_factory=asyncio.Event)
    error: BaseException = None


RECONNECT, INVALID_SESSION = 7, 9
DEFAULT_GATEWAY = "wss://gateway.discord.gg/"


FINAL_CLOSES = (1000, 4004, 4010, 4011, 4012, 4013, 4014)    # DiscordWebSocket._can_handle_close: no resume after these


class _ClosedSocket:
    def __init__(self, code):
        self.close_code = code


class FakeGateway:
    """Stands where discord.gateway.DiscordWebSocket stands in Client.connect: from_client is what connect calls,
    poll_event what it calls in its loop, close what Client.close calls. Each event is handed to the parser that
    DiscordWebSocket.received_message would call for it, with the dispatch of socket_event_type before it."""
    world = None                 # the DiscordWorld; set on the class made for one (DiscordWorld.gateway_class)

    def __init__(self, client, *, gateway, shard_id, session, sequence):
        self.client = client
        self._discord_parsers = client._connection.parsers
        self._dispatch = client.dispatch
        self.gateway = gateway or DEFAULT_GATEWAY
        self.shard_id, self.session_id, self.sequence = shard_id, session, sequence
        self.open, self.latency = True, 0.0
        self.intents = client._connection._intents
        self.inbox = asyncio.Queue()
        self.seq = itertools.count(1)
        self.names = []           # the events handed to discord.py, in order

    @classmethod
    async def from_client(cls, client, *, initial=False, gateway=None, shard_id=None, session=None, sequence=None,
                          resume=False, encoding="json", compress=True):
        if cls.world.held is not None:
            await cls.world.held.wait()            # the network is away: the connection opens once it is back
        ws = cls(client, gateway=gateway, shard_id=shard_id, session=session, sequence=sequence)
        ws.resumed = resume                        # it asked to resume a session (RESUME), else identified
        cls.world.gateway_opened(ws, resume=resume)
        return ws

    def push(self, name, data) -> Dispatch:
        item = Dispatch(name, wire(data), next(self.seq))
        self.inbox.put_nowait(item)
        return item

    def push_op(self, op, data=None) -> Dispatch:
        item = Dispatch(data=data, op=op)
        self.inbox.put_nowait(item)
        return item

    def close_with(self, code, ours=False) -> Dispatch:
        """The connection is closed with this code: by Discord, or (ours) by her client."""
        item = Dispatch(close_code=code, ours=ours)
        self.inbox.put_nowait(item)
        return item

    async def poll_event(self):
        item = await self.inbox.get()
        try:
            if item.close_code is not None:
                # as DiscordWebSocket.poll_event: a close it may come back from is a reconnect that resumes
                self.open = False
                code = item.close_code
                if (not item.ours and code == 1000) or code not in FINAL_CLOSES:
                    raise discord.gateway.ReconnectWebSocket(self.shard_id)
                raise discord.ConnectionClosed(_ClosedSocket(code), shard_id=self.shard_id, code=code)
            # as DiscordWebSocket.received_message
            if item.op == RECONNECT:
                await self.close()
                raise discord.gateway.ReconnectWebSocket(self.shard_id)
            if item.op == INVALID_SESSION:
                if item.data is True:
                    await self.close()
                    raise discord.gateway.ReconnectWebSocket(self.shard_id)
                self.sequence, self.session_id, self.gateway = None, None, DEFAULT_GATEWAY
                await self.close(code=1000)
                raise discord.gateway.ReconnectWebSocket(self.shard_id, resume=False)
            self.sequence = item.seq
            if item.name == "READY":
                self.session_id = item.data["session_id"]
            self._dispatch("socket_event_type", item.name)
            self.names.append(item.name)
            try:
                self._discord_parsers[item.name](item.data)
            except Exception as error:
                item.error = error
                raise
        finally:
            item.handled.set()

    async def close(self, code=1000):
        if self.open:
            self.open = False
            self.close_with(code, ours=True)

    def is_ratelimited(self):
        return False


# ───────────────────────────── the HTTP API ─────────────────────────────
class FakeResponse:
    """What HTTPClient.request reads of an aiohttp response: status, reason, headers and text()."""

    def __init__(self, status, body=None, headers=None):
        self.status, self.reason = status, REASONS.get(status, "")
        self.headers = CIMultiDict(headers or {})
        self._text = "" if body is None else json.dumps(body)
        if body is not None:
            self.headers["Content-Type"] = "application/json"

    async def text(self, encoding=None):
        return self._text


@dataclasses.dataclass
class Request:
    """One request discord.py made: its method, the path after /api/v10, the JSON body it built (parsed back from the
    bytes it would have sent), the headers, when it came (the event loop's clock), and what Discord answered
    (status, and the message it made, if any)."""
    method: str
    path: str
    body: dict
    headers: dict
    status: int = 0
    made: dict = None
    at: float = 0.0


class _Exchange:
    def __init__(self, world, method, url, kwargs):
        self.world, self.method, self.url, self.kwargs = world, method, url, kwargs

    async def __aenter__(self):
        await asyncio.sleep(0)                      # an answer comes after the call returns, as over a network
        return self.world.answer(self.method, str(self.url), self.kwargs)

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    """The aiohttp.ClientSession of discord.http.HTTPClient: request() is all HTTPClient sends through. Anything else
    of a session (a websocket, a CDN download) is outside what the service does and fails the test."""

    def __init__(self, world):
        self.world, self.closed = world, False

    def request(self, method, url, **kwargs):
        return _Exchange(self.world, method, url, kwargs)

    async def ws_connect(self, url, **kwargs):
        self.world.unmodeled.append(f"websocket {url}")
        raise AssertionError(f"discord.py opened a websocket outside the fake gateway: {url}")

    def get(self, url, **kwargs):
        self.world.unmodeled.append(f"GET {url}")
        raise AssertionError(f"discord.py fetched {url}")

    async def close(self):
        self.closed = True


class _AiohttpForDiscord(types.ModuleType):
    """discord.http's name `aiohttp`: the real module, except that the session static_login opens is a FakeSession
    and the connector it makes for it connects nowhere."""

    def __init__(self, world):
        super().__init__("aiohttp")
        self._world = world

    def __getattr__(self, name):
        return getattr(aiohttp, name)

    def ClientSession(self, *args, **kwargs):  # noqa: N802 (aiohttp's name)
        return FakeSession(self._world)

    def TCPConnector(self, *args, **kwargs):  # noqa: N802
        return object()


@dataclasses.dataclass
class Rule:
    method: str
    path: re.Pattern
    status: int
    body: dict
    headers: dict
    times: int
    after: int = 0          # matching requests that are answered as usual before this one holds


BUCKET_LIMIT, BUCKET_WINDOW_S = 50, 5.0     # a route's rate limit while a test gives it none (DiscordWorld.bucket)
CLOCK_SLACK_S = 0.05    # asyncio wakes a sleeper up to one clock tick early (15.6 ms on Windows): a bucket is new then


@dataclasses.dataclass
class Bucket:
    """One of Discord's rate limit buckets: `limit` requests within `window_s` seconds of the first of them. `name` is
    what Discord sends as X-RateLimit-Bucket: the same for every channel, whose id is the route's major parameter."""
    name: str
    limit: int
    window_s: float
    used: int = 0
    opened: float = None


# ───────────────────────────── the world ─────────────────────────────
class DiscordWorld:
    """Discord as one test sees it: the accounts, the servers with their roles, channels, overwrites and threads, the
    DMs, every message, the gateway connections her client opened and every HTTP request it made."""

    def __init__(self):
        self.users = {}               # id -> user payload: every account the API knows
        self.members = {}             # guild id -> {user id: member payload with its user}: who is on each server
        self.guilds = {}              # id -> guild payload, without channels, members and threads
        self.channels = {}            # id -> channel payload, as GET /channels/{id} answers (threads and DMs too)
        self.uncached = set()         # channels and threads the gateway never told her client about
        self.messages = {}            # id -> message payload: every message of this world
        self.deleted = set()
        self.closed_dms = set()       # user ids whose DMs refuse her (Discord's 50007)
        self.grants_content = True    # the Message Content Intent is ticked in the Developer Portal
        self.echo = True              # her own messages come back to her through the gateway, as Discord sends them
        self.requests = []
        self.rules = []
        self.buckets, self.bucket_rules = {}, []
        self.unmodeled = []
        self.gateways = []
        self.held = None              # an asyncio.Event while the network is away: no connection opens until it is set
        self.resumable = True         # Discord still holds her session: a reconnect that asks to resume is RESUMED
        self.seconds = 0.0            # the clock of message timestamps
        self.me = self.user("amika", "Amika", bot=True)
        self.token = "the-test-bot-token"      # discord.py sends it as it is: "Authorization: Bot <token>"
        self.application = {"id": snowflake(), "name": "Amika", "description": "", "icon": None,
                            "bot_public": False, "bot_require_code_grant": False, "verify_key": "0" * 64,
                            "owner": self.user("someone", None), "flags": 0, "team": None}

    # ── patching discord.py's two ends ──
    def install(self, case):
        """For the length of a test: Client.connect opens a FakeGateway of this world, and HTTPClient.static_login
        opens a FakeSession of it."""
        for target, name, value in ((discord.client, "DiscordWebSocket", self.gateway_class()),
                                    (discord.http, "aiohttp", _AiohttpForDiscord(self))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            case.addCleanup(patcher.stop)

    def gateway_class(self):
        return type("FakeGateway", (FakeGateway,), {"world": self})

    # ── accounts, servers, channels ──
    def user(self, username, global_name=None, bot=False):
        data = {"id": snowflake(), "username": username, "global_name": global_name, "discriminator": "0",
                "avatar": None, "public_flags": 0, "flags": 0, **({"bot": True} if bot else {})}
        self.users[data["id"]] = data
        return data

    def guild(self, name, owner):
        gid = snowflake()
        self.guilds[gid] = {"id": gid, "name": name, "icon": None, "owner_id": owner["id"], "features": [],
                            "verification_level": 0, "default_message_notifications": 1, "explicit_content_filter": 0,
                            "mfa_level": 0, "premium_tier": 0, "nsfw_level": 0, "preferred_locale": "en-US",
                            "system_channel_id": None, "afk_channel_id": None, "afk_timeout": 300,
                            "roles": [self._role(gid, "@everyone", EVERYONE, 0)], "emojis": [], "stickers": []}
        self.members[gid] = {}
        self.member(gid, owner)
        return gid

    def _role(self, rid, name, permissions, position, managed=False, tags=None):
        return {"id": rid, "name": name, "permissions": str(permissions), "position": position, "color": 0,
                "colors": {"primary_color": 0, "secondary_color": None, "tertiary_color": None}, "hoist": False,
                "icon": None, "unicode_emoji": None, "managed": managed, "mentionable": False, "flags": 0,
                **({"tags": tags} if tags else {})}

    def role(self, gid, name, permissions, managed_by=None):
        roles = self.guilds[gid]["roles"]
        data = self._role(snowflake(), name, permissions, len(roles), managed=managed_by is not None,
                          tags={"bot_id": managed_by["id"]} if managed_by else None)
        roles.append(data)
        return data["id"]

    def everyone(self, gid):
        return self.guilds[gid]["roles"][0]

    def member(self, gid, user, roles=(), nick=None):
        self.members[gid][user["id"]] = {"user": user, "roles": [str(r) for r in roles], "nick": nick,
                                         "joined_at": stamp(-86400), "premium_since": None, "deaf": False,
                                         "mute": False, "flags": 0, "pending": False, "avatar": None,
                                         "communication_disabled_until": None}

    def leave(self, gid, user):
        self.members[gid].pop(user["id"], None)

    def channel(self, gid, name, kind=TEXT, *, parent=None, position=0, overwrites=(), cached=True):
        """A server channel (kind: TEXT, NEWS, VOICE, STAGE, FORUM, MEDIA, CATEGORY). overwrites: (role or member
        id, allow, deny) with 0 for a role and 1 for a member as the fourth item, a role when it is left out."""
        cid = snowflake()
        data = {"id": cid, "type": kind, "guild_id": gid, "name": name, "position": position, "parent_id": parent,
                "permission_overwrites": [self._overwrite(*o) for o in overwrites], "nsfw": False, "flags": 0}
        if kind in (TEXT, NEWS):
            data.update(topic=None, last_message_id=None, rate_limit_per_user=0, default_auto_archive_duration=1440,
                        default_thread_rate_limit_per_user=0)
        elif kind in (VOICE, STAGE):
            data.update(bitrate=64000, user_limit=0, rtc_region=None, video_quality_mode=1, last_message_id=None,
                        rate_limit_per_user=0)
        elif kind in POSTS_ONLY:
            data.update(topic=None, last_message_id=None, rate_limit_per_user=0, default_auto_archive_duration=1440,
                        default_thread_rate_limit_per_user=0, available_tags=[], default_reaction_emoji=None,
                        default_sort_order=None, default_forum_layout=0)
        self.channels[cid] = data
        if not cached:
            self.uncached.add(cid)
        return cid

    @staticmethod
    def _overwrite(target, allow=0, deny=0, kind=0):
        return {"id": str(target), "type": kind, "allow": str(allow), "deny": str(deny)}

    def thread(self, parent, name, owner, kind=PUBLIC_THREAD, cached=True, archived=False):
        """A thread of a channel (a post, for a forum). cached False: one the gateway has not told her client of.
        archived: Discord leaves it out of GUILD_CREATE, which carries the active threads only, until a message in it
        brings it back (world.unarchive)."""
        tid = snowflake()
        self.channels[tid] = {"id": tid, "type": kind, "guild_id": self.channels[parent]["guild_id"],
                              "parent_id": parent, "owner_id": owner["id"], "name": name, "message_count": 1,
                              "member_count": 2, "rate_limit_per_user": 0, "flags": 0, "last_message_id": None,
                              "applied_tags": [], "total_message_sent": 1,
                              "thread_metadata": {"archived": archived, "auto_archive_duration": 1440,
                                                  "archive_timestamp": stamp(-3600), "locked": False,
                                                  "create_timestamp": stamp(-3600)}}
        if not cached or archived:
            self.uncached.add(tid)
        return tid

    def unarchive(self, tid):
        """An archived thread is active again (a message was sent in it): the THREAD_UPDATE Discord sends."""
        self.channels[tid]["thread_metadata"]["archived"] = False
        self.uncached.discard(tid)
        return copy.deepcopy(self.channels[tid])

    def thread_list_sync(self, gid, channel_ids):
        """THREAD_LIST_SYNC, which Discord sends when her bot gains access to channels: their active threads."""
        threads = [copy.deepcopy(c) for cid, c in self.channels.items()
                   if c["type"] in THREADS and c["parent_id"] in channel_ids
                   and not c["thread_metadata"]["archived"]]
        for thread in threads:
            self.uncached.discard(thread["id"])
        return {"guild_id": gid, "channel_ids": list(channel_ids), "threads": threads, "members": []}

    def overwrite(self, cid, target, allow=0, deny=0, kind=0):
        """Set one overwrite of a channel (in place of an earlier one for the same target)."""
        kept = [o for o in self.channels[cid]["permission_overwrites"] if o["id"] != str(target)]
        self.channels[cid]["permission_overwrites"] = [*kept, self._overwrite(target, allow, deny, kind)]

    def dm_channel(self, user):
        """Her DM channel with this account (Discord makes one per pair of accounts)."""
        found = next((cid for cid, c in self.channels.items()
                      if c["type"] == DM and c["recipients"][0]["id"] == user["id"]), None)
        if found:
            return found
        cid = snowflake()
        self.channels[cid] = {"id": cid, "type": DM, "last_message_id": None, "flags": 0, "recipients": [user]}
        return cid

    # ── what Discord computes ──
    def permissions(self, cid, user_id) -> int:
        """Discord's permissions of an account in a channel, as its documentation computes them: @everyone and the
        member's roles, all of them for the server's owner or an administrator, then the overwrites of the channel
        (a thread's are its parent's): @everyone's, the roles' together, the member's own. A member in a timeout
        keeps only View Channel and Read Message History. Without View Channel, none."""
        channel = self.channels[cid]
        if channel["type"] in THREADS:
            channel = self.channels[channel["parent_id"]]
        gid = channel["guild_id"]
        if self.guilds[gid]["owner_id"] == user_id:
            return ALL
        member = self.members[gid].get(user_id)
        if member is None:
            return 0
        roles = {r["id"]: int(r["permissions"]) for r in self.guilds[gid]["roles"]}
        base = roles[gid]
        for rid in member["roles"]:
            base |= roles.get(rid, 0)
        if base & ADMINISTRATOR:
            return ALL
        overwrites = {o["id"]: o for o in channel["permission_overwrites"]}
        if gid in overwrites:
            base = (base & ~int(overwrites[gid]["deny"])) | int(overwrites[gid]["allow"])
        allow = deny = 0
        for rid in member["roles"]:
            if rid in overwrites:
                allow |= int(overwrites[rid]["allow"])
                deny |= int(overwrites[rid]["deny"])
        base = (base & ~deny) | allow
        if user_id in overwrites:
            base = (base & ~int(overwrites[user_id]["deny"])) | int(overwrites[user_id]["allow"])
        until = member.get("communication_disabled_until")
        if until and datetime.datetime.fromisoformat(until) > datetime.datetime.now(datetime.timezone.utc):
            base &= VIEW_CHANNEL | READ_MESSAGE_HISTORY
        return base if base & VIEW_CHANNEL else 0

    def timeout(self, gid, user, seconds):
        """A moderator times the account out on that server for `seconds` (Discord's communication_disabled_until):
        the GUILD_MEMBER_UPDATE Discord then sends."""
        member = self.members[gid][user["id"]]
        until = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=seconds)
        member["communication_disabled_until"] = until.isoformat()
        return {**copy.deepcopy(member), "guild_id": gid}

    def may_send(self, cid, user_id) -> bool:
        need = SEND_MESSAGES_IN_THREADS if self.channels[cid]["type"] in THREADS else SEND_MESSAGES
        return bool(self.permissions(cid, user_id) & need)

    def may_answer(self, cid, user_id) -> bool:
        """The account may answer a message here. In a forum (or a media channel) every message is in one of its
        posts, which are threads: Send Messages there only lets it start a post (Discord's own page calls it Create
        Posts)."""
        if self.channels[cid]["type"] in POSTS_ONLY:
            return bool(self.permissions(cid, user_id) & SEND_MESSAGES_IN_THREADS)
        return self.may_send(cid, user_id)

    def _refusal(self, cid):
        """Discord's 403 for her message or typing in this channel, or None."""
        channel = self.channels[cid]
        if channel["type"] == DM:
            return (403, CANNOT_DM) if channel["recipients"][0]["id"] in self.closed_dms else None
        allowed = self.permissions(cid, self.me["id"])
        if not allowed & VIEW_CHANNEL:
            return 403, MISSING_ACCESS
        if not self.may_send(cid, self.me["id"]):
            return 403, MISSING_PERMISSIONS
        return None

    # ── the gateway ──
    def gateway_opened(self, ws, resume=False):
        self.gateways.append(ws)
        if ws.intents.message_content and not self.grants_content:
            ws.close_with(4014)               # Discord: "Disallowed intent(s)"
            return
        if resume and self.resumable:
            ws.push("RESUMED", {"_trace": ["[\"gateway-prd\"]"]})
            return
        if resume:
            ws.push_op(INVALID_SESSION, False)     # the session is gone: her client identifies again
            return
        ws.client._connection.guild_ready_timeout = READY_WAIT_S
        ws.push("READY", self.ready())
        for gid in self.guilds:
            ws.push("GUILD_CREATE", self.guild_create(gid))

    def drop(self, code=1006):
        """The connection closes: by Discord (1006: the network went away; 4004: the token is no longer valid), or
        4000, the code her client closes it with when Discord's heartbeat answers stop (a PC that slept)."""
        self.gateway().close_with(code)

    async def op(self, op, data=None):
        """Discord sends an opcode on the open connection (RECONNECT, or INVALID_SESSION), and discord.py has read it."""
        item = self.gateway().push_op(op, data)
        await asyncio.wait_for(item.handled.wait(), 5)

    def ready(self):
        # GATEWAY_MESSAGE_CONTENT_LIMITED: the intent is ticked for an app that is not verified (fewer than 100
        # servers), as hers is; no flag when it is not ticked
        content = (1 << 19) if self.grants_content else 0
        return {"v": 10, "user": {**self.me, "verified": True, "mfa_enabled": False, "email": None, "bot": True},
                "guilds": [{"id": gid, "unavailable": True} for gid in self.guilds], "session_id": snowflake(),
                "resume_gateway_url": "wss://gateway-us-east1-b.discord.gg",
                "application": {"id": self.application["id"], "flags": content}, "private_channels": [],
                "relationships": [], "presences": [], "guild_join_requests": [], "geo_ordered_rtc_regions": [],
                "user_settings": {}, "shard": [0, 1], "_trace": ["[\"gateway-prd\"]"]}

    def guild_create(self, gid):
        """GUILD_CREATE as a bot without the members intent gets it: every channel of the server, the active threads
        her bot may view, and of its members only her own."""
        channels = [c for cid, c in self.channels.items()
                    if c.get("guild_id") == gid and c["type"] not in THREADS and cid not in self.uncached]
        threads = [c for cid, c in self.channels.items()
                   if c.get("guild_id") == gid and c["type"] in THREADS and cid not in self.uncached
                   and self.permissions(cid, self.me["id"]) & VIEW_CHANNEL]
        mine = self.members[gid].get(self.me["id"])
        return {**self.guilds[gid], "unavailable": False, "large": False, "member_count": len(self.members[gid]),
                "joined_at": stamp(-86400), "channels": channels, "threads": threads,
                "members": [mine] if mine else [], "voice_states": [], "presences": [], "stage_instances": [],
                "guild_scheduled_events": [], "soundboard_sounds": []}

    def gateway(self):
        open_ones = [ws for ws in self.gateways if ws.open]
        assert open_ones, "her client has no open gateway connection"
        return open_ones[-1]

    def delivered(self, data, ws):
        """A message as Discord sends it over this connection. Without the Message Content Intent, a server message
        that is not hers and does not mention her account comes with no content, embeds, attachments, components or
        poll (Discord's documentation, "Message Content Intent"); so does the message it replies to. A mention of her
        bot's role is no mention of her account here: whether Discord counts it is only Discord's to show."""
        if ws.intents.message_content or not data.get("guild_id"):
            return data

        def blank(message):
            if (not message or message["author"]["id"] == self.me["id"]
                    or any(user["id"] == self.me["id"] for user in message.get("mentions", []))):
                return message
            return {**message, "content": "", "embeds": [], "attachments": [], "components": [],
                    **({"poll": None} if "poll" in message else {})}

        shown = blank(data)
        if shown.get("referenced_message"):
            shown = {**shown, "referenced_message": blank(shown["referenced_message"])}
        return shown

    async def send(self, name, data):
        """One gateway event to her client, and the service's handlers of it (on_message, ...) run to their end:
        discord.py runs each handler as a task named "discord.py: on_<event>"."""
        before = set(asyncio.all_tasks())
        ws = self.gateway()
        if name in ("MESSAGE_CREATE", "MESSAGE_UPDATE"):
            data = self.delivered(data, ws)
        item = ws.push(name, data)
        await asyncio.wait_for(item.handled.wait(), 5)
        if item.error is not None:
            raise item.error
        handlers = [task for task in asyncio.all_tasks()
                    if task not in before and task.get_name().startswith("discord.py: ")]
        if handlers:
            await asyncio.wait_for(asyncio.gather(*handlers), 10)

    # ── messages ──
    def member_of(self, gid, user_id):
        """The partial member Discord puts on a message and a mention in a server: the member without its user."""
        member = self.members[gid].get(user_id)
        return None if member is None else {k: v for k, v in member.items() if k != "user"}

    def message(self, cid, author, content="", *, mentions=(), roles=(), everyone=False, reply_to=None,
                referenced="resolved", ping=True, kind=None, webhook=False, attachments=(), embeds=(), stickers=()):
        """A MESSAGE_CREATE payload in Discord's shape. In a server it carries the author's partial member (none when
        the author is not on the server, or for a webhook), and each mention its member. reply_to: the id of the message
        it replies to; referenced "resolved" carries that message, None says it was deleted, "absent" that Discord did
        not look it up. A reply with ping (Discord's default) mentions the author of what it replies to."""
        channel = self.channels[cid]
        gid = channel.get("guild_id")
        if webhook:
            author = {"id": snowflake(), "username": author["username"], "avatar": None, "discriminator": "0000",
                      "bot": True, "global_name": None}
        mentioned = [self.users[str(u["id"])] for u in mentions]
        data = {"id": snowflake(), "channel_id": cid, "author": author, "content": content,
                "timestamp": stamp(self.seconds), "edited_timestamp": None, "tts": False, "mention_everyone": everyone, "mentions": [],
                "mention_roles": [str(r) for r in roles], "attachments": list(attachments), "embeds": list(embeds),
                "pinned": False, "type": kind if kind is not None else (REPLY if reply_to else DEFAULT), "flags": 0,
                "components": [], "nonce": None}
        self.seconds += 1
        if stickers:
            data["sticker_items"] = list(stickers)
        if webhook:
            data["webhook_id"] = author["id"]
        if reply_to is not None:
            target = self.messages[str(reply_to)]
            data["message_reference"] = {"type": 0, "message_id": target["id"], "channel_id": target["channel_id"],
                                         **({"guild_id": gid} if gid else {})}
            if referenced == "resolved":
                data["referenced_message"] = as_referenced(target)
            elif referenced is None:
                data["referenced_message"] = None
            if ping and target["author"]["id"] not in [u["id"] for u in mentioned]:
                mentioned.append(target["author"])
        if gid:
            member = None if webhook else self.member_of(gid, author["id"])
            if member is not None:
                data["member"] = member
            data["guild_id"] = gid
            for user in mentioned:
                partial = self.member_of(gid, user["id"])
                data["mentions"].append({**user, **({"member": partial} if partial else {})})
        else:
            data["mentions"] = list(mentioned)
        self.messages[data["id"]] = data
        return data

    def her_messages(self, cid=None):
        """The requests that created a message of hers (in channel cid), in order."""
        return [r for r in self.requests if r.method == "POST" and r.path.endswith("/messages") and r.made
                and (cid is None or r.path == f"/channels/{cid}/messages")]

    def posts(self, cid=None):
        """Every request that tried to create a message (in channel cid), accepted or not."""
        return [r for r in self.requests if r.method == "POST" and r.path.endswith("/messages")
                and (cid is None or r.path == f"/channels/{cid}/messages")]

    def typing(self, cid=None):
        return [r for r in self.requests if r.method == "POST" and r.path.endswith("/typing")
                and (cid is None or r.path == f"/channels/{cid}/typing")]

    def pinged(self, request) -> dict:
        """Whom Discord notifies for a message she sent, read from the JSON body discord.py built: the users, roles and
        @everyone of its text that allowed_mentions lets through, and the author of the message it replies to when
        replied_user is true (or allowed_mentions is not given at all)."""
        body = request.body
        content = body.get("content") or ""
        users = set(re.findall(r"<@!?(\d+)>", content))
        roles = set(re.findall(r"<@&(\d+)>", content))
        everyone = bool(re.search(r"@(everyone|here)", content))
        allowed = body.get("allowed_mentions")
        replied = True
        if allowed is not None:
            parse = allowed.get("parse", [])
            users = users if "users" in parse else users & {str(u) for u in allowed.get("users", [])}
            roles = roles if "roles" in parse else roles & {str(r) for r in allowed.get("roles", [])}
            everyone = everyone and "everyone" in parse
            replied = bool(allowed.get("replied_user"))
        reference = body.get("message_reference")
        if reference and replied and str(reference.get("message_id")) in self.messages:
            users.add(self.messages[str(reference["message_id"])]["author"]["id"])
        return {"users": sorted(users), "roles": sorted(roles), "everyone": everyone}

    # ── the HTTP API ──
    def fail(self, method, path, status, body=None, headers=None, times=1, after=0):
        """`times` requests of `method` to a path that matches `path` (a regular expression of the path after /api/v10)
        get this answer, whatever else would hold: the next ones, or those after the first `after` of them."""
        self.rules.append(Rule(method, re.compile(path), status, body, headers or {}, times, after))

    def rate_limit(self, path, times=1, retry_after=0.01, after=0, method="POST"):
        """Discord's 429 for `times` requests to a path: its body (retry_after in seconds) and the headers that tell
        discord.py it is Discord's and not Cloudflare's."""
        self.fail(method, path, 429, {"message": "You are being rate limited.", "retry_after": retry_after,
                                      "global": False, "code": 20028}, RATE_LIMITED_HEADERS, times, after)

    def bucket(self, method, path, limit, window_s):
        """The requests of `method` to a path that matches `path` (for each channel: its id is the major parameter)
        share a rate limit of `limit` requests within `window_s` seconds; the default is BUCKET_LIMIT in
        BUCKET_WINDOW_S. Discord says so in the X-RateLimit headers of each answer, and answers 429 past it."""
        self.bucket_rules.append((method, re.compile(path), limit, window_s))

    def _bucket(self, request):
        """(the Bucket of a request, seconds until it resets): by the request's route, its ids replaced but the
        channel's (the major parameter discord.py keys its own buckets with)."""
        parts = request.path.split("/")
        route = "/".join("{id}" if part.isdigit() else part for part in parts)
        major = parts[2] if len(parts) > 2 and parts[1] == "channels" else ""
        key = f"{request.method} {route} {major}"
        if key not in self.buckets:
            limit, window_s = next(((limit, window_s) for method, path, limit, window_s in self.bucket_rules
                                    if method == request.method and path.fullmatch(request.path)),
                                   (BUCKET_LIMIT, BUCKET_WINDOW_S))
            name = hashlib.sha1(f"{request.method} {route}".encode()).hexdigest()[:12]
            self.buckets[key] = Bucket(name, limit, window_s)
        bucket, now = self.buckets[key], asyncio.get_running_loop().time()
        if bucket.opened is None or now - bucket.opened >= bucket.window_s - CLOCK_SLACK_S:
            bucket.used, bucket.opened = 0, now
        return bucket, bucket.window_s - (now - bucket.opened)

    def answer(self, method, url, kwargs) -> FakeResponse:
        assert url.startswith(API), url
        path = url[len(API):]
        headers = dict(kwargs.get("headers") or {})
        data = kwargs.get("data")
        body = json.loads(data) if isinstance(data, str) else None
        request = Request(method, path, body, headers, at=asyncio.get_running_loop().time())
        self.requests.append(request)
        bucket, reset_after = self._bucket(request)
        status, answer, extra = self._answer(request, bucket, reset_after)
        request.status = status
        if status == 429:
            remaining, reset_after = 0, float((answer or {}).get("retry_after", reset_after))
        else:
            bucket.used += 1
            remaining = max(bucket.limit - bucket.used, 0)
        limits = {"X-RateLimit-Limit": str(bucket.limit), "X-RateLimit-Remaining": str(remaining),
                  "X-RateLimit-Reset": f"{time.time() + reset_after:.3f}", "X-RateLimit-Reset-After": f"{reset_after:.3f}",
                  "X-RateLimit-Bucket": bucket.name}
        return FakeResponse(status, answer, {**limits, **extra})

    def _answer(self, request, bucket, reset_after):
        for rule in self.rules:
            if rule.times and rule.method == request.method and rule.path.fullmatch(request.path):
                if rule.after:
                    rule.after -= 1
                    continue
                rule.times -= 1
                return rule.status, rule.body, rule.headers
        if bucket.used >= bucket.limit:
            return 429, {"message": "You are being rate limited.", "retry_after": round(reset_after, 3),
                         "global": False, "code": 0}, RATE_LIMITED_HEADERS
        if request.headers.get("Authorization") != f"Bot {self.token}":
            return 401, UNAUTHORIZED, {}
        method, path = request.method, request.path
        if (method, path) == ("GET", "/users/@me"):
            return 200, {**self.me, "verified": True, "mfa_enabled": False, "bot": True}, {}
        if (method, path) == ("GET", "/oauth2/applications/@me"):
            return 200, self.application, {}
        found = re.fullmatch(r"/users/(\d+)", path)
        if method == "GET" and found:
            user = self.users.get(found.group(1))
            return (200, user, {}) if user else (404, UNKNOWN_USER, {})
        found = re.fullmatch(r"/channels/(\d+)(/typing|/messages)?", path)
        if found and found.group(1) not in self.channels:
            return 404, UNKNOWN_CHANNEL, {}
        if found and method == "GET" and not found.group(2):
            return 200, self.channels[found.group(1)], {}
        if found and method == "POST" and found.group(2) == "/typing":
            refused = self._refusal(found.group(1))
            return (*refused, {}) if refused else (204, None, {})
        if found and method == "POST" and found.group(2) == "/messages":
            return self._create_message(found.group(1), request)
        self.unmodeled.append(f"{method} {path}")
        return 404, {"message": "404: Not Found", "code": 0}, {}

    def _create_message(self, cid, request):
        refused = self._refusal(cid)
        if refused:
            return (*refused, {})
        body = request.body or {}
        content = body.get("content") or ""
        if not content and not body.get("embeds") and not body.get("sticker_ids"):
            return 400, {"message": "Cannot send an empty message", "code": 50006}, {}
        if len(content) > 2000:
            return 400, invalid_form("content", "BASE_TYPE_MAX_LENGTH", "Must be 2000 or fewer in length."), {}
        allowed = body.get("allowed_mentions") or {}
        if len(allowed.get("users") or []) > 100:
            return 400, invalid_form("allowed_mentions.users", "BASE_TYPE_MAX_LENGTH",
                                     "Must be 100 or fewer in length."), {}
        if "users" in allowed.get("parse", []) and allowed.get("users"):
            return 400, invalid_form("allowed_mentions", "MESSAGE_ALLOWED_MENTIONS_PARSE_EXCLUSIVE",
                                     "parse:[\"users\"] and users: [ids] are mutually exclusive."), {}
        reference, target = body.get("message_reference"), None
        if reference and cid in self.channels and self.channels[cid].get("guild_id") and not (
                self.permissions(cid, self.me["id"]) & READ_MESSAGE_HISTORY):
            return 403, NO_HISTORY, {}
        if reference:
            mid = str(reference.get("message_id"))
            target = self.messages.get(mid)
            if target is None or mid in self.deleted or target["channel_id"] != cid:
                if reference.get("fail_if_not_exists", True):
                    return 400, unknown_reference(), {}
                reference, target = None, None
        channel = self.channels[cid]
        made = {"id": snowflake(), "channel_id": cid, "author": self.me, "content": content,
                "timestamp": stamp(self.seconds), "edited_timestamp": None, "tts": bool(body.get("tts")),
                "mention_everyone": False, "mentions": [self.users[u] for u in self.pinged(request)["users"]
                                                        if u in self.users],
                "mention_roles": [], "attachments": [], "embeds": [], "pinned": False,
                "type": REPLY if target else DEFAULT, "flags": int(body.get("flags") or 0), "components": [],
                "nonce": body.get("nonce")}
        self.seconds += 1
        if target is not None:
            made["message_reference"] = {"type": 0, "message_id": target["id"], "channel_id": cid,
                                         **({"guild_id": channel["guild_id"]} if channel.get("guild_id") else {})}
            made["referenced_message"] = as_referenced(target)
        if channel.get("guild_id"):
            made["guild_id"] = channel["guild_id"]
        self.messages[made["id"]] = made
        request.made = made
        if self.echo and any(ws.open for ws in self.gateways):
            echoed = dict(made)
            if channel.get("guild_id"):
                echoed["member"] = self.member_of(channel["guild_id"], self.me["id"])
            self.gateway().push("MESSAGE_CREATE", echoed)
        return 200, made, {}

    def delete(self, mid):
        """The message is deleted on Discord: what the gateway then sends."""
        self.deleted.add(str(mid))
        message = self.messages[str(mid)]
        return {"id": message["id"], "channel_id": message["channel_id"],
                **({"guild_id": message["guild_id"]} if message.get("guild_id") else {})}

    def channel_update(self, cid):
        """CHANNEL_UPDATE of a channel as it stands now."""
        return copy.deepcopy(self.channels[cid])
