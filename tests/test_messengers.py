"""messengers/: config handling, her words as text, message splitting, and the outbox's turn handling."""
import asyncio
import json
import os
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "messengers") not in sys.path:
    sys.path.insert(0, str(ROOT / "messengers"))

import core  # noqa: E402
import service  # noqa: E402


# ───────────────────────────── config ─────────────────────────────
def test_load_missing_file_is_defaults(tmp_path):
    cfg = core.load_config(tmp_path / "nope.json")
    assert cfg["discord"] == {"enabled": False, "token": "", "allowed_users": []}
    assert cfg["state"]["last_chat"] is None


def test_load_merges_and_normalises(tmp_path):
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"telegram": {"enabled": True, "token": " abc ", "allowed_users": ["7", 3, "x", -1]},
                                "state": {"last_chat": {"platform": "telegram", "chat_id": "7"}}}), "utf-8")
    cfg = core.load_config(path)
    assert cfg["telegram"] == {"enabled": True, "token": "abc", "allowed_users": [3, 7]}
    assert cfg["discord"]["enabled"] is False
    assert cfg["state"]["last_chat"]["chat_id"] == "7"


def test_parse_ids_accepts_strings_and_lists():
    assert core.parse_ids("123, 456;789 123") == [123, 456, 789]
    assert core.parse_ids([1, "2", "junk", 0, None]) == [1, 2]
    assert core.parse_ids(None) == []


def test_apply_update_keeps_token_when_blank_and_clears_on_request():
    cfg = core.default_config()
    cfg["discord"].update(token="tok-saved-1234", enabled=True, allowed_users=[1])
    out = core.apply_update(cfg, {"discord": {"token": "", "allowed_users": "5, 6", "enabled": True}})
    assert out["discord"] == {"enabled": True, "token": "tok-saved-1234", "allowed_users": [5, 6]}
    out = core.apply_update(out, {"discord": {"clear_token": True}})
    assert out["discord"]["token"] == "" and out["discord"]["enabled"] is False     # nothing to connect with
    out = core.apply_update(out, {"telegram": {"token": "new", "enabled": True}})
    assert out["telegram"]["enabled"] is True and out["telegram"]["token"] == "new"
    assert cfg["discord"]["token"] == "tok-saved-1234"                               # the input is untouched


def test_public_view_masks_tokens():
    cfg = core.default_config()
    cfg["telegram"].update(token="123456:ABCDEFxyz", allowed_users=[42])
    view = core.public_view(cfg)
    assert view["telegram"] == {"enabled": False, "token_present": True, "token_hint": "…Fxyz", "allowed_users": ["42"]}
    assert "123456:ABCDEFxyz" not in json.dumps(view) and "ABCDEF" not in json.dumps(view)


def test_save_and_reload_round_trip(tmp_path):
    cfg = core.default_config()
    cfg["discord"].update(enabled=True, token="t", allowed_users=[9])
    core.save_config(cfg, tmp_path / "m.json")
    assert core.load_config(tmp_path / "m.json") == cfg


linux_only = pytest.mark.skipif(sys.platform != "linux", reason="file modes as Linux keeps them")


@linux_only
@pytest.mark.parametrize("umask", [0o022, 0o002, 0o277])
def test_on_linux_the_saved_file_is_readable_by_her_user_only_whatever_the_umask(tmp_path, umask):
    """config/messengers.json holds the bots' tokens and her never-say list: on Linux only her user may read it, as
    brain/.env and config/tools.json. A new file, and a rewrite of one others could read (a copy of the example made
    by hand), both come out 0600; a umask that also takes her own write bit away leaves it 0600 as well."""
    folder = tmp_path / "config"
    folder.mkdir()
    path = folder / "messengers.json"
    cfg = core.default_config()
    cfg["discord"].update(enabled=True, token="t", allowed_users=[9])
    before = os.umask(umask)
    try:
        core.save_config(cfg, path)
        made = stat.S_IMODE(path.stat().st_mode)
        path.chmod(0o644)
        core.save_config(cfg, path)
    finally:
        os.umask(before)
    assert (made, stat.S_IMODE(path.stat().st_mode)) == (0o600, 0o600)
    assert core.load_config(path) == cfg and [p.name for p in folder.iterdir()] == ["messengers.json"]


@linux_only
def test_on_linux_a_temporary_file_a_save_cut_short_left_is_never_written_into(tmp_path, monkeypatch):
    """A save that was stopped before its temporary file was put in place leaves that file behind, readable by others
    if it came from somewhere else. The next save never opens it again: it makes a new one (here the leftover's name
    comes first, as if chosen again), so the saved file is 0600 and the leftover keeps what it held."""
    folder = tmp_path / "config"
    folder.mkdir()
    leftover = folder / ".messengers-left.json"
    leftover.write_text("{}\n", "utf-8")
    leftover.chmod(0o644)
    monkeypatch.setattr(core.tempfile, "_get_candidate_names", lambda: iter(["left", "fresh"]))
    core.save_config(core.default_config(), folder / "messengers.json")
    assert stat.S_IMODE((folder / "messengers.json").stat().st_mode) == 0o600
    assert (leftover.read_text("utf-8"), stat.S_IMODE(leftover.stat().st_mode)) == ("{}\n", 0o644)
    assert sorted(p.name for p in folder.iterdir()) == [".messengers-left.json", "messengers.json"]


def test_a_save_that_cannot_be_put_in_place_keeps_the_old_file_and_leaves_no_temporary_one(tmp_path, monkeypatch):
    path = tmp_path / "messengers.json"
    core.save_config(core.default_config(), path)
    before = path.read_bytes()
    cfg = core.default_config()
    cfg["discord"].update(enabled=True, token="t", allowed_users=[9])

    def refused(_source, _target):
        raise PermissionError("the file is held open")

    monkeypatch.setattr(core.os, "replace", refused)
    with pytest.raises(PermissionError):
        core.save_config(cfg, path)
    assert path.read_bytes() == before and [p.name for p in tmp_path.iterdir()] == ["messengers.json"]


# ───────────────────────────── a config saved by v1.1.3 ─────────────────────────────
# config/messengers.json as v1.1.3 saved it (save_config of its default_config, after a Setup save): no listen block,
# no owner, no sfx_emoji. The update must leave such an install as it was: the same bots with the same allow lists,
# nothing new switched on, and the old Setup page's save (every field as typed) still read.
V113_FILE = {"discord": {"enabled": True, "token": "MTEx.discord-token-abcd", "allowed_users": [111, 222]},
             "telegram": {"enabled": True, "token": "123456:telegram-token-wxyz", "allowed_users": [333]},
             "state": {"last_chat": {"platform": "discord", "chat_id": "999", "label": "Discord DM with @sam"}}}
# what v1.1.3's public_view showed of it (its messengers/core.py), all of which the page is shown still
V113_VIEW = {"discord": {"enabled": True, "token_present": True, "token_hint": "…abcd", "allowed_users": ["111", "222"]},
             "telegram": {"enabled": True, "token_present": True, "token_hint": "…wxyz", "allowed_users": ["333"]},
             "last_chat": {"platform": "discord", "chat_id": "999", "label": "Discord DM with @sam"}}
V113_PAGE_SAVE = {"discord": {"token": "", "allowed_users": "111, 222", "enabled": True},
                  "telegram": {"token": "", "allowed_users": "333", "enabled": True}}


def test_a_config_saved_by_v1_1_3_loads_and_runs_as_it_did(tmp_path, monkeypatch, caplog):
    path = tmp_path / "messengers.json"
    path.write_text(json.dumps(V113_FILE, indent=2) + "\n", "utf-8")
    monkeypatch.setattr(service, "CONFIG_PATH", path)
    monkeypatch.setattr(core.load_config, "__defaults__", (path,))
    monkeypatch.setattr(core.save_config, "__defaults__", (path,))
    started = []

    async def start(bot, token, allowed):           # nothing reaches Discord or Telegram
        started.append((bot.platform, token, sorted(allowed)))
        bot.status = {"enabled": True, "connected": True, "name": f"@{bot.platform}_bot", "error": ""}

    monkeypatch.setattr(service.TelegramBot, "start", start)
    monkeypatch.setattr(service.DiscordBot, "start", start)
    caplog.set_level("WARNING", logger="messengers")
    running = service.Service()
    assert caplog.records == []                     # nothing in it is unread, nothing is retired
    cfg = running.cfg
    assert cfg["discord"] == V113_FILE["discord"] and cfg["telegram"] == V113_FILE["telegram"]
    assert cfg["state"] == V113_FILE["state"] and cfg["sfx_emoji"] is False
    # nothing new is on: no listening, no channel, no chime-in, no channel open to everyone, no emoji
    listen = core.listen_settings(cfg["discord"].get("listen"))
    assert listen == core.ListenSettings() and not listen.enabled and not listen.public_enabled
    assert (listen.places, listen.servers, listen.chime.enabled) == ({}, {}, False)
    # the bots start as they did, once
    assert asyncio.run(running.apply()) == ["discord", "telegram"]
    assert started == [("discord", "MTEx.discord-token-abcd", [111, 222]), ("telegram", "123456:telegram-token-wxyz", [333])]
    status = running.status()
    for platform in ("discord", "telegram"):
        assert {key: status[platform][key] for key in V113_VIEW[platform]} == V113_VIEW[platform]
    assert status["last_chat"] == V113_VIEW["last_chat"]
    # two people on the list and no owner saved: she cannot tell which is him, as v1.1.3 never asked
    assert (status["discord"]["owner"], status["discord"]["owner_effective"]) == ("", "")
    assert status["live"]["discord"]["owner"] == "not set" and status["live"]["discord"]["blocked"] == {}
    # the old page's save is read whole, changes nothing and starts nothing again
    saved = core.apply_save(cfg, V113_PAGE_SAVE)
    assert saved.unread == [] and saved.cfg == cfg
    running.cfg = saved.cfg
    assert asyncio.run(running.apply()) == [] and len(started) == 2
    core.save_config(saved.cfg)
    assert core.load_config() == saved.cfg
    assert set(json.loads(path.read_text("utf-8"))) == {"discord", "telegram", "sfx_emoji", "state"}
    # with one person on the list she takes that person for him
    one = core.apply_update(cfg, {"discord": {"allowed_users": [111]}})
    assert (core.owner_id(one), core.owner_state(one)) == ("111", "the only allowed account")


def test_a_save_that_changes_only_what_a_bot_reads_per_message_starts_nothing(tmp_path, monkeypatch):
    """discord.owner and sfx_emoji are read at each message; the first save after the update, which writes the
    default discord.listen block into a config that had none, does not start the bot again either."""
    path = tmp_path / "messengers.json"
    path.write_text(json.dumps(V113_FILE), "utf-8")
    monkeypatch.setattr(service, "CONFIG_PATH", path)
    monkeypatch.setattr(core.load_config, "__defaults__", (path,))
    started = []

    async def start(bot, token, allowed):
        started.append(bot.platform)

    monkeypatch.setattr(service.TelegramBot, "start", start)
    monkeypatch.setattr(service.DiscordBot, "start", start)
    running = service.Service()
    asyncio.run(running.apply())
    for update in ({"sfx_emoji": True}, {"discord": {"owner": "111"}}, {"discord": {"listen": {"nicknames": []}}},
                   {"discord": {"listen": {"continue_window_s": 180}}}, {"discord": {"reopen": []}}):
        running.cfg = core.apply_update(running.cfg, update)
        assert asyncio.run(running.apply()) == [], update
    running.cfg = core.apply_update(running.cfg, {"discord": {"listen": {"nicknames": ["Ami"]}}})
    assert asyncio.run(running.apply()) == ["discord"]
    running.reconnect("discord")
    assert asyncio.run(running.apply()) == ["discord"] and started == ["discord", "telegram", "discord", "discord"]


def test_a_bot_that_answers_bots_uses_the_number_the_page_is_shown():
    assert service.DiscordBot.bot_turns == core.BOT_TURNS == core.limits()["place"]["bot_turns"][2]


# ───────────────────────────── her words ─────────────────────────────
def test_her_text_strips_stage_markup():
    assert core.her_text("（中文）【Laugh】好呀，[casual_happy] 那就这么定了。【想想】") == "好呀， 那就这么定了。"
    assert core.her_text("status: ok\ntone: casual_happy\nreply: hi there\n\n  \nsecond line\\nthird") == "hi there\nsecond line\nthird"
    assert core.her_text("") == "" and core.her_text(None) == ""


def test_split_message_prefers_paragraphs_then_sentences():
    text = "First paragraph here.\n\nSecond paragraph is here. It has two sentences. " + "x" * 30
    pieces = core.split_message(text, 60)
    assert all(len(p) <= 60 for p in pieces)
    assert pieces[0] == "First paragraph here."
    assert "".join(p.replace(" ", "") for p in pieces) == text.replace(" ", "").replace("\n", "")
    assert core.split_message("short", 2000) == ["short"]
    assert core.split_message("a" * 100, 40) == ["a" * 40, "a" * 40, "a" * 20]
    assert core.split_message("", 10) == []


def test_her_channel_cue_names_where_she_is_and_that_pictures_do_not_reach_her():
    discord = core.turn_context("discord")
    assert "他自己服务器上的 Discord 频道" in discord and "“我在你服务器上的 Discord 频道”" in discord
    assert "图片和语音到不了你这儿" in discord and "不要声效" in discord
    telegram = core.turn_context("telegram")
    assert "Telegram" in telegram and "图片和语音到不了你这儿" in telegram and "Discord" not in telegram


def test_incoming_text_is_one_trimmed_line_with_a_cap():
    assert core.incoming_text("  hi\r\nthere   you ") == "hi there you"
    assert len(core.incoming_text("y" * 5000)) == core.MAX_INCOMING


def test_replies_from_events():
    assert core.replies_from("surface_done", {"reply": "【Sigh】okay."}) == ["okay."]
    assert core.replies_from("deep_done", {"speech": "the real answer", "thought": "private"}) == ["the real answer"]
    assert core.replies_from("deep_done", {"speech": ""}) == []
    assert core.replies_from("begin", {"proactive": True}) == []
    assert core.replies_from("error", {"message": "boom"}) == ["⚠ OpenAmika: boom"]


def test_light_levels():
    assert core.light(False, {})["level"] == "err"
    assert core.light(True, {"discord": {"enabled": False}})["level"] == "warn"
    assert core.light(True, {"discord": {"enabled": True, "connected": False, "error": "token rejected"}}) == \
        {"level": "err", "detail": "Discord: token rejected"}
    assert core.light(True, {"telegram": {"enabled": True, "connected": False, "error": ""}})["level"] == "warn"
    assert core.light(True, {"telegram": {"enabled": True, "connected": True, "name": "@amika_bot", "error": ""}}) == \
        {"level": "ok", "detail": "ready · Telegram @amika_bot"}


# ───────────────────────────── the outbox ─────────────────────────────
class FakeBrain:
    def __init__(self):
        self.connected, self.sent, self.protected, self.spoken = True, [], 0, []

    async def send(self, text, turn_id, context, channel="", origin=None):
        self.sent.append((text, turn_id, context))
        self.channels = getattr(self, "channels", []) + [channel]

    async def protect(self):
        self.protected += 1

    async def speech_done(self, turn_id):
        self.spoken.append(turn_id)


class FakeChat(service.Chat):
    platform = "telegram"

    def __init__(self, label="fake chat"):
        super().__init__("1", label)
        self.out, self.closed_calls = [], 0

    async def send(self, text):
        self.out.append(text)

    def closed(self):
        self.closed_calls += 1


class FakeService:
    def __init__(self, last=None):
        self.brain, self.last = FakeBrain(), last
        self.outbox = service.Outbox(self)

    async def last_chat(self):
        return self.last


def test_outbox_runs_one_turn_and_protects_after_the_first_send():
    async def scenario():
        svc = FakeService()
        chat = FakeChat()
        worker = asyncio.create_task(svc.outbox.run())
        await svc.outbox.put(chat, "hello there", "telegram")
        await asyncio.sleep(0.05)
        assert len(svc.brain.sent) == 1 and svc.brain.sent[0][0] == "hello there"
        assert "Telegram" in svc.brain.sent[0][2]
        turn_id = svc.brain.sent[0][1]
        ob = svc.outbox
        await ob.on_event("begin", {"turn_id": turn_id})
        await ob.on_event("surface_done", {"turn_id": turn_id, "reply": "【Laugh】hi!"})
        assert chat.out == ["hi!"] and svc.brain.protected == 1
        await ob.on_event("deep_done", {"turn_id": turn_id, "speech": "x" * 5000})
        assert len(chat.out) == 3 and all(len(p) <= core.LIMITS["telegram"] for p in chat.out[1:])
        assert svc.brain.protected == 1                       # protected once per turn
        await ob.on_event("end", {"turn_id": turn_id})
        await asyncio.sleep(0.05)
        assert chat.closed_calls == 1 and turn_id not in ob.turns
        assert svc.brain.spoken == [turn_id]                  # "played out" = delivered: the brain may archive it
        worker.cancel()
    asyncio.run(scenario())


def test_the_end_of_a_turn_waits_for_a_message_still_on_its_way():
    """The brain's events reach the outbox as separate tasks. A short reply's "end" arrives while its only message
    is still being sent; taken at once, it found nothing delivered yet and never reported the turn as said, so the
    brain did not keep the reply."""
    class SlowChat(FakeChat):
        async def send(self, text):
            await asyncio.sleep(0.05)                         # the platform's API takes its time
            await super().send(text)

    async def scenario():
        svc = FakeService()
        chat = SlowChat()
        worker = asyncio.create_task(svc.outbox.run())
        await svc.outbox.put(chat, "hi", "telegram")
        await asyncio.sleep(0.05)
        turn_id = svc.brain.sent[0][1]
        ob = svc.outbox
        await ob.on_event("begin", {"turn_id": turn_id})
        reply = asyncio.create_task(ob.on_event("deep_done", {"turn_id": turn_id, "speech": "hello."}))
        await asyncio.sleep(0)                                # the send has started
        await ob.on_event("end", {"turn_id": turn_id})
        await reply
        await asyncio.sleep(0.05)
        assert chat.out == ["hello."] and svc.brain.protected == 1
        assert svc.brain.spoken == [turn_id]
        worker.cancel()
    asyncio.run(scenario())


def test_outbox_sends_a_proactive_turn_to_her_last_chat():
    async def scenario():
        last = FakeChat("her last chat")
        svc = FakeService(last=last)
        ob = svc.outbox
        await ob.on_event("begin", {"turn_id": "open-1", "proactive": True})
        await ob.on_event("deep_done", {"turn_id": "open-1", "speech": "miss you"})
        await ob.on_event("end", {"turn_id": "open-1"})
        assert last.out == ["miss you"] and svc.brain.protected == 1 and "open-1" not in ob.turns
        assert svc.brain.spoken == ["open-1"]
        # events for a turn nobody sent (a browser's) are ignored, and so is a proactive one with no last chat
        svc2 = FakeService(last=None)
        await svc2.outbox.on_event("begin", {"turn_id": "open-2", "proactive": True})
        await svc2.outbox.on_event("deep_done", {"turn_id": "open-2", "speech": "lost"})
        await svc2.outbox.on_event("surface_done", {"turn_id": "web-9", "reply": "not mine"})
        assert svc2.outbox.turns == {} and svc2.brain.protected == 0
    asyncio.run(scenario())


def test_outbox_tells_the_sender_when_the_brain_is_down():
    async def scenario():
        svc = FakeService()
        svc.brain.connected = False
        chat = FakeChat()
        worker = asyncio.create_task(svc.outbox.run())
        await svc.outbox.put(chat, "anyone?", "telegram")
        await asyncio.sleep(0.05)
        assert chat.out and chat.out[0].startswith("⚠ OpenAmika") and chat.closed_calls == 1
        assert svc.brain.sent == [] and svc.brain.spoken == []
        worker.cancel()
    asyncio.run(scenario())


def test_bot_hints_unknown_senders_once_an_hour():
    bot = service.TelegramBot(FakeService())
    assert bot.hint_due(5) is True
    assert bot.hint_due(5) is False
    assert bot.hint_due(6) is True
    assert "5" in bot.hint_text(5) and "Telegram" in bot.hint_text(5)


@pytest.mark.parametrize("platform,limit", [("discord", 2000), ("telegram", 4096)])
def test_platform_limits(platform, limit):
    assert core.LIMITS[platform] == limit
