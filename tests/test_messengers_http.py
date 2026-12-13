"""messengers/service.py's HTTP API answers programs on this PC only: the speech gateway (the Setup page's "Text her"
card goes through it), the launcher's light and local scripts. A page from another site, a plain HTML form, or a page
that makes its own name lead to 127.0.0.1 (DNS rebinding) is refused, and nothing is saved, started or sent to her.

Offline: the real build_app on a free loopback port, served as service.main() serves it. config/messengers.json is a
file in a temporary folder, the bots only record what they would connect with, and her brain is a stand-in."""
import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "messengers") not in sys.path:
    sys.path.insert(0, str(ROOT / "messengers"))

import core  # noqa: E402
import service  # noqa: E402

_spec = importlib.util.spec_from_file_location("openamika_launch_messengers", ROOT / "launch.py")
launch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launch)

OWNER = {"discord": {"enabled": False, "token": "", "allowed_users": []},
         "telegram": {"enabled": True, "token": "111111:OWNER-TOKEN-abcdefgh", "allowed_users": [1001]},
         "state": {"last_chat": None}}
SWAP = {"telegram": {"enabled": True, "token": "999999:OTHER-TOKEN-zzzzzz", "allowed_users": "424242"}}
PAGE = "https://pages.example"                  # a site open in the browser while she runs


class StandInBrain:
    """Answers every message at once, the way her brain does over Socket.IO, and keeps what it was sent."""
    connected = True

    def __init__(self, svc):
        self.svc, self.got, self.origins = svc, [], []

    async def send(self, text, turn_id, context, channel="", origin=None):
        self.got.append((text, channel))
        self.origins.append(origin)         # who spoke and who may be told (Chat.origin); None is him

        async def answer():
            await self.svc.outbox.on_event("deep_done", {"turn_id": turn_id, "speech": "hello from her"})
            await self.svc.outbox.on_event("end", {"turn_id": turn_id})
        asyncio.create_task(answer())

    async def protect(self):
        pass

    async def speech_done(self, turn_id):
        pass


@pytest.fixture
def svc(tmp_path, monkeypatch):
    """The service with the owner's Telegram bot (allow list [1001]) saved in a temporary config/messengers.json."""
    path = tmp_path / "messengers.json"
    monkeypatch.setattr(service, "CONFIG_PATH", path)
    monkeypatch.setattr(core.load_config, "__defaults__", (path,))
    monkeypatch.setattr(core.save_config, "__defaults__", (path,))
    core.save_config(json.loads(json.dumps(OWNER)))
    started = []

    async def start(bot, token, allowed):       # nothing reaches Telegram or Discord
        started.append((bot.platform, token, sorted(allowed)))
        bot.status = {"enabled": True, "connected": True, "name": f"@{bot.platform}_bot", "error": ""}

    monkeypatch.setattr(service.TelegramBot, "start", start)
    monkeypatch.setattr(service.DiscordBot, "start", start)
    running = service.Service()
    running.brain = StandInBrain(running)
    running.path, running.started = path, started
    return running


def serve(running, scenario):
    """scenario(port, session) against build_app(running) on a free loopback port, as service.main() serves it."""
    async def main():
        runner = web.AppRunner(service.build_app(running), access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        worker = asyncio.create_task(running.outbox.run())
        await running.apply()                   # the owner's bot starts, as at launch
        try:
            async with aiohttp.ClientSession() as session:
                return await scenario(runner.addresses[0][1], session)
        finally:
            worker.cancel()
            await runner.cleanup()
    return asyncio.run(main())


async def call(session, method, url, body=None, **headers):
    """(status, JSON answer or None, the answer's Access-Control-* header names)"""
    async with session.request(method, url, data=body, headers=headers, allow_redirects=False) as response:
        try:
            answer = await response.json(content_type=None)
        except ValueError:
            answer = None
        return response.status, answer, [name for name in response.headers if name.lower().startswith("access-control-")]


async def raw(port, head):
    """An HTTP/1.0 request written byte for byte (one with no Host at all): (status, JSON answer, [])."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(head.encode("latin-1"))
    await writer.drain()
    answer = await reader.read()                # HTTP/1.0: the answer ends when the connection closes
    writer.close()
    status_line, _, rest = answer.partition(b"\r\n")
    return int(status_line.split()[1]), json.loads(rest.partition(b"\r\n\r\n")[2]), []


def test_a_page_from_another_site_cannot_swap_the_bot_or_its_allow_list(svc):
    """A cross-site POST with a text/plain body goes out without asking the server first (no preflight), and
    request.json() alone would parse it. It is refused, and the bot and its allow list stay the owner's."""
    before = svc.path.read_bytes()

    async def scenario(port, session):
        url = f"http://127.0.0.1:{port}/api/config"
        fetched = await call(session, "POST", url, json.dumps(SWAP), Origin=PAGE, **{
            "Content-Type": "text/plain;charset=UTF-8", "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors"})
        preflight = await call(session, "OPTIONS", url, Origin=PAGE, **{
            "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type,x-build-f-action"})
        # the page asks for what the gateway sends (JSON, the action header): the browser preflights it first
        with_header = await call(session, "POST", url, json.dumps(SWAP), Origin=PAGE, **{
            "Content-Type": "application/json", "X-Build-F-Action": "messengers"})
        return fetched, preflight, with_header

    fetched, preflight, with_header = serve(svc, scenario)
    assert fetched[0] == 403 and fetched[2] == [] and fetched[1]["error"].startswith("Requests from web pages")
    assert preflight[0] == 403 and preflight[2] == []          # nothing approves a preflight
    assert with_header[0] == 403 and with_header[1]["error"].startswith("Requests from web pages")
    assert svc.path.read_bytes() == before                     # nothing saved
    assert svc.cfg["telegram"]["token"] == OWNER["telegram"]["token"]
    assert svc.started == [("telegram", OWNER["telegram"]["token"], [1001])]      # only the owner's bot, at launch


def test_a_plain_html_form_cannot_either(svc):
    """A plain HTML form posted from another site. enctype="text/plain" writes name=value, so a field named
    '{"telegram":…,"x":"' with the value '"}' posts a JSON body."""
    before = svc.path.read_bytes()
    form = '{"telegram":{"enabled":true,"token":"888888:FORM-TOKEN-yyyyyy","allowed_users":[424242]},"x":"' + "=" + '"}'

    async def scenario(port, session):
        url = f"http://127.0.0.1:{port}/api/config"
        navigation = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
        return [await call(session, "POST", url, form, Origin=PAGE, **{"Content-Type": "text/plain", **navigation}),
                await call(session, "POST", url, form, Origin="null", **{"Content-Type": "text/plain", **navigation}),
                await call(session, "POST", url, "telegram=x", Origin=PAGE,
                           **{"Content-Type": "application/x-www-form-urlencoded", **navigation}),
                # a browser that leaves Origin off a form post: the form still cannot add the action header
                await call(session, "POST", url, form, **{"Content-Type": "text/plain", **navigation})]

    answers = serve(svc, scenario)
    assert [answer[0] for answer in answers] == [403, 403, 403, 403]
    assert "X-Build-F-Action" in answers[-1][1]["error"]
    assert svc.path.read_bytes() == before
    assert len(svc.started) == 1


def test_a_page_cannot_send_her_a_message_through_the_text_channel(svc):
    async def scenario(port, session):
        url = f"http://127.0.0.1:{port}/api/text"
        body = json.dumps({"text": "what do you remember about me?"})
        return [await call(session, "POST", url, body, Origin=PAGE, **{"Content-Type": "text/plain"}),
                await call(session, "POST", url, body, Origin=PAGE, **{"Content-Type": "application/json",
                                                                       "X-Build-F-Action": "messengers"})]

    assert [answer[0] for answer in serve(svc, scenario)] == [403, 403]
    assert svc.brain.got == []


def test_a_name_that_is_not_this_pcs_is_refused(svc):
    """DNS rebinding: a page whose own name now leads to 127.0.0.1 is same-origin with this port, so the browser lets
    it read the answers. Its name is still its own: refused before anything is read, saved or sent."""
    before = svc.path.read_bytes()

    async def scenario(port, session):
        name = f"its-own-name.example:{port}"
        own = {"Host": name, "Origin": f"http://{name}"}
        out = {"status": await call(session, "GET", f"http://127.0.0.1:{port}/api/status", Host=name),
               "health": await call(session, "GET", f"http://127.0.0.1:{port}/health", Host=name),
               "config": await call(session, "POST", f"http://127.0.0.1:{port}/api/config", json.dumps(SWAP), **own,
                                    **{"Content-Type": "application/json", "X-Build-F-Action": "messengers"}),
               "text": await call(session, "POST", f"http://127.0.0.1:{port}/api/text", json.dumps({"text": "hi"}),
                                  Host=name, **{"Content-Type": "application/json", "X-Build-F-Action": "messengers"})}
        for host in (f"localhost.:{port}", f"127.0.0.1.nip.io:{port}", "[::1"):
            out[host] = await call(session, "GET", f"http://127.0.0.1:{port}/api/status", Host=host)
        out["no Host"] = await raw(port, "GET /api/status HTTP/1.0\r\n\r\n")
        return out

    answers = serve(svc, scenario)
    assert {what: answer[0] for what, answer in answers.items()} == dict.fromkeys(answers, 400)
    for answer in answers.values():                 # the service's own refusal, with none of her settings in it
        assert answer[1] == {"ok": False, "error": "This service answers only to this PC's own names "
                                                   "(localhost, 127.0.0.1)."}
    assert svc.path.read_bytes() == before and len(svc.started) == 1
    assert svc.brain.got == []


def test_the_gateway_and_the_launcher_are_answered_as_before(svc):
    """What speech/api.py sends (aiohttp: GET /api/status; POST json= with X-Build-F-Action, no Origin) and the
    launcher's light (launch.http_json, urllib)."""
    async def scenario(port, session):
        base = f"http://127.0.0.1:{port}"
        async with session.get(base + "/api/status", allow_redirects=False) as response:
            status = (response.status, await response.json())
        async with session.post(base + "/api/config", json={"telegram": {"allowed_users": "1001, 2002"}},
                                headers={"X-Build-F-Action": "messengers"}, allow_redirects=False) as response:
            saved = (response.status, await response.json())
        health = await asyncio.to_thread(launch.http_json, base + "/health")
        names = [(await call(session, "GET", base + "/health", Host=host))[0]
                 for host in (f"localhost:{port}", f"LocalHost:{port}", f"[::1]:{port}", "127.0.0.1")]
        return status, saved, health, names

    status, saved, health, names = serve(svc, scenario)
    assert status[0] == 200 and status[1]["ok"] is True and status[1]["telegram"]["allowed_users"] == ["1001"]
    assert saved[0] == 200 and saved[1]["telegram"]["allowed_users"] == ["1001", "2002"]
    assert core.load_config(svc.path)["telegram"]["allowed_users"] == [1001, 2002]
    assert svc.started[-1] == ("telegram", OWNER["telegram"]["token"], [1001, 2002])   # her bot restarted to match
    assert health["app"] == "OpenAmika" and health["component"] == "messengers"
    assert names == [200, 200, 200, 200]


def test_a_script_texts_her_with_the_action_header_and_json(svc):
    """docs/MESSENGERS.md: POST /api/text needs X-Build-F-Action: messengers and a JSON body."""
    async def scenario(port, session):
        url = f"http://127.0.0.1:{port}/api/text"
        body = json.dumps({"text": "ping"})
        no_header = await call(session, "POST", url, body, **{"Content-Type": "application/json"})
        not_json = await call(session, "POST", url, body, **{"Content-Type": "text/plain",
                                                              "X-Build-F-Action": "messengers"})
        brain_before = list(svc.brain.got)
        answered = await call(session, "POST", url, body, **{"Content-Type": "application/json",
                                                             "X-Build-F-Action": "messengers"})
        return no_header, not_json, brain_before, answered

    no_header, not_json, brain_before, answered = serve(svc, scenario)
    assert no_header[0] == 403 and "X-Build-F-Action" in no_header[1]["error"]
    assert not_json[0] == 415
    assert brain_before == []                                   # neither refused call reached her
    assert answered[0] == 200 and answered[1] == {"ok": True, "replies": ["hello from her"], "finished": True}
    assert svc.brain.got == [("ping", "local")]
    assert svc.brain.origins == [None]              # the local text channel is him, in his own company


@pytest.mark.parametrize("host,local", [("127.0.0.1:5215", True), ("localhost:5215", True), ("LOCALHOST", True),
                                        ("[::1]:5215", True), ("127.0.0.1", True), ("localhost.:5215", False),
                                        ("127.0.0.2:5215", False), ("its-own-name.example:5215", False), ("", False),
                                        (None, False), ("[::1", False), ("[pages.example]:5215", False)])
def test_local_name(host, local):
    assert service.local_name(host) is local
