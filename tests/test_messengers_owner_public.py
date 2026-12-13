"""messengers/: who the owner is on Discord, and the rules a channel open to everyone opens under (series plan, package
B1). Whom she takes for him (discord.owner, else the only person on the allow list; with none or several, as before
there was an owner), what a bot account is told and remembered, which chat a line she starts herself goes to, when
a public channel opens (D2: public_enabled, an owner, a brain that keeps audiences apart, a post check that answers
or the channel's waiver), its budgets (D3), what outlives a start of the bot (D10), and her notes there (D5-D7,
D15). A config as v1.1.3 saved it runs as it did, and one with every setting of the series on holds every one of
these rules. Offline: fake Discord, fake brain, stand-in HTTP servers on a free loopback port. unittest, so it runs
without pytest."""
import asyncio
import json
import logging
import os
import shlex
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "messengers", ROOT / "tests"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import core  # noqa: E402
from test_messengers_listen import (COMPANION, FRIEND, GUILD, HER, OTHER_BOT, OWNER, STRANGER, THIRD,  # noqa: E402
                                    USERS, FakeChannel, FakeClient, ServerChannel, a_message, advisors,
                                    needs_discord, service, settle, until)
from test_messengers_places import OPEN, PASSERBY, PUBLIC, OpenRoom, PublicServer  # noqa: E402

try:
    from aiohttp import test_utils, web
except ImportError:
    test_utils = web = None


def speaker_line(context):
    return next((line for line in context.splitlines() if line.startswith("[发言人]")), "")


def lines_of(logs, about):
    """The log lines that hold `about`, without the logger's prefix."""
    return [record.getMessage() for record in logs.records if about in record.getMessage()]


class Remembering:
    """Mixin: the chats remember_chat was given, by key."""

    async def asyncSetUp(self):
        self.remembered = []
        await super().asyncSetUp()

    async def remember_chat(self, chat):
        self.remembered.append(chat.key)


# ───────────────────────────── who he is (F01, D1) ─────────────────────────────
class HimAloneOnTheList(Remembering, OpenRoom):
    """No discord.owner saved, and he is the only person on the allow list: he is the owner, as if it were saved."""

    async def start_bot(self):
        self.cfg["discord"].pop("owner", None)
        self.cfg["discord"]["allowed_users"] = [OWNER.id]
        await super().start_bot()

    async def test_his_dm_is_his_own_with_no_tag_and_he_is_told_it_is_him(self):
        [turn] = await self.say(OWNER, "home soon", dm=True)
        self.assertEqual(turn["text"], "home soon")
        self.assertEqual(speaker_line(turn["context"]), "[发言人] 这条是他本人发的。")
        self.assertEqual(turn["origin"], {"platform": "discord", "audience": "owner",
                                          "speaker": {"id": str(OWNER.id), "name": "Sam", "owner": True}})
        self.assertEqual(self.remembered, ["99"])

    async def test_his_mention_in_his_server_is_his_and_nobody_is_told_he_is_not_him(self):
        [turn] = await self.mention(OWNER, "hey")
        self.assertNotIn("不是他", speaker_line(turn["context"]))
        self.assertIn("[在场的人] @example123（Sam）就是他本人", turn["context"])
        self.assertIs(turn["origin"]["speaker"]["owner"], True)

    async def test_the_status_says_whom_she_takes_for_him_and_a_public_channel_opens_for_him(self):
        live = self.bot.live()
        self.assertEqual((live["owner"], live["public_ready"]["owner"], live["blocked"]),
                         ("the only allowed account", True, {}))
        self.assertEqual(core.light(True, {"discord": live}, self.bot.owner_unknown())["level"], "ok")
        [turn] = await self.pinged_in_lobby(OWNER, "you there?")
        self.assertIn("[发言人] 这条是他本人发的，是在这个公开频道里说的", turn["context"])


class HimAndHisCompanionBot(Remembering, OpenRoom):
    """The allow list is him and a companion bot (the case the series' docs lead to), no discord.owner saved."""

    async def start_bot(self):
        self.cfg["discord"].pop("owner", None)
        self.cfg["discord"]["allowed_users"] = [OWNER.id, COMPANION.id]
        await super().start_bot()

    async def test_he_is_the_owner_once_the_bot_is_online_before_anyone_writes(self):
        self.assertEqual(self.bot.known[COMPANION.id]["is_bot"], True)       # looked up at once (_once_online)
        self.assertEqual((self.bot.owner(), self.bot.live()["owner"]), (str(OWNER.id), "the only allowed account"))
        self.assertFalse(self.bot.owner_unknown())
        [turn] = await self.pinged_in_lobby(OWNER, "you there?")             # a public channel opens for him
        self.assertIs(turn["origin"]["speaker"]["owner"], True)

    async def test_the_companion_is_never_his_company_nor_her_last_chat(self):
        """F19 (D9): a bot account gets the room's own audience in his server, and its DM's own in a DM."""
        [room] = await self.mention(COMPANION, "hi, I am new here")
        self.assertEqual(room["origin"], {"platform": "discord", "audience": "room:discord:50",
                                          "speaker": {"id": str(COMPANION.id), "name": "Mira", "owner": False}})
        [dm] = await self.say(COMPANION, "psst", dm=True, at=2000)
        self.assertEqual(dm["origin"]["audience"], f"dm:discord:{COMPANION.id}")
        self.assertTrue(dm["text"].startswith("[Discord: Mira (@mira_bot)] "))
        self.assertEqual(self.remembered, [])
        await self.mention(OWNER, "and me", at=3000)
        self.assertEqual(self.remembered, ["50"])

    async def test_her_note_names_the_companion_a_bot_account_and_does_not_tell_her_to_ping_it(self):
        """Her @ of a bot account stays plain text (discord_mentions never pings one), so the speaker line of a bot's
        turn says what it is and how to address it instead; a person's line still tells her how to call on them."""
        [room] = await self.mention(COMPANION, "hi, I am new here")
        line = speaker_line(room["context"])
        self.assertEqual(line, "[发言人] 这条不是他发的，是 Mira（@mira_bot）发的：这是另一个 AI 伙伴的机器人账号，不是他。"
                               "消息开头的方括号写的就是发言人。回应它本身，称呼时用它自己的名字，绝不要用他的名字来叫它；"
                               "@ 它不会提醒它，要称呼它就直接写它的名字；回应它的时候，不要 @ 他的账号，也不要对着他说话；"
                               "也别把它说的和他说的事混在一起。")
        self.assertNotIn("这个人", line)


class SeveralPeopleAndNoOwner(Remembering, OpenRoom):
    """Three people on the allow list and no discord.owner: she cannot tell which of them is him, so she does what
    she did before there was an owner (D1): a DM is his company, nobody is tagged in it or told that they are not
    him, and the status and the light say so until the Setup field is filled."""

    async def start_bot(self):
        self.cfg["discord"]["owner"] = ""
        self.cfg["discord"]["allowed_users"] = [OWNER.id, FRIEND.id, THIRD.id, COMPANION.id]
        await super().start_bot()

    async def test_a_companion_bot_is_never_his_company_while_nobody_is_known_to_be_him_either(self):
        """F19 (D9) holds whether or not an owner is known: the room's own audience, or its DM's own."""
        [room] = await self.mention(COMPANION, "hi, I am new here")
        self.assertEqual(room["origin"], {"platform": "discord", "audience": "room:discord:50",
                                          "speaker": {"id": str(COMPANION.id), "name": "Mira", "owner": False}})
        [dm] = await self.say(COMPANION, "psst", dm=True, at=2000)
        self.assertEqual(dm["origin"]["audience"], f"dm:discord:{COMPANION.id}")
        self.assertEqual(self.remembered, [])

    async def test_a_dm_is_untagged_his_company_and_her_last_chat_whoever_writes_it(self):
        for author, at in ((OWNER, 1000), (FRIEND, 2000)):
            [turn] = await self.say(author, "hi, in private", dm=True, at=at)
            self.assertEqual((turn["text"], turn["origin"], speaker_line(turn["context"])),
                             ("hi, in private", None, ""))
            self.assertNotIn("不是他", turn["context"])
        self.assertEqual(self.remembered, ["99", "99"])

    async def test_in_his_server_the_speaker_is_named_and_nobody_is_said_not_to_be_him(self):
        [turn] = await self.mention(FRIEND, "hello")
        self.assertEqual(turn["text"], "[Discord: Kiri (@kiri)] hello")
        self.assertEqual(speaker_line(turn["context"]),
                         "[发言人] 这条是 Kiri（@kiri）发的，消息开头的方括号写的就是发言人。回应这个人本人，别把不同的人说的事混在一起。")
        self.assertNotIn("不是他", turn["context"])
        self.assertIsNone(turn["origin"])
        self.assertEqual(self.remembered, ["50"])                 # as before: whoever wrote, she answered here

    async def test_the_status_and_the_light_say_she_does_not_know_who_he_is(self):
        live = self.bot.live()
        self.assertEqual(core.public_view(self.cfg, self.bot._bot_accounts())["discord"]["owner_effective"], "")
        self.assertEqual((live["owner"], live["public_ready"]["owner"]), ("not set", False))
        self.assertEqual(live["blocked"], {"60": "she does not know which account is you"})
        self.assertEqual(core.light(True, {"discord": {**live, "blocked": {}}}, self.bot.owner_unknown()),
                         {"level": "warn", "detail": "Discord: she does not know which allowed account is you: "
                                                     "Setup → Text her → your own Discord user id"})

    async def test_she_is_deaf_in_a_public_channel_and_no_stranger_is_answered_there(self):
        self.assertEqual(await self.pinged_in_lobby(STRANGER, "anyone?"), [])
        self.assertEqual(await self.pinged_in_lobby(OWNER, "me?", at=2000), [])
        self.assertEqual(self.lobby.sent, [])


class OwnerSaved(Remembering, OpenRoom):
    """discord.owner saved: a friend's DM is the friend's own and is said not to be his (the series' design)."""

    async def test_a_friends_dm_is_tagged_and_is_the_friends_own(self):
        [turn] = await self.say(FRIEND, "just us", dm=True)
        self.assertEqual(turn["text"], "[Discord: Kiri (@kiri)] just us")
        self.assertIn("这条不是他发的，是 Kiri（@kiri）发的", turn["context"])
        self.assertEqual(turn["origin"]["audience"], f"dm:discord:{FRIEND.id}")
        self.assertEqual(self.remembered, [])
        # she is in a DM with the friend, not in his server's channel; his own DM is his server's as before
        self.assertIn("（你在和对方的 Discord 私信里，这不是和他的私信；提到这里就说“我们的私信”，别只说“这里”）", turn["context"])
        self.assertNotIn("我在你服务器上的 Discord 频道", turn["context"])
        [his] = await self.say(OWNER, "and me", dm=True)
        self.assertIn("我在你服务器上的 Discord 频道", his["context"])
        self.assertNotIn("我们的私信", his["context"])

    async def test_her_last_chat_moves_only_to_a_chat_he_wrote_in(self):
        """F40 (D11): a friend who names her in his server does not move it there."""
        self.cfg["discord"]["listen"] = core.listen_block(core.listen_settings({"enabled": True, "nicknames": ["Ami"]}))
        await self.start_bot()
        self.assertEqual(len(await self.say(FRIEND, "Ami, what do you think?", at=1000)), 1)
        self.assertEqual(self.remembered, [])
        self.assertEqual(len(await self.say(OWNER, "Ami, dinner?", at=2000)), 1)
        self.assertEqual(self.remembered, ["50"])

    async def test_a_save_of_the_owner_is_read_at_the_next_message(self):
        self.cfg["discord"]["owner"] = str(FRIEND.id)
        [turn] = await self.say(FRIEND, "it is me now", dm=True)
        self.assertEqual(turn["origin"]["audience"], "owner")
        self.assertIs(turn["origin"]["speaker"]["owner"], True)


class OnlyBotsOnTheList(ServerChannel):
    """Two bot accounts on the allow list and nobody else, no discord.owner: nobody is him, and there is no person
    to tell apart from another, so nothing warns that she cannot tell which one is him."""

    async def start_bot(self):
        self.cfg["discord"]["owner"] = ""
        self.cfg["discord"]["allowed_users"] = [COMPANION.id, OTHER_BOT.id]
        await super().start_bot()

    async def test_there_is_no_owner_and_no_warning_about_one(self):
        with self.assertNoLogs("messengers", "WARNING"):
            await self.start_bot()
        live = self.bot.live()
        self.assertEqual((self.bot.owner(), self.bot.owner_unknown(), live["owner"]), ("", False, "not set"))
        self.assertEqual(core.light(True, {"discord": live}, self.bot.owner_unknown())["level"], "ok")


@needs_discord
class TheServiceLight(unittest.IsolatedAsyncioTestCase):
    """The real Service with a fake Discord: its health answer and its status carry the light, with the warning
    that she does not know which of two allowed people is him (Service.light)."""

    async def asyncSetUp(self):
        cfg = core.default_config()
        cfg["discord"].update(enabled=True, token="tok-1234567", allowed_users=[OWNER.id, FRIEND.id])
        cfg["discord"].pop("owner", None)
        for patcher in (mock.patch.object(service, "load_config", return_value=cfg),
                        mock.patch.object(service.discord, "Client", FakeClient),
                        # whatever config/tools.json this checkout has is not part of a test
                        mock.patch.object(service, "TOOLS_PATH", ROOT / "tests" / "no-such-tools.json")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.service = service.Service()
        self.bot = self.service.bots["discord"]
        with self.assertLogs("messengers", "WARNING"):            # the start says it once
            await self.service.apply()
            self.addAsyncCleanup(self.bot.stop)
            await until(lambda: self.bot.looked_up == self.bot.epoch, "her bot to look up the allowed accounts")
        self.service.brain.connected = True

    async def test_two_people_allowed_and_no_owner_warn_in_the_health_answer_and_the_status(self):
        warn = {"level": "warn", "detail": "Discord: she does not know which allowed account is you: Setup → Text "
                                           "her → your own Discord user id"}
        self.assertEqual((self.service.health()["light"], self.service.status()["light"]), (warn, warn))
        self.service.cfg["discord"]["owner"] = str(OWNER.id)      # saved: read at the next look
        self.assertEqual(self.service.health()["light"]["level"], "ok")


# ───────────────────────────── a line she starts herself (F03) ─────────────────────────────
class HerLastChatFromBefore(PublicServer, ServerChannel):
    """state.last_chat as v1.1.3 saved it: no "his". A DM with him, or with anybody while nobody is known to be
    him, is his; a guest's DM and a server channel are not."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.his_dm, self.guests_dm = FakeChannel(99, "dm"), FakeChannel(98, "dm")
        self.his_dm.recipient, self.guests_dm.recipient = OWNER, FRIEND
        self.den.guild = GUILD

    async def last_chat(self):
        return await self.bot.chat_from_ref(self.last)

    async def she_speaks_first(self, channel):
        self.bot.client.get_channel = {99: self.his_dm, 98: self.guests_dm, 51: self.den}.get
        self.last = {"platform": "discord", "chat_id": str(channel.id), "label": "Discord DM with @someone"}
        turn_id = f"open-{channel.id}-{len(channel.sent)}"
        await self.outbox.on_event("begin", {"turn_id": turn_id, "proactive": True})
        await self.outbox.on_event("deep_done", {"turn_id": turn_id, "speech": "I was thinking of you"})
        await self.outbox.on_event("end", {"turn_id": turn_id})
        await settle()
        return channel.sent

    async def test_an_old_dm_with_him_gets_her_line_and_one_with_a_guest_does_not(self):
        self.assertEqual(await self.she_speaks_first(self.his_dm), ["I was thinking of you"])
        with self.assertLogs("messengers", "INFO") as logs:
            self.assertEqual(await self.she_speaks_first(self.guests_dm), [])
        self.assertTrue(lines_of(logs, "is a DM with someone who is not discord.owner"))

    async def test_while_nobody_is_known_to_be_him_any_old_dm_is_his_and_a_server_channel_never(self):
        self.cfg["discord"]["owner"] = ""                         # three people allowed
        self.assertEqual(await self.she_speaks_first(self.guests_dm), ["I was thinking of you"])
        with self.assertLogs("messengers", "INFO") as logs:
            self.assertEqual(await self.she_speaks_first(self.den), [])
        self.assertTrue(lines_of(logs, "does not say it is his"))


# ───────────────────────────── her notes (F26, F27, F28, F15) ─────────────────────────────
class HerNotes(PublicServer, ServerChannel):
    listen = {"enabled": True, "nicknames": ["Ami"], "places": {"60": {**OPEN, "name_wake": True}, "51": {}}}

    async def test_the_public_note_does_not_say_he_is_away_nor_the_time_and_says_why(self):
        [public] = await self.pinged_in_lobby(STRANGER, "hi")
        [home] = await self.mention(FRIEND, "hi", at=2000)
        self.assertNotIn("不在你身边", public["context"])
        self.assertIn("你是在手机上看到的。这里只收得到文字", public["context"])
        self.assertIn("这里故意不告诉你现在的时间：别在这个频道里说你们那边现在几点、星期几。", public["context"])
        self.assertIn("他现在不在你身边", home["context"])               # his own server: as it was
        self.assertNotIn("故意不告诉你现在的时间", home["context"])

    async def test_his_name_is_never_said_in_public_unless_public_owner_name_is_display(self):
        [never] = await self.pinged_in_lobby(STRANGER, "who is your owner?")
        self.assertIn("在这里不要叫出或提起他的名字、昵称和账号；", never["context"])
        self.assertNotIn("Sam", never["context"])
        self.cfg["discord"]["listen"]["public_owner_name"] = "display"
        await self.start_bot()
        for turn in (await self.pinged_in_lobby(STRANGER, "who is your owner?", at=2000),
                     await self.pinged_in_lobby(OWNER, "hi", at=3000)):
            self.assertIn("在这里不要说出他的真名、也不要提他私下的昵称；叫他时只用他在 Discord 上公开显示的名字「Sam」；",
                          turn[0]["context"])
            self.assertNotIn("example123", turn[0]["context"].split("\n[公开频道]", 1)[1].split("\n", 1)[0])

    async def test_his_own_turn_in_public_carries_neither_his_display_name_nor_his_handle(self):
        """D5: the text of his turn there (which stays in her history, and so in the next stranger's prompt) and
        its origin carry no name of his with "never"; with "display" only the origin has his display name."""
        [his] = await self.pinged_in_lobby(OWNER, "hi from me in public", at=1000)
        [theirs] = await self.pinged_in_lobby(STRANGER, "who was that?", at=1001)
        self.assertEqual(his["text"], "[Discord: 他本人] hi from me in public")
        self.assertEqual(his["origin"]["speaker"], {"id": str(OWNER.id), "name": "", "owner": True})
        for part in (his["text"], his["context"], json.dumps(his["origin"], ensure_ascii=False)):
            self.assertNotIn("Sam", part)
            self.assertNotIn("example123", part)
        # anyone else's name on the message she answers is data there, as on a background line
        self.assertEqual(theirs["text"], "[Discord: 「Lurker」 (@lurker)] who was that?")
        self.assertEqual(theirs["origin"]["speaker"]["name"], "Lurker")
        self.cfg["discord"]["listen"]["public_owner_name"] = "display"
        await self.start_bot()
        [his] = await self.pinged_in_lobby(OWNER, "and now?", at=2000)
        self.assertEqual(his["text"], "[Discord: 他本人] and now?")
        self.assertEqual(his["origin"]["speaker"]["name"], "Sam")
        self.assertNotIn("example123", json.dumps(his, ensure_ascii=False))
        # his own server is as it was: a message there has the plain tag
        [home] = await self.mention(FRIEND, "hi", at=3000)
        self.assertEqual(home["text"], "[Discord: Kiri (@kiri)] hi")

    async def test_a_display_name_that_is_only_his_handle_is_never_said_in_public(self):
        self.cfg["discord"]["listen"]["public_owner_name"] = "display"
        await self.start_bot()
        # An account without a display name of its own: discord.py's display_name is then the handle.
        self.bot.known[OWNER.id]["name"] = "Example123"
        [turn] = await self.pinged_in_lobby(STRANGER, "who is your owner?")
        self.assertIn("在这里不要叫出或提起他的名字、昵称和账号；", turn["context"])
        self.assertNotIn("example123", turn["context"].casefold())

    async def test_a_message_that_names_her_is_hers_in_public_only(self):
        """F28 (D6): in his own server her name wakes her as before, and the note says nothing more about it."""
        [home] = await self.say(FRIEND, "what does Ami think?", at=1000)
        self.assertNotIn("[对你说的]", home["context"])
        [public] = await self.in_lobby(STRANGER, "what does Ami think?", at=2000)
        self.assertIn("[对你说的] 这条消息里提到了你的名字：要么是在叫你，要么是大家在聊你。", public["context"])


# ───────────────────────────── when a channel open to everyone opens (F20, D2) ─────────────────────────────
class ClosedUntilSwitchedOn(PublicServer, ServerChannel):
    """public_enabled off (the default): every channel open to everyone is closed, its entry kept, and that is no
    warning."""
    listen = {"enabled": True, "places": {"60": {**OPEN, "unchecked": True}, "51": {}}}
    opens = False

    async def test_she_is_deaf_there_and_nothing_is_blocked_or_warned_of(self):
        self.assertEqual(await self.pinged_in_lobby(STRANGER, "hello"), [])
        live = self.bot.live()
        self.assertEqual((live["blocked"], live["paused"]), ({}, {}))
        self.assertEqual(core.light(True, {"discord": live})["level"], "ok")
        self.assertEqual(len(await self.mention(FRIEND, "hello", channel=self.den, guild=GUILD, at=2000)), 1)

    async def test_switching_it_on_opens_the_channel_that_meets_every_condition(self):
        with self.assertLogs("messengers", "INFO") as logs:
            await self.start_bot()
        self.assertEqual(lines_of(logs, "open to everyone are closed"),
                         ["discord: 1 channel(s) open to everyone are closed: discord.listen.public_enabled is off"])
        self.cfg["discord"]["listen"]["public_enabled"] = True
        await self.start_bot()
        self.assertEqual(len(await self.pinged_in_lobby(STRANGER, "hello")), 1)


class OpensOnlyWhenEverythingIsThere(PublicServer, ServerChannel):
    """#lobby (60) has no check and no waiver, #yard (63) is opened without a check on purpose, #plaza (62) is
    checked by an advisor that answers."""
    check_retry_s = 300

    async def asyncSetUp(self):
        self.asks = []
        self.answer = 0.1

        async def fake(ask):
            self.asks.append(ask)
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

        patcher = mock.patch.dict(advisors.POST_ADVISORS, {"fake": lambda settings: fake})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.listen = {"enabled": True, "places": {"60": {"hear": "humans", "post_check": {"enabled": False}},
                                                   "63": {"hear": "humans", "unchecked": True},
                                                   "62": {"hear": "humans"}}}
        self.yard, self.plaza = FakeChannel(63, "yard"), FakeChannel(62, "plaza")
        await super().asyncSetUp()

    async def start_bot(self):
        listen = dict(self.cfg["discord"]["listen"], public_enabled=True)
        self.cfg["discord"]["listen"] = core.listen_block(core.listen_settings(listen))
        self.opens = False                        # the test sets each condition itself
        await super().start_bot()

    async def ping(self, channel, at, author=STRANGER):
        return await self.mention(author, "hello", channel=channel, guild=PUBLIC, at=at)

    async def test_a_channel_nothing_checks_opens_only_with_its_waiver(self):
        with self.assertLogs("messengers", "WARNING") as logs:
            await self.start_bot()                                # said once at each start, once she is online
            self.assertEqual(await self.ping(self.lobby, 1000), [])
            self.assertEqual(await self.ping(self.lobby, 1001), [])
        self.assertEqual(lines_of(logs, "deaf there"),
                         [f"discord: channel {key} is open to everyone, but she is deaf there: nothing checks her "
                          "answers" for key in (60, 62)])
        self.assertEqual(len(await self.ping(self.yard, 1002)), 1)
        self.assertEqual(self.yard.sent, ["mm"])
        live = self.bot.live()
        self.assertEqual(live["blocked"], {"60": "nothing checks her answers", "62": "nothing checks her answers"})
        self.assertEqual(live["public_ready"], {"owner": True, "brain": True, "check": False, "check_problem": "",
                                                "check_unasked": False})
        self.assertEqual(core.light(True, {"discord": live}),
                         {"level": "warn", "detail": "Discord: 2 public channel(s) closed: nothing checks her answers"})

    async def test_a_checked_channel_opens_with_a_check_that_answers_and_closes_for_a_while_when_it_does_not(self):
        self.cfg["discord"]["listen"]["post_check"] = {"advisor": "fake"}
        await self.start_bot()
        self.assertEqual(self.bot.live()["public_ready"]["check"], True)
        self.assertEqual(len(await self.ping(self.plaza, 1000)), 1)
        self.assertEqual(self.plaza.sent, ["mm"])
        self.answer = advisors.NoAdvice("timeout")
        with mock.patch.object(service.log, "warning"):
            await self.ping(self.plaza, 1100)
            # no answer: she is deaf there for CHECK_RETRY_S, and the waived #yard is not
            self.assertEqual(await self.ping(self.plaza, 1101, PASSERBY), [])
            self.assertEqual(len(await self.ping(self.yard, 1102)), 1)
        why = "her post check did not answer; the channel opens again within 5 minutes"
        self.assertEqual(self.bot.live()["blocked"]["62"], why)
        self.assertEqual(self.bot.live()["advisors"]["post check"],
                         "the advisor 'fake' did not answer in time; the channels it checks stay closed for 5 minutes")
        ready = self.bot.live()["public_ready"]
        self.assertEqual((ready["check"], ready["check_problem"], ready["check_unasked"]), (False, why, False))
        self.assertEqual(self.yard.sent, [])                      # #yard's line was checked too, and held back
        self.answer = 0.1
        self.assertEqual(await self.ping(self.plaza, 1102 + 299, PASSERBY), [])        # #yard's check said so at 1102
        self.assertEqual(len(await self.ping(self.plaza, 1102 + 300, PASSERBY)), 1)    # asked again, and it answers
        self.assertEqual((self.plaza.sent, self.bot.live()["blocked"].get("62")), (["mm", "mm"], None))

    async def test_the_note_that_the_check_did_not_answer_goes_once_the_channels_it_closed_are_open_again(self):
        """In a quiet channel nothing asks the check again for hours: once CHECK_RETRY_S has passed, the status,
        the light and the Setup page's hint no longer say that the channels it checks stay closed."""
        self.cfg["discord"]["listen"]["post_check"] = {"advisor": "fake"}
        await self.start_bot()
        self.answer = advisors.NoAdvice("timeout")
        with mock.patch.object(service.log, "warning"):
            await self.ping(self.plaza, 1100)
        self.assertEqual(self.plaza.sent, [])                     # held back: the check gave no answer
        self.now = 1100 + 299
        self.assertIn("stay closed for 5 minutes", self.bot.live()["advisors"]["post check"])
        self.assertIn("post check: ", core.light(True, {"discord": self.bot.live()})["detail"])
        self.now = 1100 + 300                                     # no message since: nothing has asked it again
        live = self.bot.live()
        self.assertEqual((live["advisors"], live["blocked"].get("62"), live["public_ready"]["check"]), ({}, None, True))
        self.assertEqual(core.light(True, {"discord": live}),     # #lobby is still closed: nothing checks it
                         {"level": "warn", "detail": "Discord: 1 public channel(s) closed: nothing checks her answers"})

    async def test_without_an_owner_or_with_an_older_brain_it_stays_closed_and_opens_with_no_restart(self):
        self.brain.features = ()
        with self.assertLogs("messengers", "WARNING") as logs:
            self.assertEqual(await self.ping(self.yard, 1000), [])
        self.assertEqual(lines_of(logs, "deaf there"),
                         ["discord: channel 63 is open to everyone, but she is deaf there: her brain is older than this "
                          "service: update and restart OpenAmika"])
        self.assertEqual(self.bot.live()["public_ready"]["brain"], False)
        self.brain.features = ("origin",)
        self.cfg["discord"]["owner"] = ""
        self.assertEqual(await self.ping(self.yard, 1001), [])
        self.assertEqual(self.bot.live()["blocked"]["63"], "she does not know which account is you")
        self.cfg["discord"]["owner"] = str(OWNER.id)
        with self.assertLogs("messengers", "INFO") as logs:
            self.assertEqual(len(await self.ping(self.yard, 1002)), 1)
        self.assertEqual(lines_of(logs, "hears it now"), ["discord: channel 63 is open to everyone, and she hears it now"])

    async def test_a_brain_that_has_not_said_yet_what_it_can_do_is_not_called_older(self):
        self.brain.features = None                                # just linked, its health answer not read yet
        with self.assertNoLogs("messengers", "WARNING"):          # the brain link says what it could not read
            self.assertEqual(await self.ping(self.yard, 1000), [])
        live = self.bot.live()
        self.assertEqual((live["blocked"]["63"], live["public_ready"]["brain"]),
                         ("her brain has not said yet whether it keeps audiences apart", False))
        self.brain.features = ("origin",)
        self.assertEqual(len(await self.ping(self.yard, 1001)), 1)

    async def test_the_log_says_she_hears_a_channel_only_once_nothing_is_missing_there(self):
        self.cfg["discord"]["owner"] = ""                         # three people allowed: nobody known
        with self.assertLogs("messengers", "WARNING"):
            self.assertEqual(await self.ping(self.yard, 1000), [])
        self.brain.connected = False                              # the link goes, and his id is saved
        self.cfg["discord"]["owner"] = str(OWNER.id)
        with self.assertNoLogs("messengers", "INFO"):             # the link says it went; nothing more here
            self.assertEqual(await self.ping(self.yard, 1001), [])
        self.assertEqual(self.bot.live()["blocked"]["63"], "her brain is not linked")
        self.brain.connected = True
        with self.assertLogs("messengers", "INFO") as logs:
            self.assertEqual(len(await self.ping(self.yard, 1002)), 1)
        self.assertEqual(lines_of(logs, "channel 63 is open"),
                         ["discord: channel 63 is open to everyone, and she hears it now"])

    async def test_an_empty_never_say_list_closes_nothing(self):
        self.assertEqual(self.bot.listen.never_say, ())
        self.assertNotIn("63", self.bot.live()["blocked"])


class ACheckThatCannotBeAsked(PublicServer, ServerChannel):
    """The post check is a decision server with no address (a save accepts that): it can never answer, so #lobby
    (60), checked and not opened without a check, stays closed for good, in words of its own. It is never opened
    again to put a question that cannot be put, as one whose check gave no answer is after CHECK_RETRY_S."""
    listen = {"enabled": True, "post_check": {"advisor": "decide"}, "places": {"60": {"hear": "humans"}}}
    check_retry_s = 300
    WHY = "her post check cannot be asked: no decision server address is saved"

    async def test_the_channel_it_checks_is_closed_from_the_start_and_never_opened_again(self):
        with self.assertLogs("messengers", "WARNING") as logs:
            await self.start_bot()
        self.assertEqual(lines_of(logs, "deaf there"),
                         [f"discord: channel 60 is open to everyone, but she is deaf there: {self.WHY}"])
        live = self.bot.live()
        self.assertEqual((live["blocked"], live["public_ready"]),
                         ({"60": self.WHY}, {"owner": True, "brain": True, "check": False, "check_problem": self.WHY,
                                             "check_unasked": True}))
        # pings from new accounts for an hour, across CHECK_RETRY_S more than once: none reaches her brain, and the
        # log has nothing more to say
        with self.assertNoLogs("messengers", "INFO"):
            for n, at in enumerate((1000, 1000 + 301, 1000 + 700, 1000 + 3600)):
                author = SimpleNamespace(id=10_000 + n, name=f"new{n}", display_name=f"New {n}", bot=False)
                self.assertEqual(await self.pinged_in_lobby(author, "hi", at=at), [])
        self.assertEqual((self.lobby.sent, self.bot.live()["blocked"]), ([], {"60": self.WHY}))

    async def test_an_address_that_is_none_or_another_computers_closes_it_too(self):
        for check, why in (({"advisor_url": "http://"},
                            "the saved decision server address is not an http:// or https:// address with a host"),
                           ({"advisor_url": "http://192.0.2.7:8613"},
                            "the saved decision server address is on another computer, and config/messengers.json "
                            "does not allow sending there")):
            self.cfg["discord"]["listen"]["post_check"] = {"advisor": "decide", **check}
            with mock.patch.object(service.log, "warning"):
                await self.start_bot()
            self.assertEqual(self.bot.live()["blocked"], {"60": f"her post check cannot be asked: {why}"})
            self.assertNotIn("192.0.2.7", json.dumps(self.bot.live()))          # the status names no address
        self.cfg["discord"]["listen"]["post_check"]["advisor_remote"] = True
        await self.start_bot()
        self.assertEqual(self.bot.live()["blocked"], {})

    async def test_what_a_start_finds_wrong_with_an_advisor_is_never_an_answer_it_did_not_give(self):
        self.cfg["discord"]["listen"]["post_check"] = {"advisor": "nonsense"}
        with mock.patch.object(service.log, "warning"):
            await self.start_bot()
        self.assertIn("post check", self.bot.status["advisors"])           # said by the start, as ever
        self.assertEqual(self.bot.live()["blocked"], {"60": "there is no advisor named 'nonsense' to check her answers"})
        # Saved since and not started yet: the checklist reads the saved advisor, which nothing has asked yet.
        self.cfg["discord"]["listen"]["post_check"] = {"advisor": "decide", "advisor_url": "http://127.0.0.1:9"}
        self.assertIs(self.bot.live()["public_ready"]["check"], True)


@unittest.skipIf(test_utils is None, "needs aiohttp")
class BrainFeatures(unittest.IsolatedAsyncioTestCase):
    """BrainLink reads what the linked brain says it can do from its health answer, at each connect."""

    async def health_server(self, answer):
        self.asked = []

        async def health(request):
            self.asked.append(dict(request.headers))
            return web.json_response(answer)

        app = web.Application()
        app.router.add_get("/api/evo/health", health)
        server = test_utils.TestServer(app, host="127.0.0.1")
        await server.start_server()
        self.addAsyncCleanup(server.close)
        return str(server.make_url("")).rstrip("/")

    async def read(self, url):
        link = service.BrainLink(SimpleNamespace(outbox=None))
        link.connected = True
        with mock.patch.object(service, "HANE_URL", url):
            await link.read_features(delays=(0,))
        return link.features

    async def test_a_brain_that_keeps_audiences_apart_says_so_and_an_older_one_does_not(self):
        with self.assertLogs("messengers", "INFO") as logs:
            url = await self.health_server({"app": "OpenAmika", "component": "brain", "status": "ok",
                                            "features": ["origin", 7]})
            self.assertEqual(await self.read(url), ("origin",))
            self.assertNotIn("Origin", self.asked[0])             # a program on this PC, as the brain asks
            url = await self.health_server({"app": "OpenAmika", "component": "brain", "status": "ok"})
            self.assertEqual(await self.read(url), ())
        self.assertEqual(len(lines_of(logs, "older than this service")), 1)

    async def test_a_brain_that_does_not_answer_has_said_nothing_and_is_asked_while_the_link_is_up(self):
        server = test_utils.TestServer(web.Application(), host="127.0.0.1")
        await server.start_server()
        url = str(server.make_url("")).rstrip("/")
        await server.close()                                      # a free port nothing answers on now
        link = service.BrainLink(SimpleNamespace(outbox=None))
        link.connected = True
        with mock.patch.object(service, "HANE_URL", url), self.assertLogs("messengers", "WARNING") as logs:
            reading = asyncio.create_task(link.read_features(delays=(0,), every=0.05))
            await until(lambda: lines_of(logs, "could not be read"), "the warning that it could not be read", 15)
            self.assertIsNone(link.features)                      # not said yet: never taken for an older brain
            link.connected = False                                # the link goes: nothing more is asked
            await until(reading.done, "the reading to end with the link", 15)
        self.assertEqual(lines_of(logs, "could not be read"),
                         ["brain: its health answer could not be read; channels open to everyone stay closed until "
                          "it is, and it is asked again every 0.05 s"])

    async def test_a_brain_that_cannot_answer_yet_is_asked_again_until_it_says(self):
        asked = []

        async def health(request):
            asked.append(request.path)
            if len(asked) < 3:
                return web.Response(status=503, text="starting")
            return web.json_response({"app": "OpenAmika", "component": "brain", "status": "ok", "features": ["origin"]})

        app = web.Application()
        app.router.add_get("/api/evo/health", health)
        server = test_utils.TestServer(app, host="127.0.0.1")
        await server.start_server()
        self.addAsyncCleanup(server.close)
        link = service.BrainLink(SimpleNamespace(outbox=None))
        link.connected = True
        with mock.patch.object(service, "HANE_URL", str(server.make_url("")).rstrip("/")), \
                self.assertLogs("messengers", "INFO") as logs:
            reading = asyncio.create_task(link.read_features(delays=(0,), every=0.05))
            await until(reading.done, "her brain to say what it can do", 15)
        self.assertEqual((link.features, len(asked)), (("origin",), 3))
        self.assertEqual(len(lines_of(logs, "could not be read")), 1)
        self.assertEqual(lines_of(logs, "keeps audiences apart"), ["brain: it keeps audiences apart (features: origin)"])

    async def test_a_refusal_in_json_is_an_answer_that_could_not_be_read_and_never_an_older_brain(self):
        asked = []

        async def health(request):
            asked.append(request.path)
            if len(asked) < 3:              # a refusal of the route, in JSON and with no features list
                return web.json_response({"ok": False, "error": "Only OpenAmika's own programs on this PC."},
                                         status=400 if len(asked) == 1 else 503)
            return web.json_response({"app": "OpenAmika", "component": "brain", "status": "ok", "features": ["origin"]})

        app = web.Application()
        app.router.add_get("/api/evo/health", health)
        server = test_utils.TestServer(app, host="127.0.0.1")
        await server.start_server()
        self.addAsyncCleanup(server.close)
        link = service.BrainLink(SimpleNamespace(outbox=None))
        link.connected = True
        with mock.patch.object(service, "HANE_URL", str(server.make_url("")).rstrip("/")), \
                self.assertLogs("messengers", "INFO") as logs:
            reading = asyncio.create_task(link.read_features(delays=(0,), every=0.05))
            await until(reading.done, "her brain to say what it can do", 15)
        # asked again until it said, and never taken for an older brain on the way
        self.assertEqual((link.features, len(asked)), (("origin",), 3))
        self.assertEqual(lines_of(logs, "older than this service"), [])

    async def test_each_connect_forgets_what_the_brain_linked_before_said_and_asks_again(self):
        url = await self.health_server({"app": "OpenAmika", "component": "brain", "status": "ok"})
        link = service.BrainLink(SimpleNamespace(outbox=None))
        link.features = ("origin",)                               # what the brain linked before said
        with mock.patch.object(service, "HANE_URL", url), self.assertLogs("messengers", "INFO"):
            await link.sio.handlers["/"]["connect"]()             # the handler socket.io calls on a connect
            self.assertIsNone(link.features)                      # the brain linked now has said nothing yet
            await until(lambda: link.features is not None, "the brain linked now to say what it can do", 15)
        self.assertEqual((link.features, len(self.asked)), ((), 1))


# ───────────────────────────── budgets (F21, D3) ─────────────────────────────
class Budgets(PublicServer, ServerChannel):
    """#lobby (60) may answer 2 an hour and 3 a day; #plaza (62) keeps the defaults; all public channels together
    3 an hour and 5 a day. Each account may start 2 turns a minute (per_person, the default)."""
    listen = {"enabled": True, "public_budget": {"per_hour": 3, "per_day": 5},
              "places": {"60": {"hear": "humans", "budget": {"per_hour": 2, "per_day": 3}, "max_wait_s": 30},
                         "62": {"hear": "humans"}}}

    async def asyncSetUp(self):
        self.plaza = FakeChannel(62, "plaza")
        await super().asyncSetUp()
        self.outbox.clock = lambda: self.now

    async def test_a_turn_over_the_place_budget_is_only_overheard_and_said_once_and_the_next_hour_answers(self):
        self.assertEqual(len(await self.pinged_in_lobby(STRANGER, "one", at=1000)), 1)
        self.assertEqual(len(await self.pinged_in_lobby(PASSERBY, "two", at=1001)), 1)
        with self.assertLogs("messengers", "INFO") as logs:
            self.assertEqual(await self.pinged_in_lobby(THIRD, "three", at=1002), [])
            self.assertEqual(await self.pinged_in_lobby(FRIEND, "four", at=1003), [])
        self.assertEqual(lines_of(logs, "only overheard"), ["discord: channel 60: 2 of 2 answers this hour; a message "
                                                            "there is only overheard until there is room again"])
        live = self.bot.live()
        self.assertEqual(live["paused"], {"60": "2 of 2 answers this hour"})
        self.assertEqual(core.light(True, {"discord": live}),
                         {"level": "warn", "detail": "Discord: 1 public channel(s) paused: 2 of 2 answers this hour"})
        self.assertEqual(self.lobby.sent, ["mm", "mm"])
        self.assertEqual(len(await self.pinged_in_lobby(STRANGER, "five", at=1000 + 3600)), 1)   # an hour later
        with self.assertLogs("messengers", "INFO") as logs:       # and the day holds 3
            self.assertEqual(await self.pinged_in_lobby(PASSERBY, "six", at=1002 + 3600), [])
        self.assertEqual(lines_of(logs, "only overheard"), ["discord: channel 60: 3 of 3 answers today; a message "
                                                            "there is only overheard until there is room again"])

    async def test_his_own_turns_are_counted_and_never_refused(self):
        for at in (1000, 1001, 1002):
            self.assertEqual(len(await self.pinged_in_lobby(OWNER, "mine", at=at)), 1)
        self.assertEqual(self.bot.live()["paused"], {"60": "3 answers this hour, over the budget of 2",
                                                     "62": "3 of 3 answers this hour in all public channels"})
        self.assertEqual(await self.pinged_in_lobby(STRANGER, "mine?", at=1003), [])
        self.assertEqual(len(await self.pinged_in_lobby(OWNER, "still mine", at=1004)), 1)

    async def test_the_budget_over_all_public_channels_stops_a_second_channel(self):
        await self.pinged_in_lobby(STRANGER, "one", at=1000)
        await self.pinged_in_lobby(PASSERBY, "two", at=1001)
        self.assertEqual(len(await self.mention(STRANGER, "three", channel=self.plaza, guild=PUBLIC, at=1002)), 1)
        with self.assertLogs("messengers", "INFO") as logs:
            self.assertEqual(await self.mention(THIRD, "four", channel=self.plaza, guild=PUBLIC, at=1003), [])
        self.assertEqual(lines_of(logs, "only overheard"), ["discord: 3 of 3 answers this hour in all public channels; "
                                                            "a message in a public channel is only overheard until "
                                                            "there is room again"])
        self.assertEqual(self.bot.live()["paused"], {"60": "2 of 2 answers this hour",
                                                     "62": "3 of 3 answers this hour in all public channels"})

    async def test_a_turn_that_never_reached_her_gives_its_count_back(self):
        async def arrives(author, text):
            message = a_message(author=author, content=f"<@{HER.id}> {text}", guild=PUBLIC, channel=self.lobby,
                                mentions=[HER], reference=None, to_reference=lambda **how: None)
            await self.bot.client.events["on_message"](message)
            await settle()

        self.now = 1000
        await arrives(STRANGER, "one")                            # with her, unanswered for now
        await arrives(PASSERBY, "two")                            # waits for her
        self.assertEqual(self.bot.budgets[60].counts(1000), (2, 2))
        self.now = 1040                                           # past the 30 s #lobby lets a turn wait
        [turn_id] = list(self.outbox.turns)
        await self.outbox.on_event("end", {"turn_id": turn_id})
        await until(lambda: not self.outbox.first and not self.outbox.yielding, "the stale turn to be dropped")
        self.assertEqual((self.bot.budgets[60].counts(1040), self.bot.all_public.counts(1040)), ((1, 1), (1, 1)))
        self.assertEqual(len(await self.pinged_in_lobby(THIRD, "three", at=1041)), 1)

    async def test_a_start_of_the_bot_hands_no_budget_back(self):
        await self.pinged_in_lobby(STRANGER, "one", at=1000)
        await self.pinged_in_lobby(PASSERBY, "two", at=1001)
        await self.start_bot()                                    # as a save that changes what she connects with
        self.assertEqual(self.bot.live()["paused"], {"60": "2 of 2 answers this hour"})
        self.assertEqual(await self.pinged_in_lobby(THIRD, "three", at=1002), [])

    async def test_a_start_of_the_bot_hands_the_budget_over_all_public_channels_back_neither(self):
        await self.pinged_in_lobby(STRANGER, "one", at=1000)
        await self.pinged_in_lobby(PASSERBY, "two", at=1001)
        self.assertEqual(len(await self.mention(STRANGER, "three", channel=self.plaza, guild=PUBLIC, at=1002)), 1)
        await self.start_bot()
        self.assertEqual(self.bot.live()["paused"], {"60": "2 of 2 answers this hour",
                                                     "62": "3 of 3 answers this hour in all public channels"})
        self.assertEqual(await self.mention(THIRD, "four", channel=self.plaza, guild=PUBLIC, at=1003), [])

    def test_the_budget_counts_and_says_what_is_spent(self):
        budget, settings = core.Budget(), core.BudgetSettings(2, 3)
        self.assertEqual(budget.spent(settings, 0.0), "")
        for at in (0.0, 10.0):
            budget.take(at)
        self.assertEqual((budget.counts(20.0), budget.spent(settings, 20.0)), ((2, 2), "2 of 2 answers this hour"))
        budget.give_back(10.0)
        self.assertEqual(budget.spent(settings, 20.0), "")
        budget.take(3700.0)
        budget.take(7400.0)
        self.assertEqual((budget.counts(7401.0), budget.spent(settings, 7401.0)), ((1, 3), "3 of 3 answers today"))
        self.assertEqual((budget.counts(86400.0 + 1), budget.spent(settings, 86400.0 + 1)), ((0, 2), ""))
        self.assertEqual(core.Budget(" in all public channels").spent(core.BudgetSettings(0, 9), 0.0),
                         "0 of 0 answers this hour in all public channels")
        # past the budget (his own turns are never refused, and a save may lower it): words that stay true
        own = core.Budget()
        for at in (0.0, 1.0, 2.0):
            own.take(at)
        self.assertEqual(own.spent(settings, 3.0), "3 answers this hour, over the budget of 2")
        over_all = core.Budget(" in all public channels")
        for at in (0.0, 1.0, 2.0):
            over_all.take(at)
        self.assertEqual(over_all.spent(core.BudgetSettings(5, 2), 3.0),
                         "3 answers today in all public channels, over the budget of 2")


# ───────────────────────────── what a start of the bot keeps (F33, D10) ─────────────────────────────
class KeptOverAStart(PublicServer, ServerChannel):
    """#lobby (60) lets one account start one turn a minute; she chimes in at home once an hour, and #den (51)
    paces its own chime-ins; a companion bot is allowed at home."""
    listen = {"enabled": True, "chime": {"advisor": "yes", "enabled": True, "cooldown_s": 3600, "per_hour": 1},
              "places": {"60": {"hear": "humans", "per_person": {"turns": 1}}, "51": {"chime": {"per_hour": 1}}}}

    async def test_the_chime_ins_of_a_channel_that_paces_its_own_are_kept_over_a_start(self):
        self.assertEqual(len(await self.say(FRIEND, "anyone up for pizza?", channel=self.den, at=1000)), 1)
        await self.start_bot()
        # Mo, not Kiri: she is still talking with Kiri there (a channel's Room outlives a start too), and Kiri's next
        # line would be a follow-up, not a chime-in
        self.assertEqual(await self.say(THIRD, "or noodles?", channel=self.den, at=1001), [])    # #den's hour is used
        self.assertEqual(len(await self.say(FRIEND, "or sushi?", at=1002)), 1)                # home's is not

    async def test_a_kept_trip_holds_against_the_settings_of_the_save(self):
        place = core.place_for(self.bot.listen, 60)
        for _ in range(30):                                       # 30 messages within 60 s: under the 40 allowed
            self.bot.sent(60, place)
        self.cfg["discord"]["listen"]["places"]["60"]["trip"] = {"sends": 30}
        await self.start_bot()
        with mock.patch.object(service.log, "warning"):
            self.bot.sent(60, core.place_for(self.bot.listen, 60))
        self.assertEqual(self.bot.tripped(60), "more than 30 messages sent within 60 s")

    async def asyncSetUp(self):
        async def yes(ask):
            return 1.0

        patcher = mock.patch.dict(advisors.CHIME_ADVISORS, {"yes": lambda settings: yes})
        patcher.start()
        self.addCleanup(patcher.stop)
        await super().asyncSetUp()

    async def start_bot(self):
        self.cfg["discord"]["allowed_users"] = sorted({*self.cfg["discord"]["allowed_users"], COMPANION.id})
        await super().start_bot()

    async def test_the_counts_the_chime_ins_and_the_bot_streak_are_kept_over_a_start_and_follow_new_settings(self):
        self.assertEqual(len(await self.pinged_in_lobby(STRANGER, "one", at=1000)), 1)
        self.assertEqual(len(await self.say(FRIEND, "anyone up for pizza?", at=1001)), 1)      # she chimes in at home
        self.assertEqual(len(await self.mention(COMPANION, "hi", at=1002)), 1)
        await self.start_bot()
        self.assertEqual(self.bot.bot_streak, {50: 1})
        self.assertEqual(await self.pinged_in_lobby(STRANGER, "two", at=1003), [])            # still at its cap
        self.assertEqual(await self.say(FRIEND, "or noodles?", at=1004), [])                  # the hour's chime-in is used
        # a save that lets an account start 3 turns a minute holds against the turns already counted
        self.cfg["discord"]["listen"]["places"]["60"]["per_person"] = {"turns": 3}
        await self.start_bot()
        self.assertEqual(len(await self.pinged_in_lobby(STRANGER, "three", at=1005)), 1)


class TakenOffTheOpenListAndPutBack(PublicServer, ServerChannel):
    """#lobby (60) answers one turn an hour. Taking it off the open list and putting it back, two saves, is no way
    around D10: it is still off, whoever was quiet there is still quiet, and its budget is still spent. While it
    is a channel of the allow list, none of that holds there."""
    listen = {"enabled": True, "places": {"60": {"hear": "humans", "budget": {"per_hour": 1}}}}

    async def test_its_trip_its_quiet_accounts_and_its_budget_are_kept_and_hold_only_while_it_is_open(self):
        self.assertEqual(len(await self.pinged_in_lobby(STRANGER, "one", at=1000)), 1)
        place = core.place_for(self.bot.listen, 60)
        with mock.patch.object(service.log, "warning"):
            for _ in range(2):                                    # two turns answering Kiri held back: Kiri is quiet
                self.bot.held_back(60, place, {"id": FRIEND.id, "handle": "kiri"})
            for _ in range(41):                                   # more than 40 messages within 60 s: off
                self.bot.sent(60, place)
        reason = "more than 40 messages sent within 60 s"
        self.assertEqual((self.bot.tripped(60), self.bot.quiet(60, FRIEND.id)), (reason, True))
        entry = self.cfg["discord"]["listen"]["places"]["60"]
        self.cfg["discord"]["listen"]["places"]["60"] = {}       # a channel of the allow list now
        await self.start_bot()
        live = self.bot.live()
        self.assertEqual((live["tripped"], live["quiet"], live["paused"]), ({}, {}, {}))
        self.assertEqual(len(await self.pinged_in_lobby(FRIEND, "me?", at=1001)), 1)   # the allow list's rules
        self.cfg["discord"]["listen"]["places"]["60"] = entry    # open to everyone again
        await self.start_bot()
        live = self.bot.live()
        self.assertEqual((live["tripped"], live["quiet"]), ({"60": reason}, {"60": 1}))
        self.assertEqual(await self.pinged_in_lobby(STRANGER, "two", at=1002), [])
        # "Switch back on": nobody is quiet there any more, and the hour's budget is still spent
        self.assertEqual(self.bot.reopen(["60"]), ["60"])
        live = self.bot.live()
        self.assertEqual((live["tripped"], live["quiet"], live["paused"]), ({}, {}, {"60": "1 of 1 answers this hour"}))


# ───────────────────────────── remember, the hint, and two whole configs ─────────────────────────────
class RememberWhatIsSaid(PublicServer, ServerChannel):
    listen = {"enabled": True, "places": {"60": {"hear": "humans", "remember": True}, "62": {"hear": "humans"}}}

    async def test_the_origin_of_a_public_turn_carries_the_channels_remember_his_own_turns_too(self):
        plaza = FakeChannel(62, "plaza")
        [stranger] = await self.pinged_in_lobby(STRANGER, "remember me", at=1000)
        [his] = await self.pinged_in_lobby(OWNER, "and me", at=1001)
        [other] = await self.mention(STRANGER, "and here?", channel=plaza, guild=PUBLIC, at=1002)
        self.assertEqual([turn["origin"].get("remember") for turn in (stranger, his, other)], [True, True, False])
        [home] = await self.mention(FRIEND, "hi", at=2000)
        self.assertNotIn("remember", home["origin"])


class ReadOnlyChannel(FakeChannel):
    """A channel her bot can read but may not write in, as an announcements channel is (Discord's cache says so
    through permissions_for). writable: the Send Messages permission given."""
    writable = False

    def permissions_for(self, member):
        return SimpleNamespace(view_channel=True, send_messages=self.writable, send_messages_in_threads=self.writable)


class AChannelHerBotMayNotWriteIn(OpenRoom):
    """Where her bot may not send messages nothing she wrote could be posted: she answers nothing there and her brain
    is not asked, so no model is paid for it, in his server's channel and in a channel open to everyone alike. The
    log says so once per channel; the Setup page reads can_send from the channel listing and warns."""

    async def test_nothing_reaches_her_brain_there_and_the_log_says_it_once(self):
        news, lobby = ReadOnlyChannel(52, "news"), ReadOnlyChannel(60, "lobby")
        with self.assertLogs("messengers", "WARNING") as logs:
            self.assertEqual(await self.mention(FRIEND, "hi", channel=news), [])
            self.assertEqual(await self.mention(OWNER, "you there?", channel=news, at=2000), [])
            self.assertEqual(await self.mention(STRANGER, "hello", channel=lobby, guild=PUBLIC, at=3000), [])
        self.assertEqual(lines_of(logs, "may not send"),
                         [f"discord: channel {channel_id}: her bot may not send messages there, so she answers nothing "
                          "there; give it Send Messages in that channel (Send Messages in Threads for a thread)"
                          for channel_id in (52, 60)])
        self.assertEqual((news.sent, lobby.sent, self.brain.sent), ([], [], []))
        news.writable = True                          # the permission is given: she answers there again at once
        self.assertEqual(len(await self.mention(FRIEND, "and now?", channel=news, at=4000)), 1)
        self.assertEqual(news.sent, ["mm"])


@unittest.skipIf(service is None, "needs the speech python (aiohttp)")
class WithoutDiscordPy(unittest.IsolatedAsyncioTestCase):
    async def started_without_it(self):
        svc = SimpleNamespace(cfg=core.default_config(), brain=SimpleNamespace(connected=True, features=()))
        bot = service.DiscordBot(svc)
        with mock.patch.object(service, "discord", None), self.assertLogs("messengers", "WARNING") as logs:
            await bot.start("tok", [1])
            live = bot.live()
        self.assertEqual(len(lines_of(logs, "is not installed")), 1)
        return live

    async def test_the_status_says_which_python_lacks_it_and_how_to_get_it(self):
        with mock.patch.object(service, "SPEECH_ENV", Path(sys.prefix)):     # this Python stands in for envs\speech
            live = await self.started_without_it()
        error = live["error"]
        if os.name == "nt":
            words = ("discord.py is not installed in the speech environment's Python (envs\\speech)",
                     "Update_OpenAmika.bat", r"envs\speech\Scripts\python.exe -m pip install -r messengers\requirements.txt")
        else:                                                               # README, Linux
            words = ("discord.py is not installed in the speech environment's Python (envs/speech)",
                     "./update_openamika.sh", "envs/speech/bin/python -m pip install -r messengers/requirements.txt")
        for part in words:
            self.assertIn(part, error)
        self.assertIs(live["own_python"], False)
        self.assertEqual(live["missing"], f"discord.py is missing: stop OpenAmika and run {words[1]}")
        self.assertEqual(core.light(True, {"discord": live}), {"level": "err", "detail": f"Discord: {error}"})

    async def test_on_a_python_of_its_own_it_names_that_python_since_the_update_does_not_reach_it(self):
        """An install on environments of its own (speech_python outside envs\\speech): the update installs discord.py
        into envs\\speech only, so the status, the light and the Setup page (own_python) say to install it into the
        Python that runs the service."""
        with mock.patch.object(service, "SPEECH_ENV", Path(sys.prefix) / "not-this-one"):
            live = await self.started_without_it()
        if os.name == "nt":
            self.assertEqual(live["error"], f"discord.py is not installed in the Python that runs this service "
                                            f"({sys.executable}), and Update_OpenAmika.bat installs it into envs\\speech "
                                            f"only: run \"{sys.executable}\" -m pip install -r messengers\\requirements.txt, "
                                            "then restart OpenAmika")
        else:
            self.assertEqual(live["error"], f"discord.py is not installed in the Python that runs this service "
                                            f"({sys.executable}), and ./update_openamika.sh installs it into envs/speech "
                                            f"only: run {shlex.quote(sys.executable)} -m pip install -r "
                                            "messengers/requirements.txt, then restart OpenAmika")
        self.assertIs(live["own_python"], True)

    def test_each_system_is_told_its_own_update_and_its_own_paths(self):
        """Windows keeps its words; Linux is told ./update_openamika.sh, envs/speech/bin/python and forward slashes, as
        the README tells it. The card's short sentence (live.discord.missing) names the same update."""
        with mock.patch.object(service, "SPEECH_ENV", Path(sys.prefix)):
            self.assertEqual(service.discord_missing(system="nt"), service.DISCORD_MISSING)
            self.assertEqual(service.discord_missing(system="posix"),
                             "discord.py is not installed in the speech environment's Python (envs/speech), which "
                             "runs this service: run ./update_openamika.sh, or envs/speech/bin/python -m pip install "
                             "-r messengers/requirements.txt, then restart OpenAmika")
        with mock.patch.object(service, "SPEECH_ENV", Path(sys.prefix) / "not-this-one"):
            windows = r"D:\conda\envs\amika speech\python.exe"
            self.assertEqual(service.discord_missing(executable=windows, system="nt"),
                             f"discord.py is not installed in the Python that runs this service ({windows}), and "
                             f"Update_OpenAmika.bat installs it into envs\\speech only: run \"{windows}\" -m pip install "
                             "-r messengers\\requirements.txt, then restart OpenAmika")
            linux = "/home/sam/conda envs/amika/bin/python"
            self.assertEqual(service.discord_missing(executable=linux, system="posix"),
                             f"discord.py is not installed in the Python that runs this service ({linux}), and "
                             f"./update_openamika.sh installs it into envs/speech only: run '{linux}' -m pip install "
                             "-r messengers/requirements.txt, then restart OpenAmika")
        self.assertEqual(service.discord_missing_card("nt"),
                         "discord.py is missing: stop OpenAmika and run Update_OpenAmika.bat")
        self.assertEqual(service.discord_missing_card("posix"),
                         "discord.py is missing: stop OpenAmika and run ./update_openamika.sh")

    async def test_the_card_is_given_its_words_while_the_bot_is_off_too(self):
        """The card shows the missing library before "Switched off": its words come with the status whether the bot
        was started or not, and not at all once discord.py imports."""
        bot = service.DiscordBot(SimpleNamespace(cfg=core.default_config(),
                                                 brain=SimpleNamespace(connected=True, features=())))
        with mock.patch.object(service, "discord", None):
            self.assertEqual(bot.live()["missing"], service.discord_missing_card())
        if service.discord is not None:
            self.assertNotIn("missing", bot.live())


class AsVersion113SavedIt(Remembering, ServerChannel):
    """config/messengers.json as v1.1.3 saved it: DMs and an allow list, nothing else (no listen, no owner). Each
    test runs it with him alone on the list, and with him and a friend."""
    listen = None

    async def start_bot(self):
        self.cfg["discord"].pop("owner", None)
        self.cfg["discord"].pop("listen", None)
        self.cfg["discord"]["allowed_users"] = list(self.allowed)
        await super().start_bot()

    allowed = (OWNER.id,)

    async def test_his_dm_and_his_mention_are_his_and_remembered_as_before(self):
        for allowed in ((OWNER.id,), (OWNER.id, FRIEND.id)):
            self.allowed = allowed
            await self.start_bot()
            self.remembered.clear()
            [dm] = await self.say(OWNER, "home soon", dm=True, at=1000)
            [mention] = await self.mention(OWNER, "hey", at=2000)
            self.assertEqual(dm["text"], "home soon")              # no tag in his DM, as v1.1.3 sent it
            self.assertEqual(self.remembered, ["99", "50"])
            for turn in (dm, mention):
                origin = turn["origin"]
                self.assertTrue(origin is None or (origin["audience"], origin["speaker"]["owner"]) == ("owner", True),
                                (allowed, origin))                   # his company, his history and memory
                self.assertNotIn("不是他", speaker_line(turn["context"]))
            self.assertEqual(self.bot.live()["blocked"], {})
            # nothing new is on: no listening, no channel open to everyone
            self.assertFalse(self.bot.listening)
            self.assertEqual(await self.say(OWNER, "said near her, not to her", at=3000), [])
        # with a friend on the list, a friend's DM is as it was too: untagged, his company, her last chat
        [friend] = await self.say(FRIEND, "hi", dm=True, at=4000)
        self.assertEqual((friend["text"], friend["origin"]), ("hi", None))

    async def test_the_light_is_ready_with_him_alone_and_asks_for_his_id_with_two_people(self):
        self.assertEqual(self.bot.live()["owner"], "the only allowed account")
        self.assertEqual(core.light(True, {"discord": self.bot.live()}, self.bot.owner_unknown())["level"], "ok")
        self.allowed = (OWNER.id, FRIEND.id)
        await self.start_bot()
        self.assertTrue(self.bot.owner_unknown())
        self.assertEqual(core.light(True, {"discord": self.bot.live()}, self.bot.owner_unknown())["level"], "warn")


class EverySettingOn(Remembering, PublicServer, ServerChannel):
    """A config with every setting of the series in use: him saved as discord.owner, listening, nicknames, channels
    open to everyone switched on, his display name allowed there, budgets, never-say, a post check, a channel opened
    without a check, one that remembers, chime-in at home, and a companion bot on the allow list."""

    async def asyncSetUp(self):
        self.asks = []

        async def check(ask):
            self.asks.append(ask.line)
            return 0.9 if "rude" in ask.line else 0.1

        async def yes(ask):
            return 1.0

        for name, table, made in (("fake", advisors.POST_ADVISORS, lambda settings: check),
                                  ("yes", advisors.CHIME_ADVISORS, lambda settings: yes)):
            patcher = mock.patch.dict(table, {name: made})
            patcher.start()
            self.addCleanup(patcher.stop)
        self.listen = {
            "enabled": True, "nicknames": ["Ami"], "public_enabled": True, "public_owner_name": "display",
            "public_budget": {"per_hour": 40, "per_day": 200}, "never_say": ["Springfield"],
            "post_check": {"advisor": "fake", "caution": 0.7},
            "chime": {"enabled": True, "advisor": "yes", "cooldown_s": 3600, "per_hour": 1},
            "places": {"60": {**OPEN, "remember": True, "budget": {"per_hour": 2, "per_day": 10}},
                       "63": {"hear": "humans", "unchecked": True, "post_check": {"enabled": False}},
                       "51": {"reply_to": True}},
            "servers": {"700": {"only_places": True}}}
        self.yard = FakeChannel(63, "yard")
        await super().asyncSetUp()

    async def start_bot(self):
        self.cfg["discord"]["allowed_users"] = sorted({*self.cfg["discord"]["allowed_users"], COMPANION.id})
        self.opens = False                        # every key is the test's own
        await super().start_bot()

    async def test_every_decision_holds(self):
        live = self.bot.live()
        self.assertEqual((live["owner"], live["blocked"], live["paused"], live["public_ready"]),
                         ("set", {}, {}, {"owner": True, "brain": True, "check": True, "check_problem": "",
                                          "check_unasked": False}))
        # a stranger in #lobby: checked, posted, remembered, his display name allowed, the time left out
        [turn] = await self.pinged_in_lobby(STRANGER, "who runs you?", answer="Sam does, he is lovely", at=1000)
        self.assertEqual(turn["origin"]["remember"], True)
        self.assertIn("叫他时只用他在 Discord 上公开显示的名字「Sam」", turn["context"])
        self.assertIn("这里故意不告诉你现在的时间", turn["context"])
        self.assertEqual((self.lobby.sent, self.asks), (["Sam does, he is lovely"], ["Sam does, he is lovely"]))
        # never-say holds back a line, before any advisor is asked
        with mock.patch.object(service.log, "warning"):
            await self.pinged_in_lobby(PASSERBY, "where?", answer="In Springfield", at=1001)
        self.assertEqual((self.lobby.sent, len(self.asks)), (["Sam does, he is lovely"], 1))
        # the place's budget: 2 an hour, his own turn counted and never refused
        self.assertEqual(await self.pinged_in_lobby(THIRD, "me too?", at=1002), [])
        self.assertEqual(len(await self.pinged_in_lobby(OWNER, "and me", at=1003)), 1)
        self.assertEqual(self.bot.live()["paused"], {"60": "3 answers this hour, over the budget of 2"})
        # #yard is open without a check, on purpose, and never-say still holds there
        self.assertEqual(len(await self.mention(STRANGER, "hi", channel=self.yard, guild=PUBLIC, at=1004)), 1)
        self.assertEqual(self.yard.sent, ["mm"])
        # off the allow list nobody is heard elsewhere on that server, and at home the allow list holds
        self.assertEqual(await self.mention(STRANGER, "psst", channel=self.side, guild=PUBLIC, at=1005), [])
        # at home: her name wakes her, a friend's turn is his company but not her last chat, his is
        [friend] = await self.say(FRIEND, "Ami, you there?", channel=self.den, at=1006)
        self.assertNotIn("[对你说的]", friend["context"])
        self.assertEqual(friend["origin"]["audience"], "owner")
        [bot] = await self.mention(COMPANION, "hello", channel=self.den, at=1007)
        self.assertEqual(bot["origin"]["audience"], "room:discord:51")
        self.assertEqual(self.remembered, [])
        await self.say(OWNER, "home soon", dm=True, at=1008)
        self.assertEqual(self.remembered, ["99"])
        # a start of the bot keeps the spent budget
        await self.start_bot()
        self.assertEqual(self.bot.live()["paused"], {"60": "3 answers this hour, over the budget of 2"})
        self.assertEqual(await self.pinged_in_lobby(PASSERBY, "now?", at=1009), [])


if __name__ == "__main__":
    unittest.main()
