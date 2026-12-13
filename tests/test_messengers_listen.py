"""messengers/: how she hears a Discord server channel (addressed, continuing, overheard, chime-in), what of it
reaches her brain, and the discord.listen config. unittest, so it runs without pytest."""
import asyncio
import contextlib
import json
import re
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "messengers") not in sys.path:
    sys.path.insert(0, str(ROOT / "messengers"))

import core  # noqa: E402

try:
    import advisors  # noqa: E402
    import service  # noqa: E402
except ImportError:
    advisors = service = None

needs_discord = unittest.skipIf(service is None or service.discord is None, "needs the speech python (aiohttp, discord.py)")
ACTION = {"X-Build-F-Action": "messengers"}     # what every POST to the service's API carries, as the gateway's do


def person(uid, handle, name):
    return SimpleNamespace(id=uid, name=handle, display_name=name, bot=False)


HER = person(900, "amika", "Amika")
OWNER = person(1, "example123", "Sam")
FRIEND = person(2, "kiri", "Kiri")
THIRD = person(4, "mo", "Mo")
STRANGER = person(3, "lurker", "Lurker")
COMPANION = SimpleNamespace(id=7, name="mira_bot", display_name="Mira", bot=True)
OTHER_BOT = SimpleNamespace(id=8, name="musicbot", display_name="MusicBot", bot=True)
USERS = {u.id: u for u in (OWNER, FRIEND, THIRD, STRANGER, COMPANION, OTHER_BOT)}
GUILD = SimpleNamespace(id=500, me=SimpleNamespace(display_name="Amika"))
SERVER_TAG = re.compile(r"^\[Discord: [^\]]+ \(@[\w.]+\)\] ")


def a_message(**fields):
    """A Discord message as the bot gets it: an ordinary one, from an account, unless a field says otherwise."""
    return SimpleNamespace(**{"type": service.discord.MessageType.default, "webhook_id": None, **fields})


def nowhere():
    """An address of this PC that nothing listens on (its port was just free)."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}"


async def settle():
    """Let what a message or a brain event set going finish: the turn worker, a typing indicator closing, a turn
    leaving the outbox. Several loop passes, and 10 ms is not always that many (Windows timers tick at 15.6 ms)."""
    await asyncio.sleep(0.05)


async def until(condition, what, limit_s=2.0):
    """Wait for the service to do something: until condition() holds, for at most limit_s seconds, and say what
    never came. A short sleep is no such wait: asyncio.sleep(0.01) is over after one pass of the loop on Windows
    (its clock ticks every 15.6 ms), before the service's own tasks have had their turn."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + limit_s
    while not condition():
        if loop.time() >= deadline:
            raise AssertionError(f"still waiting after {limit_s} s for {what}")
        await asyncio.sleep(0.001)


class FakeChannel:
    def __init__(self, cid=50, name="general"):
        self.id, self.name, self.sent, self.typing_now = cid, name, [], 0
        self.typed = 0                  # how often "typing…" was shown here, ever
        self.sends = []                 # one dict per message: its text and what else send() was given
        self.seen = []                  # what the channel showed, in order: a message's text, "typing…", "typing ends"

    async def send(self, text, allowed_mentions=None, **how):
        self.sends.append({"text": text, "allowed_mentions": allowed_mentions, **how})
        self.sent.append(text)
        self.seen.append(text)

    @contextlib.asynccontextmanager
    async def typing(self):
        self.typed += 1
        self.typing_now += 1
        self.seen.append("typing…")
        try:
            yield
        finally:
            self.typing_now -= 1
            self.seen.append("typing ends")


class FakeClient:
    """discord.Client as these tests need it. tests/test_messengers_real_discord.py runs the service on the real one."""
    grants_content = True
    made = []

    def __init__(self, *, intents, **options):
        self.intents, self.options, self.user, self.events = intents, options, HER, {}
        FakeClient.made.append(self)

    def event(self, handler):
        self.events[handler.__name__] = handler
        return handler

    async def start(self, token):
        if self.intents.message_content and not FakeClient.grants_content:
            raise service.discord.PrivilegedIntentsRequired(None)
        await self.events["on_ready"]()
        await asyncio.Event().wait()

    async def close(self):
        pass

    def get_user(self, uid):
        return None                     # with Intents.default() discord.py caches no other account: each is fetched

    async def fetch_user(self, uid):
        if uid not in USERS:
            raise LookupError("404 Not Found (error code: 10013): Unknown User")
        return USERS[uid]

    def get_channel(self, cid):
        return None                     # nothing is cached


class FakeBrain:
    def __init__(self):
        self.connected, self.sent, self.spoken, self.protects = True, [], [], 0
        self.features = ("origin",)     # a brain that keeps audiences apart (BrainLink.read_features)

    async def send(self, text, turn_id, context, channel="", origin=None):
        self.sent.append({"text": text, "turn_id": turn_id, "context": context, "origin": origin})

    async def protect(self):
        self.protects += 1

    async def speech_done(self, turn_id):
        self.spoken.append(turn_id)


def opened(listen):
    """discord.listen with its channels open to everyone opened, as the series' rules ask of whoever opens one
    (decisions.md D2 and §7): public_enabled on, and a channel whose lines nothing checks opened without a check
    on purpose (`unchecked`), as the Setup page writes it. A channel's own `unchecked` is kept; a test that keeps
    them closed does not open them (ServerChannel.opens)."""
    listen = json.loads(json.dumps(listen or {}))
    places = listen.get("places") or {}
    if any(isinstance(entry, dict) and entry.get("hear") == "humans" for entry in places.values()):
        listen["public_enabled"] = True
        settings = core.listen_settings(listen)
        for key, entry in places.items():
            if (isinstance(entry, dict) and entry.get("hear") == "humans" and "unchecked" not in entry
                    and core.place_for(settings, core._snowflake(key) or key).post_caution is None):
                entry["unchecked"] = True
    return listen


@needs_discord
class ServerChannel(unittest.IsolatedAsyncioTestCase):
    """A server with him (the owner), two allow-listed friends and one stranger who is not allow-listed. Its
    channels open to everyone are opened (opened()) at each start of the bot, unless `opens` is False. A post check
    that gave no answer closes the channels it checks for check_retry_s (service.CHECK_RETRY_S): 0 here, so that a
    test of what happens to one turn is not about the next one; the tests of that rule set it, and so do the tests
    that read the status' note of that failure, which goes when the channels open again."""
    listen = {"enabled": True}
    opens = True
    check_retry_s = 0

    async def asyncSetUp(self):
        FakeClient.grants_content, FakeClient.made = True, []
        self.cfg = core.default_config()
        self.cfg["discord"].update(enabled=True, token="tok", allowed_users=[OWNER.id, FRIEND.id, THIRD.id],
                                   owner=str(OWNER.id))
        if self.listen is not None:
            # A public place of these tests is not checked unless the test picks a post check. The default, her own
            # model, is tested where a test gives it a stand-in brain (test_messengers_advisors.py).
            listen = {"post_check": {"advisor": "never"}, **self.listen}
            self.cfg["discord"]["listen"] = core.listen_block(core.listen_settings(listen))
        # No test reaches her real brain: "brain" asks an address with nothing behind it unless a test gives one.
        patcher = mock.patch.object(advisors, "BRAIN_URL", nowhere())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.brain, self.now = FakeBrain(), 1000.0
        self.outbox = service.Outbox(self)
        self.channel = FakeChannel()
        self.bot = service.DiscordBot(self)
        self.bot.clock = lambda: self.now
        patcher = mock.patch.object(service.discord, "Client", FakeClient)
        patcher.start()
        self.addCleanup(patcher.stop)
        # whatever config/tools.json this checkout has is not part of a test
        patcher = mock.patch.object(service, "TOOLS_PATH", ROOT / "tests" / "no-such-tools.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(service, "CHECK_RETRY_S", self.check_retry_s)
        patcher.start()
        self.addCleanup(patcher.stop)
        await self.start_bot()
        self.worker = asyncio.create_task(self.outbox.run())

    async def start_bot(self):
        if self.opens and self.cfg["discord"].get("listen") is not None:
            self.cfg["discord"]["listen"] = core.listen_block(core.listen_settings(opened(self.cfg["discord"]["listen"])))
        await self.bot.start("tok", self.cfg["discord"]["allowed_users"])
        await until(lambda: self.bot.status["connected"], "the fake Discord to say it is ready")
        await until(lambda: getattr(self.bot, "looked_up", self.bot.epoch) == self.bot.epoch,
                    "her bot to look up the allowed accounts once it is online")

    async def asyncTearDown(self):
        self.worker.cancel()
        await self.bot.stop()

    async def remember_chat(self, chat):
        pass

    async def last_chat(self):
        return None

    async def say(self, author, text, *, at=None, answer_at=None, mentions=(), reply_to=None, dm=False,
                  channel=None, guild=GUILD, quick="", answer="mm", **fields):
        """One message into the channel (or a DM, or another `channel` of `guild`); she answers every turn she
        is sent with `answer` (after the quick line `quick`, if given), at answer_at if given. Returns the
        brain turns it caused; the message itself is kept as self.said. `fields` are further fields of the
        message: its `type`, a `webhook_id`."""
        if at is not None:
            self.now = at
        before = len(self.brain.sent)
        message = a_message(author=author, content=text, guild=None if dm else guild,
                            channel=FakeChannel(99, "dm") if dm else channel or self.channel, mentions=list(mentions),
                            reference=SimpleNamespace(resolved=reply_to) if reply_to else None, **fields)
        message.to_reference = lambda **how: SimpleNamespace(to=message, **how)
        self.said = message
        await self.bot.client.events["on_message"](message)
        await settle()
        if answer_at is not None:
            self.now = answer_at
        for turn_id in list(self.outbox.turns):
            if quick:
                await self.outbox.on_event("surface_done", {"turn_id": turn_id, "reply": quick})
            await self.outbox.on_event("deep_done", {"turn_id": turn_id, "speech": answer})
            await self.outbox.on_event("end", {"turn_id": turn_id})
        await settle()
        return self.brain.sent[before:]

    async def mention(self, author, text, **kw):
        return await self.say(author, f"<@{HER.id}> {text}", mentions=[HER, *kw.pop("mentions", ())], **kw)


class Addressed(ServerChannel):
    async def test_an_at_mention_is_answered_with_the_speaker_named(self):
        turns = await self.mention(FRIEND, "are you there?")
        self.assertEqual([t["text"] for t in turns], ["[Discord: Kiri (@kiri)] are you there?"])
        self.assertEqual(self.channel.sent, ["mm"])

    async def test_a_discord_reply_to_her_is_answered_without_a_mention(self):
        turns = await self.say(FRIEND, "haha true", reply_to=SimpleNamespace(author=HER))
        self.assertEqual([t["text"] for t in turns], ["[Discord: Kiri (@kiri)] haha true"])

    async def test_she_is_told_she_was_pinged_or_replied_to_since_her_mention_is_cut_from_the_text(self):
        [pinged] = await self.mention(FRIEND, "you good?")
        self.assertEqual(pinged["text"], "[Discord: Kiri (@kiri)] you good?")
        self.assertIn("[对你说的] 这条消息里对方 @ 了你", pinged["context"])
        [replied] = await self.say(FRIEND, "haha true", reply_to=SimpleNamespace(author=HER), at=5000)
        self.assertIn("[对你说的] 这条是对方直接回复你上一条消息的", replied["context"])

    async def test_a_reply_to_someone_else_is_not_for_her(self):
        self.assertEqual(await self.say(FRIEND, "haha true", reply_to=SimpleNamespace(author=OWNER)), [])


class Dropped(ServerChannel):
    """The brain discards a turn that is still being written when a newer message arrives, and sends no
    "end" for it. It says "dropped" instead, so the chat is not left showing "typing"."""

    async def last_chat(self):
        return service.DiscordChat(self.channel, "Discord #general with @kiri")

    async def test_a_line_she_started_herself_stops_typing_as_soon_as_it_is_dropped(self):
        await self.outbox.on_event("begin", {"turn_id": "open-1", "proactive": True})
        await settle()
        self.assertEqual(self.channel.typing_now, 1)
        await self.outbox.on_event("dropped", {"turn_id": "open-1"})
        await settle()
        self.assertEqual(self.channel.typing_now, 0)
        self.assertNotIn("open-1", self.outbox.turns)
        self.assertEqual(self.channel.sent, [])

    async def test_a_reply_dropped_before_she_said_anything_is_sent_once_more_and_then_frees_her(self):
        message = a_message(author=FRIEND, content=f"<@{HER.id}> first", guild=GUILD, channel=self.channel,
                                  mentions=[HER], reference=None)
        await self.bot.client.events["on_message"](message)
        await until(lambda: self.outbox.turns, "the message to become a turn")
        [first] = list(self.outbox.turns)
        await self.outbox.on_event("dropped", {"turn_id": first})
        await until(lambda: set(self.outbox.turns) - {first}, "it to be sent once more, as a turn of its own")
        [again] = list(self.outbox.turns)
        await self.outbox.on_event("dropped", {"turn_id": again})
        await until(lambda: not self.outbox.turns, "it to be gone after a second drop")
        self.assertEqual([turn["text"] for turn in self.brain.sent], ["[Discord: Kiri (@kiri)] first"] * 2)
        self.assertEqual((self.channel.sent, self.channel.typing_now), ([], 0))
        self.assertEqual(len(await self.mention(FRIEND, "second", at=2000)), 1)

    async def test_to_a_brain_that_does_not_keep_audiences_apart_a_dropped_reply_is_not_sent_again(self):
        # Such a brain answers no busy: sent again, the message would discard the turn he is having at home.
        self.brain.features = ()
        message = a_message(author=FRIEND, content=f"<@{HER.id}> first", guild=GUILD, channel=self.channel,
                            mentions=[HER], reference=None)
        await self.bot.client.events["on_message"](message)
        await until(lambda: self.outbox.turns, "the message to become a turn")
        [first] = list(self.outbox.turns)
        await self.outbox.on_event("dropped", {"turn_id": first})
        await until(lambda: not self.outbox.turns and not self.outbox.first, "the turn to be over")
        self.assertEqual((len(self.brain.sent), self.channel.sent, self.channel.typing_now), (1, [], 0))


class TypingWaitsForHer(ServerChannel):
    """"typing…" shows once her surface model has chosen to answer. Shown from the start, it was up for every
    message she then chose not to answer, and a room read that as being ignored."""

    async def a_turn(self, author, text):
        """An @mention of her that has reached her brain; whatever that set going has had its turn to run."""
        message = a_message(author=author, content=f"<@{HER.id}> {text}", guild=GUILD, channel=self.channel,
                                  mentions=[HER], reference=None)
        await self.bot.client.events["on_message"](message)
        await until(lambda: self.outbox.turns, "the message to become a turn")    # it may wait in her line first
        await settle()
        [turn_id] = list(self.outbox.turns)
        return turn_id

    async def test_typing_shows_only_once_she_chooses_to_answer(self):
        turn_id = await self.a_turn(FRIEND, "not for you")
        self.assertEqual(self.channel.typing_now, 0)              # sent to her; she has not chosen yet
        with self.assertLogs("messengers", "INFO") as logs:
            await self.outbox.on_event("surface_done", {"turn_id": turn_id, "mode": "say", "reply": "",
                                                        "status": "not-for-me"})
            await settle()
            self.assertEqual(self.channel.typing_now, 0)
            await self.outbox.on_event("end", {"turn_id": turn_id})
            await until(lambda: not self.outbox.turns, "the turn she did not answer to end")
        # it never showed for this message, not even for a moment between two looks
        self.assertEqual((self.channel.sent, self.channel.typing_now, self.channel.typed, self.outbox.turns),
                         ([], 0, 0, {}))
        self.assertTrue(any("chose not to answer (status: not-for-me)" in line for line in logs.output))

        turn_id = await self.a_turn(FRIEND, "and this one?")
        self.assertEqual(self.channel.typed, 0)
        await self.outbox.on_event("surface_done", {"turn_id": turn_id, "mode": "think", "reply": ""})
        await until(lambda: self.channel.typing_now == 1, 'her "typing…" to show')    # her deep layer writes the answer
        await self.outbox.on_event("deep_done", {"turn_id": turn_id, "speech": "smaller numbers"})
        await self.outbox.on_event("end", {"turn_id": turn_id})
        await until(lambda: not self.outbox.turns and not self.channel.typing_now,
                    'the turn to end and "typing…" to go')
        self.assertEqual((self.channel.sent, self.channel.typing_now, self.channel.typed, self.outbox.turns),
                         (["smaller numbers"], 0, 1, {}))

    async def test_a_quick_reply_with_nothing_after_it_never_shows_typing(self):
        turn_id = await self.a_turn(FRIEND, "hi!")
        await self.outbox.on_event("surface_done", {"turn_id": turn_id, "mode": "say", "reply": "hey!"})
        turn = self.outbox.turns[turn_id]
        self.assertEqual((turn.answers.is_set(), turn.quiet.is_set()), (False, True))     # nothing more is coming
        await self.outbox.on_event("end", {"turn_id": turn_id})
        await until(lambda: not self.outbox.turns, "the turn to end")
        self.assertEqual((self.channel.seen, self.channel.typed), (["hey!"], 0))

    async def test_typing_starts_after_her_quick_line_and_goes_with_her_last_message(self):
        turn_id = await self.a_turn(FRIEND, "what is quantization?")
        await self.outbox.on_event("surface_done", {"turn_id": turn_id, "mode": "say+think", "reply": "oh, good one"})
        await until(lambda: self.channel.typing_now == 1, '"typing…" while her deep layer writes')
        await self.outbox.on_event("deep_done", {"turn_id": turn_id, "speech": "smaller numbers"})
        await until(lambda: self.channel.typing_now == 0, '"typing…" to go with her last message')
        self.assertIn(turn_id, self.outbox.turns)                 # before her brain says "end"
        await self.outbox.on_event("end", {"turn_id": turn_id})
        await until(lambda: not self.outbox.turns, "the turn to end")
        self.assertEqual(self.channel.seen, ["oh, good one", "typing…", "smaller numbers", "typing ends"])

    async def test_in_a_dm_typing_shows_from_the_start_of_her_turn_as_it_did_before(self):
        dm = FakeChannel(99, "dm")
        await self.bot.client.events["on_message"](a_message(author=FRIEND, content="hi", guild=None, channel=dm,
                                                             mentions=[], reference=None))
        await until(lambda: self.outbox.turns, "the message to become a turn")
        [turn_id] = self.outbox.turns
        await self.outbox.on_event("begin", {"turn_id": turn_id})
        await until(lambda: dm.typing_now == 1, '"typing…" as soon as her brain begins')
        await self.outbox.on_event("surface_done", {"turn_id": turn_id, "mode": "say", "reply": "hey!"})
        await until(lambda: dm.typing_now == 0, '"typing…" to go with her only message')
        await self.outbox.on_event("end", {"turn_id": turn_id})
        await until(lambda: not self.outbox.turns, "the turn to end")
        self.assertEqual(dm.seen, ["typing…", "hey!", "typing ends"])

    def test_her_surface_choice_is_read_from_its_mode_and_reply(self):
        self.assertTrue(core.she_answers({"mode": "say", "reply": "oh, hi!"}))
        self.assertTrue(core.she_answers({"mode": "think", "reply": ""}))
        self.assertTrue(core.she_answers({"mode": "say+think", "reply": "hmm,"}))
        self.assertFalse(core.she_answers({"mode": "say", "reply": "", "status": "not-for-me"}))
        self.assertFalse(core.she_answers({}))


class Companions(ServerChannel):
    """Another companion is a bot account on her allow list."""

    async def start_bot(self):
        self.cfg["discord"]["allowed_users"].append(COMPANION.id)
        await super().start_bot()

    async def test_an_allow_listed_bot_is_heard_and_named_like_anyone_else(self):
        turns = await self.mention(COMPANION, "hi, I am new here")
        self.assertEqual([t["text"] for t in turns], ["[Discord: Mira (@mira_bot)] hi, I am new here"])
        self.assertEqual(self.channel.sent, ["mm"])

    async def test_a_bot_that_is_not_allow_listed_is_ignored_without_a_hint(self):
        self.assertEqual(await self.mention(OTHER_BOT, "now playing"), [])
        self.assertEqual(self.channel.sent, [])

    async def test_her_own_messages_are_never_a_turn(self):
        self.assertEqual(await self.say(HER, "mm"), [])

    async def test_she_stops_answering_bots_after_a_run_until_a_person_speaks(self):
        answered = [len(await self.mention(COMPANION, f"round {n}", at=1000 + n)) for n in range(5)]
        self.assertEqual(answered, [1, 1, 1, 0, 0])
        [turn] = await self.mention(FRIEND, "hello both", at=1100)
        for n in (3, 4):                                          # what it said past the run is still heard
            self.assertIn(f"[Discord: Mira (@mira_bot)] round {n}", turn["context"])
        self.assertEqual(len(await self.mention(COMPANION, "back again", at=1101)), 1)


class Continuing(ServerChannel):
    listen = {"enabled": True, "nicknames": ["Ami", "阿米卡"], "continue_window_s": 180}

    async def test_her_name_or_a_nickname_is_answered(self):
        self.assertEqual(len(await self.say(FRIEND, "what does amika think")), 1)
        self.assertEqual(len(await self.say(OWNER, "Ami, dinner?", at=2000)), 1)
        self.assertEqual(len(await self.say(THIRD, "阿米卡在吗", at=3000)), 1)
        self.assertEqual(await self.say(THIRD, "that is so amigable", at=4000), [])

    async def test_the_same_person_going_on_inside_the_window_is_answered(self):
        await self.mention(FRIEND, "guess what", at=1000)
        self.assertEqual(len(await self.say(FRIEND, "I got the job", at=1100)), 1)
        self.assertEqual(len(await self.say(FRIEND, "starting monday", at=1270)), 1)

    def test_a_window_of_0_is_no_window_not_even_inside_one_clock_tick(self):
        kiri = {"id": FRIEND.id, "handle": "kiri", "name": "Kiri"}
        for window, heard in ((0, core.Heard.OVERHEARD), (0.5, core.Heard.CONTINUING)):
            room = core.Room(core.listen_settings({"continue_window_s": window}))
            room.spoke(FRIEND.id, 1000.0)
            self.assertIs(room.classify(core.Said(kiri, "and tomorrow?", 1000.0), ()), heard, window)

    async def test_the_window_runs_out_after_she_last_spoke(self):
        await self.mention(FRIEND, "guess what", at=1000)
        self.assertEqual(await self.say(FRIEND, "anyway", at=1181), [])

    async def test_the_window_counts_from_her_reply_not_from_their_message(self):
        await self.mention(FRIEND, "long question", at=1000, answer_at=1150)
        self.assertEqual(len(await self.say(FRIEND, "thanks", at=1300)), 1)

    async def test_someone_else_going_on_is_not_continuing(self):
        await self.mention(FRIEND, "guess what", at=1000)
        self.assertEqual(await self.say(OWNER, "nice weather", at=1010), [])

    async def test_a_third_person_addressed_in_between_ends_it(self):
        await self.mention(FRIEND, "guess what", at=1000)
        self.assertEqual(await self.say(OWNER, f"<@{THIRD.id}> did you see this", at=1010, mentions=[THIRD]), [])
        self.assertEqual(await self.say(FRIEND, "so yeah", at=1020), [])

    async def test_the_person_she_talks_with_turning_to_someone_else_ends_it(self):
        await self.mention(FRIEND, "guess what", at=1000)
        self.assertEqual(await self.say(FRIEND, "@mo you too", at=1010, mentions=[THIRD]), [])
        self.assertEqual(await self.say(FRIEND, "so yeah", at=1020), [])


class Overheard(ServerChannel):
    listen = {"enabled": True, "context_messages": 3}

    async def test_overheard_lines_never_reach_her_brain_or_the_channel(self):
        for i, author in enumerate((FRIEND, OWNER, THIRD, FRIEND)):
            self.assertEqual(await self.say(author, f"chatter {i}", at=1000 + i), [])
        self.assertEqual(self.brain.sent, [])
        self.assertEqual(self.brain.spoken, [])
        self.assertEqual(self.channel.sent, [])

    async def test_when_she_answers_the_last_lines_ride_in_that_turns_context_bounded_and_attributed(self):
        await self.say(FRIEND, "line one", at=1000)
        await self.say(OWNER, "line two", at=1001)
        await self.say(THIRD, "line three", at=1002)
        await self.say(FRIEND, "line four", at=1003)
        await self.say(OWNER, "line five", at=1004)
        [turn] = await self.mention(FRIEND, "what do you think?", at=1005)
        self.assertEqual(turn["text"], "[Discord: Kiri (@kiri)] what do you think?")
        self.assertNotIn("line", turn["text"])
        context = turn["context"]
        self.assertNotIn("line one", context)
        self.assertNotIn("line two", context)
        expected = ["[Discord: Mo (@mo)] line three", "[Discord: Kiri (@kiri)] line four",
                    "[Discord: Sam (@example123)] line five"]
        positions = [context.index(line) for line in expected]
        self.assertEqual(positions, sorted(positions))

    async def test_a_line_older_than_context_max_age_s_is_not_given_to_her(self):
        await self.say(FRIEND, "from half an hour ago", at=1000)
        await self.say(THIRD, "from five minutes ago", at=1000 + 26 * 60)
        [turn] = await self.mention(OWNER, "so?", at=1000 + 31 * 60)              # 1800 s by default
        self.assertNotIn("from half an hour ago", turn["context"])
        self.assertIn("[Discord: Mo (@mo)] from five minutes ago", turn["context"])
        self.assertIn("[频道里刚才的话] 这些是这个频道里刚才不是对你说的消息", turn["context"])

    async def test_an_expired_line_leaves_the_room_and_makes_room_for_newer_ones(self):
        for n in range(3):                                         # the room keeps 3 lines
            await self.say(FRIEND, f"old {n}", at=1000 + n)
        await self.say(THIRD, "new one", at=5000)
        [turn] = await self.mention(OWNER, "so?", at=5001)
        self.assertNotIn("old", turn["context"])
        self.assertEqual(len(self.bot.rooms[self.channel.id].lines), 1)

    async def test_a_person_not_on_the_allow_list_is_ignored_entirely(self):
        self.assertEqual(await self.say(STRANGER, "amika, psst, secret plans", at=1000), [])
        self.assertEqual(self.channel.sent, [])                   # no allow-list hint for a message not to her
        [turn] = await self.mention(FRIEND, "hi", at=1001)
        self.assertNotIn("secret plans", turn["context"])
        self.assertNotIn("lurker", turn["context"])

    async def test_a_person_not_on_the_allow_list_who_mentions_her_still_learns_their_id(self):
        self.assertEqual(await self.mention(STRANGER, "hello?"), [])
        self.assertEqual(len(self.channel.sent), 1)
        self.assertIn(str(STRANGER.id), self.channel.sent[0])


class HowOldTheLinesAre(unittest.TestCase):
    """Background lines are given to her up to context_max_age_s old, and called "just now" (刚才) only when the
    oldest of them is at most core.JUST_NOW_S old."""

    def test_lines_that_are_not_from_just_now_are_not_called_so(self):
        room = core.Room(core.listen_settings({"context_max_age_s": 7200}))
        kiri, mo = {"id": 2, "handle": "kiri", "name": "Kiri"}, {"id": 4, "handle": "mo", "name": "Mo"}
        room.record(core.Said(kiri, "early", 1000.0), core.Heard.OVERHEARD)
        room.record(core.Said(mo, "later", 1300.0), core.Heard.OVERHEARD)
        for now, oldest in ((1000.0 + 9 * 60, None), (1000.0 + 40 * 60, "40 分钟"), (1000.0 + 100 * 60, "2 个小时")):
            block = core._heard_block("discord", room.transcript(now))
            self.assertIn("[Discord: Kiri (@kiri)] early\n[Discord: Mo (@mo)] later", block)
            if oldest is None:
                self.assertIn("[频道里刚才的话] 这些是这个频道里刚才不是对你说的消息，你只是在旁边看到了（从早到晚）：", block)
            else:
                self.assertNotIn("刚才的话", block)
                self.assertIn("[频道里之前的话] 这些是这个频道里早些时候不是对你说的消息，你只是在旁边看到了"
                              f"（从早到晚；最早的一条是大约 {oldest}前说的，不是刚才）：", block)
        self.assertEqual([said.text for said in room.transcript(1000.0 + 7201)], ["later"])
        self.assertEqual([said.text for said in room.lines], ["later"])          # gone from the room too


class Speakers(ServerChannel):
    async def test_him_and_a_friend_are_tagged_the_same_way_in_a_server_channel(self):
        [his] = await self.mention(OWNER, "hey", at=1000)
        [theirs] = await self.mention(FRIEND, "hey", at=2000)
        self.assertEqual(his["text"], "[Discord: Sam (@example123)] hey")
        self.assertEqual(theirs["text"], "[Discord: Kiri (@kiri)] hey")
        for turn in (his, theirs):
            self.assertRegex(turn["text"], SERVER_TAG)

    async def test_she_is_told_which_handle_is_his_whoever_speaks(self):
        [his] = await self.mention(OWNER, "hey", at=1000)
        [theirs] = await self.mention(FRIEND, "hey", at=2000)
        identity = "[在场的人] @example123（Sam）就是他本人"
        for turn in (his, theirs):
            self.assertIn(identity, turn["context"])
            self.assertNotIn("这条是他本人发的", turn["context"])
        speaker = lambda c: next(line for line in c.splitlines() if line.startswith("[发言人]"))  # noqa: E731
        self.assertIn("这条是 Sam（@example123）发的", speaker(his["context"]))
        self.assertNotIn("不是他", speaker(his["context"]))
        self.assertIn("这条不是他发的，是 Kiri（@kiri）发的：这个人不是他", speaker(theirs["context"]))
        self.assertIn("绝不要用他的名字来叫这个人", speaker(theirs["context"]))
        self.assertIn("要点名这个人就写 @kiri；回应这个人的时候，不要 @ 他的账号", speaker(theirs["context"]))
        self.assertNotIn("@example123", speaker(theirs["context"]))

    async def test_dms_are_unchanged(self):
        [his] = await self.say(OWNER, "home soon", dm=True)
        [theirs] = await self.say(FRIEND, "hi amika", dm=True)
        self.assertEqual(his["text"], "home soon")
        self.assertIn("[发言人] 这条是他本人发的。", his["context"])
        self.assertEqual(theirs["text"], "[Discord: Kiri (@kiri)] hi amika")
        self.assertIn("这条不是他发的，是 Kiri（@kiri）发的", theirs["context"])
        for turn in (his, theirs):
            self.assertNotIn("[在场的人]", turn["context"])
            self.assertNotIn("[点名]", turn["context"])


class MentionsInHerWords(unittest.TestCase):
    """@name in her words becomes a mention by the letters around it and by its spelling."""
    people = [{"id": 2, "handle": "kiri", "name": "Kiri"}, {"id": 5, "handle": "sam", "name": "Sam"}]

    def test_an_at_name_next_to_chinese_text_is_a_mention(self):
        for text, sent in (("你好@kiri你在吗", "你好<@2>你在吗"), ("@kiri你好", "<@2>你好"),
                           ("问问@Sam。", "问问<@5>。"), ("@kiriさん", "<@2>さん"), ("@kiri님", "<@2>님"),
                           ("（@kiri）", "（<@2>）")):
            self.assertEqual(core.discord_mentions(text, self.people), sent)

    def test_an_at_name_inside_a_word_of_accented_letters_stays_as_written(self):
        people = [*self.people, {"id": 7, "handle": "zo", "name": "Zo"}, {"id": 10, "handle": "jo", "name": "Jo"}]
        for text in ("@Zoë said", "@Joël hi", "café@sam", "josé@sam.com", "привет@sam"):
            self.assertEqual(core.discord_mentions(text, people), text)
        self.assertEqual(core.discord_mentions("@Jo's idea, @Zo!", people), "<@10>'s idea, <@7>!")

    def test_a_spelling_the_match_takes_for_a_name_is_a_mention_or_stays_as_written(self):
        # the long s folds to s; the dotless i matches i with case ignored but does not fold to it
        self.assertEqual(core.discord_mentions("hi @ſam", self.people), "hi <@5>")
        self.assertEqual(core.discord_mentions("hi @kırı and @kiri", self.people),
                         "hi @kırı and <@2>")

    def test_an_address_markup_and_a_longer_word_stay_as_they_are(self):
        for text, sent in (("me@sam.com", "me@sam.com"), ("<@1> @sam", "<@1> <@5>"), ("@samuel", "@samuel"),
                           ("@sam-a", "@sam-a"), ("x@kiri", "x@kiri")):
            self.assertEqual(core.discord_mentions(text, self.people), sent)

    def test_a_message_is_never_cut_inside_discords_markup(self):
        mention = "<@123456789012345678>"
        for markup in (mention, "<#123456789012345678>", "<:wave:123456789012345678>", "<t:1700000000:R>"):
            pieces = core.split_message("字" * 1990 + markup + "字" * 100, 2000)
            self.assertEqual([len(piece) for piece in pieces], [1990, len(markup) + 100], markup)
            self.assertTrue(pieces[1].startswith(markup), markup)
        # cut at a space as before, which never falls inside it
        self.assertEqual(core.split_message("word " * 300 + mention, 1000)[-1][-len(mention):], mention)


LONG_IDS = [person(123456789012345670 + n, f"u{n}", f"U{n}") for n in range(10)]    # ids as long as Discord's


@needs_discord
class MentionsAndTheLimit(ServerChannel):
    """Ten more allow-listed people, with ids as long as Discord's: a mention of one is 21 characters."""

    async def asyncSetUp(self):
        patcher = mock.patch.dict(USERS, {user.id: user for user in LONG_IDS})
        patcher.start()
        self.addCleanup(patcher.stop)
        await super().asyncSetUp()

    async def start_bot(self):
        self.cfg["discord"]["allowed_users"] = [*self.cfg["discord"]["allowed_users"], *(u.id for u in LONG_IDS)]
        await super().start_bot()

    async def test_her_mentions_never_grow_a_message_past_discords_limit(self):
        reply = (" ".join(f"@u{n} hello there my friend" for n in range(10)) + " " + "x" * 2000)[:1950]
        await self.mention(FRIEND, "say hi to everyone", answer=reply)
        self.assertGreater(len(self.channel.sent), 1)
        self.assertEqual([len(piece) > 2000 for piece in self.channel.sent], [False] * len(self.channel.sent))
        sent = "".join(self.channel.sent)
        self.assertEqual([sent.count(f"<@{user.id}>") for user in LONG_IDS], [1] * 10)
        self.assertNotIn("@u", sent)


class AnIdNobodyHas(ServerChannel):
    """An id on the allow list that Discord cannot resolve: a deleted account, or a typo. The bot looks the allow
    list up as soon as it is online (_once_online, at 1000 here), so the first lookup and its one warning come with
    the start."""
    GONE = 66

    async def start_bot(self):
        self.cfg["discord"]["allowed_users"] = [*self.cfg["discord"]["allowed_users"], self.GONE]
        self.fetched = []

        async def fetch_user(user_id):
            self.fetched.append(user_id)
            if user_id in USERS:              # the accounts Discord has, fetched since the client caches none
                return USERS[user_id]
            raise LookupError("404 Not Found (error code: 10013): Unknown User")

        patcher = mock.patch.object(FakeClient, "fetch_user", staticmethod(fetch_user), create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        with self.assertLogs("messengers", "WARNING") as logs:
            await super().start_bot()
        self.started = logs.output

    def gone_fetched(self):
        return [user_id for user_id in self.fetched if user_id == self.GONE]

    async def test_it_is_looked_up_once_in_ten_minutes_and_logged_once(self):
        self.assertEqual(self.fetched, [OWNER.id, FRIEND.id, THIRD.id, self.GONE])
        self.assertEqual(len([line for line in self.started if f"could not look up {self.GONE}" in line]), 1)
        with self.assertNoLogs("messengers", "WARNING"):
            for n in range(3):
                self.assertEqual(len(await self.mention(FRIEND, f"hi {n}", at=1000 + n)), 1)
            await self.mention(FRIEND, "still there?", at=1599)
            self.assertEqual(self.gone_fetched(), [self.GONE])
            await self.mention(FRIEND, "ten minutes on", at=1601)
        self.assertEqual(self.fetched, [OWNER.id, FRIEND.id, THIRD.id, self.GONE, self.GONE])

    async def test_messages_that_arrive_while_it_is_looked_up_wait_for_that_lookup(self):
        release, entered = asyncio.Event(), []

        async def slow_fetch(user_id):
            entered.append(user_id)
            await release.wait()
            raise LookupError("Unknown User")

        self.bot.client.fetch_user = slow_fetch
        self.now = 1000 + service.LOOKUP_AGAIN_S + 1          # ten minutes after the lookup at the start: due again
        messages = [a_message(author=FRIEND, content=f"<@{HER.id}> hi {n}", guild=GUILD, channel=self.channel,
                              mentions=[HER], reference=None) for n in range(3)]
        with self.assertNoLogs("messengers", "WARNING"):        # said once already, at the start
            handled = asyncio.gather(*(self.bot.client.events["on_message"](message) for message in messages))
            await until(lambda: entered, "the lookup to start")
            release.set()
            await handled
        self.assertEqual(entered, [self.GONE])


class ListenOff(ServerChannel):
    listen = None

    async def test_it_does_not_ask_for_the_privileged_intent(self):
        self.assertEqual([c.intents.message_content for c in FakeClient.made], [False])

    async def test_only_mentions_and_dms_are_answered_as_today(self):
        self.assertEqual(await self.say(FRIEND, "amika are you there", at=1000), [])
        self.assertEqual(await self.say(FRIEND, "haha", at=1001, reply_to=SimpleNamespace(author=HER)), [])
        [turn] = await self.mention(FRIEND, "now?", at=1002)
        self.assertEqual(turn["text"], "[Discord: Kiri (@kiri)] now?")
        self.assertNotIn("[频道里刚才的话]", turn["context"])
        self.assertEqual(await self.say(FRIEND, "and this", at=1003), [])
        self.assertEqual(len(await self.say(FRIEND, "dm", dm=True)), 1)

    async def test_a_stranger_who_mentions_her_still_learns_their_id(self):
        await self.mention(STRANGER, "hello?")
        self.assertEqual(len(self.channel.sent), 1)


class IntentMissing(ServerChannel):
    async def start_bot(self):
        FakeClient.grants_content = False
        with self.assertLogs("messengers", "WARNING") as logs:
            await super().start_bot()
        self.logs = "\n".join(logs.output)

    async def test_it_says_so_and_falls_back_to_mentions_only(self):
        self.assertIn("Message Content Intent is not granted", self.logs)
        self.assertIn("Developer Portal", self.logs)
        self.assertEqual([c.intents.message_content for c in FakeClient.made], [True, False])
        self.assertTrue(self.bot.status["connected"])
        self.assertTrue(self.bot.status["listen"].startswith("mention-only"))
        self.assertEqual(self.bot.status["error"], "")
        self.assertEqual(await self.say(FRIEND, "amika?", at=1000), [])
        self.assertEqual(len(await self.mention(FRIEND, "amika?", at=1001)), 1)


async def advisor_yes(ask):
    advisor_yes.asks.append(ask)
    return 1.0


class WithAdvisor(ServerChannel):
    async def asyncSetUp(self):
        advisor_yes.asks = []
        patcher = mock.patch.dict(advisors.CHIME_ADVISORS, {"yes": lambda settings: advisor_yes})
        patcher.start()
        self.addCleanup(patcher.stop)
        await super().asyncSetUp()


class ChimeOffByDefault(WithAdvisor):
    listen = {"enabled": True, "chime": {"advisor": "yes"}}

    async def test_she_never_chimes_in_unless_it_is_switched_on(self):
        self.assertEqual(await self.say(FRIEND, "anyone up for pizza", at=1000), [])
        self.assertEqual(advisor_yes.asks, [])


class ChimeIn(WithAdvisor):
    listen = {"enabled": True, "continue_window_s": 0,
              "chime": {"enabled": True, "advisor": "yes", "cooldown_s": 600, "per_hour": 2}}

    async def test_an_advisor_yes_lets_her_join_within_the_cooldown_and_the_hourly_cap(self):
        await self.say(STRANGER, "hidden", at=900)
        answered = {}
        for at in (1000, 1100, 1700, 2400, 4700):
            answered[at] = len(await self.say(FRIEND, f"pizza at {at}", at=at))
        self.assertEqual(answered, {1000: 1, 1100: 0, 1700: 1, 2400: 0, 4700: 1})
        self.assertEqual(len(advisor_yes.asks), 3)                  # not asked while the cooldown or the cap holds her back
        self.assertEqual(advisor_yes.asks[0].said.text, "pizza at 1000")
        self.assertIn("amika", [n.lower() for n in advisor_yes.asks[0].names])
        seen = [s.text for ask in advisor_yes.asks for s in ask.lines]
        self.assertNotIn("hidden", seen)
        self.assertIn("pizza at 1100", seen)


class ChimeInTogether(WithAdvisor):
    """The advisor takes a moment to answer, and four messages arrive before it has."""
    listen = {"enabled": True, "continue_window_s": 0,
              "chime": {"enabled": True, "advisor": "yes", "cooldown_s": 600, "per_hour": 2}}

    async def test_messages_that_arrive_together_cannot_all_pass_the_cooldown(self):
        async def slow_yes(ask):
            asked.append(ask.said.text)
            await asyncio.sleep(0.05)
            return 1.0

        asked, self.bot.advisor = [], slow_yes
        messages = [a_message(author=author, content=f"pizza {n}?", guild=GUILD, channel=self.channel, mentions=[],
                              reference=None) for n, author in enumerate((FRIEND, THIRD, OWNER, FRIEND))]
        await asyncio.gather(*(self.bot.client.events["on_message"](message) for message in messages))
        # every message has been handled: the one she joins in on is on its way to her, and no other follows it
        await until(lambda: len(self.outbox.turns) + len(self.outbox.first), "the turn she joins in with")
        await settle()
        queued = len(self.outbox.turns) + len(self.outbox.first)
        self.assertEqual((asked, queued), (["pizza 0?"], 1))


class UnknownAdvisor(ServerChannel):
    listen = {"enabled": True, "chime": {"enabled": True, "advisor": "gpt-somewhere"}}

    async def test_an_unknown_advisor_keeps_her_quiet(self):
        self.assertEqual(await self.say(FRIEND, "pizza?", at=1000), [])

    async def test_it_shows_in_the_status_and_makes_the_light_a_warning(self):
        self.assertEqual(self.bot.live()["advisors"], {"chime-in": "there is no advisor named 'gpt-somewhere', so she "
                                                                   "does not join in"})
        self.assertEqual(core.light(True, {"discord": self.bot.live()})["level"], "warn")


# ───────────────────────────── config ─────────────────────────────
DEFAULT_LISTEN = {"enabled": False, "continue_window_s": 180.0, "context_messages": 8, "nicknames": [],
                  "context_max_age_s": 1800.0, "public_enabled": False, "public_owner_name": "never",
                  "public_budget": {"per_hour": 40, "per_day": 200},
                  # advisor_timeout_s is left out while it follows the advisor (8 s for brain, 2 s for decide)
                  "chime": {"enabled": False, "advisor": "never", "cooldown_s": 900.0, "per_hour": 2,
                            "advisor_url": "", "advisor_model": "", "advisor_remote": False, "asks_per_hour": 20,
                            "eagerness": 0.5, "eagerness_toward": {}}}


class ListenConfig(unittest.TestCase):
    def test_a_file_without_listen_loads_as_today(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.json"
            path.write_text(json.dumps({"discord": {"enabled": True, "token": "t", "allowed_users": [1]}}), "utf-8")
            self.assertEqual(core.load_config(path)["discord"], {"enabled": True, "token": "t", "allowed_users": [1]})

    def test_the_public_view_shows_listen_with_its_defaults(self):
        self.assertEqual(core.public_view(core.default_config())["discord"]["listen"], DEFAULT_LISTEN)
        self.assertNotIn("listen", core.public_view(core.default_config())["telegram"])

    def test_listen_survives_save_and_load_and_junk_is_clamped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.json"
            path.write_text(json.dumps({"discord": {"enabled": True, "token": "t", "allowed_users": [1], "listen": {
                "enabled": True, "continue_window_s": "soon", "context_messages": 999, "nicknames": "Ami, 阿米卡, Ami",
                "chime": {"per_hour": -5}}}}), "utf-8")
            cfg = core.load_config(path)
            self.assertEqual(cfg["discord"]["listen"], {**DEFAULT_LISTEN, "enabled": True, "context_messages": 50,
                                                        "nicknames": ["Ami", "阿米卡"],
                                                        "chime": {**DEFAULT_LISTEN["chime"], "per_hour": 0}})
            core.save_config(cfg, path)
            self.assertEqual(core.load_config(path), cfg)

    def test_the_setup_page_save_keeps_listen_and_a_listen_update_changes_only_what_it_names(self):
        cfg = core.default_config()
        cfg["discord"].update(token="tok-1234567", enabled=True, allowed_users=[1],
                              listen={**DEFAULT_LISTEN, "enabled": True, "nicknames": ["Ami"]})
        out = core.apply_update(cfg, {"discord": {"token": "", "allowed_users": "1, 2", "enabled": True}})
        self.assertEqual(out["discord"]["listen"], cfg["discord"]["listen"])
        out = core.apply_update(out, {"discord": {"listen": {"continue_window_s": 60, "chime": {"enabled": True}}}})
        self.assertEqual(out["discord"]["listen"], {**DEFAULT_LISTEN, "enabled": True, "nicknames": ["Ami"],
                                                    "continue_window_s": 60.0,
                                                    "chime": {**DEFAULT_LISTEN["chime"], "enabled": True}})


if __name__ == "__main__":
    unittest.main()
