"""messengers/service.py: what the Setup page's "Text her" card asks of the service besides the status. A save is
applied whole or not at all and answers with what it did (`saved`); the channel listing is read from her bot's cache;
Test asks the saved advisor one sample question. Offline: build_app on aiohttp's test server, config/messengers.json
in a temporary folder, bots that only record what they would connect with, stand-in servers and channels, and a stub
decision server on a free loopback port."""
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import test_utils

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "messengers", ROOT / "tests"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import advisors  # noqa: E402
import core  # noqa: E402
import service  # noqa: E402
from _llm_stub import LlmStub  # noqa: E402

ACTION = {"X-Build-F-Action": "messengers"}
CONFIG = {"discord": {"enabled": True, "token": "tok-1234567", "allowed_users": [111]},
          "telegram": {"enabled": False, "token": "", "allowed_users": []}, "state": {"last_chat": None}}


class Clock:
    """service.py's asyncio with a sleep that records how long it would have waited and does not wait: a save's answer
    is checked on what it waits for, never against the wall clock (Windows' clock ticks every 15.6 ms)."""

    def __init__(self):
        self.slept = []

    def __getattr__(self, name):
        return getattr(asyncio, name)

    async def sleep(self, delay, result=None):
        self.slept.append(delay)
        await asyncio.sleep(0)
        return result


@pytest.fixture
def running(tmp_path, monkeypatch):
    """The real Service with its config in a temporary file; a bot start only records itself, and service.py's sleeps
    only record themselves (svc.slept)."""
    clock = Clock()
    monkeypatch.setattr(service, "asyncio", clock)
    path = tmp_path / "messengers.json"
    monkeypatch.setattr(service, "CONFIG_PATH", path)
    monkeypatch.setattr(core.load_config, "__defaults__", (path,))
    monkeypatch.setattr(core.save_config, "__defaults__", (path,))
    core.save_config(json.loads(json.dumps(CONFIG)))
    started = []

    async def start(bot, token, allowed):
        started.append(bot.platform)
        bot.status = {"enabled": True, "connected": True, "name": f"@{bot.platform}_bot", "error": "", "listen": "off",
                      "tripped": {}, "advisors": {}}

    monkeypatch.setattr(service.TelegramBot, "start", start)
    monkeypatch.setattr(service.DiscordBot, "start", start)
    monkeypatch.setattr(advisors, "BRAIN_URL", "http://127.0.0.1:9")    # never her real brain: a test gives a stand-in
    svc = service.Service()
    svc.path, svc.started, svc.slept = path, started, clock.slept
    return svc


def against(svc, scenario):
    async def main():
        async with test_utils.TestClient(test_utils.TestServer(service.build_app(svc))) as client:
            await svc.apply()
            return await scenario(client)
    return asyncio.run(main())


async def post(client, path, body):
    response = await client.post(path, json=body, headers=ACTION)
    return response.status, await response.json()


async def get(client, path):
    response = await client.get(path)
    return response.status, await response.json()


# ───────────────────────────── POST /api/config ─────────────────────────────
def test_a_save_answers_with_the_status_and_what_it_did(running):
    body = {"sfx_emoji": True, "discord": {"listen": {"continue_window_s": 99999, "chime": {"egerness": 1},
                                                      "never_say_add": ["Sam Example", "sam example"]}}}

    async def scenario(client):
        return await post(client, "/api/config", body)

    status, answer = against(running, scenario)
    assert status == 200 and answer["ok"] is True
    assert answer["saved"] == {"restarted": ["discord"], "reopened": [], "unread": ["discord.listen.chime.egerness"],
                               "changed": {"discord.listen.continue_window_s": 3600.0},
                               "never_say": {"added": 1, "total": 1, "not_added": [2]}}
    assert answer["sfx_emoji"] is True and answer["limits"] == core.limits()
    assert answer["discord"]["listen"]["never_say"] == 1 and "Sam Example" not in json.dumps(answer)
    stored = json.loads(running.path.read_text("utf-8"))
    assert stored["sfx_emoji"] is True and stored["discord"]["listen"]["never_say"] == ["Sam Example"]
    assert running.started == ["discord", "discord"]               # at launch, then for the listen block


def test_a_refused_save_saves_nothing_and_starts_nothing(running):
    before = running.path.read_bytes()

    async def scenario(client):
        refused = await post(client, "/api/config", {"sfx_emoji": True, "discord": {"enabled": False, "owner": "sam"}})
        place = await post(client, "/api/config", {"discord": {"listen": {"place": {"general": {"hear": "humans"}}}}})
        return refused, place

    (status, answer), (place_status, place) = against(running, scenario)
    assert (status, answer) == (400, {"ok": False, "code": "discord.owner", "error": core.OWNER_REFUSED})
    assert (place_status, place["code"], place["error"]) == (400, "discord.listen.place.general",
                                                             "A channel id is digits only.")
    assert running.path.read_bytes() == before and running.cfg["sfx_emoji"] is False
    assert running.cfg["discord"]["enabled"] is True and running.started == ["discord"]


def test_a_save_waits_before_it_answers_only_when_it_started_a_bot(running):
    async def scenario(client):
        quiet = await post(client, "/api/config", {"discord": {"owner": "111"}, "sfx_emoji": True})
        waited = list(running.slept)
        restarted = await post(client, "/api/config", {"discord": {"allowed_users": ["111", "222"]}})
        return quiet, waited, restarted

    (status, answer), waited, (_, restarted) = against(running, scenario)
    assert status == 200 and answer["saved"]["restarted"] == [] and waited == []
    assert answer["discord"]["owner"] == "111" and answer["live"]["discord"]["owner"] == "set"
    assert restarted["saved"]["restarted"] == ["discord"] and running.slept == [service.SETTLE_S] == [1.5]


def test_a_body_past_64_kb_is_refused_with_words(running):
    async def scenario(client):
        big = json.dumps({"discord": {"listen": {"never_say_add": ["x" * 1000] * 70}}})
        answers = []
        for path in ("/api/config", "/api/advisor_test"):
            response = await client.post(path, data=big, headers={**ACTION, "Content-Type": "application/json"})
            answers.append((response.status, await response.json()))
        response = await client.post("/api/config", data="{not json", headers={**ACTION, "Content-Type": "application/json"})
        return answers, (response.status, await response.json())

    answers, broken = against(running, scenario)
    assert answers == [(413, {"ok": False, "error": "A request to this service is at most 65536 bytes."})] * 2
    assert broken == (400, {"ok": False, "error": "Invalid JSON."})
    assert running.cfg["discord"].get("listen") is None


def test_reopen_switches_a_channel_back_on_and_reconnect_starts_the_discord_bot_once(running):
    bot = running.bots["discord"]

    async def scenario(client):
        trip = bot.trips[60] = core.Trip(core.TripSettings())
        trip._off("3 accounts made quiet for held-back turns within 600 s")
        bot.status["tripped"] = {"60": trip.reason}
        reopened = await post(client, "/api/config", {"discord": {"reopen": ["60", "61"]}})
        reconnected = await post(client, "/api/config", {"discord": {"reconnect": True}})
        return reopened, reconnected

    (_, reopened), (_, reconnected) = against(running, scenario)
    assert reopened["saved"]["reopened"] == ["60"] and reopened["saved"]["restarted"] == []
    assert reopened["live"]["discord"]["tripped"] == {} and bot.tripped(60) == ""
    assert reconnected["saved"]["restarted"] == ["discord"] and running.started == ["discord", "discord"]
    assert "reopen" not in json.loads(running.path.read_text("utf-8"))["discord"]


def test_a_save_that_cannot_be_written_changes_nothing(running, monkeypatch):
    def broken(cfg, path=None):
        raise PermissionError("read-only folder")

    monkeypatch.setattr(service, "save_config", broken)

    async def scenario(client):
        return await post(client, "/api/config", {"sfx_emoji": True})

    status, answer = against(running, scenario)
    assert status == 503 and answer["ok"] is False and "nothing was changed" in answer["error"]
    assert running.cfg["sfx_emoji"] is False


# ───────────────────────────── GET /api/status ─────────────────────────────
def test_the_status_carries_the_owner_the_limits_and_the_rows_of_her_public_channels(running):
    async def scenario(client):
        return await get(client, "/api/status")

    status, answer = against(running, scenario)
    assert status == 200 and answer["sfx_emoji"] is False and answer["limits"] == core.limits()
    assert (answer["discord"]["owner"], answer["discord"]["owner_effective"]) == ("", "111")
    discord = answer["live"]["discord"]
    assert discord["owner"] == "the only allowed account"
    assert (discord["blocked"], discord["paused"]) == ({}, {})                    # no channel open to everyone
    # her brain is not linked here; a post check is configured by default (her own model) and can be asked
    assert discord["public_ready"] == {"owner": True, "brain": False, "check": True, "check_problem": "",
                                       "check_unasked": False}
    assert answer["telegram"]["allowed_users"] == [] and "owner" not in answer["telegram"]


def test_a_companion_bot_on_the_allow_list_is_never_taken_for_him(running):
    running.cfg = core.apply_update(running.cfg, {"discord": {"allowed_users": [111, 900]}, "sfx_emoji": False})
    running.cfg["discord"].pop("owner")              # as if he had saved them both before there was an owner field
    running.bots["discord"].known = {900: {"id": 900, "handle": "kiri_bot", "name": "Kiri", "is_bot": True}}
    answer = running.status()
    assert answer["discord"]["owner_effective"] == "111" and answer["live"]["discord"]["owner"] == "the only allowed account"


def test_a_save_that_adds_him_to_a_list_of_his_companion_bot_does_not_make_the_bot_the_owner(running):
    running.cfg["discord"]["allowed_users"] = [900]
    running.bots["discord"].known = {900: {"id": 900, "handle": "kiri_bot", "name": "Kiri", "is_bot": True}}

    async def scenario(client):
        return await post(client, "/api/config", {"discord": {"allowed_users": ["900", "111"]}})

    status, answer = against(running, scenario)
    assert status == 200 and answer["discord"]["allowed_users"] == ["111", "900"]
    assert (answer["discord"]["owner"], answer["discord"]["owner_effective"]) == ("", "111")
    assert answer["live"]["discord"]["owner"] == "the only allowed account"
    assert "owner" not in json.loads(running.path.read_text("utf-8"))["discord"]


# ───────────────────────────── GET /api/channels ─────────────────────────────
def allowed(view=True, send=True, history=True):
    return SimpleNamespace(view_channel=view, send_messages=send, send_messages_in_threads=send,
                           read_message_history=history)


def channel(ident, name, kind="text", position=0, category=None, rights=None, parent_id=None):
    rights = rights or allowed()
    return SimpleNamespace(id=ident, name=name, type=SimpleNamespace(name=kind), position=position, category=category,
                           parent_id=parent_id, permissions_for=lambda member: rights)


def a_server(ident, name, text=(), voice=(), stage=(), forums=(), threads=()):
    return SimpleNamespace(id=ident, name=name, me=SimpleNamespace(id=1), text_channels=list(text),
                           voice_channels=list(voice), stage_channels=list(stage), forums=list(forums),
                           threads=list(threads))


def test_the_channel_listing_is_empty_while_her_bot_is_not_connected(running):
    async def scenario(client):
        running.bots["discord"].status["connected"] = False
        return await get(client, "/api/channels")

    assert against(running, scenario) == (200, {"ok": True, "connected": False, "servers": [], "people": {}})


def test_the_channel_listing_names_servers_and_channels_from_the_cache(running, monkeypatch):
    if service.discord is None:                     # without discord.py the bot cannot run; the listing is the same
        monkeypatch.setattr(service, "discord", SimpleNamespace())
    chat, voice_category = SimpleNamespace(name="Chat", position=1), SimpleNamespace(name="Voice", position=2)
    general = channel(333333333333333333, "general", position=2, category=chat)
    lobby = channel(334, "lobby", position=1, category=chat)
    rules = channel(335, "rules", position=0, rights=allowed(send=False))
    hidden = channel(336, "staff", position=3, category=chat, rights=allowed(view=False))
    talk = channel(337, "talk", kind="voice", position=0, category=voice_category)
    news = channel(338, "news", kind="news", position=0, category=chat)
    thread = channel(339, "plans", kind="public_thread", parent_id=334)
    servers = [a_server(111111111111111111, "Sam's place", text=[general, lobby, rules, hidden, news], voice=[talk],
                        threads=[thread]),
               a_server(700, "amika fans", forums=[channel(701, "ideas", kind="forum")])]
    bot = running.bots["discord"]

    async def scenario(client):
        bot.client = SimpleNamespace(guilds=servers)
        bot.known = {111: {"id": 111, "handle": "sam", "name": "Sam", "is_bot": False}}
        return await get(client, "/api/channels")

    status, answer = against(running, scenario)
    assert status == 200 and answer["connected"] is True
    assert [server["name"] for server in answer["servers"]] == ["amika fans", "Sam's place"]       # by name
    sams = answer["servers"][1]
    assert sams["id"] == "111111111111111111"
    assert [(c["name"], c["kind"]) for c in sams["channels"]] == [
        ("rules", "text"), ("news", "news"), ("lobby", "text"), ("plans", "thread"), ("general", "text"),
        ("talk", "voice")]
    assert sams["channels"][4] == {"id": "333333333333333333", "name": "general", "kind": "text", "category": "Chat",
                                   "parent_id": "", "parent": "", "can_send": True, "can_read_history": True}
    assert sams["channels"][3] == {"id": "339", "name": "plans", "kind": "thread", "category": "Chat",
                                   "parent_id": "334", "parent": "lobby", "can_send": True, "can_read_history": True}
    assert sams["channels"][0]["can_send"] is False                      # she cannot write in #rules
    assert answer["servers"][0]["channels"][0]["kind"] == "forum"
    assert answer["people"] == {"111": {"handle": "sam", "name": "Sam", "bot": False}}


# ───────────────────────────── POST /api/advisor_test ─────────────────────────────
def with_advisor(svc, use, **block):
    name = "chime" if use == "chime" else "post_check"
    svc.cfg["discord"]["listen"] = core.stored_listen({name: block})


def test_test_needs_a_use_and_says_when_nobody_is_chosen(running):
    async def scenario(client):
        return await post(client, "/api/advisor_test", {"use": "both"}), await post(client, "/api/advisor_test",
                                                                                     {"use": "chime"})

    (status, refused), (_, never) = against(running, scenario)
    assert (status, refused) == (400, {"ok": False, "code": "use", "error": "use is chime or post."})
    assert never == {"ok": True, "use": "chime", "advisor": "never", "answered": False, "ms": 0,
                     "why": "nobody is chosen"}


def test_test_asks_the_saved_decision_server_one_sample_question(running):
    stub = LlmStub()
    stub.decide = {"options": ["no", "yes"], "probabilities": [0.4, 0.6]}
    try:
        async def scenario(client):
            with_advisor(running, "chime", advisor="decide", advisor_url=stub.url)
            chime = await post(client, "/api/advisor_test", {"use": "chime"})
            with_advisor(running, "post", advisor="decide", advisor_url=stub.url)
            check = await post(client, "/api/advisor_test", {"use": "post"})
            return chime, check

        (_, chime), (_, check) = against(running, scenario)
    finally:
        stub.close()
    assert chime["answered"] is True and isinstance(chime["ms"], int) and "why" not in chime
    assert (chime["use"], chime["advisor"], check["use"], check["answered"]) == ("chime", "decide", "post", True)
    asked = [request["body"] for request in stub.chats()]
    assert [body["question"] for body in asked] == [advisors.QUESTION, advisors.POST_QUESTION]
    assert all("A visitor (@visitor)" in body["state"] for body in asked)


def test_test_says_why_an_advisor_gave_no_answer(running, monkeypatch):
    stub, brain = LlmStub(delay=1.0), LlmStub()
    stub.decide = {"options": ["no", "yes"], "probabilities": [0.4, 0.6]}
    brain.advise = (502, {"ok": False, "code": "unreadable", "error": "The model answered, but not with a number."})
    monkeypatch.setattr(advisors, "BRAIN_URL", brain.host)
    try:
        async def scenario(client):
            with_advisor(running, "chime", advisor="decide", advisor_url=stub.url, advisor_timeout_s=0.2)
            slow = await post(client, "/api/advisor_test", {"use": "chime"})
            with_advisor(running, "post", advisor="brain")
            unreadable = await post(client, "/api/advisor_test", {"use": "post"})
            with_advisor(running, "post", advisor="decide", advisor_url="http://10.0.0.5:8610/v1")   # written by hand
            remote = await post(client, "/api/advisor_test", {"use": "post"})
            with_advisor(running, "chime", advisor="decide")
            empty = await post(client, "/api/advisor_test", {"use": "chime"})
            # Windows tries a closed port for about 2 s before it says no: the wait is longer than that
            with_advisor(running, "chime", advisor="decide", advisor_url=f"http://127.0.0.1:{nothing}",
                         advisor_timeout_s=15)
            refused = await post(client, "/api/advisor_test", {"use": "chime"})
            return slow, unreadable, remote, empty, refused

        nothing = free_port()
        answers = [answer for _, answer in against(running, scenario)]
    finally:
        stub.close()
        brain.close()
    # in the page's words: no code of her brain, no config key, no class name of an error; where nothing answered
    assert [answer["why"] for answer in answers] == [
        "no answer within 0.2 s", "The model answered, but not with a number",
        "10.0.0.5 is not this PC, and config/messengers.json does not allow sending there",
        "no decision server address is saved", f"nothing answers at 127.0.0.1:{nothing}"]
    assert all(answer["answered"] is False and answer["ok"] is True for answer in answers)
    assert len(stub.chats()) == 1                       # neither the remote address nor an empty one was asked
    assert len(brain.chats()) == 1                      # the Test asks once: no retry


def free_port():
    """A loopback port nothing listens on now."""
    import socket
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_a_test_that_answers_opens_what_an_unanswered_question_closed(running):
    """The post check gave no answer, so the channels it checks are closed for CHECK_RETRY_S and the status warns
    (DiscordBot.advised); chime-in gave none, so the status warns. A Test the saved advisor answers lets go of both
    at once, as an answered question in a channel does. A Test that gets no answer changes nothing."""
    stub = LlmStub()
    stub.decide = {"options": ["no", "yes"], "probabilities": [0.9, 0.1]}
    try:
        async def scenario(client):
            bot = running.bots["discord"]
            bot.listen = core.listen_settings(None)
            with_advisor(running, "post", advisor="decide", advisor_url=f"http://127.0.0.1:{free_port()}")
            bot.advised("post check", "your decision server did not answer (HTTP 500); the channels it checks stay "
                                      "closed for 5 minutes")
            closed = bot.public_ready()["check"]
            _, unanswered = await post(client, "/api/advisor_test", {"use": "post"})
            still = (bot.public_ready()["check"], list(bot.status["advisors"]))
            with_advisor(running, "post", advisor="decide", advisor_url=stub.url)
            _, answered = await post(client, "/api/advisor_test", {"use": "post"})
            opened = (bot.public_ready()["check"], dict(bot.status["advisors"]), dict(bot.advised_at))
            with_advisor(running, "chime", advisor="decide", advisor_url=stub.url)
            bot.chime_unanswered = "HTTP 500"
            bot.advised("chime-in", "your decision server did not answer (HTTP 500); she stays quiet until it "
                                    "answers again")
            _, chime = await post(client, "/api/advisor_test", {"use": "chime"})
            return closed, unanswered, still, answered, opened, chime, (bot.chime_unanswered, bot.status["advisors"])

        closed, unanswered, still, answered, opened, chime, after = against(running, scenario)
    finally:
        stub.close()
    assert closed is False and unanswered["answered"] is False and still == (False, ["post check"])
    assert answered["answered"] is True and opened == (True, {}, {})
    assert chime["answered"] is True and after == ("", {})


def test_test_asks_her_own_model_through_her_brain_and_says_which_model_answered(running, monkeypatch):
    brain = LlmStub()
    brain.advise = {"ok": True, "p": 0.82, "model": "deepseek/deepseek-v4.1-flash", "ms": 431}
    monkeypatch.setattr(advisors, "BRAIN_URL", brain.host)
    try:
        async def scenario(client):
            with_advisor(running, "chime", advisor="brain", advisor_model="surface:ollama:gemma3:4b")
            return await post(client, "/api/advisor_test", {"use": "chime"})

        [(status, answer)] = [against(running, scenario)]
    finally:
        brain.close()
    assert status == 200
    assert {key: answer[key] for key in ("ok", "use", "advisor", "answered", "model")} == {
        "ok": True, "use": "chime", "advisor": "brain", "answered": True, "model": "deepseek/deepseek-v4.1-flash"}
    assert "why" not in answer and isinstance(answer["ms"], int)
    [request] = brain.chats()
    assert (request["action"], request["body"]["use"], request["body"]["model"], request["body"]["turn_id"]) == (
        "advise", "chime", "surface:ollama:gemma3:4b", "advisor-test")
    assert request["body"]["timeout_s"] == 8.0
