"""speech/api.py: the Setup page's "Text her" routes through the gateway, and "Forget one person". Offline: the route
functions are lifted out of the file by AST, as the other gateway tests do (no torch, no models), and run in a
namespace of their own with a fake messengers service and a fake brain behind their addresses."""
import ast
import asyncio
import copy
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "tests", ROOT / "speech"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import pet_window  # noqa: E402  (speech/pet_window.py: is_local, who may ask)
from test_wipe_proxy import SOURCE, FakeHTTP, HTTPException, Response, Session  # noqa: E402

TREE = ast.parse(SOURCE.read_text(encoding="utf-8"))
ROUTES = {"_build_f_session_busy", "_build_f_control", "build_f_messengers", "build_f_messengers_save",
          "build_f_messengers_channels", "build_f_messengers_advisor_test", "build_f_forget"}
CONSTANTS = {"_MESSENGER_FIELDS", "_messengers_control"}
MESSENGERS, BRAIN = "http://127.0.0.1:5215", "http://127.0.0.1:5202"
JSON_ACTION = {"X-Build-F-Action": "messengers", "Content-Type": "application/json"}
STATUS = {"ok": True, "sfx_emoji": True, "limits": {"places": 200}, "discord": {"owner": "111"}, "telegram": {},
          "last_chat": None, "live": {"discord": {"owner": "set"}}, "brain": True, "light": {"level": "ok"},
          "discord_library": True, "config_path": "config/messengers.json"}


@pytest.fixture
def gateway():
    http = FakeHTTP()
    http.get = http.post
    ns = {"asyncio": asyncio, "json": json, "aiohttp": http, "HTTPException": HTTPException, "Request": object,
          "_dialog_sessions": set(), "_wipe_in_progress": False, "HANE_URL": BRAIN, "MESSENGERS_URL": MESSENGERS,
          "pet_window": pet_window}
    nodes = []
    for node in TREE.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in ROUTES:
            node = copy.deepcopy(node)
            node.decorator_list = []
            nodes.append(node)
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in CONSTANTS for t in node.targets):
            nodes.append(copy.deepcopy(node))
    exec(compile(ast.Module(nodes, type_ignores=[]), "<gateway messengers>", "exec"), ns)
    assert ROUTES <= set(ns) and CONSTANTS <= set(ns)
    return SimpleNamespace(ns=ns, http=http, run=lambda name, *args: asyncio.run(ns[name](*args)))


class Page:
    """A request from her page as the gateway sees it: on this PC unless told otherwise."""

    def __init__(self, action, body, client="127.0.0.1", host="localhost:53000", origin=None, headers=None):
        self.url = SimpleNamespace(scheme="http", netloc=host)
        self.headers = {"origin": origin or f"http://{host}", "content-type": "application/json",
                        "x-build-f-action": action, "host": host, **(headers or {})}
        self.client = SimpleNamespace(host=client)
        self.data = body if isinstance(body, bytes) else json.dumps(body).encode()

    async def body(self):
        return self.data


def refused(gateway, name, *args):
    with pytest.raises(HTTPException) as caught:
        gateway.run(name, *args)
    assert gateway.ns["_wipe_in_progress"] is False and gateway.ns["_messengers_control"]["busy"] is False
    return caught.value.status_code, caught.value.detail


# ───────────────────────────── the status and the save ─────────────────────────────
def test_the_status_reaches_the_page_with_its_new_fields_and_nothing_else(gateway):
    gateway.http.response = Response(data={**STATUS, "private": "not for the page"})
    answer = gateway.run("build_f_messengers")
    assert answer == STATUS and set(answer) == set(gateway.ns["_MESSENGER_FIELDS"])
    assert gateway.http.calls[0][0] == MESSENGERS + "/api/status"


def test_a_save_goes_to_the_service_whole_and_its_answer_carries_what_it_did(gateway):
    saved = {"restarted": [], "reopened": [], "unread": [], "changed": {}, "never_say": None}
    gateway.http.response = Response(data={**STATUS, "saved": saved, "private": "x"})
    body = {"discord": {"listen": {"never_say_add": ["a long entry %d" % n + "x" * 500 for n in range(100)]}}}
    assert 50000 < len(json.dumps(body)) < 65536                        # past the 8 KB of other controls
    page = Page("messengers", body)
    answer = gateway.run("build_f_messengers_save", page)
    assert answer == {**STATUS, "saved": saved}
    url, sent = gateway.http.calls[0]
    assert (url, sent["data"], sent["headers"], sent["allow_redirects"]) == (
        MESSENGERS + "/api/config", page.data, JSON_ACTION, False) and "json" not in sent
    assert refused(gateway, "build_f_messengers_save", Page("messengers", b"{" + b" " * 65536 + b"}")) == (
        400, "Control request is too large.")
    assert len(gateway.http.calls) == 1


def test_a_save_goes_on_as_the_page_sent_it_so_that_the_service_takes_what_the_gateway_took(gateway):
    """Read and written again, a body of Chinese never-say lines doubled in size (each character as \\uXXXX) and passed
    the service's 64 KB; the service then answered "Invalid JSON."."""
    gateway.http.response = Response(data={**STATUS, "saved": {}})
    body = json.dumps({"discord": {"listen": {"never_say_add": ["李明住在春田市示例街" * 30] * 40}}},
                      ensure_ascii=False).encode()
    assert len(body) <= 65536 < len(json.dumps(json.loads(body)).encode())
    gateway.run("build_f_messengers_save", Page("messengers", body))
    assert gateway.http.calls[0][1]["data"] == body


def test_a_refusal_of_the_service_reaches_the_page_with_its_code(gateway):
    gateway.http.response = Response(status=400, data={"ok": False, "code": "discord.owner",
                                                       "error": "Your own Discord user id is digits only."})
    assert refused(gateway, "build_f_messengers_save", Page("messengers", {"discord": {"owner": "sam"}})) == (
        400, {"code": "discord.owner", "message": "Your own Discord user id is digits only."})
    assert refused(gateway, "build_f_messengers_save", Page("forget-person", {}))[0] == 403


def test_a_save_or_a_test_the_service_never_got_says_so_and_one_it_did_not_answer_in_time_says_that(gateway):
    """The card knows what happened in both cases, so neither answer says "unconfirmed. Refresh status": nothing was
    sent to a service that is not running, and a save sent to one that answered too late shows on the card once it
    answers (the card polls by itself). Other troubles keep the gateway's general words."""
    class ClientConnectorError(FakeHTTP.ClientError):         # aiohttp's own name for a connection never made
        pass

    for name, page, words in (
            ("build_f_messengers_save", Page("messengers", {"sfx_emoji": True}),
             ("The messengers service is not answering: nothing was saved.",
              "The messengers service gave no answer within 10 s. The card shows what is saved once it answers.")),
            ("build_f_messengers_advisor_test", Page("messengers", {"use": "post"}),
             ("The messengers service is not answering: nothing was asked.",
              "The messengers service gave no answer within 35 s."))):
        gateway.http.response = ClientConnectorError("Cannot connect to host 127.0.0.1:5215")
        assert refused(gateway, name, page) == (503, words[0])
        gateway.http.response = asyncio.TimeoutError()
        assert refused(gateway, name, page) == (503, words[1])
        gateway.http.response = Response(data={"ok": False})
        assert refused(gateway, name, page) == (503, "The action's result is unconfirmed. Refresh status before "
                                                     "retrying.")


# ───────────────────────────── the channel listing and Test ─────────────────────────────
def test_the_channel_listing_is_read_from_the_service(gateway):
    listing = {"ok": True, "connected": True, "servers": [{"id": "111111111111111111", "name": "Sam's place",
                                                           "channels": []}]}
    people = {"111": {"handle": "sam", "name": "Sam", "bot": False}}      # the service's; no page needs them
    gateway.http.response = Response(data={**listing, "people": people, "private": "x"})
    assert gateway.run("build_f_messengers_channels") == listing
    assert gateway.http.calls[0][0] == MESSENGERS + "/api/channels" and gateway.http.calls[0][1]["allow_redirects"] is False
    for trouble in (Response(status=503, data={}), Response(data={"ok": False}), FakeHTTP.ClientError("down")):
        gateway.http.response = trouble
        assert refused(gateway, "build_f_messengers_channels") == (503, "Her bot's channels cannot be listed now.")


def test_test_goes_to_the_service_with_the_messengers_action(gateway):
    answer = {"ok": True, "use": "post", "advisor": "brain", "model": "deepseek/deepseek-v4.1-flash", "answered": True,
              "ms": 640}
    gateway.http.response = Response(data={**answer, "state": "never shown"})
    # every field of the answer is there; one the service left out is null (here: why, since it answered)
    assert gateway.run("build_f_messengers_advisor_test", Page("messengers", {"use": "post"})) == {**answer, "why": None}
    url, sent = gateway.http.calls[0]
    assert (url, sent["data"], sent["headers"]) == (MESSENGERS + "/api/advisor_test", b'{"use": "post"}', JSON_ACTION)
    # while she talks too: it touches nothing of hers
    gateway.ns["_dialog_sessions"] = {Session()}
    next(iter(gateway.ns["_dialog_sessions"]))._state = "SPEAKING"
    assert gateway.run("build_f_messengers_advisor_test", Page("messengers", {"use": "chime"}))["ok"] is True


def test_save_and_test_hold_the_cards_own_lock_and_never_the_shared_gate(gateway):
    """Test waits for an advisor up to 30 s. Under the shared gate her stage conversation was cut off for that time (a
    new /ws/dialog was refused and her open session's frames were dropped); the card's two routes only exclude each
    other."""
    held = []
    gateway.http.on_post = lambda: held.append((gateway.ns["_wipe_in_progress"], gateway.ns["_messengers_control"]["busy"]))
    gateway.http.response = Response(data={"ok": True, "use": "chime", "advisor": "never", "answered": False, "ms": 0,
                                           "why": "nobody is chosen"})
    gateway.run("build_f_messengers_advisor_test", Page("messengers", {"use": "chime"}))
    gateway.http.response = Response(data={**STATUS, "saved": {}})
    gateway.run("build_f_messengers_save", Page("messengers", {"sfx_emoji": True}))
    assert held == [(False, True), (False, True)]
    assert gateway.ns["_messengers_control"]["busy"] is False
    # one of them running: the other is told so, and nothing is sent
    gateway.http.on_post, calls = None, len(gateway.http.calls)
    gateway.ns["_messengers_control"]["busy"] = True
    with pytest.raises(HTTPException) as caught:
        gateway.run("build_f_messengers_save", Page("messengers", {"sfx_emoji": True}))
    assert (caught.value.status_code, caught.value.detail) == (409, {
        "code": "busy", "message": "Another change of the Text her card is still being applied. Try again in a moment."})
    assert len(gateway.http.calls) == calls
    # a wipe or a model switch under the shared gate does not hold the card back
    gateway.ns["_messengers_control"]["busy"], gateway.ns["_wipe_in_progress"] = False, True
    assert gateway.run("build_f_messengers_save", Page("messengers", {"sfx_emoji": True}))["ok"] is True
    assert gateway.ns["_wipe_in_progress"] is True


# ───────────────────────────── forget one person ─────────────────────────────
FORGOTTEN = {"ok": True, "events": 2, "event_ids": ["live-t1", "live-t2"], "facts": 1, "files": 0, "query_embeddings": 3,
             "turns": 4, "reflection_notes": 1, "recalled_in": 0, "provider_responses": 2}


def test_forget_one_person_goes_to_the_brain_with_its_action_and_its_counts_come_back(gateway):
    gateway.http.response = Response(data=FORGOTTEN)
    body = {"account": "123456789012345678", "confirmation": "FORGET"}
    answer = gateway.run("build_f_forget", Page("forget-person", body))
    assert answer == {key: value for key, value in FORGOTTEN.items() if key != "event_ids"}
    url, sent = gateway.http.calls[0]
    assert (url, sent["json"], sent["headers"], sent["allow_redirects"]) == (
        BRAIN + "/api/build_f/forget", body, {"X-Build-F-Action": "forget-person"}, False)


def test_forget_one_person_forwards_only_what_it_checked(gateway):
    gateway.http.response = Response(data=FORGOTTEN)
    gateway.run("build_f_forget", Page("forget-person", {"account": " 0123 ", "confirmation": "FORGET",
                                                         "event_ids": ["live-t1"], "force": True}))
    assert gateway.http.calls[0][1]["json"] == {"account": "123", "confirmation": "FORGET"}


@pytest.mark.parametrize("client,host,headers", [
    ("100.101.102.103", "amika.tail1234.ts.net:53000", {}),            # a phone over Tailscale
    ("192.168.1.20", "192.168.1.5:53000", {}),                          # another computer at home
    ("127.0.0.1", "localhost:53000", {"x-forwarded-for": "203.0.113.9"}),   # forwarded to this PC
    ("127.0.0.1", "rebound.example:53000", {})])                        # a name that leads here but is not this PC's
def test_forget_one_person_answers_this_pc_only(gateway, client, host, headers):
    page = Page("forget-person", {"account": "123", "confirmation": "FORGET"}, client=client, host=host, headers=headers)
    assert refused(gateway, "build_f_forget", page) == (403, "Forgetting a person works only on the PC OpenAmika runs on.")
    assert gateway.http.calls == []


def test_forget_one_person_needs_the_typed_word_and_an_id(gateway):
    for body, words in (({"account": "123", "confirmation": "forget"}, "Type FORGET to confirm."),
                        ({"account": "123"}, "Type FORGET to confirm."),
                        ({"account": "@sam", "confirmation": "FORGET"}, "A Discord user id is digits only."),
                        ({"account": 123, "confirmation": "FORGET"}, "A Discord user id is digits only."),
                        ({"account": "", "confirmation": "FORGET"}, "A Discord user id is digits only."),
                        ({"account": "0", "confirmation": "FORGET"}, "A Discord user id is digits only."),
                        ({"account": "１２３", "confirmation": "FORGET"}, "A Discord user id is digits only."),
                        ({"account": "1" * 21, "confirmation": "FORGET"}, "A Discord user id is digits only.")):
        assert refused(gateway, "build_f_forget", Page("forget-person", body)) == (400, words), body
    assert refused(gateway, "build_f_forget", Page("forget-person", b'{"account": "1", "pad": "' + b"x" * 1100 + b'"}')) \
        == (400, "Control request is too large.")
    assert refused(gateway, "build_f_forget", Page("wipe-memory", {"account": "1", "confirmation": "FORGET"}))[0] == 403
    assert gateway.http.calls == []


def test_forget_one_person_waits_while_she_is_busy_and_passes_the_brains_refusal_on(gateway):
    page = Page("forget-person", {"account": "123", "confirmation": "FORGET"})
    session = Session()
    session._state = "SPEAKING"
    gateway.ns["_dialog_sessions"] = {session}
    status, detail = refused(gateway, "build_f_forget", page)
    assert status == 409 and detail["code"] == "busy" and gateway.http.calls == []
    gateway.ns["_dialog_sessions"] = set()
    gateway.http.response = Response(status=409, data={"ok": False, "error": "She is answering; try again when the turn is over"})
    assert refused(gateway, "build_f_forget", page) == (409, "She is answering; try again when the turn is over")


def test_forget_one_person_asks_who_is_asking_before_anything_else():
    route = next(node for node in TREE.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "build_f_forget")
    decorators = [ast.unparse(decorator) for decorator in route.decorator_list]
    assert decorators == ["app.post('/api/build_f/forget')"]
    text = ast.unparse(route)
    assert text.index("pet_window.is_local(") < text.index("await") and "_tools_this_pc_only" not in text
