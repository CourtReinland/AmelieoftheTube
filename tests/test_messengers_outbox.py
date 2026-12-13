"""messengers/service.py's Outbox: her text turns one at a time, what "typing…" shows while she writes, and what
becomes of a message her brain answers with busy (a turn it may not discard is not protected yet) or drops
before she has said anything. unittest, so it runs without pytest; a test waits on a condition."""
import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import socketio
from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "messengers", ROOT / "tests"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from test_messengers_listen import HER, STRANGER, a_message, service, until  # noqa: E402
from test_messengers_outbound import Checked  # noqa: E402
from test_messengers_places import PUBLIC  # noqa: E402


class StandInBrain:
    """Her brain's side of the link as brain/PROTOCOL.md 1.1-1.2 has it, on a free loopback port: to each of the
    first `busy` messages it answers busy {turn_id} and starts nothing; after that it answers a message with begin,
    surface_done and end of that turn id, and acknowledges protect."""

    def __init__(self, busy):
        self.busy, self.got, self.spoken = busy, [], []
        self.sio = socketio.AsyncServer(async_mode="aiohttp")
        self.app = web.Application()
        self.sio.attach(self.app)

        @self.sio.on("message")
        async def message(sid, data):
            self.got.append(data)
            if len(self.got) <= self.busy:
                await self.sio.emit("busy", {"turn_id": data["turn_id"]}, to=sid)
                return
            for event, payload in (("begin", {}), ("surface_done", {"mode": "say", "reply": "hello from her"}),
                                   ("end", {})):
                await self.sio.emit(event, {"turn_id": data["turn_id"], **payload}, to=sid)

        @self.sio.on("protect")
        async def protect(sid, data):
            return {"ok": True}

        @self.sio.on("speech_done")
        async def speech_done(sid, data):
            self.spoken.append(data["turn_id"])

    async def serve(self):
        self.runner = web.AppRunner(self.app, access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", 0).start()
        return f"http://127.0.0.1:{self.runner.addresses[0][1]}"


@unittest.skipIf(service is None, "needs the speech python (aiohttp, python-socketio)")
class BusyOverTheLink(unittest.IsolatedAsyncioTestCase):
    """The real BrainLink and Outbox, a local text chat (POST /api/text's), and the stand-in brain."""

    async def test_a_message_her_brain_is_busy_for_is_sent_again_under_its_turn_id_and_answered(self):
        brain = StandInBrain(busy=2)
        url = await brain.serve()
        self.addAsyncCleanup(brain.runner.cleanup)
        host = SimpleNamespace(cfg={})                  # what of the service the Outbox and the link read
        with mock.patch.object(service, "HANE_URL", url), mock.patch.object(service, "BUSY_AGAIN_S", 0.05):
            host.outbox, host.brain = service.Outbox(host), service.BrainLink(host)
            await asyncio.wait_for(host.brain.start(), 10)
            self.addAsyncCleanup(host.brain.sio.disconnect)
            worker = asyncio.create_task(host.outbox.run())
            self.addCleanup(worker.cancel)
            chat = service.LocalChat()
            await host.outbox.put(chat, "hi there", "local")
            await asyncio.wait_for(chat.finished.wait(), 10)
        self.assertEqual(chat.replies, ["hello from her"])
        self.assertEqual([message["text"] for message in brain.got], ["hi there"] * 3)
        self.assertEqual(len({message["turn_id"] for message in brain.got}), 1)
        await until(lambda: brain.spoken, "her delivered line to be reported as said")
        self.assertEqual(brain.spoken, [brain.got[0]["turn_id"]])


class TypingWhileHerLinesAreChecked(Checked):
    """#lobby is a public place whose post check is on: her lines are kept until her turn ends."""

    async def test_typing_shows_while_her_quick_line_waits_for_the_check_and_goes_once_it_is_posted(self):
        message = a_message(author=STRANGER, content=f"<@{HER.id}> say it", guild=PUBLIC, channel=self.lobby,
                            mentions=[HER], reference=None)
        message.to_reference = lambda **how: SimpleNamespace(to=message, **how)
        await self.bot.client.events["on_message"](message)
        await until(lambda: self.outbox.turns, "the message to become a turn")
        [turn_id] = self.outbox.turns
        await self.outbox.on_event("surface_done", {"turn_id": turn_id, "mode": "say", "reply": "oh, sure"})
        await until(lambda: self.lobby.typing_now == 1, '"typing…" while her line waits for the check')
        await self.outbox.on_event("end", {"turn_id": turn_id})
        await until(lambda: not self.outbox.turns and not self.lobby.typing_now, "the turn to end")
        self.assertEqual(self.lobby.seen, ["typing…", "oh, sure", "typing ends"])


if __name__ == "__main__":
    unittest.main()
