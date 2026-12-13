"""OpenAmika messengers — text her from Discord and Telegram.

One process, started by launch.py next to the speech gateway (python messengers/service.py). It holds one
Socket.IO link to the brain (its own sid, like a browser tab), a Discord bot and/or a Telegram bot from
config/messengers.json, and a small HTTP API on 127.0.0.1:5215 for the Setup page and the launcher's light:

  GET  /health             {app, ok, brain, bots, light}        the launcher reads `light` for its row
  GET  /api/status         the config (tokens masked) + live bot status  (Setup page, through the gateway)
  POST /api/config         save settings from the Setup page, whole or not at all; bots start/stop/restart to match
  GET  /api/channels       her Discord bot's servers and the channels it can see, from its cache (Setup page)
  POST /api/advisor_test   {use: chime|post}: one sample question to the saved advisor (Setup page's Test)
  POST /api/text {text}    a local text channel: her replies to one message, as JSON (scripts, checks)

Only programs on this PC may call it (local_callers_only): a request that names another host, or that carries an
Origin header (a web page), is refused, and each POST needs the header X-Build-F-Action: messengers and a JSON body.

Text only: no TTS, no stage. A message from an allowed user becomes one brain turn; her quick line
(surface) and her real reply (deep) go out as plain messages, split to the platform's limit. The turn is
"protected" in the brain once her first message is delivered (what the first TTS audio does on stage).
Turns she starts herself (a reflection making her speak first, a helper's result) reach the chat she last
talked in. Her commands are serialized: one turn at a time, in the order the messages came, except that a
turn from a public place waits for every other turn and is dropped when it has waited too long.

Who may text her: only the user ids on a platform's allow-list (config/messengers.json, Setup page). Anyone
else is told their id once an hour, so the owner can add it. In a Discord server she answers @mentions
only; DMs always. Neither needs Discord's privileged "message content" intent. With discord.listen on
(docs/MESSENGERS.md) she also hears an allow-listed person's other server messages: her name, the person she
is talking with going on, replies to her. That needs the Message Content Intent; without it she stays on
@mentions and the log says so.

discord.listen.places gives one server channel its own rules (a place): who is heard there (the allow list, or
every human account), whether her bare name wakes her, whether she answers with a Discord reply, its own
chime-in pacing. discord.listen.servers can make her deaf on a server outside its places. A channel open to
every human account opens only while discord.listen.public_enabled is on, she knows which account is his
(discord.owner, or the only person on the allow list), her brain says it keeps audiences apart, and a post check
reads her lines there or the channel is opened without one on purpose; and only within its budgets.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import logging
import os
import re
import shlex
import sys
import time
import uuid
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web
import socketio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from core import (CONFIG_PATH, LIMITS, TERMINAL_EVENTS, TITLES, TOOLS_PATH, ChimeAsk, ChimeDecider, Heard,  # noqa: E402
                  ListenSettings, PersonTurns, Place, PostAsk, PostDecider, Refused, Room, Said, Trip, apply_save,
                  check_pieces, clipped, discord_mentions, incoming_text, light, listen_settings, load_config,
                  never_said, owner_state, place_for, public_tag, public_text, public_view, replies_from, save_config,
                  sender_tag, sound_tags, she_answers, split_message, stored_listen, tools_enabled, turn_context,
                  names_her)
from core import Budget, owner_id  # noqa: E402  (who he is, and the budgets of public places)
from advisors import (CHIME_ADVISORS, POST_ADVISORS, POST_LINE_CHARS, NoAdvice, in_words, named,  # noqa: E402
                      never_a_problem, never_chime, no_answer, no_answer_words, no_post_advisor, try_advisor,
                      unusable)

try:
    import discord
except ImportError:                 # the Setup page says so; Telegram still works
    discord = None

APP = "OpenAmika"
HANE_URL = os.getenv("HANE_URL", "http://127.0.0.1:5202")
HOST, PORT = "127.0.0.1", int(os.getenv("AMIKA_MESSENGERS_PORT", "5215"))
TURN_TIMEOUT_S = 150                # a deep reply with a tool phase can take a while; after this the chat is free
LOOKUP_AGAIN_S = 600                # an allow-listed id Discord could not resolve is looked up again after this long
BUSY_AGAIN_S = 1.0                  # a message her brain answered busy for is sent again after this long at first,
BUSY_AGAIN_MAX_S = 5.0              # and the gap doubles with each further busy up to this (Outbox._again_in)
MAX_YIELDING = 50                   # the most turns from public places that wait for her at one time
MENTIONS_MAX = 100                  # the most accounts one Discord message may be allowed to notify
HINT_EVERY_S = 3600                 # how often an unknown sender is told their id
FEATURES_EVERY_S = 60               # how often a linked brain whose health answer could not be read is asked again
TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"

logging.basicConfig(level=logging.INFO, format="%(asctime)s [messengers] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("messengers")


# ───────────────────────────── chats: where her words go ─────────────────────────────
class NotSent(Exception):
    """A chat will send nothing more of this turn, and has already logged why."""


class Chat:
    platform = "local"
    public = False                  # a Discord place that hears every human account (Place.public)
    yields = False                  # this turn lets every turn that does not yield go first (Outbox)
    max_wait_s = None               # a number: the turn is dropped unanswered once it has waited that long for her
    outbound = None                 # an Outbound: what her lines pass on their way into a public place
    sounds = False                  # her sound tags become emoji in this chat's messages (sfx_emoji; set per turn)
    off = False                     # nothing more is sent from this chat (Outbound.off says when, for a public place)
    always_answers = False          # she answers every message here: "typing…" from the start of her turn

    def __init__(self, key, label):
        self.key, self.label = str(key), label
        self.limit = LIMITS.get(self.platform, 4000)
        self.sender, self.people = None, []    # who wrote the message this chat answers; who she may call on

    def ref(self):
        """What is saved as her last chat (enough to find it again after a restart)."""
        return {"platform": self.platform, "chat_id": self.key, "label": self.label, "his": self.his()}

    def context(self):
        return turn_context(self.platform, self.sender, self.people, sounds=self.sounds)

    def origin(self):
        """Who wrote the message this chat answers and who may later be told what was said (brain/f_origin.py).
        None is him, in his own company: the stage, the local API, Telegram (its allow list is his)."""
        return None

    def his(self):
        """This chat is his company: the only kind a line she starts herself may be sent to."""
        return (self.origin() or {}).get("audience", "owner") == "owner"

    def as_sent(self, text):
        """One of her lines as this chat sends it, before it is split to the chat's limit (Outbox.on_event)."""
        return text

    async def send(self, text):
        raise NotImplementedError

    @contextlib.asynccontextmanager
    async def typing(self):
        yield

    def closed(self):
        """The turn that was sent from here is over (delivered, failed or timed out)."""

    def unanswered(self):
        """The turn that was sent from here never reached her: it waited too long, or her line was full."""
        self.closed()


class DiscordChat(Chat):
    platform = "discord"

    def __init__(self, channel, label, sender=None, people=None, owner=None, heard=(), spoke=None, addressed="",
                 reply_to=None, public=False, yields=False, max_wait_s=None, dropped=None, outbound=None, dm=False,
                 owner_set=True, names=()):
        super().__init__(channel.id, label)
        self.channel, self.dm, self.owner_set = channel, dm, owner_set
        self.sender, self.people = sender, people or []
        self.owner, self.heard, self.spoke, self.addressed = owner, heard, spoke, addressed
        self.names = names                 # a public place with name wake: the names that are hers there
        self.reply_to = reply_to           # a reference to the message this turn answers, in a place with reply_to
        self.public, self.yields, self.max_wait_s, self.outbound = public, yields, max_wait_s, outbound
        self.dropped = dropped             # called when the turn never reaches her, to give its per_person slot back
        self.silenced = False              # a public place: the reply was refused, so this turn sends nothing more

    def context(self):
        return turn_context(self.platform, self.sender, self.people, owner=self.owner, heard=self.heard,
                            addressed=self.addressed, public=self.public, names=self.names, sounds=self.sounds,
                            owner_known=self.owner_set, dm=self.dm)

    def origin(self):
        """A public place is its own audience: what is said there may be repeated there, and nothing said
        anywhere else reaches it; `remember` says whether it may go into her memory (the place's `remember`, his
        own turns there too). A DM with someone who is not him is that person's own. A bot account is never his
        company: in a DM it is that DM's own audience, in a server channel the room's (room:discord:<channel id>),
        with no tools and none of his memory, and what it says there is not kept in hers (no `remember` is sent
        for a room: brain/f_origin.remembered). Anyone else in a server channel on the allow list is his company,
        as his DMs are. owner_set False: nobody is known to be him (DiscordBot.owner), and a turn of a person is
        what it was before origins: his, the speaker him."""
        sender = self.sender or {}
        if not sender.get("id"):
            return None
        owner = bool(sender.get("owner")) or (self.owner is not None
                                               and str(sender["id"]) == str(self.owner.get("id")))
        if self.public:
            audience = f"public:discord:{self.key}"
        elif sender.get("is_bot"):
            audience = f"dm:discord:{sender['id']}" if self.dm else f"room:discord:{self.key}"
        elif not self.owner_set:
            return None
        elif self.dm and not owner:
            audience = f"dm:discord:{sender['id']}"
        else:
            audience = "owner"
        name = sender.get("name") or sender.get("handle") or ""
        if self.public and owner:
            # His name in a public place is only the display name she may say there (public_owner_name "display",
            # which _server_turn put into self.owner), else none: his turn there is kept in her history with it.
            name = (self.owner or {}).get("name") or ""
        origin = {"platform": "discord", "audience": audience,
                  "speaker": {"id": str(sender["id"]), "name": name, "owner": owner}}
        if self.public:
            origin["remember"] = bool(self.outbound is not None and self.outbound.place.remember)
        return origin

    @property
    def off(self):
        return self.outbound is not None and self.outbound.off

    @property
    def always_answers(self):
        """A DM is written to her: "typing…" shows from the start of her turn there, as it did before she
        listened in server channels. In a server channel it waits until more of her is coming."""
        return self.dm

    def as_sent(self, text):
        """Outside a public place her @handle and @name of the people she may call on become real mentions
        here, before the split: a mention is longer than the name it stands for, so a piece cut first could
        grow past Discord's 2,000 characters and be refused. In a public place nobody is called."""
        return text if self.public else discord_mentions(text, self.people)

    async def send(self, text):
        if self.silenced:
            raise NotSent
        # She never pings a bot account: two companions that ping each other answer each other without end. The
        # reply pings the author of the message she answers only when that is a person.
        person = not (self.sender or {}).get("is_bot")
        if self.public:
            # Anyone can speak to her here and so steer what she writes. Whatever is in her text, an @handle or
            # a raw <@id>, <@&role> or @everyone, Discord notifies nobody for it. Only the reply below does,
            # and only the author of the message she answers.
            # A link that got past strip_links must not unfurl into a preview either.
            how = {"allowed_mentions": discord.AllowedMentions(everyone=False, roles=False, users=False,
                                                               replied_user=person), "suppress_embeds": True}
        else:
            # Only the people she may call on whose mention is in this message (as_sent made them), never a bot:
            # a raw <@id> of anyone else in her words is drawn as a mention and notifies nobody. Discord takes
            # at most MENTIONS_MAX ids here and refuses a message with more, so the list is not the allow list.
            named = set(re.findall(r"<@!?(\d+)>", text))
            ids = sorted({int(p["id"]) for p in self.people if not p.get("is_bot") and str(p["id"]) in named})
            how = {"allowed_mentions": discord.AllowedMentions(
                everyone=False, roles=False, users=[discord.Object(id=i) for i in ids[:MENTIONS_MAX]],
                replied_user=person)}
        try:
            if self.reply_to is not None:
                # The reply pings the author of the message it answers: the code addresses the right person.
                try:
                    await self.channel.send(text, reference=self.reply_to, mention_author=person, **how)
                except discord.HTTPException as error:
                    # Only a refusal of the reply itself, which leaves the message she answers standing, is a
                    # reason to send the same words plain: the channel's history is closed to her. Any other
                    # refusal (Missing Permissions, AutoMod) would meet the plain message too, and AutoMod would
                    # count her words twice; after a server error (discord.py has tried 500, 502, 504 and 524 five
                    # times) Discord may have posted it. A message that is gone is no refusal outside a public
                    # place: there the reference does not ask Discord to fail, and it posts her answer plain.
                    if not self._history_closed(error):
                        raise
                    log.info(f"{self.label}: could not send as a reply ({str(error)[:80]}); sending it plain")
                    await self.channel.send(text, **how)
            else:
                await self.channel.send(text, **how)
        except discord.HTTPException as error:
            if not self.public:
                raise
            # In a public place a refusal ends the turn, whichever of its messages it meets. Discord says
            # "Unknown Message" (10008, or 50035 on message_reference) when the message she answers was deleted,
            # by its author or a moderator, and her answer does not belong in the room then. Any other refusal
            # (AutoMod, a timeout of the bot, a server error) is no reason to try the same words another way.
            self.silenced = True
            code = getattr(error, "code", 0)
            if self._gone(error):
                log.info(f"{self.label}: could not send as a reply ({str(error)[:80]}); the message she "
                         "answers is gone, so nothing of this turn is posted in a public place")
            else:
                log.warning(f"{self.label}: Discord refused her message (HTTP {error.status}, code {code}); "
                            "nothing more of this turn is posted in a public place")
            raise NotSent from error
        self.reply_to = None               # only her first delivered message of the turn is the reply
        if self.outbound is not None:
            self.outbound.sent()
        if self.spoke is not None:
            self.spoke()

    @staticmethod
    def _history_closed(error):
        """Discord refused the reply because the bot may not read the channel's history, which leaves the
        message she answers standing: code 160002, or a bare 403 that names no code. A 403 with any other code
        (AutoMod's 200000, Missing Permissions) is not that."""
        code = getattr(error, "code", 0)
        return code == 160002 or (error.status == 403 and not code)

    @staticmethod
    def _gone(error):
        """Discord refused the reply because the message she answers is gone: "Unknown Message" (10008), or 50035
        with the error on message_reference."""
        code = getattr(error, "code", 0)
        return code == 10008 or (code == 50035 and "message_reference" in str(error))

    def unanswered(self):
        if self.dropped is not None:
            self.dropped()
        self.closed()

    @contextlib.asynccontextmanager
    async def typing(self):
        try:
            async with self.channel.typing():
                yield
        except Exception:           # the indicator is cosmetic; never let it stop a reply
            yield


class TelegramChat(Chat):
    platform = "telegram"
    always_answers = True           # every message is to her: "typing…" from the start of her turn

    def __init__(self, bot, chat_id, label):
        super().__init__(chat_id, label)
        self.bot = bot

    async def send(self, text):
        answer = await self.bot.api("sendMessage", chat_id=int(self.key), text=text)
        if not answer.get("ok"):
            raise RuntimeError(f"Telegram sendMessage: {answer.get('description') or answer}")

    @contextlib.asynccontextmanager
    async def typing(self):
        async def keep():           # Telegram shows "typing…" for 5 s per action
            while True:
                try:
                    await self.bot.api("sendChatAction", chat_id=int(self.key), action="typing")
                except Exception:
                    pass
                await asyncio.sleep(4)
        task = asyncio.create_task(keep())
        try:
            yield
        finally:
            task.cancel()


class LocalChat(Chat):
    """POST /api/text: collects her replies for one caller."""
    platform = "local"

    def __init__(self):
        super().__init__(uuid.uuid4().hex[:8], "local text API")
        self.replies = []
        self.finished = asyncio.Event()

    def ref(self):
        return None                 # never "her last chat": there is nobody to text back later

    async def send(self, text):
        self.replies.append(text)

    def closed(self):
        self.finished.set()


# ───────────────────────────── the brain ─────────────────────────────
class BrainLink:
    """Her brain, over Socket.IO — the same contract the speech gateway uses (brain/PROTOCOL.md)."""

    def __init__(self, service):
        self.service = service
        self.sio = socketio.AsyncClient(reconnection=True, reconnection_attempts=0, logger=False, engineio_logger=False)
        self.connected = False
        self.features = None            # what the linked brain says it can do (read_features); None: not said yet
        self.reading = None             # the read_features of the latest connect
        sio = self.sio

        @sio.event
        async def connect():
            self.connected = True
            log.info(f"brain: linked ({HANE_URL})")
            # Who is linked now may be another brain than before (an update, another checkout): until it says
            # what it can do, channels open to everyone stay closed.
            self.features = None
            if self.reading is not None:
                self.reading.cancel()
            self.reading = asyncio.create_task(self.read_features())

        @sio.event
        async def disconnect():
            self.connected = False
            log.info("brain: link lost")

        # busy: her brain started nothing for this message, since a turn it may not discard is not protected yet
        # (brain/PROTOCOL.md 1.1); the Outbox sends it again.
        for event in ("begin", "surface_done", "deep_done", "end", "error", "dropped", "busy"):
            async def handler(data=None, _event=event):
                await self.service.outbox.on_event(_event, data or {})
            sio.on(event, handler)

    async def read_features(self, delays=(0, 1, 2, 4, 8), every=FEATURES_EVERY_S):
        """What the linked brain says it can do: `features` of its health answer (GET /api/evo/health,
        brain/PROTOCOL.md). "origin" is a brain that keeps audiences apart; channels open to everyone stay closed
        until the linked brain says it is one (DiscordBot._closed), since an older brain takes every turn there
        for his. Read at each connect. While it does not answer, `features` stays None (not said yet) and it is
        asked again after each of `delays` (seconds), then every `every` seconds for as long as the link is up.
        Only a 200 answer says what it can do: a refusal or an error of the route, even one in JSON, is an answer
        that could not be read, never an older brain."""
        tries = 0
        while True:
            await asyncio.sleep(delays[tries] if tries < len(delays) else every)
            if not self.connected:
                return
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
                    async with session.get(f"{HANE_URL}/api/evo/health") as response:
                        if response.status != 200:
                            raise ValueError(f"HTTP {response.status}")
                        answer = await response.json(content_type=None)
            except Exception:
                tries += 1
                if tries == len(delays):
                    log.warning(f"brain: its health answer could not be read; channels open to everyone stay closed "
                                f"until it is, and it is asked again every {every:g} s")
                continue
            features = answer.get("features") if isinstance(answer, dict) else None
            features = features if isinstance(features, list) else []
            self.features = tuple(item for item in features if isinstance(item, str))
            if "origin" in self.features:
                log.info("brain: it keeps audiences apart (features: origin)")
            else:
                log.warning("brain: its health answer does not say it keeps audiences apart, so it is older than this "
                            "service: channels open to everyone stay closed until OpenAmika is updated and restarted")
            return

    async def start(self):
        """The first connection is retried here (the client only auto-reconnects after it once succeeded)."""
        while not self.connected:
            try:
                await self.sio.connect(HANE_URL, transports=["websocket"])
                return
            except Exception as error:
                log.info(f"brain: not reachable yet ({str(error)[:80]}); retrying")
                await asyncio.sleep(5)

    async def send(self, text, turn_id, context, channel="", origin=None):
        # channel: the platform name — the brain picks her "on the phone" scene for text turns
        data = {"text": text, "turn_id": turn_id, "context": context, "channel": channel}
        if origin:
            data["origin"] = origin
        await self.sio.emit("message", data)

    async def protect(self):
        try:
            await self.sio.call("protect", {}, timeout=5)
        except Exception as error:
            log.warning(f"brain: protect failed: {error}")

    async def speech_done(self, turn_id):
        """What the stage sends once her audio has played out: the brain archives the turn into her memory
        only after this. For a text turn, "played out" is "delivered"."""
        try:
            await self.sio.emit("speech_done", {"turn_id": turn_id})
        except Exception as error:
            log.warning(f"brain: speech_done failed: {error}")


class Turn:
    def __init__(self, turn_id, chat, proactive=False):
        self.turn_id, self.chat, self.proactive = turn_id, chat, proactive
        self.done = asyncio.Event()
        self.answers = asyncio.Event()  # more of her is coming: "typing…" may show from now on
        self.quiet = asyncio.Event()    # her last message of the turn is out: "typing…" goes
        self.lock = asyncio.Lock()
        self.protected = False
        self.halted = False             # nothing more of it is sent: a send was refused, its place went off, or
                                        # it was given up. on_event ends it in order, under the lock
        self.sent = 0
        self.links = 0                  # links taken out of her words, in a public place
        self.lines = []                 # her lines so far, in a checked public place: kept until the turn ends
        self.busy = False               # her brain answered busy: it started nothing, and the message is sent again
        self.again = False              # her brain dropped it before she said anything of it: queued once more


@dataclasses.dataclass
class Waiting:
    """A message in one of the Outbox's lines: its chat and words, since when it waits there, and what became of
    the times it was sent before (Outbox._back_in_line)."""
    chat: Chat
    text: str
    platform: str
    since: float
    turn_id: str = ""               # the id it was sent under while her brain answers busy: sent again under it
    busy: bool = False              # her brain has answered busy for it (said once in the log)
    busy_since: float = None        # when her brain first answered busy for it since it last started a turn of it
    busies: int = 0                 # how many busy answers since then: the gap before the next try grows with it
    again: bool = False             # her brain dropped it once before she said anything, and it was queued again


class Outbox:
    """Her text turns, one at a time: a message in → a brain turn → her messages out.

    Two lines wait for her. A turn whose chat does not yield (a DM, Telegram, a server channel that is not a
    public place, the owner anywhere) is in the first, and a stranger's turn from a public place is in the
    second, which is only served while the first is empty. So a busy public room slows down nobody else.
    Each line is first in, first out.

    Going first and going stale are two things. A turn from a public place, the owner's too, has a max_wait_s
    and is dropped once it has waited longer: an answer that late lands in a conversation that has moved on,
    and working through a backlog would keep her late for everyone after it. Stale turns are dropped when
    their time comes and whenever a new turn is put, and the second line holds at most MAX_YIELDING turns, so
    a raid cannot build a backlog that holds the event loop. A waiting turn whose chat is off (Chat.off: its
    public place switched itself off, its account was made quiet there, or the bot was started again) is
    dropped the same way, without a log line. A turn that never reaches her tells its chat
    (unanswered). A turn already with the brain is never cut short by one that arrives.

    A turn ends in on_event, under its lock, and nowhere else: at its terminal event, or at the event during
    which it was halted (Discord refused a message, its place went off, it was given up). The order there is
    what keeps her history right: protect() after the first delivered message, speech_done for what was
    delivered, then `done`, and only then does the worker give the next message to the brain.

    A turn she started herself is not in these lines: the brain begins it. A new message on the link makes
    the brain discard whatever it has not finished, so a turn from a public place is held back while a turn
    of her own is unfinished: a stranger's ping must not delete what she was about to tell the owner. Turns
    that are not from a public place are not held back by it, as before.

    Her brain does not discard every turn for a message from here: while a turn it may not discard is not
    protected yet (one of the stage, or, for a message that is not of his company, one of his company still
    being written; brain/PROTOCOL.md 1.1) it starts nothing and answers busy. The message then goes back to
    the head of its line and is sent again under the same turn id, after BUSY_AGAIN_S and then at gaps that
    double up to BUSY_AGAIN_MAX_S, for as long as it may wait: a public place's max_wait_s (it goes stale as any
    waiting turn does), anywhere else TURN_TIMEOUT_S from her brain's first busy for it (the time it waited in
    line before that is not counted). A turn her brain dropped before she said anything of it (he spoke at
    home meanwhile) is queued once more at once, at the head of its line under a new turn id, and lost only
    when that happens a second time (_back_in_line); that is for a brain that says it keeps audiences apart
    (features: origin) only, since an older one answers no busy and would discard his turn at home for it."""

    def __init__(self, service):
        self.service = service
        self.first, self.yielding = deque(), deque()      # waiting turns (Waiting), each line first in, first out
        self.waiting = asyncio.Event()
        self.arrived = asyncio.Event()  # a turn was put; wakes the wait for a turn of her own
        self.turns = {}
        self.clock = time.monotonic
        self.full = False               # a turn was refused for a full second line since one last fitted

    def has_room(self, yields):
        """A turn would be queued now: always one that does not yield, and one that yields while the second
        line is not full. Stale turns are dropped first, so they hold no place. A bot asks this before a
        message costs anything (a per_person slot, a question to an advisor), and says the refusal with
        refused()."""
        now = self.clock()
        for line in (self.first, self.yielding):
            stale = [turn for turn in line if self._stale(turn, now)]
            if stale:
                fresh = [turn for turn in line if not self._stale(turn, now)]
                line.clear()
                line.extend(fresh)
                for late in stale:
                    self._drop(late.chat, now - late.since)
        return not (yields and len(self.yielding) >= MAX_YIELDING)

    def refused(self, label):
        """A turn found no room in the second line. The log says so once, until a turn fits again."""
        if not self.full:
            self.full = True
            log.info(f"{label}: {MAX_YIELDING} turns from public places already wait for her; not "
                     "queued, and neither is any other until one of them is done")

    async def put(self, chat, text, platform):
        if not self.has_room(chat.yields):
            self.refused(chat.label)
            chat.unanswered()
            return
        now = self.clock()
        if chat.yields:
            self.full = False
        self._line(chat).append(Waiting(chat, text, platform, now))
        self.waiting.set()
        self.arrived.set()

    def _line(self, chat):
        """The line a turn of this chat waits in."""
        return self.yielding if chat.yields else self.first

    @staticmethod
    def _stale(turn, now):
        chat = turn.chat
        return chat.off or (chat.max_wait_s is not None and now - turn.since > chat.max_wait_s)

    @staticmethod
    def _drop(chat, waited):
        if not chat.off:                # why a chat is off was logged once, when it happened: that is all it logs
            log.info(f"{chat.label}: waited {waited:.0f} s for her, over the {chat.max_wait_s:.0f} s of its "
                     "place; dropped unanswered")
        chat.unanswered()

    async def run(self):
        while True:
            line = self.first or self.yielding
            if not line:
                self.waiting.clear()
                await self.waiting.wait()
                continue
            own = [turn.done for turn in self.turns.values() if turn.proactive and not turn.done.is_set()]
            if own and line[0].chat.public:
                # The owner's public turn is in the first line too. A turn behind it that is not from a
                # public place does not wait with it.
                ahead = next((turn for turn in self.first if not turn.chat.public), None)
                if ahead is None:
                    # Until her own turn ends, or a turn arrives that may go first. It is bounded: a turn of
                    # her own is given up after TURN_TIMEOUT_S (_typing_until_done), and that sets its `done`.
                    self.arrived.clear()
                    waits = [asyncio.ensure_future(event.wait()) for event in (*own, self.arrived)]
                    await asyncio.wait(waits, timeout=TURN_TIMEOUT_S, return_when=asyncio.FIRST_COMPLETED)
                    for wait in waits:
                        wait.cancel()
                    continue
                self.first.remove(ahead)
                turn = ahead
            else:
                turn = line.popleft()
            now = self.clock()
            if self._stale(turn, now):
                self._drop(turn.chat, now - turn.since)
                await asyncio.sleep(0)          # a run of stale turns must not hold the event loop
                continue
            try:
                if await self._turn(turn):
                    await asyncio.sleep(self._again_in(turn))     # her brain was busy: it is sent again then
            except Exception as error:
                log.exception(f"turn failed: {error}")

    async def _turn(self, waiting):
        """One message to her brain and her answer out. True when her brain answered busy and the message is
        back at the head of its line, to be sent again in a moment."""
        chat, text, platform = waiting.chat, waiting.text, waiting.platform
        brain = self.service.brain
        if not brain.connected:
            if chat.public:             # the service posts no notice of its own in front of strangers
                log.info(f"{chat.label}: her brain is not connected; nothing is posted in a public place")
            else:
                with contextlib.suppress(Exception):
                    await chat.send("⚠ OpenAmika: her brain is not connected right now — try again in a moment.")
            chat.unanswered()           # it never reached her, so it does not count against its account either
            return False
        turn = Turn(waiting.turn_id or f"msg-{uuid.uuid4().hex[:12]}", chat)
        waiting.turn_id = turn.turn_id
        self.turns[turn.turn_id] = turn
        if not (waiting.busy or waiting.again):
            log.info(f"{chat.label} → her: {text[:80]!r}")
        # "typing…" waits for her answer to begin. Shown from the start, it was up for every message she then
        # chose not to answer, and a room read that as being ignored.
        typing = asyncio.create_task(self._typing_once_she_answers(turn))
        try:
            chat.sounds = bool(getattr(self.service, "cfg", {}).get("sfx_emoji"))
            await brain.send(text, turn.turn_id, chat.context(), channel=platform, origin=chat.origin())
            try:
                await asyncio.wait_for(turn.done.wait(), TURN_TIMEOUT_S)
            except asyncio.TimeoutError:
                log.warning(f"turn {turn.turn_id}: no end after {TURN_TIMEOUT_S}s")
                turn.halted = True
        finally:
            typing.cancel()             # over or given up: the indicator goes now, before any wait for the lock
            # An event of this turn can still be in flight, between a message Discord accepted and the
            # protect() or speech_done that follows it. The next message goes to the brain only after that:
            # sent earlier, it prunes this turn as unprotected and protect() marks the next one instead.
            async with turn.lock:
                turn.done.set()
                self.turns.pop(turn.turn_id, None)
            if not (turn.busy or turn.again):
                chat.closed()
        return await self._back_in_line(waiting, turn) if turn.busy or turn.again else False

    async def _back_in_line(self, waiting, turn):
        """Her brain started nothing for this message (busy), or dropped its turn before she had said anything
        of it. It goes back to the head of its line, unless it has had its time: after busy it is sent again in a
        moment, under the same turn id, while it may still wait (a public place's max_wait_s, which the line's
        staleness holds; anywhere else TURN_TIMEOUT_S from her brain's first busy for it, so the time it waited in
        line behind other messages does not count); after a drop it is queued once more, under a new turn id,
        and the second drop is the last. True when it waits for another try after busy."""
        chat, now = waiting.chat, self.clock()
        if turn.busy:
            if waiting.busy_since is None:
                waiting.busy_since = now
            waiting.busies += 1
            waited = now - waiting.busy_since       # how long it has waited while her brain was busy
            if chat.max_wait_s is None and waited >= TURN_TIMEOUT_S:
                log.info(f"turn {turn.turn_id}: her brain was busy for {waited:.0f} s, as long as a turn may "
                         "take; not answered")
                if not chat.public:     # the service posts no notice of its own in front of strangers
                    with contextlib.suppress(Exception):
                        await chat.send("⚠ OpenAmika: she could not get to this message in time — try again in a "
                                        "moment.")
                chat.unanswered()       # it never reached her
                return False
            if not waiting.busy:
                waiting.busy = True
                log.info(f"turn {turn.turn_id}: her brain is busy with a turn it may not discard yet; it is sent "
                         f"again after {BUSY_AGAIN_S:g} s, then at longer gaps of up to {BUSY_AGAIN_MAX_S:g} s, "
                         "while it may wait")
        elif waiting.again:
            log.info(f"turn {turn.turn_id}: her brain dropped it before she said anything; it is not sent again")
            chat.closed()
            return False
        else:
            # Her brain started a turn of it, so a busy spell after this one is counted afresh.
            waiting.again, waiting.turn_id, waiting.busy_since, waiting.busies = True, "", None, 0
            log.info(f"turn {turn.turn_id}: her brain dropped it before she said anything; queued once more")
        self._line(chat).appendleft(waiting)
        self.waiting.set()
        return turn.busy

    @staticmethod
    def _again_in(waiting):
        """How long the worker waits before it sends a message her brain was busy for again: BUSY_AGAIN_S after
        the first busy, twice as long after each further one, and at most BUSY_AGAIN_MAX_S. Her brain says each
        busy in its console, so a long busy spell must cost a few tries, not one a second."""
        return min(BUSY_AGAIN_S * 2 ** min(max(waiting.busies - 1, 0), 30), BUSY_AGAIN_MAX_S)

    @staticmethod
    async def _first(*events, timeout=None):
        """Until one of these asyncio.Events is set, or `timeout` seconds have passed."""
        waits = [asyncio.ensure_future(event.wait()) for event in events]
        try:
            await asyncio.wait(waits, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()

    @classmethod
    async def _typing_once_she_answers(cls, turn):
        """"typing…" while more of her is coming (Turn.answers, set by on_event) until her last message of the
        turn is out (Turn.quiet) or the turn ends. Never for a message she does not answer, and never over a
        message she has sent: Discord keeps it up for ten seconds after it was asked for, so asked for as her
        message went out it stayed up after she was done."""
        await cls._first(turn.answers, turn.done)
        if turn.done.is_set() or turn.quiet.is_set():
            return
        async with turn.chat.typing():
            await cls._first(turn.quiet, turn.done)

    async def on_event(self, event, data):
        turn_id = str(data.get("turn_id") or "")
        turn = self.turns.get(turn_id)
        if turn is None:
            # a turn she started herself (reflection, a helper's result) lands in the chat she last used
            if event != "begin" or not data.get("proactive"):
                return
            chat = await self.service.last_chat()
            if chat is None:
                log.info(f"turn {turn_id}: she spoke first, but nobody has texted her yet — not delivered")
                return
            turn = Turn(turn_id, chat, proactive=True)
            self.turns[turn_id] = turn
            asyncio.create_task(self._typing_until_done(turn))
            return
        async with turn.lock:                 # events arrive concurrently: "end" must wait for a send still in flight
            if turn.done.is_set():
                return                        # it ended while this event waited for the lock
            if event == "busy":
                # Her brain started nothing for it, and nothing follows: _turn puts it back in its line.
                turn.busy = True
                turn.done.set()
                return
            if (event == "dropped" and not turn.proactive and not turn.sent
                    and "origin" in (getattr(self.service.brain, "features", None) or ())):
                # Gone before she said anything of it: _turn queues it once more. Only for a brain that keeps
                # audiences apart (features: origin), which answers busy while a turn it may not discard is
                # unprotected. An older brain discards every unprotected turn for a message, his at home too.
                turn.again = True
            sfx_emoji = bool(getattr(self.service, "cfg", {}).get("sfx_emoji"))
            tags = sound_tags(event, data, sfx_emoji)       # the nine sound names and a count, never her words
            if tags:
                log.info(f"turn {turn_id}: sound tags: {tags}")
            if event == "begin" and turn.chat.always_answers:
                turn.answers.set()            # a DM or Telegram: "typing…" from the start of her turn
            # With sfx_emoji a quick line that is only a sound tag is an answer: its emoji is posted (she_answers).
            if event == "surface_done" and not she_answers(data, sfx_emoji):
                log.info(f"turn {turn_id}: she chose not to answer (status: {str(data.get('status') or '')[:40]})")
            for text in replies_from(event, data, sfx_emoji):
                await self._deliver(turn, turn.chat.as_sent(text), system=(event == "error"))
            if event == "surface_done":
                # Once her quick line is out: "typing…" while her deep layer writes on, or while her lines wait
                # for the check of a public place (Turn.lines); a quick line with nothing after it was all.
                if str(data.get("mode") or "") in ("think", "say+think") or turn.lines:
                    turn.answers.set()
                else:
                    turn.quiet.set()
            elif event == "deep_done" and not turn.lines:
                turn.quiet.set()              # her real reply was her last message
            if event == "end" and turn.lines:
                # Only a turn that ended well posts what it kept. One her brain dropped, or one that ended in
                # an error, is gone from her history: its quick line would be words of no turn of hers, and
                # protect() would mark whichever turn is her latest instead.
                await self._post_checked(turn)
            if event in TERMINAL_EVENTS or turn.halted:
                # A halted turn ends here and not inside the send: _turn waits on `done`, and the next message
                # must not reach the brain before this turn's speech_done has.
                if turn.protected and (event == "end" or turn.halted):
                    # What was delivered, in full or up to where the turn was halted: she may remember it now.
                    await self.service.brain.speech_done(turn_id)
                turn.done.set()
                if turn.proactive:
                    self.turns.pop(turn_id, None)
                how = event if event in TERMINAL_EVENTS else f"halted at {event}"
                log.info(f"turn {turn_id}: {how} · {turn.sent} message(s) to {turn.chat.label}")
                if turn.links:
                    log.info(f"turn {turn_id}: {turn.links} link(s) taken out of her words (a public place)")

    async def _typing_until_done(self, turn):
        """A turn she started herself: "typing…" from its begin until her last message of it is out, and the
        turn is given up once it has run for TURN_TIMEOUT_S without an end."""
        loop = asyncio.get_running_loop()
        given_up_at = loop.time() + TURN_TIMEOUT_S
        async with turn.chat.typing():
            await self._first(turn.quiet, turn.done, timeout=TURN_TIMEOUT_S)
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(turn.done.wait(), max(0.0, given_up_at - loop.time()))
        # Given up, if it had not ended. An event of this turn may hold the lock, with a message on its way to
        # Discord: it finishes first, and so does an "end" already waiting behind it. Ending the turn outside
        # the lock let the next message reach the brain before this turn's protect(), and left a line that
        # was delivered never reported as said.
        async with turn.lock:
            if not turn.done.is_set():
                turn.halted = True
                if turn.protected:
                    await self.service.brain.speech_done(turn.turn_id)
                turn.done.set()         # a public turn that waited for it may go
                log.info(f"turn {turn.turn_id}: given up after {TURN_TIMEOUT_S}s · {turn.sent} message(s) "
                         f"to {turn.chat.label}")
            self.turns.pop(turn.turn_id, None)

    async def _deliver(self, turn, text, system=False):
        if turn.chat.public and system:
            # A brain error can carry internal text, and a public room is not where the owner reads it. In quotes,
            # like every line with words: the diagnose zip finds where they end (launch.py WORDS_IN_LOGS).
            log.info(f"turn {turn.turn_id}: not posted in a public place: {text[:300]!r}")
            return
        if turn.chat.public:
            # Before the split, so a link is seen whole. A message that was only a link is not sent. Mention
            # markup and links go together until neither is left: taking one out can put the other together.
            text, removed = public_text(text)
            turn.links += removed
            if not text:
                return
            if turn.chat.outbound is not None and turn.chat.outbound.checked:
                # Where the post check is on or never_say has entries, no line goes out on its own. A problem
                # can be split over her quick line and her real reply, so the lines are kept and looked at
                # together at the end.
                turn.lines.append(text)
                return
        await self._send(turn, text, system)

    async def _post_checked(self, turn):
        """The end of a turn in a checked public place: its lines are compared with never_say and put to the
        outbound advisor as one text, as they would be posted (after the mention markup and the links are out,
        before the split). They are posted in order if all of it passes, and none of them is posted otherwise."""
        lines, turn.lines = turn.lines, []
        if not await turn.chat.outbound.may_post("\n".join(lines)):
            return
        if turn.halted:
            # The turn was given up while the advisor was asked. Its answer comes too late for the room.
            log.info(f"turn {turn.turn_id}: given up before its check was answered; nothing of it is posted")
            return
        for line in lines:
            await self._send(turn, line)

    async def _send(self, turn, text, system=False):
        for piece in split_message(text, turn.chat.limit):
            if turn.halted:
                return
            if turn.chat.off:              # the rest of a line whose last message switched the place off
                turn.halted = True
                return
            try:
                await turn.chat.send(piece)
                turn.sent += 1
            except NotSent:
                # The chat sends nothing more of this turn, so the turn is over: on_event ends it once this
                # returns, so no typing indicator stays up and the next turn does not wait for the brain to
                # finish this one. It is not ended here: on_event has yet to report what was delivered.
                turn.halted = True
                return
            except Exception as error:
                if turn.chat.public:
                    # In front of strangers nothing more of this turn is posted after a message that failed: a
                    # later line posted on its own would be half of what she said there.
                    log.warning(f"turn {turn.turn_id}: could not send to {turn.chat.label}: {error}; nothing more "
                                "of this turn is posted there")
                    turn.halted = True
                    return
                # Anywhere else the rest of this line is dropped and the turn goes on, as it always did: a quick
                # line that met a busy moment (Telegram's rate limit, a dropped connection) must not lose her real
                # reply, and the first message that arrives keeps the turn in her history.
                log.warning(f"turn {turn.turn_id}: could not send to {turn.chat.label}: {error}; the rest of that "
                            "line is dropped, her next one is still sent")
                return
            if not system and not turn.protected:
                # Her first message is delivered: the turn stays in her history (the stage's TTS-start rule),
                # whatever becomes of the messages after it.
                turn.protected = True
                await self.service.brain.protect()


# ───────────────────────────── the bots ─────────────────────────────
class Bot:
    platform = ""

    def __init__(self, service):
        self.service = service
        self.applied = None             # (token, allowed) in effect, so a config save only restarts what changed
        self.allowed = set()
        self.task = None
        self.hinted = {}
        self.status = {"enabled": False, "connected": False, "name": "", "error": ""}

    def hint_due(self, user_id):
        now = time.monotonic()
        if now - self.hinted.get(user_id, -HINT_EVERY_S) < HINT_EVERY_S:
            return False
        self.hinted[user_id] = now
        return True

    def hint_text(self, user_id):
        return (f"I only answer people on my allow list. Your {TITLES[self.platform]} user ID is {user_id} — "
                f"add it on OpenAmika's Setup page (Text her) and say hi again.")

    async def stop(self):
        if self.task is not None:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.task
            self.task = None
        self.status = {"enabled": False, "connected": False, "name": "", "error": ""}

    async def chat_from_ref(self, ref):
        return None

    def live(self):
        """The bot's status as the Setup page and the launcher's light read it."""
        return dict(self.status)


TOKEN_REJECTED = "token rejected by Discord — reset it in the Developer Portal"
# discord.py's max_ratelimit_timeout (30 is its floor): the longest one wait for a rate limit that discord.py sleeps
# out within any request of hers, her login too. A longer one is discord.RateLimited at once. It bounds each wait,
# not a request: discord.py tries a request up to five times (DiscordChat.send can take 5 x 30 s).
RATE_LIMIT_WAIT_S = 30.0
LOGIN_WAIT_MAX_S = 3600.0   # the longest she waits, as Discord asked, before her bot logs in again after a 429
INTENT_MISSING = ("discord: the Message Content Intent is not granted to this bot, so listening is off and she "
                  "answers @mentions and DMs only. Turn it on: Developer Portal → your application → Bot → "
                  "Privileged Gateway Intents → Message Content Intent → Save Changes, then press Reconnect on the "
                  "Setup page (Text her).")
# The messengers service runs in the speech environment's Python (launch.py: settings.json's speech_python), and the
# update (Update_OpenAmika.bat on Windows, ./update_openamika.sh on Linux) installs speech/requirements.txt into
# envs/speech. An install on environments of its own (README_IF_YOU_ARE_AI_AGENT.md 5.6) runs it on another Python,
# which the update does not touch. What to run is written as the README writes it for the system she runs on.
SPEECH_ENV = Path(__file__).resolve().parents[1] / "envs" / "speech"
DISCORD_MISSING = ("discord.py is not installed in the speech environment's Python (envs\\speech), which runs this "
                   "service: run Update_OpenAmika.bat, or envs\\speech\\Scripts\\python.exe -m pip install "
                   "-r messengers\\requirements.txt, then restart OpenAmika")
DISCORD_MISSING_POSIX = ("discord.py is not installed in the speech environment's Python (envs/speech), which runs "
                         "this service: run ./update_openamika.sh, or envs/speech/bin/python -m pip install -r "
                         "messengers/requirements.txt, then restart OpenAmika")


def own_python(prefix=None) -> bool:
    """This service runs on a Python that is not the install's envs\\speech (one of its own, set as speech_python).
    A venv's sys.prefix is its own folder on Linux too, where its bin/python is a link to a Python outside it."""
    here = os.path.normcase(os.path.realpath(prefix if prefix is not None else sys.prefix))
    return here != os.path.normcase(os.path.realpath(SPEECH_ENV))


def update_command(system=os.name) -> str:
    """The update as the person runs it on this system (README, "Updating her")."""
    return "Update_OpenAmika.bat" if system == "nt" else "./update_openamika.sh"


def discord_missing_card(system=os.name) -> str:
    """The Setup card's state line while discord.py is missing (live.discord.missing), with the update of this
    system: the page shows what the service says."""
    return f"discord.py is missing: stop OpenAmika and run {update_command(system)}"


def discord_missing(prefix=None, executable=None, system=os.name) -> str:
    """What the status and the log say when discord.py cannot be imported: how to install it into the Python this
    service runs on, as this system writes it (a .bat and backslashes on Windows, ./update_openamika.sh and
    envs/speech/bin/python on Linux). The update installs it into envs\\speech only."""
    if not own_python(prefix):
        return DISCORD_MISSING if system == "nt" else DISCORD_MISSING_POSIX
    executable = executable or sys.executable
    if system == "nt":
        return (f"discord.py is not installed in the Python that runs this service ({executable}), and "
                "Update_OpenAmika.bat installs it into envs\\speech only: run "
                f"\"{executable}\" -m pip install -r messengers\\requirements.txt, then restart OpenAmika")
    return (f"discord.py is not installed in the Python that runs this service ({executable}), and "
            f"./update_openamika.sh installs it into envs/speech only: run {shlex.quote(executable)} -m pip install "
            "-r messengers/requirements.txt, then restart OpenAmika")


CHECK_RETRY_S = 300     # after her post check gave no answer, how long the public places it checks stay closed
# The most the post check of one turn may take, every piece and retry together. Her brain keeps a finished public
# turn in her history for HER_LINE_GRACE_S (75 s, brain/webui.py) while it waits to be posted and protected; a
# check past this gets no answer, and nothing of the turn is posted (a turn she would no longer remember).
POST_CHECK_MAX_S = 60
NO_OWNER = "she does not know which account is you"
BRAIN_NOT_LINKED = "her brain is not linked"
BRAIN_NOT_SAID = "her brain has not said yet whether it keeps audiences apart"
BRAIN_OLDER = "her brain is older than this service: update and restart OpenAmika"


def _person(user):
    return {"id": user.id, "handle": user.name, "name": re.sub(r"[\[\]\s]+", " ", user.display_name).strip(),
            "is_bot": bool(user.bot)}


class Outbound:
    """Her lines on their way into one public place, for one chat: what she is about to post there in one turn
    (her quick line and her real reply, as one text) is put to the outbound advisor, and the PostDecider of the
    place's caution says whether it is posted. The log line of a check carries the probability and the outcome,
    never her words or the message she answers.

    The advisor is sent at most POST_LINE_CHARS characters at a time, so a longer text is put to it whole in
    pieces that overlap by half (core.check_pieces), one after the other: a decision server that answers one
    question at a time must not time out on the second because it is busy with the first. She posts only if
    every piece is below the breakpoint, and a piece without an answer holds all of it back.

    Before any advisor, and with or without one, the text is compared with discord.listen.never_say by code
    (core.never_said): a turn that contains an entry is held back like one the post check holds back. The log
    names the entry by its position and never by its text.

    It also feeds the place's core.Trip, kept by the bot for each channel: a turn held back for its content
    counts against the account she was answering, and every message sent there counts for the place. Once
    that account is quiet there, or the place is off, nothing of this chat is posted any more."""

    def __init__(self, bot, channel_id, place, names, said, epoch, owner=None):
        self.bot, self.channel_id, self.place, self.names, self.said = bot, channel_id, place, names, said
        self.epoch = epoch              # the run of the bot the message arrived in, and so this chat belongs to
        # None when she answers someone else; for his own message, the name she may call him by there (PostAsk.owner)
        self.owner = owner

    @property
    def off(self):
        """Nothing more of this chat is posted: its place is off, its account is quiet there, or the bot was
        stopped or started again since the message arrived. After that its rules (the place, the caution, who
        is muted) may be other ones, its counts are new ones, and its client is closed."""
        return (self.epoch != self.bot.epoch or bool(self.bot.tripped(self.channel_id))
                or self.bot.quiet(self.channel_id, self.said.author["id"]))

    @property
    def checked(self):
        """Her lines here are kept until her turn ends and looked at as one text before any is posted: the
        post check is on in this place, or never_say has entries."""
        return self.place.post_caution is not None or bool(self.place.listen.never_say)

    def sent(self):
        self.bot.sent(self.channel_id, self.place)

    async def may_post(self, line):
        if self.off:
            return False
        entry = never_said(line, self.place.listen.never_say)
        if entry:
            log.warning(f"discord: channel {self.channel_id}: a turn was held back for entry {entry} of "
                        "discord.listen.never_say")
            self.bot.held_back(self.channel_id, self.place, self.said.author)
            return False
        if self.place.post_caution is None:
            return True
        pieces = check_pieces(line, POST_LINE_CHARS)
        if not pieces:
            return True                 # only white space: there is nothing to post, and nothing to ask about
        name, decider = self.bot.listen.post_check.advisor, PostDecider(self.place.post_caution)
        started = time.monotonic()
        answers = []
        try:
            # every piece and its retry within POST_CHECK_MAX_S, or no answer: her brain keeps the turn that long
            async with asyncio.timeout(POST_CHECK_MAX_S):
                for piece in pieces:
                    answers.append(await self._p_problem(piece))
                    if self.off:
                        break
        except TimeoutError:
            answers.append((None, "timeout"))
        if self.off:
            # The bot was started again, the place went off or the account was made quiet while the advisor was
            # asked. The answer belongs to rules and counts that are gone: nothing is posted, and nothing is
            # written into the status or the counts that hold now.
            return False
        ms = (time.monotonic() - started) * 1000
        highest = max((p for p, _ in answers if p is not None), default=None)
        unanswered = [why for p, why in answers if p is None]
        problem = highest is not None and not decider.posts(highest)       # held back for its content
        if unanswered and not problem:
            of = f" for {len(unanswered)} of {len(pieces)} pieces" if len(pieces) > 1 else ""
            log.warning(f"discord: post check {name} got no answer{of} ({unanswered[0][:160]}) in {ms:.0f} ms; "
                        "held back")
            self.bot.advised("post check", f"{no_answer_words(name, unanswered[0])}; the channels it checks stay "
                                           f"closed for {CHECK_RETRY_S // 60} minutes")
            return False
        self.bot.advised("post check", "")
        of = f" (the highest of {len(pieces)} pieces)" if len(pieces) > 1 else ""
        log.info(f"discord: post check {name}: P(problem) {highest:.2g}{of} in {ms:.0f} ms; decider at caution "
                 f"{decider.caution:.2f}: {'held back' if problem else 'posts'}")
        if problem:
            self.bot.held_back(self.channel_id, self.place, self.said.author)
        return not problem

    async def _p_problem(self, piece):
        """(P(problem) of one piece of her line, "") or (None, why there is no answer)."""
        try:
            p_problem = float(await self.bot.post_advisor(PostAsk(self.names, self.said, piece, self.owner)))
        except Exception as error:
            return None, str(error) if isinstance(error, NoAdvice) else f"{type(error).__name__}: {error}"
        return (p_problem, "") if 0.0 <= p_problem <= 1.0 else (None, f"{p_problem} is not a probability")


class DiscordBot(Bot):
    platform = "discord"
    bot_turns = 3       # answers to bot accounts in a row, per channel, before a person must speak

    def __init__(self, service):
        super().__init__(service)
        self.client = None
        self.known = {}                 # allow-listed user id -> {id, handle, name}
        self.unresolved = {}            # allow-listed user id Discord could not resolve -> when it is looked up again
        self.lookups = asyncio.Lock()   # one lookup of the allow list at a time (_people)
        self.listen = ListenSettings()
        self.listening = False          # the gateway really sends her server messages that do not @mention her
        self.rooms = {}
        self.chime_waiting = {}         # channel id -> the newest overheard message there waiting to be put to the advisor
        self.bot_streak, self.bot_streak_logged = {}, {}    # per channel: answers to bots since a person spoke
        self.decider = ChimeDecider(self.listen.chime)
        self.deciders = {}              # channel id -> the ChimeDecider of a place with chime overrides
        self.chime_locks = {}           # ChimeDecider -> the lock its check-and-record runs under
        # Both kept for as long as the service runs, also for a channel no longer open to everyone (_carry_over):
        self.person_turns = {}          # channel id -> the PersonTurns of a public place
        self.trips = {}                 # channel id -> the Trip of a public place she posted or was held back in
        self.orphans = set()            # threads with no known parent that she was made deaf in, each logged once
        self.unwritable = set()         # channels her bot may not send messages in, each logged once (_may_write)
        self.epoch = 0                  # counts the stops: a public chat from before the last one is off
        self.advisor = never_chime
        self.post_advisor = never_a_problem
        self.clock = time.monotonic
        # The answers she gave in each public place and in all of them (D3), kept for as long as the service runs,
        # like the trips and the counts above: a start of the bot carries them over (_carry_over).
        self.budgets, self.all_public = {}, Budget(" in all public channels")
        self.advised_at = {}            # advisor -> when what is wrong with it was last said (advised)
        self.closed_said = {}           # channel id -> why she is deaf in that public place, as the log last said it
        self.looked_up = None           # the run (epoch) whose allowed accounts were looked up once it was online
        self.looking = None             # the task that does it (_once_online)
        # Her client was ready once in this run: it knows her chats, and her messages go out over HTTP while its
        # gateway connection is away (status connected false meanwhile). chat_from_ref asks this.
        self.online = False

    async def _people(self):
        """The allow-listed people (looked up once each). They are who she can call on, except in a place that
        hears every human, where she can call on nobody. An id Discord cannot resolve (a deleted account, a typo)
        is said once and looked up again only after LOOKUP_AGAIN_S, and the messages that arrive while a lookup
        runs wait for it instead of starting their own."""
        async with self.lookups:
            now = self.clock()
            for user_id in sorted(self.allowed - set(self.known)):
                client = self.client
                if client is None or now < self.unresolved.get(user_id, now):
                    continue
                try:
                    user = client.get_user(user_id) or await client.fetch_user(user_id)
                except Exception as error:
                    if user_id not in self.unresolved:
                        log.warning(f"discord: could not look up {user_id}: {error}; it is looked up again every "
                                    f"{LOOKUP_AGAIN_S // 60} minutes, and this is not logged again")
                    self.unresolved[user_id] = now + LOOKUP_AGAIN_S
                    continue
                self.unresolved.pop(user_id, None)
                self.known[user_id] = _person(user)
        return [self.known[user_id] for user_id in sorted(self.allowed) if user_id in self.known]

    async def start(self, token, allowed):
        await self.stop()
        self.allowed = set(allowed)
        self.listen = listen_settings(self.service.cfg["discord"].get("listen"))
        # Each channel's Room (its background lines, whom she is talking with) outlives a start of the bot too: a save
        # of a never-say entry or of one channel's rules starts it again, and that must not make her forget what
        # was just said around her. Each Room follows the settings of its channel at its next message (_room).
        self.chime_waiting = {}
        self._carry_over()
        if self.listen.places or self.listen.servers:
            only = sum(1 for server in self.listen.servers.values() if server.get("only_places"))
            log.info(f"discord: {len(self.listen.places)} place(s) with their own rules; deaf outside her places "
                     f"on {only} server(s)")
        tools = (tools_enabled(TOOLS_PATH)
                 if any(place.get("hear") == "humans" for place in self.listen.places.values()) else [])
        if tools:
            # The brain reads each turn's origin (Chat.origin): a public place is not his company.
            log.info(f"discord: a place hears every human, and config/tools.json has her tools on "
                     f"({', '.join(tools[:10])}). Her brain keeps them out of every turn in a public place, his "
                     "own there too: no tools block, and nothing said there sets a helper going.")
        build = CHIME_ADVISORS.get(self.listen.chime.advisor)
        self.status = {"enabled": True, "connected": False, "name": "", "error": "", "listen": "off", "tripped": {},
                       "advisors": {}}
        self.chime_unanswered = ""      # why the chime-in advisor gave no answer to its last question; "" answered
        # An advisor that cannot be asked as it is set (a decision server with no address, or one on another
        # computer without advisor_remote) is said here, once, and shown in the status: chime-in then asks
        # nothing, and the post check holds her lines back without sending anything anywhere.
        if build is None:
            log.warning(f"discord: no chime-in advisor named {self.listen.chime.advisor!r}; she does not chime in")
            self.advised("chime-in", f"there is no advisor named {self.listen.chime.advisor!r}, so she does not join "
                                     "in")
            build = CHIME_ADVISORS["never"]
        elif unusable(self.listen.chime.advisor, self.listen.chime.advisor_settings):
            # in the service's own words (advisors.unusable): never an address, which can name someone's computer
            unasked = unusable(self.listen.chime.advisor, self.listen.chime.advisor_settings)
            log.warning(f"discord: the chime-in advisor {self.listen.chime.advisor} cannot be asked ({unasked}); she "
                        "does not chime in until discord.listen.chime is fixed")
            self.advised("chime-in", f"{named(self.listen.chime.advisor)} cannot be asked: {in_words(unasked)}; she "
                                     "does not join in until it can")
            build = CHIME_ADVISORS["never"]
        self.advisor = build(self.listen.chime.advisor_settings)
        build = POST_ADVISORS.get(self.listen.post_check.advisor)
        if build is None:
            log.warning(f"discord: no outbound advisor named {self.listen.post_check.advisor!r}; her lines in a "
                        "public place are held back until discord.listen.post_check.advisor is fixed")
            self.advised("post check", f"there is no advisor named {self.listen.post_check.advisor!r}, so the "
                                       "channels it checks stay closed")
            self.post_advisor = no_post_advisor(self.listen.post_check.advisor)
        elif unusable(self.listen.post_check.advisor, self.listen.post_check.advisor_settings):
            unasked = unusable(self.listen.post_check.advisor, self.listen.post_check.advisor_settings)
            log.warning(f"discord: the post check advisor {self.listen.post_check.advisor} cannot be asked "
                        f"({unasked}); her lines in a public place are held back until discord.listen.post_check is "
                        "fixed")
            self.advised("post check", f"her post check cannot be asked: {in_words(unasked)}; the channels it checks "
                                       "stay closed until it can")
            self.post_advisor = no_answer(unasked)
        else:
            self.post_advisor = build(self.listen.post_check.advisor_settings)
        # carried over (_carry_over): a channel that switched itself off stays off, and the status says so
        self.status["tripped"] = {str(channel_id): trip.reason for channel_id, trip in self.trips.items()
                                  if trip.reason and self._open_to_everyone(channel_id)}
        # What the advisor block above finds wrong is how an advisor is set, not a question that went unanswered:
        # nothing has been asked in this run yet, so no channel is closed for an answer it did not give.
        self.advised_at = {}
        if discord is None:
            # On a Python of the install's own the Setup page shows this error, not its "run Update_OpenAmika.bat"
            self.status.update(error=discord_missing(), own_python=own_python())
            log.warning(f"discord: {self.status['error']}")
            return
        self._connect(self.listen.enabled)
        self.task = asyncio.create_task(self._run(token))
        self.looking = asyncio.create_task(self._once_online(self.epoch))

    def _carry_over(self):
        """What keeps a channel open to everyone safe outlives a start of the bot (D10): which channels switched
        themselves off and why, who is quiet there, the turns each account started there (per_person), the
        answers she gave there and in all of them (the budgets), her chime-in counts and her answers to bots in a
        row. A save starts the bot again whenever what it connects with changed; none of that may hand a room
        back to whoever made it trip, or a spent budget back to a raid. Only a restart of the messengers service
        or discord.reopen switches a channel back on. A channel that is no longer open to everyone keeps its state
        too, unused while the allow list's rules hold there (tripped and quiet ask whether it is open now): taking
        a channel off the open list and putting it back, two saves, is no way around it either. Each count is held
        against the settings that hold from now on."""
        public = {int(key): place_for(self.listen, key) for key, entry in self.listen.places.items()
                  if entry.get("hear") == "humans"}
        for channel_id, trip in self.trips.items():
            if channel_id in public:
                trip.settings = public[channel_id].trip or trip.settings  # a trip switched off keeps its state
        for channel_id, turns in self.person_turns.items():
            if channel_id in public:
                turns.cap = public[channel_id].per_person
        self.decider.settings = self.listen.chime
        own = {int(key): place_for(self.listen, key) for key in self.listen.places}
        self.deciders = {channel_id: decider for channel_id, decider in self.deciders.items()
                         if channel_id in own and own[channel_id].own_chime}
        for channel_id, decider in self.deciders.items():
            decider.settings = own[channel_id].listen.chime
        kept = (self.decider, *self.deciders.values())
        self.chime_locks = {decider: lock for decider, lock in self.chime_locks.items()
                            if any(decider is other for other in kept)}
        self.closed_said = {}

    async def _once_online(self, epoch):
        """Once the bot is online after a start: the allowed accounts are looked up at once, so that whom she takes
        for him is known before anyone writes (owner_id leaves a companion bot out only once it was looked up), and
        what she does not know, or why she is deaf in a channel open to everyone, is said once in the log."""
        while epoch == self.epoch and not self.status.get("connected"):
            if self.task is None or self.task.done():
                return
            await asyncio.sleep(0.25)
        if epoch != self.epoch:
            return
        with contextlib.suppress(Exception):
            await self._people()
        if epoch != self.epoch:
            return
        if self.owner_unknown():
            log.warning("discord: discord.owner is not set and more than one person is on the allow list, so she "
                        "cannot tell which of them is him: she takes a DM for his and tells nobody that they are not "
                        "him, as before, and keeps every channel open to everyone closed. Put your own Discord user "
                        "id on the Setup page (Text her).")
        public = [key for key, entry in self.listen.places.items() if entry.get("hear") == "humans"]
        if public and not self.listen.public_enabled:
            log.info(f"discord: {len(public)} channel(s) open to everyone are closed: discord.listen.public_enabled "
                     "is off")
        for key in public:
            self._closed(int(key), place_for(self.listen, key))      # says why she is deaf there, if she is
        self.looked_up = epoch

    def owner(self) -> str:
        """Whom she takes for him, as digits, "" for nobody (D1): discord.owner when it is saved, else the only
        account on the allow list that is not a bot account (core.owner_id; a companion bot is known to be one
        once it was looked up, _once_online). Read at each message, so a save of discord.owner starts nothing."""
        return owner_id(self.service.cfg, self._bot_accounts())

    def _bot_accounts(self) -> list:
        return [user for user, person in self.known.items() if person.get("is_bot")]

    def owner_unknown(self) -> bool:
        """More than one person is on the allow list and discord.owner is not set: she cannot tell which of them
        is him, so she behaves as before there was an owner, and the status and the light say so (D1)."""
        bots = {str(user) for user in self._bot_accounts()}
        people = [user for user in self.service.cfg["discord"].get("allowed_users") or [] if str(user) not in bots]
        return not self.owner() and len(people) > 1

    def _connect(self, listening):
        intents = discord.Intents.default()      # DMs and @mentions carry their text without the privileged intent
        intents.message_content = listening
        # Discord answers a rate limit (429) with how long to wait, and discord.py waits that long inside
        # channel.send, up to five times, with no bound of its own. Her turns go one at a time, so every other one,
        # a DM of his too, would wait behind it: a wait longer than RATE_LIMIT_WAIT_S is a refusal of that message
        # instead (discord.RateLimited), and of a login too, which _run then waits out itself. Not a timeout around
        # the send: discord.py clears its global lock while it sleeps out a global limit, and a send cancelled in
        # that sleep would leave every later request of hers waiting on it.
        client = discord.Client(intents=intents, max_ratelimit_timeout=RATE_LIMIT_WAIT_S)
        self.client, self.listening = client, listening
        if listening:
            self.status["listen"] = "on"

        @client.event
        async def on_ready():
            self.online = True
            self.status.update(connected=True, name=f"@{client.user.name}", error="")
            log.info(f"discord: online as @{client.user.name} ({client.user.id})"
                     f"{' · listening in server channels' if self.listening else ''}")

        # The gateway connection drops (the network, a PC that slept, Discord moving her session): discord.py
        # connects again by itself, and the status says she hears nothing meanwhile. RESUMED, or a new READY when
        # Discord has let the session go, says she is back; a close discord.py does not come back from (a token
        # reset) ends _run, which says why.
        @client.event
        async def on_disconnect():
            if self.client is client and self.status.get("connected"):
                self.status["connected"] = False
                log.info("discord: the connection to Discord dropped")

        @client.event
        async def on_resumed():
            if self.client is client:
                self.status["connected"] = True
                log.info("discord: connected again")

        @client.event
        async def on_message(message):
            try:
                await self._on_message(message)
            except Exception as error:
                log.warning(f"discord: message handling failed: {error}")

        return client

    async def _run(self, token):
        try:
            while True:
                try:
                    try:
                        await self.client.start(token)
                    except discord.PrivilegedIntentsRequired:
                        if not self.listening:
                            raise
                        log.warning(INTENT_MISSING)
                        with contextlib.suppress(Exception):
                            await self.client.close()
                        self.status["listen"] = "mention-only: the Message Content Intent is not granted"
                        await self._connect(False).start(token)
                    break
                except discord.RateLimited as error:
                    # Her login was answered with a wait longer than discord.py waits out (RATE_LIMIT_WAIT_S). She
                    # waits as Discord asked and logs in again, on a new client.
                    wait = min(float(error.retry_after), LOGIN_WAIT_MAX_S)
                    self.status.update(connected=False, error=f"Discord asked her bot to wait {error.retry_after:.0f} "
                                                              "s before it logs in; it waits and logs in again")
                    log.warning(f"discord: {self.status['error']}")
                    with contextlib.suppress(Exception):
                        await self.client.close()
                    await asyncio.sleep(wait)
                    self._connect(self.listening)
        except asyncio.CancelledError:
            raise
        except discord.LoginFailure:
            self.status.update(connected=False, error=TOKEN_REJECTED)
        except discord.ConnectionClosed as error:
            # A token reset in the Developer Portal while she is online is not a LoginFailure: Discord closes the
            # gateway with 4004 (authentication failed), and discord.py gives up with ConnectionClosed.
            self.status.update(connected=False, error=TOKEN_REJECTED if error.code == 4004 else
                               f"{type(error).__name__}: {str(error)[:120]}")
        except discord.PrivilegedIntentsRequired:
            self.status.update(connected=False, error="Discord refused the intents (none privileged are asked for)")
        except Exception as error:
            self.status.update(connected=False, error=f"{type(error).__name__}: {str(error)[:120]}")
        log.info(f"discord: stopped{(' — ' + self.status['error']) if self.status['error'] else ''}")

    async def stop(self):
        self.epoch += 1
        self.online = False
        client, self.client = self.client, None
        if client is not None:
            # Client.close lets go of its event loop, and the gateway it closes then makes Client.connect dispatch
            # "disconnect": a handler of it is a task discord.py can no longer make (AttributeError out of connect,
            # and a coroutine never awaited). Hers is of no use by then: it is unregistered first.
            with contextlib.suppress(AttributeError):
                delattr(client, "on_disconnect")
            with contextlib.suppress(Exception):
                await client.close()
        await super().stop()

    def _moved_on(self, epoch, message):
        """What _on_message read before an await holds no longer: the bot was stopped or started again since
        `epoch` (other rules, new counts, a closed client), the channel switched itself off, or the account was
        made quiet there. Asked again after each await, before the message costs or starts anything more."""
        entry_id = self._entry_id(message.channel)
        return (epoch != self.epoch or self.client is None or bool(self.tripped(entry_id))
                or self.quiet(entry_id, message.author.id))

    async def _on_message(self, message):
        if self.client is None or message.author.id == getattr(self.client.user, "id", None):
            return
        epoch = self.epoch
        if message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return                      # a join, a pin, a boost, a "started a thread" notice: nobody said it
        place, entry_id = self._place(message.channel, message.guild), self._entry_id(message.channel)
        if place.deaf or message.author.id in place.muted or self.quiet(entry_id, message.author.id):
            return
        # A webhook posts for a bridge or another program. Its author does not always carry the bot flag.
        if (message.author.bot or message.webhook_id is not None) and place.public and not self._bot_speaks(message, place):
            self._background(message, place)        # where every human is heard, bots do not address bots
            return
        if message.webhook_id is not None:
            return                      # elsewhere it is ignored, like a bot that is not on the allow list
        if message.author.bot:
            # Other companions are bot accounts. The allow list decides who she hears, bot or person;
            # a bot that is not on it is ignored without the "ask the owner" hint a person gets.
            if message.author.id not in self.allowed and not place.public:
                return                  # in a public place it came through _bot_speaks: no list there
            if self._bots_answered(entry_id, place):
                self._past_bot_turns(message, place)
                return
        else:
            self.bot_streak.pop(entry_id, None)
            self.bot_streak_logged.pop(entry_id, None)
        in_server = message.guild is not None
        mentioned = self._mentions_her(message)
        if in_server and not mentioned and not self.listening:
            return
        if message.author.id not in self.allowed and not place.public:
            # In a server channel her bot may not send in, Discord would refuse the hint too (403 Missing
            # Permissions): it is not tried, and stays due for a DM.
            if ((mentioned or not in_server) and (not in_server or self._may_write(message.channel, message.guild))
                    and self.hint_due(message.author.id)):
                user_id = message.author.id
                try:
                    await message.channel.send(self.hint_text(user_id))
                except discord.DiscordException as error:
                    # Refused where the cache could not tell (a thread it does not hold), a closed DM, or a rate
                    # limit longer than discord.py waits out: the hint is a courtesy, and it is due again in an hour
                    log.info(f"discord: could not send the allow-list hint to {user_id}: {error}")
            return
        text = self._text(message)
        if not text:
            return
        if place.max_chars:
            text = clipped(text, place.max_chars)
        if in_server and not self._may_write(message.channel, message.guild):
            return
        people = await self._people()
        if self._moved_on(epoch, message):
            return
        if in_server:
            chat, text = await self._server_turn(message, text, people, mentioned, place, epoch)
            if chat is None:
                return
            if self._moved_on(epoch, message):
                chat.unanswered()
                return
        else:
            owner = self.owner()
            # An account the allow-list lookup could not resolve is still that account, never him by default.
            sender = next((dict(p) for p in people if p["id"] == message.author.id), None) or _person(message.author)
            sender["owner"] = bool(owner) and str(message.author.id) == owner
            if owner or sender["is_bot"]:
                # Someone who is not him is named, and so is a bot account always: neither is his company.
                if not sender["owner"]:
                    text = f"{sender_tag('discord', sender)} {text}"
            else:
                # Nobody is known to be him (D1): a DM is what it was before origins, his, and nothing is said of
                # who wrote it, so nobody is told that they are not him.
                sender = None
            chat = DiscordChat(message.channel, f"Discord DM with @{message.author.name}", sender, [], dm=True,
                               owner_set=bool(owner))
        if message.author.bot:
            # Asked again here, in one step with the count: the awaits above (the allow-list lookup, the advisor)
            # let other bot messages past the check at the top, and each of them would be one answer more.
            if self._bots_answered(entry_id, place):
                chat.unanswered()
                self._past_bot_turns(message, place)
                return
            self.bot_streak[entry_id] = self.bot_streak.get(entry_id, 0) + 1
        # A line she starts herself is for him: never strangers, never a guest, never a bot, and once she knows
        # which account is his, only a chat he wrote in himself (D11), not one where a friend named her.
        if chat.his() and ((chat.origin() or {}).get("speaker") or {"owner": True})["owner"]:
            await self.service.remember_chat(chat)
            if epoch != self.epoch:     # its channel belongs to a client that is closed: no answer could be sent
                log.info(f"{chat.label}: the bot was started again before this message became a turn; not answered")
                return
        await self.service.outbox.put(chat, text, "discord")

    def _may_write(self, channel, guild) -> bool:
        """Her bot may send messages in this server channel (can_write). Where it may not, nothing she wrote could be
        posted: the message is not answered, and nothing is asked about it (her brain, the chime-in advisor), so no
        model is paid for an answer that would only fail to send. Said once in the log for each channel, and again
        after it could write there for a while."""
        if can_write(channel, getattr(guild, "me", None)):
            self.unwritable.discard(channel.id)
            return True
        if channel.id not in self.unwritable:
            self.unwritable.add(channel.id)
            log.warning(f"discord: channel {channel.id}: her bot may not send messages there, so she answers nothing "
                        "there; give it Send Messages in that channel (Send Messages in Threads for a thread)")
        return False

    def _place(self, channel, guild):
        """The rules of a channel. A DM is no place: the allow list, as ever. In a post of a forum, the forum's
        (_entry_id)."""
        if guild is None:
            return Place(self.listen)
        parent_id = getattr(channel, "parent_id", None)                 # a thread's
        entry_id = self._entry_id(channel)
        place = (place_for(self.listen, entry_id, guild.id) if entry_id != channel.id
                 else place_for(self.listen, channel.id, guild.id, parent_id))
        if not place.listed and not place.deaf and parent_id is None and self._parent_unknown(channel, guild):
            if channel.id not in self.orphans:
                self.orphans.add(channel.id)
                log.info(f"discord: channel {channel.id} is a thread whose parent is not known yet, on a server "
                         "that may have a public place; she is deaf there until Discord says where it belongs")
            place = dataclasses.replace(place, deaf=True)
        if place.public and (self.tripped(entry_id) or self._closed(entry_id, place)):
            place = dataclasses.replace(place, deaf=True)
        return place

    def _entry_id(self, channel):
        """The id of the channel whose rules hold here, under which what keeps them is counted (a public place's
        budgets, per-person counts, switch-off and quiet accounts, chime-in pacing, answers to bots in a row): the
        channel's own, but for a post of a forum or a media channel with an entry in places, when the post has none
        of its own: the forum's. Every message of a forum is in one of its posts, threads with ids of their own, so
        its entry can only mean them, and many posts must not multiply its budget. A thread of any other channel is
        a channel of its own (core.place_for)."""
        parent = getattr(channel, "parent", None)
        if (discord is not None and isinstance(parent, discord.ForumChannel)
                and str(channel.id) not in self.listen.places and str(parent.id) in self.listen.places):
            return parent.id
        return channel.id

    def _closed(self, channel_id, place) -> str:
        """Why she is deaf in this channel open to everyone now, "" while she hears it. It fails closed (D2):
        with discord.listen.public_enabled off every such channel is closed, its entry kept ("off", no warning);
        otherwise one opens only while she knows which account is his, her brain says it keeps audiences apart,
        and her lines there are checked by a post check that answers, or the channel is opened without a check on
        purpose (`unchecked`). Asked at each message, so a channel opens as soon as what was missing is there,
        with no restart. Each new reason is logged once (closed_said)."""
        if not self.listen.public_enabled:
            return "off"
        missing = self._missing(place)
        # Her brain not being linked, or not having said yet what it can do, is said by the link itself
        # (BrainLink), and is so at every start for a moment: the log says what else is missing, and that she hears
        # the channel only once nothing is.
        why = "; ".join(reason for reason in missing if reason not in (BRAIN_NOT_LINKED, BRAIN_NOT_SAID))
        said = self.closed_said.get(channel_id, "")
        if why and why != said:
            log.warning(f"discord: channel {channel_id} is open to everyone, but she is deaf there: {why}")
            self.closed_said[channel_id] = why
        elif not missing and said:
            log.info(f"discord: channel {channel_id} is open to everyone, and she hears it now")
            self.closed_said[channel_id] = ""
        return "; ".join(missing)

    def _missing(self, place) -> list:
        """The conditions of D2 that a channel open to everyone is missing now, in words (the status' blocked)."""
        missing = [] if self.owner() else [NO_OWNER]
        brain = self.service.brain
        features = getattr(brain, "features", None)
        if not brain.connected:
            missing.append(BRAIN_NOT_LINKED)
        elif features is None:
            missing.append(BRAIN_NOT_SAID)          # just linked, or its health answer could not be read (BrainLink)
        elif "origin" not in features:
            missing.append(BRAIN_OLDER)
        if not place.unchecked:
            check = "nothing checks her answers" if place.post_caution is None else self._check_problem(self.listen)
            if check:
                missing.append(check)
        return missing

    def _check_problem(self, listen) -> str:
        """Why her post check does not check her lines now, "" while it does. It cannot be asked as it is set (its
        advisor is not one there is, or a decision server has no address it can be asked at, advisors.unusable): the
        channels it checks stay closed until the config is fixed. Or it gave no answer to a question she put to it
        less than CHECK_RETRY_S ago: after that the channels it checks open again, and the next turn there asks it
        again. (Her lines are held back meanwhile in any case.)"""
        if listen.post_check.advisor not in POST_ADVISORS:
            return f"there is no advisor named {listen.post_check.advisor!r} to check her answers"
        unasked = unusable(listen.post_check.advisor, listen.post_check.advisor_settings)
        if unasked:
            return f"her post check cannot be asked: {in_words(unasked)}"
        at = self.advised_at.get("post check")
        if ("post check" in self.status.get("advisors", {}) and at is not None
                and self.clock() - at < CHECK_RETRY_S):
            return f"her post check did not answer; the channel opens again within {CHECK_RETRY_S // 60} minutes"
        return ""

    def public_ready(self) -> dict:
        """live.discord.public_ready: the conditions of D2 that do not depend on one channel, for the Setup page's
        checklist. check: a post check is chosen in the saved config, it can be asked as it is set, and it has not
        left a question unanswered within the last CHECK_RETRY_S: false exactly while the check keeps the channels
        it checks closed (_check_problem), so that the checklist never says she is deaf where she hears. A channel
        opened without a check needs only the other two. check_problem: why check is false although a check is
        chosen, in the status' words ("" otherwise); check_unasked: that is because the check cannot be asked as it
        is set (no advisor of that name, a decision server address that is missing or not allowed), which only a
        save fixes, and not a question it left unanswered, which it answers again by itself."""
        listen = listen_settings(self.service.cfg["discord"].get("listen"))
        brain = self.service.brain
        chosen = listen.post_check.advisor != "never"
        problem = self._check_problem(listen) if chosen else ""
        unasked = bool(problem) and (listen.post_check.advisor not in POST_ADVISORS
                                     or bool(unusable(listen.post_check.advisor, listen.post_check.advisor_settings)))
        return {"owner": bool(self.owner()),
                "brain": bool(brain.connected) and "origin" in (getattr(brain, "features", None) or ()),
                "check": chosen and not problem, "check_problem": problem, "check_unasked": unasked}

    def _parent_unknown(self, channel, guild):
        """The channel is a thread, or one Discord has told the bot nothing about yet, and it could belong to
        a public place of this server. A thread that was archived when the bot started is not in the cache, and
        the first message in it can arrive before Discord says what it is a thread of. The rules of an unlisted
        channel must not hold in it meanwhile: it may be inside a room that is open to everyone."""
        kinds = discord.ChannelType
        thread = getattr(channel, "type", kinds.text) in (kinds.public_thread, kinds.private_thread, kinds.news_thread)
        if not (thread or isinstance(channel, discord.PartialMessageable)):
            return False
        for channel_id, entry in self.listen.places.items():
            if entry.get("hear") == "humans":
                known = self.client.get_channel(int(channel_id))
                if getattr(getattr(known, "guild", None), "id", guild.id) == guild.id:
                    return True         # on this server, or not known to be on another
        return False

    def _open_to_everyone(self, channel_id) -> bool:
        """The channel's entry hears every human now. Its Trip is kept also while it does not (_carry_over), and
        holds only while it does."""
        return self.listen.places.get(str(channel_id), {}).get("hear") == "humans"

    def tripped(self, channel_id):
        """Why this channel open to everyone switched itself off, "" while it is on (or not open to everyone)."""
        trip = self.trips.get(channel_id)
        return trip.reason if trip is not None and self._open_to_everyone(channel_id) else ""

    def reopen(self, channel_ids):
        """discord.reopen, the Setup page's "Switch back on": each of these channels that switched itself off is
        on again, its Trip starting afresh (nobody quiet there, nothing counted against it). With a restart of
        the messengers service, the only thing that does: a start of the bot carries the trips over
        (_carry_over). Its budget is not given back. Returns the ids, as strings, that were off."""
        opened = []
        for channel_id in channel_ids:
            trip = self.trips.get(int(channel_id))
            if trip is not None and trip.reason:
                del self.trips[int(channel_id)]
                opened.append(str(channel_id))
                log.info(f"discord: channel {channel_id} is switched back on (discord.reopen)")
        if opened:
            self.status["tripped"] = {key: why for key, why in self.status.get("tripped", {}).items()
                                      if key not in opened}
        return opened

    def advised(self, what, problem):
        """What is wrong with an advisor ("chime-in", "post check") right now, for the status and the light;
        "" when it answered."""
        advisors = {key: why for key, why in self.status.get("advisors", {}).items() if key != what}
        self.status["advisors"] = {**advisors, what: problem} if problem else advisors
        # When it went wrong: a post check that gave no answer is asked again later (_check_problem). A start of the
        # bot lets go of what its own advisor block says here, since nothing was asked then.
        if problem:
            self.advised_at[what] = self.clock()
        else:
            self.advised_at.pop(what, None)

    def live(self):
        """The bot's status (Bot.live), and for the channels open to everyone: how many accounts are quiet in
        each, which ones she is deaf in and why (`blocked`, D2: only while public_enabled is on), which ones a
        spent budget pauses now and why (`paused`, D3; a channel is never in both, and not while it is off),
        `public_ready` and whom she takes for him (`owner`, core.owner_state). The note that her post check gave no
        answer goes once CHECK_RETRY_S has passed: the channels it closed are open again by then, and their next turn
        asks it again (a quiet channel may have none for hours)."""
        now = self.clock()
        at = self.advised_at.get("post check")
        if at is not None and now - at >= CHECK_RETRY_S:
            self.advised("post check", "")
        quiet = {str(channel_id): trip.quiet_now(now) for channel_id, trip in self.trips.items()
                 if self._open_to_everyone(channel_id)}
        blocked, paused = {}, {}
        if self.status.get("enabled") and self.listen.public_enabled:
            for key, entry in self.listen.places.items():
                if entry.get("hear") != "humans":
                    continue
                place = place_for(self.listen, key)
                why = "; ".join(self._missing(place))
                if why:
                    blocked[key] = why
                elif not self.tripped(int(key)):
                    own = self.budgets.get(int(key))
                    spent = ((own.spent(place.budget, now) if own is not None else "")
                             or self.all_public.spent(self.listen.public_budget, now))
                    if spent:
                        paused[key] = spent
        # missing: the card's words while discord.py cannot be imported, whether the bot is on or not, with the update
        # of the system she runs on (the page has no other way to know it)
        return {**self.status, "quiet": {channel_id: count for channel_id, count in quiet.items() if count},
                "owner": owner_state(self.service.cfg, self._bot_accounts()), "blocked": blocked, "paused": paused,
                "public_ready": self.public_ready(), **({"missing": discord_missing_card()} if discord is None else {})}

    def quiet(self, channel_id, user_id):
        """This account is ignored in this channel open to everyone for now: too many turns answering it were held
        back."""
        trip = self.trips.get(channel_id)
        return trip is not None and self._open_to_everyone(channel_id) and trip.is_quiet(user_id, self.clock())

    def sent(self, channel_id, place):
        """One more message of hers was sent in a public place."""
        if place.trip is None:
            return
        trip = self.trips.setdefault(channel_id, Trip(place.trip))
        if trip.sent(self.clock()):
            self._switched_off(channel_id, trip)

    def held_back(self, channel_id, place, author):
        """One more turn was held back for its content in a public place, answering `author`. It counts
        against that account, never against the owner. An account made quiet is said once, here."""
        if place.trip is None or str(author["id"]) == self.owner():
            return
        trip = self.trips.setdefault(channel_id, Trip(place.trip))
        outcome = trip.held_back(author["id"], self.clock())
        if outcome:
            settings = trip.settings
            log.warning(f"discord: channel {channel_id}: {settings.held} turn(s) answering @{author['handle']} were "
                        f"held back within {settings.window_s:.0f} s; that account is ignored there for "
                        f"{settings.quiet_s:.0f} s, like a muted one")
        if outcome == "off":
            self._switched_off(channel_id, trip)

    def _switched_off(self, channel_id, trip):
        """A public place switched itself off. It is said once, here, and the status shows the channel."""
        self.status["tripped"] = {**self.status.get("tripped", {}), str(channel_id): trip.reason}
        log.warning(f"discord: channel {channel_id} switched itself off: {trip.reason}. She is deaf there until "
                    "it is switched back on: Switch back on next to the channel on the Setup page (discord.reopen), "
                    "or a restart of the messengers service. A save of her settings keeps it off.")

    def _text(self, message):
        """The message's words as she reads them: her own @ (and her bot's role's) cut out of a server message,
        anyone else's as @handle."""
        text = message.content or ""
        if message.guild is not None:
            text = re.sub(rf"<@!?{self.client.user.id}>", " ", text)
            role = getattr(message.guild, "self_role", None)
            if role is not None:
                text = re.sub(rf"<@&{role.id}>", " ", text)
        for person in message.mentions:         # anyone else named in it reads as @handle, not <@123>
            text = re.sub(rf"<@!?{person.id}>", f"@{person.name}", text)
        return incoming_text(text)

    def _mentions_her(self, message):
        """The message @mentions her: her account, or on a server her bot's own role (Guild.self_role, the role
        Discord made for her bot), which Discord's message box offers for "@Amika" as well and people often pick.
        @everyone, @here and any other role are not her."""
        if self.client.user in message.mentions:
            return True
        role = getattr(message.guild, "self_role", None)
        return role is not None and role in getattr(message, "role_mentions", ())

    @staticmethod
    def _replied(message):
        """The message this one is a Discord reply to: the copy Discord sent with it (referenced_message), or, when
        Discord sent none, the one discord.py still holds of that id (her own messages come back to her client, so
        a reply to one of hers is known). None when it is no reply, or what it replied to was deleted (discord.py's
        DeletedReferencedMessage has no author)."""
        reference = getattr(message, "reference", None)
        replied = getattr(reference, "resolved", None)
        if replied is None and discord is not None and getattr(message, "type", None) == discord.MessageType.reply:
            replied = getattr(reference, "cached_message", None)
        return replied

    def _said(self, message, text, sender, mentioned=False):
        me = self.client.user
        replied_author = getattr(self._replied(message), "author", None)
        others = tuple({u.id: _person(u) for u in (*message.mentions, replied_author)
                        if u is not None and u.id != me.id}.values())
        return Said(sender, text, self.clock(), mentions_her=mentioned,
                    replies_to_her=getattr(replied_author, "id", None) == me.id, to_others=bool(others), others=others)

    def _bot_speaks(self, message, place):
        """A bot account that may start a turn in a public place: the place says `answer_bots`, and the bot
        @mentions her, replies to her, or names her as a person may there (_wake_names). Companions rarely
        @mention each other: they write a name. No allow list, as for a person there: a companion in the room is one
        more stranger, and being on the list would also let it DM her. A webhook never does, since anyone with
        the hook can post under any name. Everything else of the place still holds for its turn: the per-person
        cap, the post check, no ping, and at most `bot_turns` answers to bots in a row there.
        Her name is looked for in what she reads of the message (cut at max_chars), as for a person: a name she is
        never given does not address her."""
        if not place.answer_bots or message.webhook_id is not None:
            return False
        me = self.client.user
        replied = self._replied(message)
        text = clipped(self._text(message), place.max_chars) if place.max_chars else self._text(message)
        return (self._mentions_her(message) or getattr(getattr(replied, "author", None), "id", None) == me.id
                or names_her(text, self._wake_names(message, place)))

    def _wake_names(self, message, place):
        """The names that make a message hers to answer in this place: all of them where the place has
        `name_wake`. Without it none for a person, and for a bot in a public place her account's username
        only, a word nobody writes by accident."""
        if place.name_wake:
            return self._names(message)
        return (self.client.user.name,) if place.public and message.author.bot else ()

    def _background(self, message, place):
        """A bot account's or a webhook's message in a place that hears every human: never a turn and never a
        question for the chime-in advisor, only a line of the room, so she knows what a companion said when a person next
        speaks to her. Like a person's overheard line, one that addresses someone else ends her conversation.
        One account holds only a few of the room's lines at a time (Room.record_bot)."""
        text = self._text(message) if self.listening else ""
        if text:
            room = self._room(message.channel.id, place)
            room.record_bot(self._said(message, text, _person(message.author)))

    def _room(self, channel_id, place):
        """This channel's Room, with the settings that hold there now: a Room outlives a start of the bot (start),
        and a save may have changed how many lines it keeps and for how long (Room.follow). A channel opened to
        everyone, or closed to it again, starts with a Room of its own: what his company said there is no
        background for strangers, and what strangers said is none for his company."""
        room = self.rooms.get(channel_id)
        if room is None or room.public != place.public:
            room = self.rooms[channel_id] = Room(place.listen, place.public)
        room.follow(place.listen)
        return room

    def _bots_answered(self, channel_id, place):
        """She has answered as many bot accounts in a row in this channel as she may before a person speaks
        (Place.bot_turns, else DiscordBot.bot_turns)."""
        return self.bot_streak.get(channel_id, 0) >= (place.bot_turns or self.bot_turns)

    def _past_bot_turns(self, message, place):
        """A bot's message past those answers: no turn, which is said once until a person speaks, and a line of
        the room all the same (a background line in a public place, an overheard one elsewhere), so she knows it
        was said when a person next speaks to her."""
        bot_turns, entry_id = place.bot_turns or self.bot_turns, self._entry_id(message.channel)
        if not self.bot_streak_logged.get(entry_id):
            self.bot_streak_logged[entry_id] = True
            log.info(f"discord: {bot_turns} answers to bots in a row with no person speaking; "
                     "quiet toward bots here until a person speaks")
        if place.public:
            self._background(message, place)
        elif self.listening and message.guild is not None:
            text = self._text(message)
            if text:
                room = self._room(message.channel.id, place)
                room.record(self._said(message, text, _person(message.author)), Heard.OVERHEARD)

    def _decider(self, channel_id, place):
        """Her chime-in pacing where this was said: a place with chime overrides keeps its own cooldown and
        hourly count, every other channel shares one."""
        if not place.own_chime:
            return self.decider
        return self.deciders.setdefault(channel_id, ChimeDecider(place.listen.chime))

    def _budgets(self, channel_id, place) -> tuple:
        """The budgets a turn in this public place counts against, each with the settings that hold now: the
        place's own (`budget`) and the one over all public places (discord.listen.public_budget). Kept by the bot
        for as long as the service runs (_carry_over)."""
        return ((self.budgets.setdefault(channel_id, Budget()), place.budget),
                (self.all_public, self.listen.public_budget))

    async def _server_turn(self, message, text, people, mentioned, place, epoch):
        """(chat, tagged text) for a server message she answers, (None, text) for one she only overhears.
        Every speaker is tagged the same way, him included; the context says once which handle is his.
        epoch: the run of the bot the message arrived in."""
        sender = next((dict(p) for p in people if p["id"] == message.author.id), None) or _person(message.author)
        said = self._said(message, text, sender, mentioned)
        owner_id = self.owner()
        where = f"#{getattr(message.channel, 'name', message.channel.id)}"
        label, outbox = f"Discord {where} with @{message.author.name}", self.service.outbox
        yields = place.public and str(sender["id"]) != owner_id
        heard, lines, spoke = Heard.ADDRESSED, (), None
        entry_id = self._entry_id(message.channel)     # the counts of a forum's posts are the forum's
        if self.listening:
            room = self._room(message.channel.id, place)     # what was said in this very channel or post
            names, decider = self._names(message), self._decider(entry_id, place)
            lines = room.transcript(said.at)
            heard = room.classify(said, self._wake_names(message, place))
        turns = None                       # the count of this account's turns here, where a cap holds for it
        if place.per_person is not None and str(sender["id"]) != owner_id:
            turns = self.person_turns.setdefault(entry_id, PersonTurns(place.per_person))
            # and the budgets a turn here counts against, with the settings that hold now (D3)
            turns.budgets = self._budgets(entry_id, place)
        # First whether her line of public turns has room: a message that would not be queued must cost
        # nothing, or a raid that has filled the line gets a slot, a log line and a question to the advisor
        # out of every further message.
        full = heard.answered and not outbox.has_room(yields)
        if full:
            outbox.refused(label)
        over = full or (heard.answered and not self._may_start(turns, said, where))
        if over:
            heard = Heard.OVERHEARD        # not a turn, and not a question for the chime-in advisor either
        if self.listening:
            # A bot account in a public place starts a turn only when it addresses her (_bot_speaks). Any other
            # message of it, one over its cap too, is a background line (Room.record_bot) and never a question
            # for the chime-in advisor.
            companion = place.public and message.author.bot
            # Recorded as it arrives, before the advisor below is asked: it takes a while, and a message that
            # comes meanwhile is answered with this line in its context, in the order the two were said.
            if companion and not heard.answered:
                room.record_bot(said)
            elif over:
                room.record_refused(said)
            else:
                room.record(said, heard)
            # An account at its cap is not put to the advisor either: that is a model call too. A turn she
            # chimes in on counts against the account she answers.
            if heard is Heard.OVERHEARD and not over and not companion and decider.open(said.at):
                # Messages are handled concurrently and the advisor takes a while to answer. Under the lock
                # of this decider the pacing is checked again and recorded in one piece, so several messages
                # that arrive together cannot all find the cooldown open. Only the newest message of a channel
                # that waits for the lock is put to the advisor (advisor.md 6.4): one that a newer message of its
                # channel overtook while it waited is skipped before a question is taken from asks_per_hour.
                self.chime_waiting[message.channel.id] = said
                async with self.chime_locks.setdefault(decider, asyncio.Lock()):
                    if (self.chime_waiting.get(message.channel.id) is said
                            and decider.open(said.at)
                            and not (turns is not None and turns.at_cap(sender["id"], said.at))
                            and outbox.has_room(yields)
                            and await self._chime(ChimeAsk(names, lines, said), decider)
                            # the advisor took a while: a turn that would be dropped uses up no chime-in
                            and not self._moved_on(epoch, message)
                            and self._may_start(turns, said, where)):
                        decider.record(said.at)
                        heard = Heard.CHIMING_IN
                        room.joined(said)

            def spoke():
                room.spoke(sender["id"], self.clock())
        if not heard.answered:
            return None, text
        # His own turns in a public place count against its budgets too, and are never refused for them (D3).
        his_counts = (self._budgets(entry_id, place) if place.public and str(sender["id"]) == owner_id
                      else ())
        for budget, _settings in his_counts:
            budget.take(said.at)

        def dropped():                  # the turn counted against this account and the budgets when it started
            if turns is not None:
                turns.give_back(sender["id"], said.at)
            for budget, _settings in his_counts:
                budget.give_back(said.at)

        # He is who DiscordBot.owner says, by id, also when he is not on the allow list or could not be looked
        # up: then his record is the sender's when he is the one speaking. In a public place her note needs
        # nothing but his id, and the Discord display name his account shows only where she may say it
        # (discord.listen.public_owner_name "display", D5): the record the allow-list lookup made of his account.
        # An account with no display name of its own shows its handle instead (discord.py's display_name), and
        # that is never said there: then she gets no name, and the rule for "never" holds.
        owner = (next((p for p in people if str(p["id"]) == owner_id), None)
                 or (sender if str(sender["id"]) == owner_id else None))
        if place.public and owner_id:
            shown = owner.get("name") if owner is not None and owner is not sender else ""
            if shown and shown.casefold() == str(owner.get("handle") or "").casefold():
                shown = ""
            owner = {"id": owner_id, **({"name": shown} if shown and self.listen.public_owner_name == "display"
                                         else {})}
        if place.public:
            people = []         # nobody to call on: a stranger could have her ping whoever is in the room
        # A Discord reply that pings her (Discord's default) has her in message.mentions too, and no @ of hers in its
        # words: her note calls it the reply it is.
        role = getattr(message.guild, "self_role", None)
        at_her = re.search(rf"<@!?{self.client.user.id}>" + (rf"|<@&{role.id}>" if role is not None else ""),
                           message.content or "")
        log.info(f"discord {where}{place.note}: {heard.value} · @{sender['handle']}")
        chat = DiscordChat(message.channel, label, sender, people,
                           owner=owner, heard=lines, spoke=spoke, owner_set=bool(owner_id),
                           # "a message that names her is hers to answer" holds in a public place only (D6)
                           addressed=("mention" if mentioned and (at_her or not said.replies_to_her)
                                      else "reply" if said.replies_to_her
                                      else "name" if place.public and names_her(text, self._wake_names(message, place))
                                      else ""),
                           names=self._names(message) if place.public and place.name_wake else (),
                           # In a public place Discord must refuse the reply when the message is gone. Elsewhere
                           # it may post the answer without the reference.
                           reply_to=(message.to_reference(fail_if_not_exists=place.public) if place.reply_to
                                     else None),
                           # He goes first here too, but his turn goes stale like anyone's: a late answer
                           # lands in a room that has moved on, whoever asked.
                           public=place.public, yields=yields,
                           max_wait_s=place.max_wait_s, dropped=dropped,
                           # the post check reads his own message there under the name she may say, or none (D5)
                           outbound=(Outbound(self, entry_id, place, self._names(message), said, epoch,
                                              owner=(owner or {}).get("name", "")
                                              if owner_id and str(sender["id"]) == owner_id else None)
                                     if place.public else None))
        # In a public place his own message is tagged [Discord: 他本人], with no name or handle (core.public_tag),
        # and anyone else's name and handle are data there, as on her background lines.
        tag = public_tag("discord", sender, owner_id) if place.public else sender_tag("discord", sender)
        return chat, f"{tag} {text}"

    def _may_start(self, turns, said, where):
        """This account may start a turn now, and the turn is counted (Place.per_person and the budgets the
        place's PersonTurns holds; turns is None where no cap holds). When it may not, its message is only
        overheard. The first refusal of an account is logged, and then nothing until that account could start a
        turn again. A room with no room for one more account is logged once too, and so is a spent budget, until
        it has room again."""
        if turns is None:
            return True
        allowed, say = turns.take(said.author["id"], said.at)
        if say == "budget":
            why = turns.spent(said.at)
            channel_id = next((channel_id for channel_id, kept in self.person_turns.items() if kept is turns), "")
            if self.all_public.over in why:
                log.info(f"discord: {why}; a message in a public channel is only overheard until there is room again")
            else:
                log.info(f"discord: channel {channel_id}: {why}; a message there is only overheard until there is "
                         "room again")
        elif say == "cap":
            log.info(f"discord {where}: @{said.author['handle']} has started {turns.cap.turns} turn(s) within "
                     f"{turns.cap.window_s:.0f} s; only overheard until one of them is that old")
        elif say == "full":
            log.info(f"discord {where}: {len(turns.times)} accounts have started a turn within "
                     f"{turns.cap.window_s:.0f} s, as many as are counted; an account that has not is only "
                     "overheard until one of them is that old")
        return allowed

    def _names(self, message):
        me, member = self.client.user, getattr(message.guild, "me", None)
        names = (me.name, getattr(me, "display_name", ""), getattr(member, "display_name", "")) + self.listen.nicknames
        return tuple(dict.fromkeys(n for n in names if n))

    async def _chime(self, ask, decider):
        """Whether she joins a conversation nobody asked her into: the chime-in advisor's P(YES) for this message
        against her eagerness. The question is taken from the decider's budget (asks_per_hour) before it is
        asked; with the budget spent, with the advisor "never" and while her brain is away (no turn could run)
        nothing is asked. No answer is P(YES) 0: she stays quiet, the status says so (advisors "chime-in") until
        a question is answered again, and the log warns once for each cause. A question still out when the bot is
        stopped or started again (a save) belongs to the run that is over: what it comes back with is dropped."""
        if self.advisor is never_chime or not getattr(getattr(self.service, "brain", None), "connected", True):
            return False
        asked, first_refusal = decider.ask(ask.said.at)
        if not asked:
            if first_refusal:           # once, until a question can be asked again: it is the cap at work
                log.info(f"discord: chime-in put {decider.settings.asks_per_hour} question(s) to its advisor within "
                         "an hour, as many as asks_per_hour allows; it asks again once the oldest is an hour old")
            return False
        epoch, name, started = self.epoch, self.listen.chime.advisor, time.perf_counter()
        # failure: why it gave no answer, an advisor's error that can hold what a server answered (its own name for the
        # log line: tests/test_launch_diagnose_words.py gives it an error's text, and `why` the service's own words)
        try:
            p_yes = float(await self.advisor(ask))
            failure = "" if 0.0 <= p_yes <= 1.0 else f"{p_yes} is not a probability"     # NaN fails this too
        except NoAdvice as error:
            p_yes, failure = 0.0, str(error)
        except Exception as error:
            p_yes, failure = 0.0, f"{type(error).__name__}: {error}"
        if epoch != self.epoch:
            # Another advisor, other settings and a new status since: neither its answer nor why it gave none is
            # theirs, and its channel's message is not answered in this run (_moved_on).
            return False
        ms = (time.perf_counter() - started) * 1000
        if failure:
            # One warning for each cause: the code or kind of error before the first colon ("model", "timeout",
            # "ValueError", "HTTP 503"), not its words, which can change with every answer (a wait, a request id).
            if failure.split(":", 1)[0] != self.chime_unanswered.split(":", 1)[0]:
                # The reason in the service's own words stays in the diagnose zip; of an error only its kind does.
                log.warning(f"discord: chime-in advisor {name} got no answer ({failure[:160]}) in {ms:.0f} ms; P(YES) "
                            "0, she stays quiet, and the status says so until it answers again")
            else:
                log.info(f"discord: chime-in advisor {name} got no answer again in {ms:.0f} ms; she stays quiet")
            self.chime_unanswered = failure
            self.advised("chime-in", f"{no_answer_words(name, failure)}; she stays quiet until it answers again")
            return False
        if self.chime_unanswered:
            self.chime_unanswered = ""
            self.advised("chime-in", "")
        eagerness = decider.eagerness_for(ask.said)
        join = decider.joins(p_yes, ask.said)
        log.info(f"discord: chime-in advisor {self.listen.chime.advisor}: P(YES) {p_yes:.2g} in {ms:.0f} ms;"
                 f" decider at eagerness {eagerness:.2f}: {'joins' if join else 'stays quiet'}")
        return join

    async def chat_from_ref(self, ref):
        if self.client is None or not self.online:
            return None
        channel = self.client.get_channel(int(ref["chat_id"]))
        if channel is None:
            channel = await self.client.fetch_channel(int(ref["chat_id"]))
        guild = getattr(channel, "guild", None)
        place = self._place(channel, guild)
        owner = self.owner()
        recipient = getattr(channel, "recipient", None)
        if guild is None and owner and (recipient is None or str(recipient.id) != owner):
            log.info(f"discord: her last chat ({ref.get('label') or channel.id}) is a DM with someone who is not "
                     "discord.owner; a line she starts herself is not sent there")
            return None
        if not ref.get("his") and (guild is not None or "his" in ref):
            # A DM saved before chats said whose company they are (v1.1.3) is his when it is a DM with him (just
            # checked), or, while nobody is known to be him, any DM, as it was then. A server channel saved then
            # could be a public place by now: his next message there saves it again.
            log.info(f"discord: her last chat ({ref.get('label') or channel.id}) does not say it is his; a line "
                     "she starts herself is not sent there until he writes to her again")
            return None
        if place.public or place.deaf:
            # The channel she last talked in has become a public place, or one she is deaf in, since. A line
            # she starts herself (a reflection, a helper's result meant for him) does not go there.
            log.info(f"discord: her last chat ({ref.get('label') or channel.id}) is now "
                     f"{'a public place' if place.public else 'a channel she is deaf in'}; a line she starts "
                     "herself is not sent there")
            return None
        return DiscordChat(channel, ref.get("label") or "Discord", None,
                           await self._people() if guild is not None else [])


class TelegramBot(Bot):
    """The Bot API over plain HTTPS: long-polling getUpdates, sendMessage, sendChatAction. No library."""
    platform = "telegram"

    def __init__(self, service):
        super().__init__(service)
        self.token = ""
        self.session = None

    async def api(self, method, **params):
        if self.session is None:
            raise RuntimeError("Telegram bot is not running")
        url = TELEGRAM_API.format(token=self.token, method=method)
        async with self.session.post(url, json={k: v for k, v in params.items() if v is not None}) as response:
            return await response.json(content_type=None)

    async def start(self, token, allowed):
        await self.stop()
        self.token, self.allowed = token, set(allowed)
        self.status = {"enabled": True, "connected": False, "name": "", "error": ""}
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=75))
        self.task = asyncio.create_task(self._run())

    async def stop(self):
        await super().stop()
        session, self.session = self.session, None
        if session is not None:
            with contextlib.suppress(Exception):
                await session.close()

    async def _run(self):
        offset = None
        try:
            while True:                       # Telegram unreachable (no network yet, a blocked host): keep trying
                try:
                    me = await self.api("getMe")
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    self.status.update(connected=False, error=f"Telegram unreachable: {str(error)[:100]}")
                    await asyncio.sleep(15)
                    continue
                if me.get("ok"):
                    break
                if me.get("error_code") == 401:
                    self.status.update(error="token rejected by Telegram — get a new one from @BotFather")
                    return
                self.status.update(connected=False, error=f"Telegram: {me.get('description') or me}")
                await asyncio.sleep(15)
            self.status.update(connected=True, name=f"@{me['result'].get('username') or 'bot'}", error="")
            log.info(f"telegram: online as {self.status['name']}")
            while True:
                try:
                    batch = await self.api("getUpdates", offset=offset, timeout=50, allowed_updates=["message"])
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    self.status.update(connected=False, error=f"Telegram unreachable: {str(error)[:100]}")
                    await asyncio.sleep(5)
                    continue
                if not batch.get("ok"):
                    code = batch.get("error_code")
                    self.status.update(connected=False, error=(
                        "another program is polling this bot token (409) — stop it or make a new bot" if code == 409
                        else f"Telegram: {batch.get('description') or batch}"))
                    await asyncio.sleep(10)
                    continue
                self.status.update(connected=True, error="")
                for update in batch.get("result") or []:
                    offset = int(update.get("update_id", 0)) + 1
                    try:
                        await self._on_update(update)
                    except Exception as error:
                        log.warning(f"telegram: update handling failed: {error}")
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.status.update(connected=False, error=f"{type(error).__name__}: {str(error)[:120]}")
        log.info(f"telegram: stopped{(' — ' + self.status['error']) if self.status['error'] else ''}")

    async def _on_update(self, update):
        message = update.get("message") or {}
        text, sender, chat = message.get("text"), message.get("from") or {}, message.get("chat") or {}
        if not text or sender.get("is_bot") or chat.get("id") is None:
            return
        user_id, chat_id = int(sender.get("id") or 0), int(chat["id"])
        command = text.strip().split()[0].lower() if text.strip().startswith("/") else ""
        if user_id not in self.allowed:
            if command in ("/start", "/id") or self.hint_due(user_id):
                await self.api("sendMessage", chat_id=chat_id, text=self.hint_text(user_id))
            return
        if command == "/id":
            await self.api("sendMessage", chat_id=chat_id, text=f"Your Telegram user ID is {user_id}.")
            return
        if command == "/start":
            await self.api("sendMessage", chat_id=chat_id, text="Hi — text me anything.")
            return
        text = incoming_text(text)
        if not text:
            return
        name = sender.get("username") or sender.get("first_name") or str(user_id)
        label = f"Telegram {'chat' if chat.get('type') == 'private' else chat.get('type', 'group')} with @{name}"
        chat_obj = TelegramChat(self, chat_id, label)
        await self.service.remember_chat(chat_obj)
        await self.service.outbox.put(chat_obj, text, "telegram")

    async def chat_from_ref(self, ref):
        if self.session is None or not self.status.get("connected"):
            return None
        return TelegramChat(self, int(ref["chat_id"]), ref.get("label") or "Telegram")


# ───────────────────────────── the service ─────────────────────────────
class Service:
    def __init__(self):
        self.cfg = load_config()
        self.cfg_stamp = self._stamp()
        self.brain = BrainLink(self)
        self.outbox = Outbox(self)
        self.bots = {"discord": DiscordBot(self), "telegram": TelegramBot(self)}

    @staticmethod
    def _stamp():
        try:
            return CONFIG_PATH.stat().st_mtime_ns
        except OSError:
            return None

    async def apply(self):
        """Start, stop or restart each bot so it matches the config. Only what changed is touched: a bot starts
        again only when what it reads as it connects changed (connect_settings). Returns the platforms that were
        started, the answer's saved.restarted."""
        started = []
        for platform, bot in self.bots.items():
            want = connect_settings(self.cfg[platform])
            if want == bot.applied:
                continue
            bot.applied = want
            if want:
                log.info(f"{platform}: starting ({len(want[1])} allowed user(s))")
                await bot.start(want[0], want[1])
                started.append(platform)
            else:
                log.info(f"{platform}: off")
                await bot.stop()
        return started

    def reconnect(self, platform):
        """discord.reconnect: the next apply starts this bot again although nothing it reads changed (the Setup
        page's Reconnect, after the Message Content Intent was granted). A bot that is off stays off."""
        self.bots[platform].applied = None

    def reopen(self, channel_ids):
        """discord.reopen: the channels that switched themselves off and are named here are on again; the ids
        that were off. A save that carries it starts no bot for it."""
        return self.bots["discord"].reopen(channel_ids)

    async def watch_config(self):
        """A config/messengers.json edited by hand is picked up within a few seconds."""
        while True:
            await asyncio.sleep(3)
            stamp = self._stamp()
            if stamp != self.cfg_stamp:
                self.cfg_stamp = stamp
                fresh = load_config()
                fresh["state"] = self.cfg["state"]       # the running service owns the state block
                self.cfg = fresh
                log.info("config: reloaded from disk")
                await self.apply()

    def save(self):
        save_config(self.cfg)
        self.cfg_stamp = self._stamp()

    async def remember_chat(self, chat):
        ref = chat.ref()
        if ref and self.cfg["state"].get("last_chat") != ref:
            self.cfg["state"]["last_chat"] = ref
            self.save()

    async def last_chat(self):
        ref = self.cfg["state"].get("last_chat")
        bot = self.bots.get((ref or {}).get("platform"))
        if not ref or bot is None:
            return None
        try:
            return await bot.chat_from_ref(ref)
        except Exception as error:
            log.warning(f"last chat ({ref.get('label')}) is not reachable: {error}")
            return None

    def bot_status(self):
        return {platform: bot.live() for platform, bot in self.bots.items()}

    def light(self, bots):
        return light(self.brain.connected, bots, self.bots["discord"].owner_unknown())

    def health(self):
        bots = self.bot_status()
        return {"app": APP, "component": "messengers", "ok": True, "brain": self.brain.connected,
                "bots": bots, "light": self.light(bots)}

    def status(self):
        """GET /api/status, and the answer of a save without its `saved`: the config as public_view shows it, the
        bots as they run, the light. live.discord also carries `owner` (owner_state), `blocked`, `paused` and
        `public_ready`, as the Discord bot reports them (DiscordBot.live)."""
        bots = self.bot_status()
        view = public_view(self.cfg, known_bots(self))
        return {"ok": True, **view, "live": bots, "brain": self.brain.connected, "light": self.light(bots),
                "discord_library": discord is not None, "config_path": str(CONFIG_PATH)}


def known_bots(service) -> list:
    """The allow-listed Discord ids her bot looked up as bot accounts (DiscordBot.known): never taken for him
    (core.owner_id), in the status and in a save alike."""
    known = getattr((getattr(service, "bots", None) or {}).get("discord"), "known", None) or {}
    return [user for user, person in known.items() if person.get("is_bot")]


def connect_settings(block):
    """What a bot reads when it connects, compared by Service.apply: (token, allowed ids, discord.listen as
    stored_listen keeps it, as JSON), or None while the bot is off or has no token. A key of discord.listen
    that the bot comes to read per message instead can be left out here (package B), so that saving it starts
    nothing again."""
    if not (block.get("enabled") and block.get("token")):
        return None
    return (block["token"], tuple(block["allowed_users"]), json.dumps(stored_listen(block.get("listen")), sort_keys=True))


LOCAL_NAMES = ("localhost", "127.0.0.1", "::1")     # this PC's own names: what the gateway and the launcher call


def local_name(host):
    """True when a request's Host header names this PC. A page from another site can make its own name lead to
    127.0.0.1 (DNS rebinding) and so reach this port, but the name it sends is still its own."""
    try:
        return bool(host) and urlsplit("//" + host).hostname in LOCAL_NAMES
    except ValueError:                  # a malformed name, such as "[::1"
        return False


@web.middleware
async def local_callers_only(request, handler):
    """Only programs on this PC call this API: the speech gateway (the Setup page's "Text her" card goes through it),
    the launcher's light and local scripts. None of them sends an Origin header, and a browser puts one on whatever a
    web page posts, so a request that carries one is refused, whichever site the page is on. A change also needs the
    gateway's action header and a JSON body, the brain's own rule (brain/f_controls.py): an HTML form can send
    neither, and request.json() alone would read a text/plain body as JSON."""
    def refused(status, error):
        return web.json_response({"ok": False, "error": error}, status=status)

    if not local_name(request.headers.get("Host")):         # not request.host: with no Host it gives this PC's name
        return refused(400, "This service answers only to this PC's own names (localhost, 127.0.0.1).")
    if "Origin" in request.headers:
        return refused(403, "Requests from web pages are refused: the Setup page goes through the speech gateway.")
    if request.method not in ("GET", "HEAD"):
        if request.headers.get("X-Build-F-Action") != "messengers":
            return refused(403, "Send the header X-Build-F-Action: messengers (docs/MESSENGERS.md).")
        if request.content_type != "application/json":
            return refused(415, "JSON is required (Content-Type: application/json).")
    return await handler(request)


# discord.py's channel types as GET /api/channels names them. A media channel holds posts only, as a forum does
# (discord.py makes a ForumChannel of it, and Guild.forums lists it).
CHANNEL_KINDS = {"text": "text", "news": "news", "forum": "forum", "media": "forum", "voice": "voice",
                 "stage_voice": "stage", "public_thread": "thread", "private_thread": "thread", "news_thread": "thread"}


def _channel_kind(channel):
    kind = getattr(channel, "type", None)
    return CHANNEL_KINDS.get(getattr(kind, "name", str(kind)), "")


def can_write(channel, me) -> bool:
    """False only when discord.py's cache says that `me`, her bot's member on the channel's server, may not send
    messages in this channel: Send Messages, or Send Messages in Threads in a thread (channel_listing's can_send).
    True when it may, and when the cache cannot say: a channel it does not hold (a PartialMessageable, whose
    permissions read as none), a thread whose parent it does not hold, her member not known yet."""
    permissions_for = getattr(channel, "permissions_for", None)
    if me is None or permissions_for is None or (discord is not None
                                                 and isinstance(channel, discord.PartialMessageable)):
        return True
    try:
        allowed = permissions_for(me)
    except Exception:                   # discord.ClientException: a thread's parent is not in the cache
        return True
    thread = _channel_kind(channel) == "thread"
    return bool(allowed.send_messages_in_threads if thread else allowed.send_messages)


def channel_listing(service) -> dict:
    """GET /api/channels: the servers her Discord bot is in and the channels it can see there, read from
    discord.py's cache (the `guilds` intent of Intents.default()); no call to Discord. Ids are strings. Servers
    by name; channels in Discord's order (those of no category first, a category's text channels before its
    voice ones), an active thread after its channel. A channel the bot cannot view is left out; can_send and
    can_read_history are the bot's own permissions there (for a forum, can_send is Send Messages in Threads: what
    she says there is in its posts). `people`: the allow-listed accounts the bot looked up
    (DiscordBot.known). With the bot off, not connected or discord.py missing: connected false and nothing."""
    bot = service.bots.get("discord")
    client = getattr(bot, "client", None)
    if discord is None or client is None or not (bot.status or {}).get("connected"):
        return {"ok": True, "connected": False, "servers": [], "people": {}}
    servers = []
    for guild in sorted(client.guilds, key=lambda guild: (str(guild.name).casefold(), guild.id)):
        me, channels = guild.me, []
        if me is None:
            servers.append({"id": str(guild.id), "name": str(guild.name), "channels": []})
            continue

        def shown(channel, parent=None):
            allowed = channel.permissions_for(me)
            if not allowed.view_channel:
                return None
            category = getattr(parent or channel, "category", None)
            thread = parent is not None
            # Every message of a forum is in one of its posts, which are threads: there Send Messages only starts a
            # post (Discord's page calls it Create Posts), and an answer of hers needs Send Messages in Threads.
            posts = _channel_kind(channel) == "forum"
            return {"id": str(channel.id), "name": str(channel.name), "kind": _channel_kind(channel),
                    "category": str(category.name) if category is not None else "",
                    "parent_id": str(parent.id) if thread else "", "parent": str(parent.name) if thread else "",
                    "can_send": bool(allowed.send_messages_in_threads if thread or posts else allowed.send_messages),
                    "can_read_history": bool(allowed.read_message_history)}

        def order(channel):
            category = getattr(channel, "category", None)
            return (-1 if category is None else category.position, _channel_kind(channel) in ("voice", "stage"),
                    channel.position, channel.id)

        listed = sorted([*guild.text_channels, *getattr(guild, "forums", []), *guild.voice_channels,
                         *guild.stage_channels], key=order)
        threads = {}
        for thread in getattr(guild, "threads", []):
            threads.setdefault(thread.parent_id, []).append(thread)
        for channel in listed:
            entry = shown(channel)
            if entry is None:
                continue
            channels.append(entry)
            for thread in sorted(threads.get(channel.id, []), key=lambda thread: thread.id):
                channels += [item for item in (shown(thread, channel),) if item is not None]
        servers.append({"id": str(guild.id), "name": str(guild.name), "channels": channels})
    people = {str(user): {"handle": person.get("handle", ""), "name": person.get("name", ""),
                          "bot": bool(person.get("is_bot"))} for user, person in getattr(bot, "known", {}).items()}
    return {"ok": True, "connected": True, "servers": servers, "people": people}


async def advisor_test(service, use):
    """POST /api/advisor_test: the saved advisor of `use` ("chime": chime-in, "post": the post check) is asked
    advisors.try_advisor's one fixed sample question, with the saved timeout and no retry. Nothing of a
    channel is in it, and it counts against no hourly budget of the service. An answer is an advisor that answers
    again: what its last question left behind is let go of, as an answered question there does (DiscordBot.advised),
    so the channels an unanswered post check closed open at once and the status no longer warns of it."""
    listen = listen_settings(service.cfg["discord"].get("listen"))
    settings = listen.chime if use == "chime" else listen.post_check
    result = await try_advisor(use, settings.advisor, settings.advisor_settings)
    bot = service.bots.get("discord")
    if result.get("answered") and bot is not None:
        if use == "chime":
            if getattr(bot, "chime_unanswered", ""):
                bot.chime_unanswered = ""
                bot.advised("chime-in", "")
        elif "post check" in bot.advised_at:          # a question of its went unanswered, not a setting it cannot be
            bot.advised("post check", "")
    return {"ok": True, "use": use, **result}


MAX_BODY = 64 * 1024        # bytes of one request; the gateway's limit for a save is the same, and it sends the body as is
SETTLE_S = 1.5              # how long a save that started a bot waits before it answers


async def json_body(request):
    """(the JSON of a request, None), or (None, the answer that refuses it): 413 past MAX_BODY, 400 when it is not
    JSON."""
    try:
        return await request.json(), None
    except web.HTTPRequestEntityTooLarge:
        return None, web.json_response({"ok": False, "error": f"A request to this service is at most {MAX_BODY} "
                                                              "bytes."}, status=413)
    except Exception:
        return None, web.json_response({"ok": False, "error": "Invalid JSON."}, status=400)


def build_app(service: Service) -> web.Application:
    app = web.Application(client_max_size=MAX_BODY, middlewares=[local_callers_only])

    async def health(_request):
        return web.json_response(service.health())

    async def status(_request):
        return web.json_response(service.status())

    async def config(request):
        """A save, applied whole or not at all: a refusal (400, with the key path the page shows it under as
        `code`) saves nothing and starts nothing. The answer is the status and `saved`: what the save did."""
        body, refused = await json_body(request)
        if refused is not None:
            return refused
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "A JSON object is required."}, status=400)
        try:
            saved = apply_save(service.cfg, body, known_bots(service))
        except Refused as refusal:
            return web.json_response({"ok": False, "code": refusal.code, "error": refusal.error}, status=400)
        before, service.cfg = service.cfg, saved.cfg
        try:
            service.save()
        except OSError:
            service.cfg = before
            return web.json_response({"ok": False, "error": "config/messengers.json could not be written, so "
                                                            "nothing was changed."}, status=503)
        reopened = service.reopen(saved.reopen) if saved.reopen else []
        if saved.reconnect:
            service.reconnect("discord")
        restarted = await service.apply() or []
        if restarted:
            await asyncio.sleep(SETTLE_S)   # long enough for a rejected token to show in the answer
        return web.json_response({**service.status(), "saved": {
            "restarted": restarted, "reopened": reopened, "unread": saved.unread, "changed": saved.changed,
            "never_say": saved.never_say}})

    async def channels(_request):
        return web.json_response(channel_listing(service))

    async def advisor(request):
        body, refused = await json_body(request)
        if refused is not None:
            return refused
        use = body.get("use") if isinstance(body, dict) else None
        if use not in ("chime", "post"):
            return web.json_response({"ok": False, "code": "use", "error": "use is chime or post."}, status=400)
        return web.json_response(await advisor_test(service, use))

    async def text(request):
        body, refused = await json_body(request)
        if refused is not None:
            return refused
        message =incoming_text((body or {}).get("text") if isinstance(body, dict) else "")
        if not message:
            return web.json_response({"ok": False, "error": "text is required"}, status=400)
        chat = LocalChat()
        await service.outbox.put(chat, message, "local")
        with contextlib.suppress(asyncio.TimeoutError):          # queued behind other turns, then her own time
            await asyncio.wait_for(chat.finished.wait(), 2 * TURN_TIMEOUT_S)
        return web.json_response({"ok": True, "replies": chat.replies, "finished": chat.finished.is_set()})

    app.router.add_get("/health", health)
    app.router.add_get("/api/status", status)
    app.router.add_post("/api/config", config)
    app.router.add_get("/api/channels", channels)
    app.router.add_post("/api/advisor_test", advisor)
    app.router.add_post("/api/text", text)
    return app


async def main():
    service = Service()
    runner = web.AppRunner(build_app(service), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, HOST, PORT).start()
    log.info(f"messengers on http://{HOST}:{PORT} · brain {HANE_URL} · config {CONFIG_PATH}")
    tasks = [asyncio.create_task(service.outbox.run()), asyncio.create_task(service.watch_config())]
    await service.apply()
    await service.brain.start()
    try:
        await asyncio.gather(*tasks)
    finally:
        for bot in service.bots.values():
            await bot.stop()
        await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
