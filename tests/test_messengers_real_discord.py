"""messengers/service.py on discord.py's own objects. The service's DiscordBot runs unchanged on a real discord.Client;
only its gateway and its HTTP session are a world of Discord's payloads (tests/_discord_world.py), so every message,
member, channel, thread, reference and permission the service reads is the object discord.py makes of what Discord
sends, and every message she sends is the JSON body discord.py builds, answered or refused as Discord would. The
brain is the stand-in the other messenger tests use. unittest, so it runs without pytest. Offline: nothing reaches
Discord or the network (the world's NetworkGuard), and no token of anyone's is used."""
import asyncio
import contextlib
import json
import logging
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT / "messengers", ROOT / "tests"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import core  # noqa: E402

try:
    import aiohttp  # noqa: E402
    import advisors  # noqa: E402
    import discord  # noqa: E402
    import service  # noqa: E402
    import _discord_world as dw  # noqa: E402
except ImportError:
    service = None

needs_discord = unittest.skipIf(service is None or service.discord is None, "needs the speech python (aiohttp, discord.py)")


def nowhere():
    """An address of this PC that nothing listens on (its port was just free)."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}"


async def until(condition, what, limit_s=5.0):
    """Wait until condition() holds, for at most limit_s seconds, and say what never came."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + limit_s
    while not condition():
        if loop.time() >= deadline:
            raise AssertionError(f"still waiting after {limit_s} s for {what}")
        await asyncio.sleep(0.001)


class FakeBrain:
    """Her brain as the other messenger tests stand it in: what it was sent, and a brain that keeps audiences apart."""

    def __init__(self):
        self.connected, self.sent, self.spoken, self.protects = True, [], [], 0
        self.features = ("origin",)

    async def send(self, text, turn_id, context, channel="", origin=None):
        self.sent.append({"text": text, "turn_id": turn_id, "context": context, "origin": origin})

    async def protect(self):
        self.protects += 1

    async def speech_done(self, turn_id):
        self.spoken.append(turn_id)


class Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)

    def lines(self, level=logging.DEBUG):
        return [r.getMessage() for r in self.records if r.levelno >= level]


PERMITTED = 0 if service is None else (dw.VIEW_CHANNEL | dw.SEND_MESSAGES | dw.SEND_MESSAGES_IN_THREADS
                                       | dw.READ_MESSAGE_HISTORY | dw.EMBED_LINKS | dw.ADD_REACTIONS)
# what her bot's role is given when it joins a server


@needs_discord
class RealDiscord(unittest.IsolatedAsyncioTestCase):
    """Her bot on two servers. On Sam's place (his, `home`): #general and #den in the category Chat, #news (an
    announcement channel), #quiet (her role may not send there), #staff (her role cannot see it), a voice channel with
    its text chat, a stage, a forum with one post, a thread of #general, a thread whose parent her client was never
    told of, and a thread her client has not been told of at all. She is Ami-chan there. On Open Plaza (`plaza`, not
    his): #lobby and #side. He is `owner`; `friend` and the companion bot are on the allow list; `stranger` and
    another bot are not.

    This TestCase is the service the bot belongs to (cfg, brain, outbox, bots, remember_chat, last_chat), as in the
    other messenger tests. `listen` is discord.listen (None: none, she answers DMs and @mentions only)."""
    listen = None
    grants_content = True
    check_retry_s = 0
    sfx_emoji = False
    token = None                # the token she connects with; None: the one Discord accepts

    def listening(self):
        """discord.listen for this test; a subclass that names channels of the world (ids made at setup) builds it
        here."""
        return self.listen

    async def asyncSetUp(self):
        self.guard = dw.NetworkGuard()
        self.guard.start(self)
        self.world = world = dw.DiscordWorld()
        world.grants_content = self.grants_content
        world.install(self)
        self.cast(world)
        self.records = Records()
        for name in ("messengers", "discord"):
            logger = logging.getLogger(name)
            logger.addHandler(self.records)
            self.addCleanup(logger.removeHandler, self.records)
        logging.getLogger("messengers").setLevel(logging.INFO)
        self.cfg = core.default_config()
        self.cfg["sfx_emoji"] = self.sfx_emoji
        self.cfg["discord"].update(enabled=True, token=self.token or world.token, owner=self.owner["id"],
                                   allowed_users=[int(u["id"]) for u in (self.owner, self.friend, self.companion)])
        if self.listening() is not None:
            listen = json.loads(json.dumps({"post_check": {"advisor": "never"}, **self.listening()}))
            places = listen.get("places") or {}
            if any(entry.get("hear") == "humans" for entry in places.values()):
                listen["public_enabled"] = True
                for entry in places.values():
                    if entry.get("hear") == "humans" and "post_check" not in entry:
                        entry.setdefault("unchecked", True)       # opened without a check on purpose (D2's waiver)
            self.cfg["discord"]["listen"] = core.listen_block(core.listen_settings(listen))
        for target, name, value in ((advisors, "BRAIN_URL", nowhere()), (service, "CHECK_RETRY_S", self.check_retry_s),
                                    (service, "TOOLS_PATH", ROOT / "tests" / "no-such-tools.json")):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.brain, self.now, self.last_ref = FakeBrain(), 1000.0, None
        self.outbox = service.Outbox(self)
        self.bot = service.DiscordBot(self)
        self.bot.clock = lambda: self.now
        self.bots = {"discord": self.bot}
        # what the service's on_message is handed: the discord.py objects, for a test to look at
        self.seen, handle = [], self.bot._on_message

        async def seen(message):
            self.seen.append(message)
            await handle(message)

        self.bot._on_message = seen
        await self.start_bot()
        self.worker = asyncio.create_task(self.outbox.run())

    def cast(self, world):
        self.her = world.me
        self.owner = world.user("example123", "Sam")
        self.friend = world.user("kiri", "Kiri")
        self.stranger = world.user("lurker", "Lurker")
        self.companion = world.user("mira_bot", "Mira", bot=True)
        self.other_bot = world.user("musicbot", "MusicBot", bot=True)
        self.home = home = world.guild("Sam's place", self.owner)
        self.her_role = world.role(home, "Amika", PERMITTED, managed_by=self.her)
        world.member(home, self.her, roles=[self.her_role], nick="Ami-chan")
        for user in (self.friend, self.stranger, self.companion, self.other_bot):
            world.member(home, user)
        chat = self.chat = world.channel(home, "Chat", dw.CATEGORY, position=1)
        self.general = world.channel(home, "general", parent=chat, position=0)
        self.den = world.channel(home, "den", parent=chat, position=1)
        self.news = world.channel(home, "news", dw.NEWS, parent=chat, position=2)
        self.quiet = world.channel(home, "quiet", parent=chat, position=3,
                                   overwrites=[(self.her_role, 0, dw.SEND_MESSAGES)])
        self.staff = world.channel(home, "staff", parent=chat, position=4,
                                   overwrites=[(home, 0, dw.VIEW_CHANNEL)])
        voice = world.channel(home, "Voice", dw.CATEGORY, position=2)
        self.lounge = world.channel(home, "Lounge", dw.VOICE, parent=voice, position=0)
        self.stage = world.channel(home, "Stage", dw.STAGE, parent=voice, position=1)
        self.ideas = world.channel(home, "ideas", dw.FORUM, parent=chat, position=5)
        self.cat_post = world.thread(self.ideas, "a name for the cat", self.friend)
        self.plans = world.thread(self.general, "plans", self.owner)
        # A thread whose parent discord.py's cache does not hold. Discord does not send this: GUILD_CREATE has every
        # channel, and discord.py drops a deleted channel's threads with it. It stands in for a parent the cache
        # lost, the case can_write and _place have code for (Thread.permissions_for raises ClientException).
        self.gone_parent = world.channel(home, "old-room", parent=chat, position=6, cached=False)
        self.orphan = world.thread(self.gone_parent, "left behind", self.friend)
        self.unseen = world.thread(self.den, "archived one", self.friend, cached=False)
        self.plaza = plaza = world.guild("Open Plaza", self.stranger)
        self.plaza_role = world.role(plaza, "Amika", PERMITTED, managed_by=self.her)
        world.member(plaza, self.her, roles=[self.plaza_role])
        for user in (self.owner, self.friend, self.companion, self.other_bot):
            world.member(plaza, user)
        self.lobby = world.channel(plaza, "lobby", position=0)
        self.side = world.channel(plaza, "side", position=1)
        self.shut = world.channel(plaza, "shut", position=2, overwrites=[(self.plaza_role, 0, dw.SEND_MESSAGES)])
        self.backroom = world.channel(plaza, "backroom", position=3, overwrites=[(plaza, 0, dw.VIEW_CHANNEL)])

    async def start_bot(self):
        await self.bot.start(self.cfg["discord"]["token"], self.cfg["discord"]["allowed_users"])
        await until(lambda: self.bot.status.get("connected") or self.bot.status.get("error")
                    or (self.bot.task is not None and self.bot.task.done()), "her client to be ready")
        if self.bot.status.get("connected"):
            await until(lambda: self.bot.looked_up == self.bot.epoch, "her bot to look up the allowed accounts")

    async def asyncTearDown(self):
        self.worker.cancel()
        before = len(self.records.records)
        await self.bot.stop()
        stopping = [r.getMessage() for r in self.records.records[before:]]
        self.assertFalse([line for line in stopping if line.startswith("discord: stopped — ")],
                         "a stop of her bot ended in an error")
        self.assertEqual(self.guard.refused, [], "something tried the network")
        self.assertEqual(self.world.unmodeled, [], "discord.py made a request this world does not answer")
        failed = [line for line in self.records.lines(logging.WARNING)
                  if "message handling failed" in line]
        self.assertEqual(failed, [], "the service failed on a real discord.py object")
        ignored = [r.getMessage() for r in self.records.records
                   if r.name.startswith("discord") and r.levelno >= logging.ERROR]
        self.assertEqual(ignored, [], "discord.py logged an error")

    # ── the service the bot belongs to ──
    async def remember_chat(self, chat):
        self.last_ref = chat.ref()

    async def last_chat(self):
        """As Service.last_chat: her last chat found again by the bot, or None."""
        if not self.last_ref:
            return None
        with contextlib.suppress(Exception):
            return await self.bot.chat_from_ref(self.last_ref)
        return None

    # ── Discord's side ──
    @property
    def client(self):
        return self.bot.client

    def lines(self):
        return self.records.lines(logging.INFO)

    async def settled(self):
        """The worker has taken every waiting message and sent it to her brain (or decided not to)."""
        await until(lambda: not self.outbox.first and not self.outbox.yielding
                    and all(t in {s["turn_id"] for s in self.brain.sent} for t in self.outbox.turns),
                    "the outbox to hand its messages to her brain")

    async def post(self, cid, author, content="", *, answer="mm", quick="", mode="", at=None, **fields):
        """One message to her client through the gateway; she answers each turn it starts with `answer` (after the
        quick line `quick`, if given; answer None: the turn is left to the test). Returns the brain turns it started;
        the payload is self.said."""
        if at is not None:
            self.now = at
        before = len(self.brain.sent)
        self.said = self.world.message(cid, author, content, **fields)
        await self.world.send("MESSAGE_CREATE", self.said)
        await self.settled()
        if answer is not None:
            await self.answer(answer, quick, mode)
        return self.brain.sent[before:]

    async def answer(self, answer="mm", quick="", mode=""):
        turns = [turn_id for turn_id, turn in self.outbox.turns.items() if not turn.proactive]
        for turn_id in turns:
            await self.outbox.on_event("begin", {"turn_id": turn_id})
            if quick or mode:
                await self.outbox.on_event("surface_done", {"turn_id": turn_id, "reply": quick, "mode": mode})
            await self.outbox.on_event("deep_done", {"turn_id": turn_id, "speech": answer})
            await self.outbox.on_event("end", {"turn_id": turn_id})
        await until(lambda: not any(t in self.outbox.turns for t in turns), "her turns to end")
        await self.settled()

    async def mention(self, cid, author, text, *, also=(), **kw):
        """An @mention of her: <@her id> in the text, and her account in the message's mentions."""
        return await self.post(cid, author, f"<@{self.her['id']}> {text}", mentions=[self.her, *also], **kw)

    async def dm(self, author, text, **kw):
        return await self.post(self.world.dm_channel(author), author, text, **kw)

    def sent(self, cid=None):
        """Her messages Discord accepted (in channel cid): their text, in order."""
        return [r.body["content"] for r in self.world.her_messages(cid)]

    def got(self, payload=None):
        """The discord.Message the service was handed for a message of the world (the last one sent, self.said)."""
        wanted = int((payload or self.said)["id"])
        return next(message for message in self.seen if message.id == wanted)


class TheHarness(RealDiscord):
    async def test_her_client_is_discord_py_logged_in_through_the_fake_api_and_fed_by_its_parsers(self):
        self.assertIs(type(self.client), discord.Client)
        self.assertIsInstance(self.client.user, discord.ClientUser)
        self.assertEqual(self.client.user.id, int(self.her["id"]))
        login = self.world.requests[:2]
        self.assertEqual([(r.method, r.path) for r in login],
                         [("GET", "/users/@me"), ("GET", "/oauth2/applications/@me")])
        self.assertEqual(login[0].headers["Authorization"], f"Bot {self.world.token}")
        self.assertEqual(self.world.gateways[-1].names[:3], ["READY", "GUILD_CREATE", "GUILD_CREATE"])
        home = self.client.get_guild(int(self.home))
        self.assertIsInstance(home.me, discord.Member)
        self.assertEqual(home.me.display_name, "Ami-chan")
        self.assertIsInstance(home.get_channel(int(self.lounge)), discord.VoiceChannel)
        self.assertIsInstance(home.get_channel(int(self.ideas)), discord.ForumChannel)
        self.assertIsInstance(home.get_thread(int(self.cat_post)), discord.Thread)
        self.assertIsNone(home.get_channel(int(self.gone_parent)))
        self.assertIsNone(home.get_thread(int(self.orphan)).parent)
        self.assertIsNone(home.get_thread(int(self.unseen)))

    async def test_nothing_reaches_the_network(self):
        with self.assertRaises(AssertionError):
            async with aiohttp.ClientSession() as session:
                await session.get("https://discord.com/api/v10/gateway")
        with self.assertRaises(AssertionError):
            async with aiohttp.ClientSession() as session:
                await session.get("http://127.0.0.1:5215/health")
        self.assertEqual(len(self.guard.refused), 2)
        self.guard.refused.clear()


class Permissions(RealDiscord):
    """discord.py's Permissions of her bot against the world's own computation from Discord's documentation, for
    each way a permission is given or taken: on Lab, an overwrite of her own member, @everyone's deny under her
    role's allow, her role's deny under her member's allow, a deny and an allow of two roles of hers, a channel
    hidden from @everyone that her member may see, Send Messages in Threads denied over a thread, and a timeout; on
    Admin place, her role is an administrator, which no overwrite takes anything from."""

    def cast(self, world):
        super().cast(world)
        me = self.her["id"]
        lab = self.lab = world.guild("Lab", self.owner)
        role = world.role(lab, "Amika", PERMITTED, managed_by=self.her)
        helpers = world.role(lab, "helpers", dw.SEND_MESSAGES)
        world.member(lab, self.her, roles=[role, helpers])
        no_threads = world.channel(lab, "no-thread-talk", overwrites=[(role, 0, dw.SEND_MESSAGES_IN_THREADS)])
        self.lab_channels = [
            world.channel(lab, "her-own-deny", overwrites=[(me, 0, dw.SEND_MESSAGES, 1)]),
            world.channel(lab, "role-over-everyone", overwrites=[(lab, 0, dw.SEND_MESSAGES), (role, dw.SEND_MESSAGES, 0)]),
            world.channel(lab, "member-over-role", overwrites=[(role, 0, dw.SEND_MESSAGES), (me, dw.SEND_MESSAGES, 0, 1)]),
            world.channel(lab, "two-roles", overwrites=[(role, 0, dw.SEND_MESSAGES), (helpers, dw.SEND_MESSAGES, 0)]),
            world.channel(lab, "hidden-but-hers", overwrites=[(lab, 0, dw.VIEW_CHANNEL), (me, dw.VIEW_CHANNEL, 0, 1)]),
            world.channel(lab, "history-closed", overwrites=[(role, 0, dw.READ_MESSAGE_HISTORY)]),
            no_threads, world.thread(no_threads, "a thread there", self.owner)]
        admin = self.admin = world.guild("Admin place", self.owner)
        boss = world.role(admin, "Amika", dw.ADMINISTRATOR, managed_by=self.her)
        world.member(admin, self.her, roles=[boss])
        self.admin_channels = [world.channel(admin, "locked", overwrites=[
            (admin, 0, dw.VIEW_CHANNEL | dw.SEND_MESSAGES), (boss, 0, dw.SEND_MESSAGES), (me, 0, dw.SEND_MESSAGES, 1)])]

    def compare(self, guild_id, channel_ids):
        guild = self.client.get_guild(int(guild_id))
        for cid in channel_ids:
            channel = guild.get_channel_or_thread(int(cid))
            # the bits the service reads (can_write, channel_listing); discord.py also clears, as Discord's client
            # shows, what cannot be used without Send Messages (embeds, files)
            bits = dw.VIEW_CHANNEL | dw.SEND_MESSAGES | dw.SEND_MESSAGES_IN_THREADS | dw.READ_MESSAGE_HISTORY
            self.assertEqual(channel.permissions_for(guild.me).value & bits,
                             self.world.permissions(cid, self.her["id"]) & bits, channel.name)
            self.assertEqual(service.can_write(channel, guild.me), self.world.may_send(cid, self.her["id"]), channel.name)

    async def test_discord_py_computes_the_permissions_discord_does(self):
        self.compare(self.home, (self.general, self.quiet, self.staff, self.lounge, self.ideas, self.cat_post,
                                 self.plans))
        self.compare(self.lab, self.lab_channels)
        self.compare(self.admin, self.admin_channels)
        sent = {name: self.world.may_send(cid, self.her["id"]) for cid in self.lab_channels
                for name in [self.world.channels[cid]["name"]]}
        self.assertEqual(sent, {"her-own-deny": False, "role-over-everyone": True, "member-over-role": True,
                                "two-roles": True, "hidden-but-hers": True, "history-closed": True,
                                "no-thread-talk": True, "a thread there": False})
        self.assertTrue(self.world.may_send(self.admin_channels[0], self.her["id"]))
        await self.world.send("GUILD_MEMBER_UPDATE", self.world.timeout(self.lab, self.her, 600))
        self.compare(self.lab, self.lab_channels)
        self.assertFalse(any(self.world.may_send(cid, self.her["id"]) for cid in self.lab_channels))


# ───────────────────────────── (1) DMs ─────────────────────────────
class DirectMessages(RealDiscord):
    async def test_his_dm_is_his_and_her_answer_goes_back_to_that_dm_notifying_nobody(self):
        [turn] = await self.dm(self.owner, "hi, it's me")
        self.assertEqual(turn["text"], "hi, it's me")
        self.assertEqual(turn["origin"]["audience"], "owner")
        self.assertIs(turn["origin"]["speaker"]["owner"], True)
        [reply] = self.world.her_messages(self.world.dm_channel(self.owner))
        self.assertEqual(reply.body["content"], "mm")
        self.assertEqual(reply.body["allowed_mentions"], {"parse": [], "users": [], "replied_user": True})
        self.assertNotIn("message_reference", reply.body)
        self.assertEqual(self.world.pinged(reply), {"users": [], "roles": [], "everyone": False})

    async def test_a_guests_dm_is_named_and_is_that_guests_own(self):
        [turn] = await self.dm(self.friend, "hello from kiri")
        self.assertEqual(turn["text"], "[Discord: Kiri (@kiri)] hello from kiri")
        self.assertEqual(turn["origin"]["audience"], f"dm:discord:{self.friend['id']}")
        self.assertEqual(self.sent(self.world.dm_channel(self.friend)), ["mm"])
        self.assertIsNone(self.last_ref)              # a line she starts herself never goes to a guest

    async def test_an_account_not_on_the_list_is_told_its_id_once_an_hour(self):
        dm = self.world.dm_channel(self.stranger)
        self.assertEqual(await self.dm(self.stranger, "hey"), [])
        self.assertEqual(await self.dm(self.stranger, "hey??"), [])
        [hint] = self.sent(dm)
        self.assertIn(f"Your Discord user ID is {self.stranger['id']}", hint)
        self.bot.hinted[int(self.stranger["id"])] -= service.HINT_EVERY_S       # an hour later
        self.assertEqual(await self.dm(self.stranger, "hello again"), [])
        self.assertEqual(len(self.sent(dm)), 2)
        self.assertEqual(self.brain.sent, [])

    async def test_a_dm_channel_her_client_never_cached_is_answered_and_found_again_for_a_line_of_her_own(self):
        dm = self.world.dm_channel(self.owner)
        await self.dm(self.owner, "are you up?")
        channel = self.client.get_channel(int(dm))
        self.assertIsNone(channel)                    # discord.py keeps no DM channel of a message it was sent
        self.assertEqual(self.sent(dm), ["mm"])
        self.assertEqual(self.last_ref["chat_id"], dm)
        # a line she starts herself: her last chat is found by a fetch of the channel, which names him as its recipient
        await self.outbox.on_event("begin", {"turn_id": "own-1", "proactive": True})
        await until(lambda: "own-1" in self.outbox.turns, "her own turn to find its chat")
        await self.outbox.on_event("deep_done", {"turn_id": "own-1", "speech": "I was thinking about you"})
        await self.outbox.on_event("end", {"turn_id": "own-1"})
        self.assertIn(("GET", f"/channels/{dm}"), [(r.method, r.path) for r in self.world.requests])
        self.assertEqual(self.sent(dm), ["mm", "I was thinking about you"])


# ───────────────────────────── (2) @mentions in a server channel ─────────────────────────────
class AtMentions(RealDiscord):
    async def her_last(self, cid):
        return self.world.her_messages(cid)[-1].made["id"]

    async def test_an_at_mention_by_a_person_on_the_list_is_answered_in_that_channel(self):
        [turn] = await self.mention(self.general, self.friend, "are you there?")
        self.assertEqual(turn["text"], "[Discord: Kiri (@kiri)] are you there?")
        message = self.got()
        self.assertIsInstance(message.author, discord.Member)
        self.assertIsInstance(message.channel, discord.TextChannel)
        self.assertIn(self.client.user, message.mentions)
        [reply] = self.world.her_messages(self.general)
        self.assertEqual(reply.body["content"], "mm")
        self.assertEqual(self.world.pinged(reply)["users"], [])

    async def test_an_at_mention_by_someone_not_on_the_list_is_told_its_id_there(self):
        self.assertEqual(await self.mention(self.general, self.stranger, "hello?"), [])
        [hint] = self.sent(self.general)
        self.assertIn(f"Your Discord user ID is {self.stranger['id']}", hint)

    async def test_without_the_intent_a_mention_of_her_role_has_no_text_and_everyone_is_no_mention_of_her(self):
        # Discord sends text with a mention of her account only; whether it counts one of her bot's role is
        # Discord's to show (the world sends none): either way, no text is no turn.
        self.assertEqual(await self.post(self.general, self.friend, f"<@&{self.her_role}> hi", roles=[self.her_role]), [])
        self.assertEqual(([r.id for r in self.got().role_mentions], self.got().content), ([int(self.her_role)], ""))
        self.assertEqual(await self.post(self.general, self.friend, "@everyone hi", everyone=True), [])
        self.assertIs(self.got().mention_everyone, True)
        self.assertEqual(self.world.posts(), [])

    async def test_the_hint_meets_a_long_rate_limit_or_a_refusal_and_is_only_logged(self):
        self.world.rate_limit(f"/channels/{self.general}/messages", retry_after=120)
        self.assertEqual(await self.mention(self.general, self.stranger, "hello?"), [])
        # a thread her client does not know, an hour later: can_write cannot tell, and Discord refuses
        self.bot.hinted[int(self.stranger["id"])] -= service.HINT_EVERY_S
        self.world.fail("POST", f"/channels/{self.unseen}/messages", 403, dw.MISSING_PERMISSIONS)
        self.assertEqual(await self.mention(self.unseen, self.stranger, "and here?"), [])
        self.assertEqual([r.status for r in self.world.posts()], [429, 403])
        said = [line for line in self.lines() if "could not send the allow-list hint" in line]
        self.assertEqual(len(said), 2)
        self.assertIn("Too many requests", said[0])

    async def test_a_reply_to_her_that_pings_her_is_answered_and_one_that_does_not_is_not_heard(self):
        await self.mention(self.general, self.owner, "hi")
        mine = await self.her_last(self.general)
        [turn] = await self.post(self.general, self.friend, "haha true", reply_to=mine)    # Discord's default: ping
        self.assertEqual(turn["text"], "[Discord: Kiri (@kiri)] haha true")
        self.assertIsInstance(self.got().reference.resolved, discord.Message)
        # a reference carries no member: discord.py takes her own from its cache (Message._handle_author)
        self.assertIs(self.got().reference.resolved.author, self.got().guild.me)
        # without the Message Content Intent Discord sends such a message with no text, and it is not hers to answer
        self.assertEqual(await self.post(self.general, self.friend, "and this", reply_to=mine, ping=False), [])
        self.assertEqual((self.got().content, self.got().reference.resolved.content), ("", "mm"))


# ───────────────────────────── (3) Server channels on ─────────────────────────────
class Listening(RealDiscord):
    listen = {"enabled": True, "continue_window_s": 120}

    def cast(self, world):
        super().cast(world)
        self.archived = world.thread(self.den, "last week", self.friend, archived=True)
        self.staff_thread = world.thread(self.staff, "rota", self.owner)
        self.mods = world.role(self.home, "mods", 0)

    async def test_a_mention_of_her_bots_role_is_a_mention_of_her_and_another_role_is_not(self):
        # Discord's message box offers her bot and its role for "@Amika", and people often pick the role
        [turn] = await self.post(self.general, self.friend, f"<@&{self.her_role}> are you there?",
                                 roles=[self.her_role])
        self.assertEqual(turn["text"], "[Discord: Kiri (@kiri)] are you there?")
        self.assertIn("@ 了你", turn["context"])
        self.assertEqual(self.got().guild.self_role.id, int(self.her_role))
        self.assertEqual(await self.post(self.den, self.friend, f"<@&{self.mods}> anyone?", roles=[self.mods],
                                         at=2000), [])
        self.assertEqual(await self.post(self.den, self.friend, "@everyone hi", everyone=True, at=2100), [])
        self.assertEqual(self.sent(self.general), ["mm"])

    async def test_her_name_and_her_nickname_on_that_server_wake_her(self):
        [named] = await self.post(self.general, self.friend, "amika, what do you think?")
        self.assertEqual(named["text"], "[Discord: Kiri (@kiri)] amika, what do you think?")
        [nicknamed] = await self.post(self.den, self.owner, "Ami-chan are you there", at=2000)
        self.assertEqual(nicknamed["text"], "[Discord: Sam (@example123)] Ami-chan are you there")
        self.assertEqual(self.client.get_guild(int(self.home)).me.display_name, "Ami-chan")

    async def test_a_follow_up_is_answered_and_overheard_lines_come_with_the_next_turn(self):
        await self.mention(self.general, self.friend, "hey")
        [follow] = await self.post(self.general, self.friend, "so anyway, the trip", at=1010)
        self.assertEqual(follow["text"], "[Discord: Kiri (@kiri)] so anyway, the trip")
        self.assertEqual(await self.post(self.general, self.owner, "pizza tonight?", at=1200), [])
        [later] = await self.mention(self.general, self.friend, "you hungry?", at=1300)
        self.assertIn("pizza tonight?", later["context"])

    async def test_a_message_to_someone_else_is_only_overheard(self):
        await self.mention(self.general, self.friend, "hey")
        to_him = f"<@{self.owner['id']}> you there?"
        self.assertEqual(await self.post(self.general, self.friend, to_him, mentions=[self.owner], at=1005), [])
        self.assertEqual(self.sent(self.general), ["mm"])

    async def test_an_edit_of_a_message_she_answered_is_not_answered_again(self):
        await self.mention(self.general, self.friend, "what time is it")
        edited = {**self.said, "content": f"<@{self.her['id']}> what time is it there?",
                  "edited_timestamp": dw.stamp(5)}
        await self.world.send("MESSAGE_UPDATE", edited)
        await self.settled()
        self.assertEqual((len(self.brain.sent), self.sent(self.general)), (1, ["mm"]))

    async def test_a_thread_a_thread_whose_parent_is_unknown_and_one_her_client_was_never_told_of(self):
        for cid, kind in ((self.plans, discord.Thread), (self.orphan, discord.Thread),
                          (self.unseen, discord.PartialMessageable)):
            [turn] = await self.mention(cid, self.friend, "in here?", at=self.now + 500)
            self.assertIsInstance(self.got().channel, kind)
            self.assertEqual(self.sent(cid), ["mm"], cid)
            if cid == self.orphan:
                self.assertIsNone(self.got().channel.parent)

    async def test_a_forum_post_and_a_voice_channels_text_chat(self):
        for cid, kind in ((self.cat_post, discord.Thread), (self.lounge, discord.VoiceChannel),
                          (self.stage, discord.StageChannel)):
            [turn] = await self.mention(cid, self.friend, "hello", at=self.now + 500)
            self.assertIsInstance(self.got().channel, kind)
            self.assertEqual(self.sent(cid), ["mm"])
        self.assertIsInstance(self.client.get_channel(int(self.ideas)), discord.ForumChannel)

    async def test_system_messages_and_webhooks_are_nobodys_words(self):
        for kind in (dw.PIN, dw.JOIN, dw.BOOST):
            self.assertEqual(await self.post(self.general, self.friend, "amika", kind=kind), [])
        self.assertEqual([m.type for m in self.seen], [discord.MessageType.pins_add, discord.MessageType.new_member,
                                                         discord.MessageType.premium_guild_subscription])
        self.assertEqual(await self.post(self.general, self.friend, "amika, a webhook says hi", webhook=True), [])
        self.assertIsNotNone(self.got().webhook_id)
        self.assertEqual(self.world.posts(), [])

    async def test_a_message_with_no_text_is_not_a_turn_and_text_with_a_file_is(self):
        await self.mention(self.general, self.friend, "look")
        picture = {"id": dw.snowflake(), "filename": "cat.png", "size": 1024, "url": "https://cdn.example/cat.png",
                   "proxy_url": "https://media.example/cat.png", "content_type": "image/png", "width": 64, "height": 64}
        sticker = {"id": dw.snowflake(), "name": "wave", "format_type": 1}
        embed = {"type": "rich", "title": "a card"}
        self.assertEqual(await self.post(self.general, self.friend, "", attachments=[picture], at=1001), [])
        self.assertEqual(await self.post(self.general, self.friend, "", stickers=[sticker], at=1002), [])
        self.assertEqual(await self.post(self.general, self.friend, "", embeds=[embed], at=1003), [])
        [turn] = await self.post(self.general, self.friend, "this one is mine", attachments=[picture], at=1004)
        self.assertEqual(turn["text"], "[Discord: Kiri (@kiri)] this one is mine")
        self.assertEqual(len(self.got().attachments), 1)

    async def test_a_reply_to_her_resolved_unresolved_and_deleted(self):
        await self.mention(self.general, self.owner, "hi")
        mine = self.world.her_messages(self.general)[-1].made["id"]
        await until(lambda: self.client._connection._get_message(int(mine)) is not None, "her message to come back")
        [resolved] = await self.post(self.general, self.friend, "true", reply_to=mine, ping=False, at=2000)
        self.assertEqual(resolved["text"], "[Discord: Kiri (@kiri)] true")
        # Discord did not look the message up: discord.py still has it, as her own message came back to her
        [unresolved] = await self.post(self.general, self.friend, "also true", reply_to=mine, ping=False,
                                       referenced="absent", at=3000)
        self.assertIsNone(self.got().reference.resolved)
        self.assertEqual(unresolved["text"], "[Discord: Kiri (@kiri)] also true")
        # deleted: nothing says whose it was, so it is a message like any other
        self.world.delete(mine)
        self.assertEqual(await self.post(self.general, self.friend, "gone now", reply_to=mine, ping=False,
                                         referenced=None, at=4000), [])
        self.assertIsInstance(self.got().reference.resolved, discord.DeletedReferencedMessage)

    async def test_a_reply_that_pings_her_is_told_to_her_as_a_reply(self):
        await self.mention(self.general, self.owner, "hi")
        mine = self.world.her_messages(self.general)[-1].made["id"]
        # Discord's default reply pings her, and so puts her in message.mentions; it is still a reply, not an @
        [reply] = await self.post(self.general, self.friend, "true", reply_to=mine, at=2000)
        self.assertIn(self.client.user, self.got().mentions)
        self.assertIn("直接回复你上一条消息", reply["context"])
        self.assertNotIn("@ 了你", reply["context"])
        [both] = await self.post(self.general, self.friend, f"<@{self.her['id']}> and you?", reply_to=mine, at=3000)
        self.assertIn("@ 了你", both["context"])                  # her @ in its text too: an @mention

    async def test_an_archived_thread_comes_back_and_a_thread_of_a_channel_she_is_let_into_is_known(self):
        home = self.client.get_guild(int(self.home))
        # Archived when she connected, so not in GUILD_CREATE: its first message comes before Discord says what it
        # is. On a server with no channel open to everyone that is answered all the same.
        await self.mention(self.archived, self.friend, "remember this?")
        self.assertIsInstance(self.got().channel, discord.PartialMessageable)
        await self.world.send("THREAD_UPDATE", self.world.unarchive(self.archived))
        self.assertIsInstance(home.get_thread(int(self.archived)), discord.Thread)
        await self.mention(self.archived, self.friend, "and now?", at=2000)
        self.assertIsInstance(self.got().channel, discord.Thread)
        self.assertEqual(self.sent(self.archived), ["mm", "mm"])
        # Her role is let into #staff: Discord sends the channel, then its active threads (THREAD_LIST_SYNC).
        self.assertIsNone(home.get_thread(int(self.staff_thread)))
        self.world.overwrite(self.staff, self.her_role, dw.VIEW_CHANNEL)
        await self.world.send("CHANNEL_UPDATE", self.world.channel_update(self.staff))
        await self.world.send("THREAD_LIST_SYNC", self.world.thread_list_sync(self.home, [self.staff]))
        await self.mention(self.staff_thread, self.owner, "rota?", at=3000)
        self.assertIsInstance(self.got().channel, discord.Thread)
        self.assertEqual(self.sent(self.staff_thread), ["mm"])


# ───────────────────────────── (4) joining in ─────────────────────────────
async def advisor_yes(ask):
    advisor_yes.asks.append(ask)
    return 1.0


class JoiningIn(RealDiscord):
    listen = {"enabled": True, "continue_window_s": 0,
              "chime": {"enabled": True, "advisor": "yes", "cooldown_s": 600, "per_hour": 60}}

    async def asyncSetUp(self):
        advisor_yes.asks = []
        patcher = mock.patch.dict(advisors.CHIME_ADVISORS, {"yes": lambda settings: advisor_yes})
        patcher.start()
        self.addCleanup(patcher.stop)
        await super().asyncSetUp()

    async def test_she_joins_a_conversation_the_advisor_puts_her_in_and_it_is_asked_with_her_names_there(self):
        [turn] = await self.post(self.general, self.friend, "pizza or sushi tonight?", at=1000, answer="sushi!")
        self.assertEqual(turn["text"], "[Discord: Kiri (@kiri)] pizza or sushi tonight?")
        self.assertEqual(await self.post(self.general, self.owner, "sushi it is", at=1001), [])     # the cooldown
        [ask] = advisor_yes.asks
        self.assertEqual(ask.said.text, "pizza or sushi tonight?")
        self.assertEqual(set(ask.names), {"amika", "Amika", "Ami-chan"})       # her username, global name, nickname
        self.assertEqual(self.sent(self.general), ["sushi!"])


# ───────────────────────────── (5) a channel open to everyone ─────────────────────────────
class OpenToEveryone(RealDiscord):
    def listening(self):
        return {"enabled": True, "places": {
            self.lobby: {"hear": "humans", "budget": {"per_hour": 2, "per_day": 10}},
            self.shut: {"hear": "humans"}, self.backroom: {"hear": "humans"}}}

    async def test_a_stranger_gets_a_discord_reply_that_pings_only_them_with_links_and_mentions_taken_out(self):
        relay = (f"see https://example.com/x and <@{self.friend['id']}> or <@&{self.plaza_role}> @everyone, "
                 "and www.example.org too")
        [turn] = await self.mention(self.lobby, self.stranger, "who is around?", answer=relay)
        self.assertEqual(turn["text"], "[Discord: 「Lurker」 (@lurker)] who is around?")
        [reply] = self.world.her_messages(self.lobby)
        body = reply.body
        self.assertEqual(body["message_reference"], {"type": 0, "message_id": int(self.said["id"]),
                                                     "channel_id": int(self.lobby), "guild_id": int(self.plaza),
                                                     "fail_if_not_exists": True})
        self.assertEqual(body["allowed_mentions"], {"parse": [], "replied_user": True})
        self.assertEqual(body["flags"], 4)                       # SUPPRESS_EMBEDS: no link unfurls
        self.assertEqual(self.world.pinged(reply), {"users": [self.stranger["id"]], "roles": [], "everyone": False})
        for gone in ("https://", "www.", "<@", "@everyone"):
            self.assertNotIn(gone, body["content"])
        self.assertEqual(reply.made["type"], dw.REPLY)

    async def test_the_budget_of_the_channel_holds(self):
        answered = [len(await self.mention(self.lobby, author, "hello", at=1000 + 60 * n))
                    for n, author in enumerate((self.stranger, self.friend, self.owner, self.stranger))]
        self.assertEqual(answered, [1, 1, 1, 0])                 # his own turns count and are never refused (D3)
        self.assertEqual(len(self.sent(self.lobby)), 3)

    async def test_the_message_she_answers_is_deleted_meanwhile_and_nothing_of_her_turn_is_posted(self):
        await self.mention(self.lobby, self.stranger, "tell me something", answer=None)
        await self.world.send("MESSAGE_DELETE", self.world.delete(self.said["id"]))
        await self.answer("here is something", quick="hmm")
        [refused] = self.world.posts(self.lobby)
        self.assertEqual((refused.status, refused.made), (400, None))
        self.assertTrue(any("the message she answers is gone" in line for line in self.lines()))
        self.assertEqual((self.brain.protects, self.brain.spoken), (0, []))

    async def test_an_author_who_is_no_member_any_more_is_a_user_and_is_answered(self):
        self.world.leave(self.plaza, self.stranger)
        await self.world.send("GUILD_MEMBER_REMOVE", {"guild_id": self.plaza, "user": self.stranger})
        [turn] = await self.mention(self.lobby, self.stranger, "still here?")
        self.assertIs(type(self.got().author), discord.User)
        self.assertEqual(turn["text"], "[Discord: 「Lurker」 (@lurker)] still here?")
        [reply] = self.world.her_messages(self.lobby)
        self.assertEqual(self.world.pinged(reply)["users"], [self.stranger["id"]])

    async def test_where_her_role_may_not_send_no_turn_starts_until_it_may(self):
        channel = self.client.get_channel(int(self.shut))
        self.assertFalse(service.can_write(channel, channel.guild.me))
        self.assertEqual(await self.mention(self.shut, self.stranger, "hello?"), [])
        self.assertEqual(await self.mention(self.shut, self.stranger, "hello??", at=1100), [])
        self.assertEqual((self.brain.sent, self.world.posts(self.shut)), ([], []))
        self.assertEqual(sum("may not send messages there" in line for line in self.lines()), 1)
        self.world.overwrite(self.shut, self.plaza_role)        # a moderator gives her Send Messages there
        await self.world.send("CHANNEL_UPDATE", self.world.channel_update(self.shut))
        self.assertTrue(service.can_write(channel, channel.guild.me))
        [turn] = await self.mention(self.shut, self.stranger, "and now?", at=1200)
        self.assertEqual(self.sent(self.shut), ["mm"])

    async def test_a_channel_she_cannot_see_is_one_she_cannot_write_in(self):
        channel = self.client.get_channel(int(self.backroom))
        self.assertFalse(channel.permissions_for(channel.guild.me).view_channel)
        self.assertFalse(service.can_write(channel, channel.guild.me))


# ───────────────────────────── (6) bots ─────────────────────────────
class Companions(RealDiscord):
    def listening(self):
        return {"enabled": True, "places": {self.side: {"hear": "humans", "answer_bots": True}}}

    async def test_a_companion_on_the_list_is_answered_as_a_bot_and_never_pinged(self):
        [turn] = await self.mention(self.general, self.companion, "hello amika")
        self.assertEqual(turn["text"], "[Discord: Mira (@mira_bot)] hello amika")
        self.assertEqual(turn["origin"]["audience"], f"room:discord:{self.general}")
        [reply] = self.world.her_messages(self.general)
        self.assertEqual(self.world.pinged(reply)["users"], [])
        self.assertFalse(reply.body["allowed_mentions"].get("replied_user", False))

    async def test_a_bot_that_is_not_on_the_list_is_ignored_without_a_hint(self):
        self.assertEqual(await self.mention(self.general, self.other_bot, "beep"), [])
        self.assertEqual(await self.dm(self.other_bot, "beep"), [])
        self.assertEqual(self.world.posts(), [])

    async def test_in_a_channel_open_to_everyone_a_companion_is_answered_with_a_reply_that_pings_nobody(self):
        [turn] = await self.mention(self.side, self.other_bot, "hi there")
        [reply] = self.world.her_messages(self.side)
        self.assertEqual(reply.body["message_reference"]["message_id"], int(self.said["id"]))
        self.assertEqual(self.world.pinged(reply), {"users": [], "roles": [], "everyone": False})


# ───────────────────────────── (7) long answers and refusals ─────────────────────────────
class Refusals(RealDiscord):
    def cast(self, world):
        super().cast(world)
        # a channel of his where her role may not read the history: Discord refuses a reply there (160002)
        self.diary = world.channel(self.home, "diary", parent=self.chat, position=8,
                                   overwrites=[(self.her_role, 0, dw.READ_MESSAGE_HISTORY)])

    def listening(self):
        return {"enabled": True, "places": {self.lobby: {"hear": "humans"}, self.den: {"reply_to": True},
                                            self.diary: {"reply_to": True}}}

    async def test_an_answer_longer_than_2000_characters_goes_in_pieces_discord_takes(self):
        answer = " ".join(f"word{n}" for n in range(900))
        await self.mention(self.general, self.friend, "tell me everything", answer=answer)
        pieces = self.sent(self.general)
        self.assertGreater(len(pieces), 2)
        self.assertTrue(all(len(piece) <= 2000 for piece in pieces))
        self.assertEqual(" ".join(pieces), answer)
        self.assertEqual([r.status for r in self.world.posts(self.general)], [200] * len(pieces))

    async def refused_with(self, status, body, cid=None, times=2):
        cid = cid or self.general
        self.world.fail("POST", f"/channels/{cid}/messages", status, body, times=times)
        await self.mention(cid, self.friend, "hi", quick="hmm", answer="the rest")
        return self.world.posts(cid)

    async def test_missing_permissions_missing_access_and_an_unknown_channel_cost_one_request_a_line(self):
        for status, body in ((403, dw.MISSING_PERMISSIONS), (403, dw.MISSING_ACCESS), (404, dw.UNKNOWN_CHANNEL)):
            self.world.requests.clear()
            posts = await self.refused_with(status, body)
            self.assertEqual([r.status for r in posts], [status, status], body)
        warned = [line for line in self.lines() if "could not send to" in line]
        self.assertEqual(len(warned), 6)
        self.assertIn("403 Forbidden (error code: 50013): Missing Permissions", warned[0])
        self.assertEqual((self.brain.protects, self.brain.spoken), (0, []))     # nothing of those turns is hers
        self.assertEqual((self.bot.status["connected"], self.bot.status["error"]), (True, ""))

    async def test_a_dm_that_refuses_her(self):
        self.world.closed_dms.add(self.owner["id"])
        await self.dm(self.owner, "hi", quick="hmm", answer="the rest")
        dm = self.world.dm_channel(self.owner)
        self.assertEqual([r.status for r in self.world.posts(dm)], [403, 403])
        self.assertTrue(any("Cannot send messages to this user" in line for line in self.lines()))

    async def test_a_rate_limit_once_is_waited_out_by_discord_py_and_the_message_arrives(self):
        self.world.rate_limit(f"/channels/{self.general}/messages")
        await self.mention(self.general, self.friend, "hi")
        self.assertEqual([r.status for r in self.world.posts(self.general)], [429, 200])
        self.assertEqual(self.sent(self.general), ["mm"])

    async def test_a_rate_limit_that_holds_costs_discord_py_s_five_tries_a_line_and_no_more(self):
        self.world.rate_limit(f"/channels/{self.general}/messages", times=10)
        await self.mention(self.general, self.friend, "hi", quick="hmm", answer="the rest")
        self.assertEqual([r.status for r in self.world.posts(self.general)], [429] * 10)
        self.world.rate_limit(f"/channels/{self.lobby}/messages", times=10)
        await self.mention(self.lobby, self.stranger, "hi", quick="hmm", answer="the rest", at=2000)
        self.assertEqual([r.status for r in self.world.posts(self.lobby)], [429] * 5)     # public: the turn ends

    async def test_a_long_rate_limit_is_not_waited_out_with_every_other_turn_held_behind_it(self):
        # Discord answers her second message with 429 and ten minutes to wait. Unbounded, discord.py sleeps that long
        # inside channel.send, five times over, while her turn holds its lock and every other turn, a DM of his
        # too, waits behind it.
        self.world.rate_limit(f"/channels/{self.general}/messages", times=5, retry_after=600.0, after=1)
        await self.mention(self.general, self.friend, "hi", answer=None)
        [turn_id] = self.outbox.turns
        await self.outbox.on_event("surface_done", {"turn_id": turn_id, "reply": "hmm", "mode": "think"})
        await asyncio.wait_for(self.outbox.on_event("deep_done", {"turn_id": turn_id, "speech": "the rest"}), 5)
        await self.outbox.on_event("end", {"turn_id": turn_id})
        self.assertEqual([r.status for r in self.world.posts(self.general)], [200, 429])
        self.assertTrue(any("could not send to" in line and "Too many requests" in line for line in self.lines()))
        await self.dm(self.owner, "are you free?", at=2000)
        self.assertEqual(self.sent(self.world.dm_channel(self.owner)), ["mm"])

    async def test_discord_py_keeps_to_a_bucket_discord_announces_and_meets_no_429(self):
        self.world.bucket("POST", f"/channels/{self.general}/messages", limit=1, window_s=0.3)
        await self.mention(self.general, self.friend, "hi", quick="hmm", answer="the rest")
        first, second = self.world.posts(self.general)
        self.assertEqual((first.status, second.status), (200, 200))
        self.assertGreaterEqual(second.at - first.at, 0.25)      # it waited out X-RateLimit-Reset-After first
        self.assertEqual(self.sent(self.general), ["hmm", "the rest"])

    async def her_line_meets_a_bucket_of(self, limit):
        """Her two lines in #general, which Discord says allows `limit` messages in the next two minutes."""
        self.world.bucket("POST", f"/channels/{self.general}/messages", limit=limit, window_s=120)
        await self.mention(self.general, self.friend, "hi", quick="hmm", answer="the rest")
        self.assertEqual(self.sent(self.general), ["hmm"])
        self.assertTrue(any("could not send to" in line and "Too many requests" in line for line in self.lines()))
        await self.dm(self.owner, "are you free?", at=2000)                    # nothing else waits behind it
        self.assertEqual(self.sent(self.world.dm_channel(self.owner)), ["mm"])
        return [r.status for r in self.world.posts(self.general)]

    async def test_a_spent_bucket_that_resets_after_more_than_30_s_refuses_her_next_line_at_once(self):
        # discord.py does not sleep out a Reset-After over max_ratelimit_timeout: it sends, and Discord says 429
        self.assertEqual(await self.her_line_meets_a_bucket_of(1), [200, 429])

    async def test_a_bucket_that_resets_after_more_than_30_s_refuses_her_next_line_before_it_is_sent(self):
        # With requests left in it, discord.py refuses the next one itself (Ratelimit.acquire) and Discord is never
        # asked: the cost of max_ratelimit_timeout on a route whose window Discord gives as longer than 30 s
        self.assertEqual(await self.her_line_meets_a_bucket_of(5), [200])

    async def test_a_timeout_of_her_bot_on_a_server_stops_her_answering_there(self):
        await self.world.send("GUILD_MEMBER_UPDATE", self.world.timeout(self.home, self.her, 3600))
        channel = self.client.get_channel(int(self.general))
        self.assertTrue(channel.guild.me.is_timed_out())
        self.assertFalse(service.can_write(channel, channel.guild.me))
        self.assertEqual(channel.permissions_for(channel.guild.me).value,
                         self.world.permissions(self.general, self.her["id"]))      # View and Read History only
        self.assertEqual(await self.mention(self.general, self.friend, "hi"), [])
        self.assertEqual((self.brain.sent, self.world.posts()), ([], []))

    async def test_a_server_error_is_not_tried_again_by_the_service(self):
        posts = await self.refused_with(503, {"message": "Service Unavailable", "code": 0})
        self.assertEqual([r.status for r in posts], [503, 503])

    async def test_in_a_channel_that_answers_with_a_reply_a_refusal_is_not_sent_again_plain(self):
        posts = await self.refused_with(403, dw.MISSING_PERMISSIONS, cid=self.den, times=4)
        self.assertEqual([("message_reference" in r.body, r.status) for r in posts], [(True, 403), (True, 403)])
        # nor after a server error, when Discord may have posted it all the same
        self.world.requests.clear()
        self.world.rules.clear()
        self.world.fail("POST", f"/channels/{self.den}/messages", 503, {"message": "Service Unavailable", "code": 0})
        await self.mention(self.den, self.friend, "and now?", at=2000)
        self.assertEqual([(r.status, "message_reference" in r.body) for r in self.world.posts(self.den)], [(503, True)])
        self.assertFalse(any("sending it plain" in line for line in self.lines()))

    async def test_in_a_channel_that_answers_with_a_reply_a_closed_history_sends_it_plain(self):
        await self.mention(self.diary, self.friend, "hi", quick="hmm", answer="the rest")
        posts = self.world.posts(self.diary)
        self.assertEqual([("message_reference" in r.body, r.status) for r in posts],
                         [(True, 403), (False, 200), (False, 200)])
        self.assertEqual(posts[0].made, None)
        self.assertTrue(any("sending it plain" in line and "160002" in line for line in self.lines()))

    async def test_where_she_answers_with_a_reply_and_the_message_is_deleted_meanwhile_discord_posts_it_plain(self):
        # Outside a public place the reference asks Discord not to fail (fail_if_not_exists false): Discord posts the
        # same message without the reply, and the service is never refused.
        await self.mention(self.den, self.friend, "what was that?", answer=None)
        await self.world.send("MESSAGE_DELETE", self.world.delete(self.said["id"]))
        await self.answer("a song", quick="hmm")
        posts = self.world.posts(self.den)
        self.assertEqual([(r.body["message_reference"]["fail_if_not_exists"], r.status, r.made["type"])
                          for r in posts[:1]], [(False, 200, dw.DEFAULT)])
        self.assertEqual(self.sent(self.den), ["hmm", "a song"])
        self.assertFalse(any("sending it plain" in line for line in self.lines()))

    async def test_in_public_the_first_refusal_ends_the_turn_and_a_piece_after_it_is_never_posted(self):
        self.world.fail("POST", f"/channels/{self.lobby}/messages", 403, dw.MISSING_PERMISSIONS, after=1)
        answer = " ".join(f"word{n}" for n in range(900))
        await self.mention(self.lobby, self.stranger, "tell me everything", answer=answer)
        self.assertEqual([r.status for r in self.world.posts(self.lobby)], [200, 403])
        self.assertEqual(self.brain.protects, 1)                 # what was posted stays in her history
        self.assertEqual(len(self.brain.spoken), 1)

    async def test_the_hint_for_an_account_not_on_the_list_is_not_tried_where_she_may_not_send(self):
        self.assertEqual(await self.mention(self.quiet, self.stranger, "hello?"), [])
        self.assertEqual(self.world.posts(self.quiet), [])
        self.assertEqual(sum("may not send messages there" in line for line in self.lines()), 1)


# ───────────────────────────── (8) the Setup page's channel list ─────────────────────────────
class SetupChannelList(RealDiscord):
    def cast(self, world):
        super().cast(world)
        odd = self.odd = world.guild("Ünïcode 🌸 \"quotes\" & <tags>", self.owner)
        role = world.role(odd, "Amika", PERMITTED, managed_by=self.her)
        world.member(odd, self.her, roles=[role])
        games = world.channel(odd, "🎮 Games ・ 遊び", dw.CATEGORY, position=0)
        self.odd_text = world.channel(odd, "général-ö", parent=games, position=0)
        self.odd_voice = world.channel(odd, "Sprach Kanal 🎧", dw.VOICE, parent=games, position=1)
        self.odd_rtl = world.channel(odd, "שלום-עולם", position=0)
        # a media channel (posts only, as a forum; discord.py makes a ForumChannel of it) where she may start posts
        self.gallery = world.channel(odd, "gallery", dw.MEDIA, parent=games, position=2,
                                     overwrites=[(role, dw.SEND_MESSAGES, dw.SEND_MESSAGES_IN_THREADS)])
        # a forum where she may start posts (Send Messages) and may not write in them (Send Messages in Threads)
        self.board = world.channel(self.home, "board", dw.FORUM, parent=self.chat, position=7,
                                   overwrites=[(self.her_role, dw.SEND_MESSAGES, dw.SEND_MESSAGES_IN_THREADS)])
        self.board_post = world.thread(self.board, "rules of the board", self.owner)

    async def listing(self, **headers):
        app = service.build_app(self)
        runner = aiohttp.web.AppRunner(app, access_log=None)
        await runner.setup()
        site = aiohttp.web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        self.addAsyncCleanup(runner.cleanup)
        port = site._server.sockets[0].getsockname()[1]
        async with aiohttp.ClientSession() as session:
            async with session.get(f"http://127.0.0.1:{port}/api/channels", headers=headers) as response:
                return response.status, await response.json()

    async def test_the_listing_names_real_servers_channels_and_threads_with_what_her_bot_may_do(self):
        status, answer = await self.listing()
        self.assertEqual((status, answer["ok"], answer["connected"]), (200, True, True))
        servers = {server["id"]: server for server in answer["servers"]}
        self.assertEqual([s["name"] for s in answer["servers"]],
                         ["Open Plaza", "Sam's place", "Ünïcode 🌸 \"quotes\" & <tags>"])
        home = [(c["name"], c["kind"], c["category"], c["parent"]) for c in servers[self.home]["channels"]]
        self.assertEqual(home, [
            ("general", "text", "Chat", ""), ("plans", "thread", "Chat", "general"), ("den", "text", "Chat", ""),
            ("news", "news", "Chat", ""), ("quiet", "text", "Chat", ""), ("ideas", "forum", "Chat", ""),
            ("a name for the cat", "thread", "Chat", "ideas"), ("board", "forum", "Chat", ""),
            ("rules of the board", "thread", "Chat", "board"), ("Lounge", "voice", "Voice", ""),
            ("Stage", "stage", "Voice", "")])
        for server in answer["servers"]:
            for channel in server["channels"]:
                self.assertEqual(channel["can_send"], self.world.may_answer(channel["id"], self.her["id"]), channel)
                self.assertEqual(channel["can_read_history"], bool(
                    self.world.permissions(channel["id"], self.her["id"]) & dw.READ_MESSAGE_HISTORY), channel)
        quiet = next(c for c in servers[self.home]["channels"] if c["name"] == "quiet")
        self.assertIs(quiet["can_send"], False)
        board = next(c for c in servers[self.home]["channels"] if c["name"] == "board")
        self.assertIs(board["can_send"], False)              # nothing she says in a forum is outside its posts
        self.assertNotIn("staff", [c["name"] for c in servers[self.home]["channels"]])       # she cannot see it
        self.assertNotIn("backroom", [c["name"] for c in servers[self.plaza]["channels"]])
        odd = [(c["name"], c["kind"], c["category"]) for c in servers[self.odd]["channels"]]
        self.assertEqual(odd, [("שלום-עולם", "text", ""), ("général-ö", "text", "🎮 Games ・ 遊び"),
                               ("gallery", "forum", "🎮 Games ・ 遊び"), ("Sprach Kanal 🎧", "voice", "🎮 Games ・ 遊び")])
        self.assertIsInstance(self.client.get_channel(int(self.gallery)), discord.ForumChannel)
        self.assertEqual(answer["people"][self.friend["id"]], {"handle": "kiri", "name": "Kiri", "bot": False})
        self.assertEqual(answer["people"][self.companion["id"]]["bot"], True)

    async def test_a_page_of_another_site_is_refused_the_listing(self):
        status, answer = await self.listing(Origin="https://example.com")
        self.assertEqual((status, answer["ok"]), (403, False))


# ───────────────────────────── (9) intents and tokens ─────────────────────────────
class IntentRefused(RealDiscord):
    """Server channels on, and the Message Content Intent not ticked in the Developer Portal."""
    listen = {"enabled": True}
    grants_content = False

    async def test_she_connects_again_without_listening_and_answers_mentions_only(self):
        first, second = self.world.gateways
        self.assertEqual((first.intents.message_content, second.intents.message_content), (True, False))
        self.assertEqual(first.names, [])                        # Discord closed it (4014) before READY
        self.assertTrue(any("Message Content Intent is not granted" in line for line in self.lines()))
        self.assertTrue(self.bot.status["connected"])
        self.assertTrue(self.bot.status["listen"].startswith("mention-only"))
        self.assertEqual(self.bot.status["error"], "")
        self.assertEqual(await self.post(self.general, self.friend, "amika?"), [])
        self.assertEqual(len(await self.mention(self.general, self.friend, "amika?", at=1001)), 1)

    async def test_once_the_intent_is_granted_a_reconnect_listens(self):
        self.world.grants_content = True
        await self.start_bot()                  # Reconnect on the Setup page: her bot is started again
        self.assertEqual(self.bot.status["listen"], "on")
        self.assertIs(self.world.gateways[-1].intents.message_content, True)
        self.assertEqual(len(await self.post(self.general, self.friend, "amika?")), 1)


class WrongToken(RealDiscord):
    token = "a-token-discord-does-not-know"

    async def test_a_wrong_token_is_said_on_the_setup_page_and_nothing_connects(self):
        self.assertEqual(self.bot.status["error"], "token rejected by Discord — reset it in the Developer Portal")
        self.assertFalse(self.bot.status["connected"])
        self.assertEqual([(r.method, r.path, r.status) for r in self.world.requests], [("GET", "/users/@me", 401)])
        self.assertEqual(self.world.gateways, [])


class LoginRateLimited(RealDiscord):
    """Discord answers her login with a 429 and two minutes to wait, longer than discord.py waits out for her
    (max_ratelimit_timeout). Her wait is cut to a moment here (LOGIN_WAIT_MAX_S)."""

    def cast(self, world):
        super().cast(world)
        world.rate_limit("/users/@me", method="GET", retry_after=120)

    async def asyncSetUp(self):
        patcher = mock.patch.object(service, "LOGIN_WAIT_MAX_S", 0.05)
        patcher.start()
        self.addCleanup(patcher.stop)
        await super().asyncSetUp()

    async def test_she_waits_as_discord_asks_and_logs_in_again(self):
        await until(lambda: self.bot.status["connected"], "her bot to log in again")
        logins = [(r.path, r.status) for r in self.world.requests if r.path.startswith(("/users/@me", "/oauth2"))]
        self.assertEqual(logins, [("/users/@me", 429), ("/users/@me", 200), ("/oauth2/applications/@me", 200)])
        self.assertTrue(any("asked her bot to wait 120 s" in line for line in self.lines()))
        self.assertEqual(self.bot.status["error"], "")
        await until(lambda: self.bot.looked_up == self.bot.epoch, "her bot to look up the allowed accounts")
        await self.dm(self.owner, "there you are")
        self.assertEqual(self.sent(self.world.dm_channel(self.owner)), ["mm"])


class Connection(RealDiscord):
    async def test_a_dropped_connection_is_resumed_by_discord_py_and_she_answers_on_it(self):
        self.world.drop(1006)
        await until(lambda: len(self.world.gateways) == 2 and "RESUMED" in self.world.gateways[-1].names
                    and self.bot.status["connected"], "discord.py to resume the session")
        self.assertEqual(len(self.client.guilds), 2)            # what it knew is kept across a resume
        await self.mention(self.general, self.friend, "still there?")
        self.assertEqual(self.sent(self.general), ["mm"])

    async def test_a_token_reset_while_she_is_online_is_said_as_a_rejected_token(self):
        self.world.token = "the-token-after-a-reset"
        self.world.drop(4004)                                    # Discord: "Authentication failed"
        await until(lambda: self.bot.task.done(), "her bot to stop")
        self.assertEqual((self.bot.status["connected"], self.bot.status["error"]),
                         (False, "token rejected by Discord — reset it in the Developer Portal"))
        self.assertTrue(self.client.is_closed())

    async def test_a_save_that_starts_her_bot_again_closes_the_old_connection_and_opens_a_new_one(self):
        old = self.client
        await self.start_bot()
        self.assertTrue(old.is_closed())
        self.assertEqual([ws.open for ws in self.world.gateways], [False, True])
        self.assertIsNot(self.client, old)
        await self.mention(self.general, self.friend, "hi")
        self.assertEqual(self.sent(self.general), ["mm"])

    async def test_the_allowed_accounts_are_fetched_and_one_discord_does_not_know_is_said_once(self):
        fetched = sorted(r.path for r in self.world.requests if r.path.startswith("/users/") and r.path != "/users/@me")
        self.assertEqual(fetched, sorted(f"/users/{u['id']}" for u in (self.owner, self.friend, self.companion)))
        self.cfg["discord"]["allowed_users"].append(123456789012345678)          # a deleted account
        await self.start_bot()
        await self.dm(self.owner, "hi")
        self.assertEqual(self.sent(self.world.dm_channel(self.owner)), ["mm"])
        [said] = [line for line in self.lines() if "could not look up" in line]
        self.assertIn("404 Not Found (error code: 10013): Unknown User", said)

    async def test_her_client_keeps_no_account_but_her_own_so_an_account_added_later_is_fetched_too(self):
        # Without the members intent discord.py stores no user it reads (store_user_no_intents), not even the
        # author of a message it was just handed: get_user finds none, and _people asks Discord.
        await self.dm(self.stranger, "hi")
        await self.mention(self.general, self.friend, "hello")
        self.assertEqual([self.client.get_user(int(u["id"])) for u in (self.stranger, self.friend)], [None, None])
        self.assertIs(self.client.get_user(int(self.her["id"])), self.client.user)
        self.cfg["discord"]["allowed_users"].append(int(self.stranger["id"]))
        before = len(self.world.requests)
        await self.start_bot()
        fetched = [r.path for r in self.world.requests[before:] if r.path.startswith("/users/") and r.path != "/users/@me"]
        self.assertEqual(fetched, [f"/users/{self.stranger['id']}"])          # the others are known since the start

    async def test_while_her_gateway_is_away_the_status_says_so_and_her_own_line_still_goes_out(self):
        dm = self.world.dm_channel(self.owner)
        await self.dm(self.owner, "hi")
        self.world.held = asyncio.Event()                # the gateway cannot be reached for a while (HTTP can)
        self.world.drop(1006)
        await until(lambda: not self.bot.status["connected"], "the status to say her bot is away")
        self.assertEqual(self.bot.status["error"], "")   # no error: discord.py connects again by itself
        await self.outbox.on_event("begin", {"turn_id": "own-1", "proactive": True})
        await until(lambda: "own-1" in self.outbox.turns, "her own turn to find its chat")
        await self.outbox.on_event("deep_done", {"turn_id": "own-1", "speech": "back soon?"})
        await self.outbox.on_event("end", {"turn_id": "own-1"})
        self.assertEqual(self.sent(dm), ["mm", "back soon?"])
        self.world.held.set()
        await until(lambda: self.bot.status["connected"] and "RESUMED" in self.world.gateways[-1].names,
                    "the status to say she is back")
        # A sleep, after which Discord has let the session go: on_ready says she is back
        self.world.held, self.world.resumable = asyncio.Event(), False
        self.world.drop(4000)
        await until(lambda: not self.bot.status["connected"], "the status to say her bot is away again")
        self.world.held.set()
        await until(lambda: self.bot.status["connected"] and len(self.world.gateways) == 4,
                    "her client to identify again")
        self.assertEqual(sum("connection to Discord dropped" in line for line in self.lines()), 2)

    async def test_discord_asks_her_client_to_reconnect_and_it_resumes(self):
        await self.world.op(dw.RECONNECT)
        await until(lambda: len(self.world.gateways) == 2 and "RESUMED" in self.world.gateways[-1].names,
                    "discord.py to resume the session")
        self.assertEqual([ws.resumed for ws in self.world.gateways], [False, True])
        await self.mention(self.general, self.friend, "still there?")
        self.assertEqual(self.sent(self.general), ["mm"])

    async def test_after_a_sleep_her_session_is_gone_and_her_client_identifies_again_with_a_new_cache(self):
        await self.mention(self.general, self.owner, "hi")
        mine = int(self.world.her_messages(self.general)[-1].made["id"])
        old = self.client.get_channel(int(self.general))
        # The PC slept: Discord's heartbeat answers stopped, so her client closed the connection (4000), and by the
        # time it is back Discord has let the session go: INVALID_SESSION, a new IDENTIFY, a new READY.
        self.world.resumable = False
        self.world.drop(4000)
        await until(lambda: len(self.world.gateways) == 3 and self.world.gateways[-1].names.count("GUILD_CREATE") == 2
                    and self.client.get_channel(int(self.general)) is not None, "her client to identify again")
        self.assertEqual([ws.resumed for ws in self.world.gateways], [False, True, False])
        self.assertEqual(self.world.gateways[1].names, [])                     # told INVALID_SESSION at once
        self.assertIsNot(self.client.get_channel(int(self.general)), old)     # parse_ready emptied the cache
        # Her messages from before are no longer in discord.py's cache: a reply to one that Discord sends without
        # the message it replies to is no longer known to be a reply to her.
        self.assertIsNone(self.client._connection._get_message(mine))
        await until(lambda: self.bot.status["connected"], "on_ready")
        await self.mention(self.general, self.friend, "still there?", at=2000)
        self.assertEqual(self.sent(self.general), ["mm", "mm"])


# ───────────────────────────── and the rest of the series, once on real objects ─────────────────────────────
class TheRestOnRealObjects(RealDiscord):
    sfx_emoji = True

    def listening(self):
        return {"enabled": True, "never_say": ["the secret plan"],
                "places": {self.lobby: {"hear": "humans"}, self.side: {"hear": "humans"}}}

    def cast(self, world):
        super().cast(world)
        self.lobby_thread = world.thread(self.lobby, "side talk", self.stranger, cached=False)

    async def test_a_line_of_her_own_goes_to_his_server_channel(self):
        await self.mention(self.general, self.owner, "hi")
        await self.outbox.on_event("begin", {"turn_id": "own-1", "proactive": True})
        await until(lambda: "own-1" in self.outbox.turns, "her own turn to find its chat")
        await self.outbox.on_event("deep_done", {"turn_id": "own-1", "speech": "@kiri come look"})
        await self.outbox.on_event("end", {"turn_id": "own-1"})
        mine = self.world.her_messages(self.general)[-1]
        self.assertEqual(mine.body["content"], f"<@{self.friend['id']}> come look")
        self.assertEqual(self.world.pinged(mine)["users"], [self.friend["id"]])

    async def test_a_never_say_entry_holds_her_turn_back_in_a_channel_open_to_everyone(self):
        await self.mention(self.lobby, self.stranger, "what is the plan?", answer="the secret plan is cake")
        self.assertEqual(self.world.posts(self.lobby), [])
        await self.mention(self.lobby, self.stranger, "and otherwise?", answer="cake", at=2000)
        self.assertEqual(self.sent(self.lobby), ["cake"])

    async def test_her_sound_tags_arrive_as_emoji(self):
        await self.dm(self.owner, "tell me a joke", answer="【Laugh】 that one is old")
        self.assertEqual(self.sent(self.world.dm_channel(self.owner)), ["😆 that one is old"])

    async def test_a_thread_of_a_channel_open_to_everyone_her_client_does_not_know_yet_is_not_heard(self):
        self.assertEqual(await self.mention(self.lobby_thread, self.stranger, "in here?"), [])
        self.assertIsInstance(self.got().channel, discord.PartialMessageable)
        self.assertTrue(any("is a thread whose parent is not known yet" in line for line in self.lines()))
        thread = {**self.world.channels[self.lobby_thread], "newly_created": False}
        await self.world.send("THREAD_CREATE", thread)
        self.assertEqual(await self.mention(self.lobby_thread, self.stranger, "and now?", at=2000), [])
        self.assertIsInstance(self.got().channel, discord.Thread)
        self.assertEqual(self.world.posts(), [])


class Forums(RealDiscord):
    """A forum open to everyone (#ideas, two answers an hour) and a media channel with rules of its own (#gallery:
    Kiri muted, answers as Discord replies). Every message of either is in one of its posts, threads with ids of
    their own."""

    def cast(self, world):
        super().cast(world)
        self.dog_post = world.thread(self.ideas, "names for the dog", self.owner)
        self.old_post = world.thread(self.ideas, "last year's names", self.friend, archived=True)
        self.gallery = world.channel(self.home, "gallery", dw.MEDIA, parent=self.chat, position=9)
        self.gallery_post = world.thread(self.gallery, "sunset", self.owner)

    def listening(self):
        return {"enabled": True, "places": {
            self.ideas: {"hear": "humans", "budget": {"per_hour": 2, "per_day": 10}},
            self.gallery: {"muted": [self.friend["id"]], "reply_to": True}}}

    async def test_a_forum_open_to_everyone_is_heard_in_its_posts_and_its_budget_is_the_forums(self):
        answered = [len(await self.mention(post, author, "a name?", at=1000 + 100 * n))
                    for n, (post, author) in enumerate(((self.cat_post, self.stranger), (self.dog_post, self.friend),
                                                        (self.dog_post, self.stranger)))]
        self.assertEqual(answered, [1, 1, 0])          # two answers an hour in the forum, not in each post
        [first] = self.world.her_messages(self.cat_post)
        self.assertEqual(first.body["message_reference"]["channel_id"], int(self.cat_post))
        self.assertEqual(self.world.pinged(first)["users"], [self.stranger["id"]])
        self.assertIn(str(self.ideas), self.bot.live()["paused"])
        self.assertEqual(list(self.bot.trips), [int(self.ideas)])     # its switch-off counts for the forum

    async def test_a_media_channels_own_rules_hold_in_its_posts(self):
        self.assertEqual(await self.mention(self.gallery_post, self.friend, "nice"), [])       # muted there
        [turn] = await self.mention(self.gallery_post, self.owner, "do you like it?", at=2000)
        [reply] = self.world.her_messages(self.gallery_post)
        self.assertEqual(reply.body["message_reference"]["message_id"], int(self.said["id"]))
        self.assertIsInstance(self.got().channel.parent, discord.ForumChannel)

    async def test_a_post_her_client_learns_of_late_is_heard_once_discord_says_what_it_is(self):
        # An archived post is not in GUILD_CREATE. A message that comes before the THREAD_UPDATE that brings it back
        # could be in any channel of this server, one open to everyone too: she is deaf to it.
        self.assertEqual(await self.mention(self.old_post, self.stranger, "remember?"), [])
        self.assertTrue(any("is a thread whose parent is not known yet" in line for line in self.lines()))
        await self.world.send("THREAD_UPDATE", self.world.unarchive(self.old_post))
        self.assertEqual(len(await self.mention(self.old_post, self.stranger, "remember?", at=2000)), 1)
        # A new post: THREAD_CREATE, then its first message
        new_post = self.world.thread(self.ideas, "a fresh one", self.stranger, cached=False)
        self.world.uncached.discard(new_post)
        await self.world.send("THREAD_CREATE", {**self.world.channels[new_post], "newly_created": True})
        self.assertEqual(len(await self.mention(new_post, self.friend, "first!", at=3000)), 1)
        self.assertEqual(self.world.posts(self.old_post)[0].body["message_reference"]["channel_id"], int(self.old_post))


class MoreOfTheSeries(RealDiscord):
    """A muted account, a server that hears only its listed channels, and bots in a channel open to everyone."""

    def listening(self):
        return {"enabled": True, "continue_window_s": 0,
                "places": {self.general: {"muted": [self.friend["id"]]},
                           self.lobby: {"hear": "humans", "answer_bots": True, "bot_turns": 2}},
                "servers": {self.plaza: {"only_places": True}}}

    async def test_a_muted_account_is_not_read_there_and_is_heard_elsewhere(self):
        self.assertEqual(await self.mention(self.general, self.friend, "hello?"), [])
        self.assertEqual(self.world.posts(), [])
        self.assertEqual(len(await self.mention(self.den, self.friend, "hello?", at=2000)), 1)

    async def test_a_server_that_hears_only_its_listed_channels(self):
        self.assertEqual(await self.mention(self.side, self.friend, "over here"), [])
        self.assertEqual(len(await self.mention(self.lobby, self.friend, "and here?", at=2000)), 1)
        self.assertEqual((self.sent(self.side), self.sent(self.lobby)), ([], ["mm"]))

    async def test_one_account_starts_at_most_two_turns_a_minute_there(self):
        answered = [len(await self.mention(self.lobby, self.stranger, f"hi {n}", at=1000 + 10 * n)) for n in range(3)]
        self.assertEqual(answered, [1, 1, 0])
        self.assertTrue(any("@lurker has started 2 turn(s) within 60 s" in line for line in self.lines()))
        self.assertEqual(len(await self.mention(self.lobby, self.stranger, "and now?", at=1100)), 1)

    async def test_a_companions_line_that_addresses_nobody_is_background_there(self):
        self.assertEqual(await self.post(self.lobby, self.companion, "the weather is lovely today"), [])
        self.assertEqual(self.world.posts(), [])
        [turn] = await self.mention(self.lobby, self.stranger, "what did mira say?", at=1010)
        self.assertIn("the weather is lovely today", turn["context"])

    async def test_her_answers_to_bots_in_a_row_stop_at_bot_turns_until_a_person_speaks(self):
        answered = [len(await self.mention(self.lobby, self.other_bot, f"beep {n}", at=1000 + 100 * n))
                    for n in range(3)]
        self.assertEqual(answered, [1, 1, 0])
        self.assertEqual(sum("2 answers to bots in a row" in line for line in self.lines()), 1)
        [person] = await self.mention(self.lobby, self.stranger, "hello", at=1400)
        self.assertIn("beep 2", person["context"])                 # the one past the streak is a line of the room
        self.assertEqual(len(await self.mention(self.lobby, self.other_bot, "beep 3", at=1500)), 1)
        self.assertTrue(all(self.world.pinged(r)["users"] in ([], [self.stranger["id"]])
                            for r in self.world.her_messages(self.lobby)))


async def judge(ask):
    """A post check that holds back a line with the word "risky" in it."""
    judge.asks.append(ask)
    return 0.9 if "risky" in ask.line else 0.05


class PostCheck(RealDiscord):
    """A channel open to everyone, checked by a stand-in for her post check advisor."""

    def listening(self):
        return {"enabled": True, "post_check": {"advisor": "brain"},
                "places": {self.lobby: {"hear": "humans", "post_check": {"enabled": True}}}}

    async def asyncSetUp(self):
        judge.asks = []
        patcher = mock.patch.dict(advisors.POST_ADVISORS, {"brain": lambda settings: judge})
        patcher.start()
        self.addCleanup(patcher.stop)
        await super().asyncSetUp()

    async def test_her_answer_is_posted_once_the_check_lets_it_and_held_back_when_it_does_not(self):
        await self.mention(self.lobby, self.stranger, "tell me about cats", quick="oh,", answer="cats are lovely")
        [ask] = judge.asks
        self.assertEqual((ask.line, ask.said.text, set(ask.names)),
                         ("oh,\ncats are lovely", "tell me about cats", {"amika", "Amika"}))
        self.assertEqual(self.sent(self.lobby), ["oh,", "cats are lovely"])
        await self.mention(self.lobby, self.stranger, "and the other thing?", answer="something risky", at=2000)
        self.assertEqual(len(judge.asks), 2)
        self.assertEqual(len(self.world.posts(self.lobby)), 2)               # nothing of the second turn
        self.assertTrue(any("held back" in line for line in self.lines()))

    async def test_two_turns_held_back_for_one_account_make_it_ignored_there_for_a_while(self):
        for n in range(2):
            await self.mention(self.lobby, self.stranger, f"say it {n}", answer="something risky", at=1000 + 100 * n)
        self.assertEqual(self.world.posts(self.lobby), [])
        self.assertTrue(any("that account is ignored there for 1800 s" in line for line in self.lines()))
        self.assertEqual(self.bot.live()["quiet"], {str(self.lobby): 1})
        self.assertEqual(await self.mention(self.lobby, self.stranger, "hello?", at=1300), [])
        self.assertEqual(len(await self.mention(self.lobby, self.friend, "hi", at=1400)), 1)     # anyone else is heard
        self.assertEqual(self.sent(self.lobby), ["mm"])


# ───────────────────────────── (10) typing ─────────────────────────────
class Typing(RealDiscord):
    async def turn_of(self, cid, author, text):
        if cid is None:
            await self.dm(author, text, answer=None)
        else:
            await self.mention(cid, author, text, answer=None)
        [turn_id] = self.outbox.turns
        return turn_id

    async def test_in_a_dm_typing_shows_from_the_start_of_her_turn_and_ends_with_her_message(self):
        dm = self.world.dm_channel(self.owner)
        turn_id = await self.turn_of(None, self.owner, "hi")
        await self.outbox.on_event("begin", {"turn_id": turn_id})
        await until(lambda: self.world.typing(dm), "typing to show in the DM")
        await self.outbox.on_event("deep_done", {"turn_id": turn_id, "speech": "hello you"})
        await self.outbox.on_event("end", {"turn_id": turn_id})
        await until(lambda: turn_id not in self.outbox.turns, "the turn to end")
        self.assertEqual([r.path.rsplit("/", 1)[-1] for r in self.world.requests[-2:]], ["typing", "messages"])
        self.assertEqual(len(self.world.typing(dm)), 1)          # discord.py would ask again only after 5 s

    async def test_in_a_server_channel_typing_waits_until_more_of_her_is_coming(self):
        turn_id = await self.turn_of(self.general, self.friend, "hi")
        await self.outbox.on_event("begin", {"turn_id": turn_id})
        await self.settled()
        self.assertEqual(self.world.typing(self.general), [])
        await self.outbox.on_event("surface_done", {"turn_id": turn_id, "reply": "hmm", "mode": "think"})
        await until(lambda: self.world.typing(self.general), "typing to show while she thinks")
        await self.outbox.on_event("deep_done", {"turn_id": turn_id, "speech": "well then"})
        await self.outbox.on_event("end", {"turn_id": turn_id})
        self.assertEqual(self.sent(self.general), ["hmm", "well then"])

    async def test_a_refused_typing_indicator_does_not_stop_her_answer(self):
        dm = self.world.dm_channel(self.owner)
        self.world.fail("POST", f"/channels/{dm}/typing", 403, dw.CANNOT_DM)
        turn_id = await self.turn_of(None, self.owner, "hi")
        await self.outbox.on_event("begin", {"turn_id": turn_id})
        await until(lambda: self.world.typing(dm), "typing to be asked for")
        await self.outbox.on_event("deep_done", {"turn_id": turn_id, "speech": "still here"})
        await self.outbox.on_event("end", {"turn_id": turn_id})
        self.assertEqual(self.sent(dm), ["still here"])


if __name__ == "__main__":
    unittest.main()
