"""messengers/service.py Outbox._send: a message of hers that fails to send. In a DM and on Telegram the rest of that
line is dropped and the turn goes on: her real reply after a quick line that met Telegram's rate limit is still
sent, the first message that arrives keeps the turn in her history (protect), and what was sent is reported as said
(speech_done). In a channel open to everyone nothing more of the turn is posted after a failed message. unittest,
so it runs without pytest."""
import asyncio
import logging
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "messengers", ROOT / "tests"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from test_messengers_listen import FakeBrain, FakeChannel, needs_discord, service, until  # noqa: E402

needs_service = unittest.skipIf(service is None, "needs the speech python (aiohttp, python-socketio)")


class Flaky:
    """Sends fail `fails` times with `error`, then go through; what went through is kept in `got`."""

    def __init__(self, fails=1, error=None):
        self.fails, self.got = fails, []
        self.error = error or RuntimeError("Telegram sendMessage: Too Many Requests: retry after 1")

    def attempt(self, text):
        if self.fails:
            self.fails -= 1
            raise self.error
        self.got.append(text)


if service is not None:
    class FlakyTelegram(service.Chat):
        platform = "telegram"

        def __init__(self, flaky):
            super().__init__(1, "Telegram chat with @sam")
            self.flaky = flaky

        async def send(self, text):
            self.flaky.attempt(text)


class FlakyChannel(FakeChannel):
    def __init__(self, flaky, cid=99, name="dm"):
        super().__init__(cid, name)
        self.flaky = flaky

    async def send(self, text, allowed_mentions=None, **how):
        self.flaky.attempt(text)
        await super().send(text, allowed_mentions=allowed_mentions, **how)


@needs_service
class Sends(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.cfg = {"sfx_emoji": False}
        self.brain = FakeBrain()
        self.outbox = service.Outbox(self)
        self.worker = asyncio.create_task(self.outbox.run())
        self.addCleanup(self.worker.cancel)
        logger = logging.getLogger("messengers")       # under pytest the service's basicConfig does nothing
        level, logger.level = logger.level, logging.INFO
        self.addCleanup(setattr, logger, "level", level)

    async def last_chat(self):
        return None

    async def a_turn(self, chat, events):
        """A message from `chat` that reaches her, then these brain events for its turn. Returns its turn id."""
        await self.outbox.put(chat, "hi", chat.platform)
        await until(lambda: self.outbox.turns, "the turn to reach her brain")
        [turn_id] = list(self.outbox.turns)
        for event, data in events:
            await self.outbox.on_event(event, {"turn_id": turn_id, **data})
        await until(lambda: not self.outbox.turns, "the turn to end")
        return turn_id

    QUICK_THEN_REPLY = (("surface_done", {"mode": "say+think", "reply": "Oh!"}),
                        ("deep_done", {"speech": "Here is the real answer."}), ("end", {}))


class AfterAFailedQuickLine(Sends):
    async def test_on_telegram_her_real_reply_is_still_sent_and_the_turn_is_kept_and_reported_as_said(self):
        flaky = Flaky()
        with self.assertLogs("messengers", "WARNING") as logs:
            turn_id = await self.a_turn(FlakyTelegram(flaky), self.QUICK_THEN_REPLY)
        self.assertEqual(flaky.got, ["Here is the real answer."])
        self.assertEqual((self.brain.protects, self.brain.spoken), (1, [turn_id]))
        self.assertEqual(logs.output, [f"WARNING:messengers:turn {turn_id}: could not send to Telegram chat with @sam: "
                                       "Telegram sendMessage: Too Many Requests: retry after 1; the rest of that line "
                                       "is dropped, her next one is still sent"])

    async def test_the_rest_of_the_line_that_failed_is_dropped_and_the_lines_after_it_are_sent(self):
        flaky = Flaky()
        long_quick = "word " * 900                  # two messages on Telegram: the first fails, the second is dropped
        with self.assertLogs("messengers", "WARNING"):
            turn_id = await self.a_turn(FlakyTelegram(flaky), (("surface_done", {"mode": "say+think",
                                                                                 "reply": long_quick}),
                                                               ("deep_done", {"speech": "And the real answer."}),
                                                               ("end", {})))
        self.assertEqual(flaky.got, ["And the real answer."])
        self.assertEqual(self.brain.spoken, [turn_id])

    async def test_a_turn_whose_every_message_failed_is_not_kept(self):
        flaky = Flaky(fails=5)
        with self.assertLogs("messengers", "WARNING"):
            await self.a_turn(FlakyTelegram(flaky), self.QUICK_THEN_REPLY)
        self.assertEqual((flaky.got, self.brain.protects, self.brain.spoken), ([], 0, []))


@needs_discord
class InDiscord(Sends):
    async def test_in_a_dm_her_real_reply_is_still_sent_after_a_quick_line_that_failed(self):
        flaky = Flaky(error=ConnectionResetError("the connection to Discord dropped"))
        chat = service.DiscordChat(FlakyChannel(flaky), "Discord DM with @sam", dm=True)
        with self.assertLogs("messengers", "WARNING"):
            turn_id = await self.a_turn(chat, self.QUICK_THEN_REPLY)
        self.assertEqual(flaky.got, ["Here is the real answer."])
        self.assertEqual((self.brain.protects, self.brain.spoken), (1, [turn_id]))

    async def test_in_a_channel_open_to_everyone_nothing_more_of_the_turn_is_posted(self):
        flaky = Flaky(error=ConnectionResetError("the connection to Discord dropped"))
        chat = service.DiscordChat(FlakyChannel(flaky, 60, "lobby"), "Discord #lobby with @lurker", public=True,
                                   yields=True)
        with self.assertLogs("messengers", "WARNING") as logs:
            turn_id = await self.a_turn(chat, self.QUICK_THEN_REPLY[:1])           # it ends at the failed send
        self.assertEqual((flaky.got, self.brain.protects, self.brain.spoken), ([], 0, []))
        self.assertTrue(logs.output[0].endswith("the connection to Discord dropped; nothing more of this turn is posted "
                                                "there"), logs.output)
        self.assertNotIn(turn_id, self.outbox.turns)


if __name__ == "__main__":
    unittest.main()
