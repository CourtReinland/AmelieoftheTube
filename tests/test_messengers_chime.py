"""messengers/advisors.py: the chime-in advisors, seen from the channel and from the server they ask: a decision
server (decide) and her own model through her brain (brain, on a stand-in route). An advisor that gives no answer
keeps her quiet and shows in the status; questions are taken from asks_per_hour before they are asked."""
import asyncio
import json
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "messengers", ROOT / "tests"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import core  # noqa: E402
from _llm_stub import ADVISE, LlmStub, unused_url  # noqa: E402
from test_messengers_listen import (ACTION, FRIEND, GUILD, OWNER, THIRD, ServerChannel, a_message,  # noqa: E402
                                    advisors, needs_discord, service, until)

try:
    from aiohttp import test_utils
except ImportError:
    test_utils = None


def answer(p_yes, options=("false", "true")):
    """What the decision server answers: the options and their probabilities, P(YES) last."""
    return {"options": list(options), "probabilities": [1 - p_yes, p_yes]}


class DecideChannel(ServerChannel):
    """She listens with chime-in on, advised by decide on a stub server that answers P(YES) `p_yes`."""
    p_yes, delay, timeout, url = 0.9, 0.0, 2.0, None
    pacing = {"cooldown_s": 0, "per_hour": 60}
    chime = {}

    async def asyncSetUp(self):
        self.stub = LlmStub(delay=self.delay)
        self.stub.decide = answer(self.p_yes)
        self.addCleanup(self.stub.close)
        self.listen = {"enabled": True, "continue_window_s": 0,
                       "chime": {"enabled": True, "advisor": "decide", "advisor_url": self.url or self.stub.url,
                                 "advisor_timeout_s": self.timeout, **self.pacing, **self.chime}}
        await super().asyncSetUp()

    async def overheard(self, text, at, author=FRIEND, **kw):
        return await self.say(author, text, at=at, **kw)

    async def restart_with(self, **chime):
        self.cfg = core.apply_update(self.cfg, {"discord": {"listen": {"chime": chime}}})
        await self.bot.stop()
        await self.start_bot()


class Likely(DecideChannel):
    async def test_a_high_p_lets_her_join_and_the_server_is_sent_who_said_what_and_the_question(self):
        self.stub.decide = answer(0.01)
        await self.say(THIRD, "is she on the new box now?", at=990)
        self.stub.decide = answer(0.9)
        self.assertEqual(len(await self.overheard("does she remember yesterday", at=1000)), 1)
        request = self.stub.chats()[-1]
        self.assertEqual(request["path"], "/v1/decide")
        body = request["body"]
        self.assertEqual(set(body), {"kind", "state", "question"})
        self.assertEqual(body["kind"], "noul")
        self.assertIn("amika", body["state"].lower())
        self.assertIn("Mo (@mo): is she on the new box now?", body["state"])
        self.assertIn("Newest message, nobody @mentioned her:\nKiri (@kiri): does she remember yesterday", body["state"])
        self.assertIn("Should she join in", body["question"])

    async def test_the_yes_option_is_found_by_its_spelling_wherever_it_stands(self):
        self.stub.decide = {"options": ["Yes", "No"], "probabilities": [0.9, 0.1]}
        self.assertEqual(len(await self.overheard("anyone know what quantization does?", at=1000)), 1)
        self.stub.decide = {"options": ["Yes", "No"], "probabilities": [0.1, 0.9]}
        self.assertEqual(await self.overheard("you still coming saturday?", at=1010), [])


class Unlikely(DecideChannel):
    p_yes = 0.1

    async def test_a_low_p_keeps_her_quiet(self):
        self.assertEqual(await self.overheard("you still coming saturday?", at=1000), [])
        self.assertEqual(len(self.stub.chats()), 1)


class NoAnswer(DecideChannel):
    """Each failure is tried at eagerness 1, where any P(YES) above 0 would let her join."""
    chime = {"eagerness": 1.0}

    async def quiet_and_logged(self, at):
        """She stays quiet, and the log says the advisor gave no answer: a warning the first time for each cause,
        a line of its own after that."""
        with self.assertLogs("messengers", "INFO") as logs:
            self.assertEqual(await self.overheard(f"anyone know what quantization does? {at}", at=at), [])
        self.assertTrue(any("chime-in advisor decide got no answer" in line for line in logs.output), logs.output)

    async def test_an_answer_that_cannot_be_read_keeps_her_quiet(self):
        unreadable = ({}, [0.1, 0.9], "true", {"probabilities": [0.1, 0.9]}, {"options": ["false", "true"]},
                      {"options": ["stay", "join"], "probabilities": [0.1, 0.9]},
                      {"options": ["false", "true"], "probabilities": [0.1]},
                      {"options": ["false", "true"], "probabilities": [0.1, "high"]},
                      {"options": ["false", "true"], "probabilities": [0.1, None]},
                      {"options": ["false", "true"], "probabilities": [-8.0, 9.0]},
                      # read loosely, these were P(YES) 0.0 (the first character of the text) and 1.0
                      {"options": ["false", "true"], "probabilities": "0.1,0.9"},
                      {"options": ["false", "true"], "probabilities": [False, True]},
                      {"options": ["false", "true"], "probabilities": {"true": 0.9}})
        for at, payload in enumerate(unreadable, start=1000):
            self.stub.decide = payload
            await self.quiet_and_logged(at)
        self.assertEqual(len(self.stub.chats()), len(unreadable))

    async def test_an_http_error_keeps_her_quiet_and_is_not_asked_again(self):
        self.stub.decide = None
        await self.quiet_and_logged(1000)
        self.assertEqual(len(self.stub.chats()), 1)

    async def test_a_redirect_is_not_followed_and_a_megabyte_of_answer_is_not_read(self):
        elsewhere = LlmStub()
        self.addCleanup(elsewhere.close)
        elsewhere.decide = answer(1.0)
        self.stub.redirect = elsewhere.url + "/decide"
        await self.quiet_and_logged(1000)
        self.assertEqual(elsewhere.chats(), [])
        self.stub.redirect = None
        self.stub.decide = {**answer(1.0), "pad": "x" * 1_000_000}
        await self.quiet_and_logged(1010)

    async def test_an_advisor_that_gives_no_answer_shows_in_the_status_is_warned_of_once_and_clears_when_it_answers(self):
        self.assertEqual(self.bot.live()["advisors"], {})
        self.stub.decide = None
        with self.assertLogs("messengers", "INFO") as logs:
            for at in (1000, 1010, 1020):
                self.assertEqual(await self.overheard(f"anyone know what quantization does? {at}", at=at), [])
        warned = [record.getMessage() for record in logs.records if record.levelno == logging.WARNING]
        self.assertEqual(len(warned), 1, logs.output)
        self.assertRegex(warned[0], r"^discord: chime-in advisor decide got no answer \(HTTP 503\) in \d+ ms; P\(YES\) "
                                    r"0, she stays quiet, and the status says so until it answers again$")
        self.assertEqual(sum("got no answer again in" in line for line in logs.output), 2)
        self.assertEqual(self.bot.live()["advisors"], {"chime-in": "your decision server did not answer (HTTP 503); "
                                                                   "she stays quiet until it answers again"})
        self.assertEqual(core.light(True, {"discord": self.bot.live()})["level"], "warn")
        self.stub.decide = answer(0.9)
        self.assertEqual(len(await self.overheard("anyone know what quantization does?", at=1030)), 1)
        self.assertEqual(self.bot.live()["advisors"], {})
        self.stub.decide = {}                                       # another cause: warned of again
        with self.assertLogs("messengers", "WARNING"):
            await self.overheard("anyone know what quantization does?", at=1040)


class AcrossARestart(DecideChannel):
    """A save restarts the bot while a question is still out: what that question comes back with belongs to the run
    that is over, and leaves the new run's status and log alone."""
    delay, timeout = 0.8, 2.0
    chime = {"eagerness": 1.0}

    async def test_no_answer_to_a_question_from_before_a_restart_is_not_written_into_the_new_status(self):
        self.stub.decide = None                     # a 503, once the delay is over
        message = asyncio.create_task(self.overheard("anyone know what quantization does?", at=1000))
        await until(lambda: self.stub.chats(), "the question to reach the decision server")
        self.cfg["discord"]["listen"]["chime"]["advisor_url"] = ""         # the owner fixes things: a restart
        await self.bot.stop()
        with self.assertLogs("messengers", "WARNING"):
            await self.start_bot()
        started = dict(self.bot.live()["advisors"])
        self.assertEqual(started, {"chime-in": "your decision server cannot be asked: no decision server address is "
                                               "saved; she does not join in until it can"})
        with self.assertNoLogs("messengers", "WARNING"):
            self.assertEqual(await message, [])
        self.assertEqual((self.bot.live()["advisors"], self.bot.chime_unanswered), (started, ""))

    async def test_an_answer_to_a_question_from_before_a_restart_lets_her_join_nowhere(self):
        self.stub.decide = answer(1.0)
        message = asyncio.create_task(self.overheard("anyone know what quantization does?", at=1000))
        await until(lambda: self.stub.chats(), "the question to reach the decision server")
        await self.bot.stop()
        await self.start_bot()
        with self.assertNoLogs("messengers", "INFO"):
            self.assertEqual(await message, [])


class Timeout(DecideChannel):
    delay, timeout = 1.5, 0.3
    chime = {"eagerness": 1.0}

    async def test_a_slow_server_keeps_her_quiet_and_is_not_asked_again(self):
        with self.assertLogs("messengers", "WARNING") as logs:
            self.assertEqual(await self.overheard("anyone know what quantization does?", at=1000), [])
        self.assertTrue(any("timeout" in line for line in logs.output), logs.output)
        self.assertEqual(len(self.stub.chats()), 1)


class ServerDown(DecideChannel):
    url = unused_url()
    chime = {"eagerness": 1.0}

    async def test_an_unreachable_server_keeps_her_quiet(self):
        with self.assertLogs("messengers", "WARNING"):
            self.assertEqual(await self.overheard("anyone know what quantization does?", at=1000), [])


class Pacing(DecideChannel):
    pacing = {"cooldown_s": 600, "per_hour": 2}

    async def test_the_server_is_not_asked_during_the_cooldown_or_past_the_hourly_cap(self):
        answered = {at: len(await self.overheard(f"pizza at {at}", at=at)) for at in (1000, 1100, 1700, 2400, 4700)}
        self.assertEqual(answered, {1000: 1, 1100: 0, 1700: 1, 2400: 0, 4700: 1})
        self.assertEqual(len(self.stub.chats()), 3)


class QuestionsPerHour(DecideChannel):
    """She rarely joins, so the join pacing never closes: asks_per_hour is what bounds the questions."""
    p_yes = 0.01
    chime = {"asks_per_hour": 5}

    async def test_25_overheard_messages_are_5_questions_and_the_cap_is_said_once(self):
        with self.assertLogs("messengers", "INFO") as logs:
            for at in range(1000, 1250, 10):
                self.assertEqual(await self.overheard(f"pizza at {at}?", at=at), [])
        self.assertEqual(len(self.stub.chats()), 5)
        capped = [line for line in logs.output if "asks_per_hour" in line]
        self.assertEqual(capped, ["INFO:messengers:discord: chime-in put 5 question(s) to its advisor within an hour, as "
                                  "many as asks_per_hour allows; it asks again once the oldest is an hour old"])
        self.assertNotIn("WARNING", " ".join(logs.output))
        self.stub.decide = answer(0.9)                             # an hour after the first question there is room
        self.assertEqual(len(await self.overheard("anyone know what quantization does?", at=4600)), 1)
        self.assertEqual(len(self.stub.chats()), 6)

    async def test_a_question_is_taken_from_the_budget_before_it_is_asked_and_one_without_an_answer_counts(self):
        self.stub.decide = None
        with self.assertLogs("messengers", "INFO"):
            for at in range(1000, 1080, 10):
                await self.overheard(f"pizza at {at}?", at=at)
        self.assertEqual(len(self.stub.chats()), 5)


class BrainAway(DecideChannel):
    chime = {"eagerness": 1.0}

    async def test_nothing_is_asked_while_her_brain_is_not_linked(self):
        self.brain.connected = False
        self.assertEqual(await self.overheard("anyone know what quantization does?", at=1000), [])
        self.assertEqual(self.stub.chats(), [])
        self.brain.connected = True
        self.assertEqual(len(await self.overheard("anyone know what quantization does?", at=1010)), 1)


class DecideWithoutAnAddress(DecideChannel):
    chime = {"eagerness": 1.0}

    async def start_bot(self):
        self.cfg["discord"]["listen"]["chime"]["advisor_url"] = ""
        with self.assertLogs("messengers", "WARNING") as logs:
            await super().start_bot()
        self.started = logs.output

    async def test_it_is_said_once_at_the_start_and_she_asks_nothing_and_warns_of_nothing_after(self):
        self.assertEqual(self.started, ["WARNING:messengers:discord: the chime-in advisor decide cannot be asked "
                                        "(advisor_url is not set); she does not chime in until discord.listen.chime "
                                        "is fixed"])
        self.assertEqual(self.bot.live()["advisors"], {"chime-in": "your decision server cannot be asked: no decision "
                                                                   "server address is saved; she does not join in "
                                                                   "until it can"})
        with self.assertNoLogs("messengers", "WARNING"):
            for at in (1000, 1010, 1020):
                self.assertEqual(await self.overheard(f"anyone know what quantization does? {at}", at=at), [])
        self.assertEqual(self.stub.chats(), [])


class AnotherComputer(DecideChannel):
    """A decision server on another computer is asked only with advisor_remote: true (written by hand here; a save
    refuses it without the flag)."""
    url = "http://10.0.0.5:8610/v1"
    chime = {"eagerness": 1.0}

    async def start_bot(self):
        with self.assertLogs("messengers", "WARNING") as logs:
            await super().start_bot()
        self.started = logs.output

    async def test_without_advisor_remote_it_is_refused_at_the_start_with_a_line_in_the_status(self):
        self.assertEqual(self.started, [f"WARNING:messengers:discord: the chime-in advisor decide cannot be asked "
                                        f"({advisors.NOT_THIS_PC}); she does not chime in until discord.listen.chime "
                                        "is fixed"])
        self.assertEqual(self.bot.live()["advisors"], {"chime-in": "your decision server cannot be asked: the saved "
                                                                   "decision server address is on another computer, "
                                                                   "and config/messengers.json does not allow sending "
                                                                   "there; she does not join in until it can"})
        self.assertEqual(core.light(True, {"discord": self.bot.live()})["level"], "warn")
        with mock.patch.object(advisors, "_post") as posted:
            self.assertEqual(await self.overheard("anyone know what quantization does?", at=1000), [])
        posted.assert_not_called()


class NoAddressAtAll(AnotherComputer):
    """An address without its http:// (written by hand; a save refuses it) read as a computer that is not this PC."""
    url = "localhost:8610"

    async def test_without_advisor_remote_it_is_refused_at_the_start_with_a_line_in_the_status(self):
        unasked = "advisor_url is not an http:// or https:// address with a host"
        self.assertEqual(self.started, [f"WARNING:messengers:discord: the chime-in advisor decide cannot be asked "
                                        f"({unasked}); she does not chime in until discord.listen.chime is fixed"])
        self.assertEqual(self.bot.live()["advisors"], {"chime-in": "your decision server cannot be asked: the saved "
                                                                   "decision server address is not an http:// or "
                                                                   "https:// address with a host; she does not join in "
                                                                   "until it can"})
        with mock.patch.object(advisors, "_post") as posted:
            self.assertEqual(await self.overheard("anyone know what quantization does?", at=1000), [])
        posted.assert_not_called()


# ───────────────────────────── her own model, through her brain ─────────────────────────────
class BrainChannel(ServerChannel):
    """She listens with chime-in on, advised by her own model through a stand-in of her brain's advise route that
    answers P(YES) `p_yes`."""
    p_yes = 0.9
    chime = {}

    async def asyncSetUp(self):
        self.stub = LlmStub()
        self.stub.advise = lambda body: {"ok": True, "p": self.p_yes, "model": "stub/quick", "ms": 4}
        self.addCleanup(self.stub.close)
        self.listen = {"enabled": True, "continue_window_s": 0,
                       "chime": {"enabled": True, "advisor": "brain", "cooldown_s": 0, "per_hour": 60, **self.chime}}
        await super().asyncSetUp()
        patcher = mock.patch.object(advisors, "BRAIN_URL", self.stub.host)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def overheard(self, text, at, author=FRIEND, **kw):
        return await self.say(author, text, at=at, **kw)


class BrainJoins(BrainChannel):
    chime = {"advisor_model": "surface:ollama:gemma3:4b"}

    async def test_a_high_p_lets_her_join_and_her_brain_is_asked_about_the_room_with_her_model(self):
        self.p_yes = 0.01
        self.assertEqual(await self.say(THIRD, "is she on the new box now?", at=990), [])
        self.assertEqual(await self.overheard("you still coming saturday?", at=995), [])
        self.p_yes = 0.9
        self.assertEqual(len(await self.overheard("does she remember yesterday", at=1000)), 1)
        asked = [request for request in self.stub.chats() if request["path"] == ADVISE]
        self.assertEqual(len(asked), 3)                         # one question for each message she overheard
        body = asked[-1]["body"]
        self.assertEqual({key: body[key] for key in ("use", "question", "model", "timeout_s")},
                         {"use": "chime", "question": advisors.QUESTION, "model": "surface:ollama:gemma3:4b",
                          "timeout_s": 8.0})
        self.assertNotIn("turn_id", body)
        self.assertIn("Mo (@mo): is she on the new box now?", body["state"])
        self.assertIn("Newest message, nobody @mentioned her:\nKiri (@kiri): does she remember yesterday", body["state"])
        self.assertEqual(asked[-1]["action"], "advise")


class BrainGivesNoAnswer(BrainChannel):
    chime = {"eagerness": 1.0}

    async def test_a_refusal_keeps_her_quiet_shows_its_words_in_the_status_and_is_not_asked_again(self):
        self.stub.advise = (429, {"ok": False, "code": "capped", "error": "More than 600 questions in the last hour."})
        with self.assertLogs("messengers", "WARNING") as logs:
            self.assertEqual(await self.overheard("anyone know what quantization does?", at=1000), [])
        self.assertIn("chime-in advisor brain got no answer (capped: More than 600 questions in the last hour.)",
                      logs.output[0])
        self.assertEqual(self.bot.live()["advisors"], {"chime-in": "her own model did not answer (More than 600 "
                                                                   "questions in the last hour); she stays quiet until "
                                                                   "it answers again"})
        self.assertEqual(len(self.stub.chats()), 1)


class BrainCauses(BrainChannel):
    chime = {"eagerness": 1.0}

    async def test_one_warning_for_each_cause_however_its_words_change_and_the_status_shows_the_newest(self):
        answers = [(503, {"ok": False, "code": "model", "error": f"OpenRouter (HTTP 429): {words}"})
                   for words in ("retry after 37 s", "retry after 12 s", "request req-8f2 refused")]
        answers += [(504, {"ok": False, "code": "timeout", "error": "No answer from the model within 8 s."})] * 2
        self.stub.advise = lambda body: answers.pop(0)
        with self.assertLogs("messengers", "INFO") as logs:
            for at in range(1000, 1050, 10):
                self.assertEqual(await self.overheard(f"anyone know what quantization does? {at}", at=at), [])
        warned = [record.getMessage() for record in logs.records if record.levelno == logging.WARNING]
        self.assertEqual([line.split(" got no answer (", 1)[1].split(":", 1)[0] for line in warned],
                         ["model", "timeout"], logs.output)
        self.assertEqual(sum("got no answer again in" in line for line in logs.output), 3)
        self.assertEqual(self.bot.chime_unanswered, "timeout: No answer from the model within 8 s.")
        self.assertEqual(self.bot.live()["advisors"], {"chime-in": "her own model did not answer in time; she stays "
                                                                   "quiet until it answers again"})


class Never(DecideChannel):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.cfg["discord"]["listen"]["chime"]["advisor"] = "never"
        await self.bot.stop()
        await self.start_bot()

    async def test_with_advisor_never_she_stays_quiet_and_no_server_is_asked(self):
        self.assertEqual(await self.overheard("anyone know what quantization does?", at=1000), [])
        self.assertEqual(self.stub.chats(), [])


class Eagerness(DecideChannel):
    p_yes = 0.35

    async def test_a_p_under_even_odds_keeps_her_quiet_by_default_and_lets_her_join_when_she_is_eager(self):
        self.assertEqual(await self.overheard("anyone tried the new llama?", at=1000), [])
        await self.restart_with(eagerness=0.6)
        self.assertEqual(await self.overheard("anyone tried the new llama?", at=1010), [])
        await self.restart_with(eagerness=0.7)
        self.assertEqual(len(await self.overheard("anyone tried the new llama?", at=1020)), 1)

    async def test_a_p_over_even_odds_joins_by_default_but_not_when_she_is_reserved(self):
        self.stub.decide = answer(0.8)
        self.assertEqual(len(await self.overheard("can someone explain quantization?", at=1000)), 1)
        await self.restart_with(eagerness=0.25)
        self.assertEqual(len(await self.overheard("can someone explain quantization?", at=1010)), 1)
        await self.restart_with(eagerness=0.15)
        self.assertEqual(await self.overheard("can someone explain quantization?", at=1020), [])

    async def test_at_eagerness_zero_she_never_joins_and_at_one_any_p_above_zero_does(self):
        self.stub.decide = answer(1.0)
        await self.restart_with(eagerness=0.0)
        self.assertEqual(await self.overheard("can someone explain quantization?", at=1000), [])
        self.stub.decide = answer(0.001)
        await self.restart_with(eagerness=1.0)
        self.assertEqual(len(await self.overheard("you still coming saturday?", at=1010)), 1)
        self.stub.decide = answer(0.0)
        self.assertEqual(await self.overheard("you still coming saturday?", at=1020), [])


class TowardOnePerson(DecideChannel):
    p_yes = 0.35
    chime = {"eagerness_toward": {"@Mo": 0.2}}

    async def test_the_offset_applies_when_that_person_speaks_or_is_mentioned_and_to_nobody_else(self):
        self.assertEqual(await self.overheard("anyone tried the new llama?", at=1000), [])
        self.assertEqual(await self.overheard("anyone tried the new llama?", at=1010, author=OWNER), [])
        self.assertEqual(len(await self.overheard("anyone tried the new llama?", at=1020, author=THIRD)), 1)
        self.assertEqual(len(await self.overheard(f"<@{THIRD.id}> tried the new llama?", at=1030, mentions=[THIRD])), 1)
        self.assertEqual(len(await self.overheard("haha", at=1040, reply_to=SimpleNamespace(author=THIRD))), 1)

    async def test_an_id_key_works_and_a_negative_offset_makes_her_cooler_toward_that_person(self):
        self.stub.decide = answer(0.8)
        await self.restart_with(eagerness_toward={str(FRIEND.id): -0.4})
        self.assertEqual(await self.overheard("can someone explain quantization?", at=1000), [])
        self.assertEqual(len(await self.overheard("can someone explain quantization?", at=1010, author=THIRD)), 1)


class SlowAdvisor(ServerChannel):
    """Chime-in is on, and the advisor answers only when the test lets it: messages come while it thinks."""
    listen = {"enabled": True, "continue_window_s": 0, "chime": {"enabled": True, "cooldown_s": 0, "per_hour": 60}}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.asked, self.answer, self.p_yes = [], asyncio.Event(), 0.0

        async def slow(ask):
            self.asked.append(ask)
            await self.answer.wait()
            return self.p_yes

        self.bot.advisor = slow

    async def overheard_while_it_thinks(self, text):
        """An overheard message whose question to the advisor is still open: (its handling, the message)."""
        message = a_message(author=FRIEND, content=text, guild=GUILD, channel=self.channel, mentions=[], reference=None)
        handling = asyncio.create_task(self.bot.client.events["on_message"](message))
        await until(lambda: self.asked, "the advisor to be asked")
        return handling

    async def answer_her_turns(self):
        while self.outbox.turns or self.outbox.first:
            await until(lambda: self.outbox.turns, "her next turn")
            [turn_id] = self.outbox.turns
            await self.outbox.on_event("deep_done", {"turn_id": turn_id, "speech": "mm"})
            await self.outbox.on_event("end", {"turn_id": turn_id})
            await until(lambda: turn_id not in self.outbox.turns, "that turn to end")

    async def test_a_message_that_arrives_while_the_advisor_thinks_has_the_overheard_line_and_the_order_holds(self):
        handling = await self.overheard_while_it_thinks("pizza tonight?")
        [during] = await self.mention(THIRD, "what do you think?", at=1001)
        self.assertIn("[Discord: Kiri (@kiri)] pizza tonight?", during["context"])
        self.answer.set()                                         # she stays quiet
        await handling
        await self.say(OWNER, "a later line", at=1002)
        [after] = await self.mention(THIRD, "and now?", at=1003)
        self.assertLess(after["context"].index("pizza tonight?"), after["context"].index("a later line"))

    async def test_of_the_messages_that_wait_for_the_advisor_only_the_newest_of_the_channel_is_asked_about(self):
        """advisor.md 6.4: while the advisor thinks about one message, four more come in the same channel. They are
        all lines of the room, but only the newest is put to the advisor: the three it overtook cost no question."""
        first = await self.overheard_while_it_thinks("pizza tonight? 0")
        later = [asyncio.create_task(self.bot.client.events["on_message"](
            a_message(author=FRIEND, content=f"pizza tonight? {n}", guild=GUILD, channel=self.channel, mentions=[],
                      reference=None))) for n in range(1, 5)]
        room = self.bot.rooms[self.channel.id]
        await until(lambda: len(room.lines) == 5, "the four later messages to be lines of the room")
        self.answer.set()                                         # she stays quiet on each
        await asyncio.gather(first, *later)
        self.assertEqual([ask.said.text for ask in self.asked], ["pizza tonight? 0", "pizza tonight? 4"])
        self.assertEqual(len(self.bot.decider.asked), 2)          # taken from asks_per_hour: two questions, not five
        [turn] = await self.mention(THIRD, "what do you think?", at=1001)
        for n in range(5):
            self.assertIn(f"[Discord: Kiri (@kiri)] pizza tonight? {n}", turn["context"])

    async def test_a_message_she_joins_in_on_is_her_turn_and_no_longer_a_background_line(self):
        self.p_yes = 1.0
        handling = await self.overheard_while_it_thinks("pizza tonight?")
        [during] = await self.mention(THIRD, "what do you think?", at=1001)
        self.assertIn("pizza tonight?", during["context"])
        self.answer.set()
        await handling
        await self.answer_her_turns()
        self.assertEqual(self.brain.sent[-1]["text"], "[Discord: Kiri (@kiri)] pizza tonight?")
        [after] = await self.mention(THIRD, "and now?", at=1010)
        self.assertNotIn("pizza tonight?", after["context"])


class ChimingInOnAFullRoom(ServerChannel):
    """Chime-in is on and the room keeps three lines. The advisor answers the questions in order, once let."""
    listen = {"enabled": True, "continue_window_s": 0, "context_messages": 3,
              "chime": {"enabled": True, "cooldown_s": 0, "per_hour": 60}}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.asked, self.answers, self.go = [], [], asyncio.Event()

        async def scripted(ask):
            self.asked.append(ask)
            await self.go.wait()
            return self.answers.pop(0) if self.answers else 0.0

        self.bot.advisor = scripted
        self.go.set()
        for n in range(3):
            await self.say(THIRD, f"line {n}", at=1000 + n)

    def lines(self):
        return [said.text for said in self.bot.rooms[self.channel.id].lines]

    def overheard(self, author, text):
        """An overheard message, handled in the background: its handling."""
        message = a_message(author=author, content=text, guild=GUILD, channel=self.channel, mentions=[], reference=None)
        return asyncio.create_task(self.bot.client.events["on_message"](message))

    async def test_a_message_she_joins_in_on_costs_the_room_none_of_its_lines(self):
        self.answers = [1.0]
        [turn] = await self.say(FRIEND, "anyone know about quantization?", at=1010)
        self.assertEqual(turn["text"], "[Discord: Kiri (@kiri)] anyone know about quantization?")
        self.assertEqual(self.lines(), ["line 0", "line 1", "line 2"])

    async def test_with_a_line_more_meanwhile_the_room_keeps_what_it_would_have_kept_had_she_not_heard_hers_first(self):
        self.go.clear()
        self.answers = [1.0, 0.0]
        first = self.overheard(FRIEND, "pizza tonight?")
        await until(lambda: self.asked, "the advisor to be asked")
        second = self.overheard(OWNER, "or sushi?")           # it waits for the advisor's first answer
        await until(lambda: "or sushi?" in self.lines(), "the second line to be recorded")
        self.go.set()
        await asyncio.gather(first, second)
        self.assertEqual(self.lines(), ["line 1", "line 2", "or sushi?"])


class TheRoomSheJoinsIn(unittest.TestCase):
    """core.Room: a line recorded as overheard that she then chimes in on (Room.joined)."""
    mo = {"id": 4, "handle": "mo", "name": "Mo"}

    def room(self, keeps, *texts):
        room = core.Room(core.listen_settings({"context_messages": keeps}))
        lines = [core.Said(self.mo, text, 1000.0 + n) for n, text in enumerate(texts)]
        for line in lines:
            room.record(line, core.Heard.OVERHEARD)
        return room, lines

    def test_the_line_it_pushed_out_of_a_full_room_comes_back(self):
        room, (*_, said) = self.room(2, "line 0", "line 1", "joined")
        room.joined(said)
        self.assertEqual(([line.text for line in room.lines], room.thread.author), (["line 0", "line 1"], 4))

    def test_one_pushed_out_by_newer_lines_meanwhile_brings_back_nothing_and_never_comes_back_itself(self):
        room, (_, _, said, *_) = self.room(2, "line 0", "line 1", "joined", "line 3", "line 4")
        room.joined(said)
        self.assertEqual([line.text for line in room.lines], ["line 3", "line 4"])
        later = core.Said(self.mo, "line 5", 1010.0)
        room.record(later, core.Heard.OVERHEARD)
        room.joined(later)
        self.assertEqual([line.text for line in room.lines], ["line 3", "line 4"])

    def test_a_room_that_keeps_no_lines_keeps_none(self):
        room, [said] = self.room(0, "joined")
        room.joined(said)
        self.assertEqual(list(room.lines), [])


MO, KIRI =(core.Said({"id": i, "handle": h, "name": h}, "hi", 0.0) for i, h in ((4, "mo"), (2, "kiri")))


def decider(**chime):
    return core.ChimeDecider(core.listen_settings({"chime": chime}).chime)


class Breakpoint(unittest.TestCase):
    def test_the_breakpoint_falls_in_a_straight_line_from_one_to_zero_and_half_is_even_odds(self):
        for i in range(101):
            self.assertAlmostEqual(core.chime_breakpoint(i / 100), 1 - i / 100)
        self.assertEqual(core.chime_breakpoint(0.5), 0.5)
        self.assertEqual((core.chime_breakpoint(-3), core.chime_breakpoint(9)), (1.0, 0.0))

    def test_she_joins_at_or_above_the_breakpoint_of_her_eagerness(self):
        for eagerness, quiet, joins in ((0.25, 0.74, 0.76), (0.5, 0.49, 0.5), (0.75, 0.24, 0.26)):
            self.assertFalse(decider(eagerness=eagerness).joins(quiet, MO), eagerness)
            self.assertTrue(decider(eagerness=eagerness).joins(joins, MO), eagerness)

    def test_eagerness_zero_never_joins_and_a_zero_p_never_joins(self):
        self.assertFalse(decider(eagerness=0).joins(1.0, MO))
        self.assertFalse(decider(eagerness=1).joins(0.0, MO))
        self.assertTrue(decider(eagerness=1).joins(1e-9, MO))

    def test_an_offset_moves_the_breakpoint_by_as_much_and_is_clamped_into_zero_to_one(self):
        warm = decider(eagerness=0.5, eagerness_toward={"mo": 0.25, "kiri": -0.25})
        self.assertEqual((warm.joins(0.26, MO), warm.joins(0.24, MO)), (True, False))
        self.assertEqual((warm.joins(0.76, KIRI), warm.joins(0.74, KIRI)), (True, False))
        eager = decider(eagerness=0.9, eagerness_toward={"mo": 1, "kiri": -1})
        self.assertEqual((eager.eagerness_for(MO), eager.eagerness_for(KIRI)), (1.0, 0.0))
        self.assertFalse(eager.joins(1.0, KIRI))


class ChimeConfig(unittest.TestCase):
    def test_eagerness_and_offsets_load_clamped_and_survive_save_load_and_a_partial_update(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.json"
            path.write_text(json.dumps({"discord": {"enabled": True, "token": "t", "allowed_users": [1], "listen": {
                "chime": {"eagerness": 7, "eagerness_toward": {" @Mo ": 3, "123": "-0.4", "": 1, "x": "lots"}}}}}), "utf-8")
            cfg = core.load_config(path)
            chime = cfg["discord"]["listen"]["chime"]
            self.assertEqual((chime["eagerness"], chime["eagerness_toward"]), (1.0, {"mo": 1.0, "123": -0.4}))
            core.save_config(cfg, path)
            self.assertEqual(core.load_config(path), cfg)
            self.assertEqual(core.public_view(cfg)["discord"]["listen"]["chime"], chime)
        # a number a save cannot read keeps the saved one, and the save says so
        saved = core.apply_save(cfg, {"discord": {"listen": {"chime": {"eagerness": "soon", "per_hour": 5}}}})
        self.assertEqual(saved.cfg["discord"]["listen"]["chime"], {**chime, "per_hour": 5})
        self.assertEqual(saved.unread, ["discord.listen.chime.eagerness"])
        self.assertEqual(core.listen_settings({}).chime.eagerness, 0.5)


@needs_discord
class SaveRoute(unittest.IsolatedAsyncioTestCase):
    async def test_the_setup_save_route_stores_the_chime_knobs_and_hands_them_to_the_running_bots(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.json"

            class Running:
                cfg, applied = core.default_config(), []

                def save(self):
                    core.save_config(self.cfg, path)

                async def apply(self):
                    self.applied.append(self.cfg["discord"]["listen"]["chime"])

                def status(self):
                    return {"ok": True, **core.public_view(self.cfg)}

            running = Running()
            async with test_utils.TestClient(test_utils.TestServer(service.build_app(running))) as client:
                response = await client.post("/api/config", headers=ACTION, json={"discord": {"listen": {"chime": {
                    "cooldown_s": 60, "per_hour": 6, "eagerness": 0.8, "eagerness_toward": {"@Kiri": 0.2}}}}})
                self.assertEqual(response.status, 200)
                shown = (await response.json())["discord"]["listen"]["chime"]
            want = {"cooldown_s": 60.0, "per_hour": 6, "eagerness": 0.8, "eagerness_toward": {"kiri": 0.2}}
            self.assertEqual({k: shown[k] for k in want}, want)
            self.assertEqual(core.load_config(path)["discord"]["listen"]["chime"], shown)
            self.assertEqual(running.applied, [shown])


class AdvisorConfigFields(unittest.TestCase):
    def test_the_advisor_fields_load_trimmed_and_clamped_and_never_stays_the_default(self):
        self.assertEqual(core.listen_settings({}).chime.advisor, "never")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.json"
            path.write_text(json.dumps({"discord": {"enabled": True, "token": "t", "allowed_users": [1], "listen": {
                "enabled": True, "chime": {"enabled": True, "advisor": "decide", "advisor_url": " http://127.0.0.1:8610/v1/ ",
                                           "advisor_timeout_s": 600}}}}), "utf-8")
            chime = core.load_config(path)["discord"]["listen"]["chime"]
            self.assertEqual({k: chime[k] for k in ("advisor", "advisor_url", "advisor_timeout_s")},
                             {"advisor": "decide", "advisor_url": "http://127.0.0.1:8610/v1", "advisor_timeout_s": 30})
            self.assertEqual(core.public_view(core.load_config(path))["discord"]["listen"]["chime"], chime)

    def test_the_model_the_remote_flag_and_the_question_budget_load_and_survive_a_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.json"
            path.write_text(json.dumps({"discord": {"enabled": True, "token": "t", "allowed_users": [1], "listen": {
                "enabled": True, "chime": {"enabled": True, "advisor": "brain", "advisor_model": " surface:ollama:gemma3:4b ",
                                           "advisor_remote": True, "asks_per_hour": 9999, "eagerness": 0.6}}}}), "utf-8")
            with self.assertNoLogs("messengers", "WARNING"):
                cfg = core.load_config(path)
            chime = cfg["discord"]["listen"]["chime"]
            self.assertEqual({k: chime[k] for k in ("advisor", "advisor_model", "advisor_remote", "asks_per_hour")},
                             {"advisor": "brain", "advisor_model": "surface:ollama:gemma3:4b", "advisor_remote": True,
                              "asks_per_hour": 600})
            self.assertNotIn("advisor_timeout_s", chime)             # not given: it follows the advisor
            settings = core.listen_settings(cfg["discord"]["listen"]).chime.advisor_settings
            self.assertEqual(settings, core.AdvisorSettings("", 8.0, "surface:ollama:gemma3:4b", True))
            core.save_config(cfg, path)
            self.assertEqual(core.load_config(path), cfg)

    def test_the_timeout_follows_the_advisor_until_one_is_given(self):
        for advisor, wait in (("brain", 8.0), ("decide", 2.0), ("never", 2.0), ("gpt-somewhere", 2.0)):
            chime = core.listen_settings({"chime": {"advisor": advisor}}).chime
            self.assertEqual(chime.advisor_settings.timeout_s, wait, advisor)
        self.assertEqual(core.listen_settings({"chime": {"advisor": "brain", "advisor_timeout_s": 3}}).chime
                         .advisor_settings.timeout_s, 3.0)

    def test_the_names_of_the_advisors_are_the_ones_advisors_py_has(self):
        import advisors
        self.assertEqual(tuple(advisors.CHIME_ADVISORS), core.ADVISORS)
        self.assertEqual(tuple(advisors.POST_ADVISORS), core.ADVISORS)
        self.assertEqual(core.limits()["chime"]["advisors"], list(core.ADVISORS))


if __name__ == "__main__":
    unittest.main()
