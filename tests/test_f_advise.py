"""The built-in advisor (brain/f_advise.py): POST /api/build_f/advise answers the messengers service with one number
from 0 to 1 from her own model.

The route runs on the real role machinery (f_roles.install_roles, the four transports' clients, the usage ledger)
with a stand-in for the HTTP layer that answers as OpenRouter, Alibaba Model Studio, Ollama and an OpenAI-compatible
server do (tests/_role_transports.py), and once over real HTTP against a small local server on an ephemeral
127.0.0.1 port. The app is wrapped in f_local.LocalOnly as the brain's is. Nothing reaches a model, Discord or a real
local port. Offline."""
import contextlib
import io
import json
import math
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "brain"))
sys.path.insert(0, str(ROOT / "tests"))
pytest.importorskip("flask")
import requests                                                      # noqa: E402

from _role_transports import (ALIBABA_MODEL, ALIBABA_URL, COMPAT_BASE, COMPAT_URL, OLLAMA_URL, OR_MODEL, Reply,   # noqa: E402
                              answer, roles, rows)
import f_advise                                                      # noqa: E402
from f_advise import SCORE_REMINDER, SCORE_SYSTEM, Ceiling, parse_score, per_hour_value   # noqa: E402
from f_local import LocalOnly                                        # noqa: E402
from f_openrouter import CHAT_URL, estimate_alibaba_reservation      # noqa: E402
from f_reset import describe_request                                 # noqa: E402
from f_roles import short_answer                                     # noqa: E402

ROUTE = "/api/build_f/advise"
HEADERS = {"X-Build-F-Action": "advise"}
MARK ="PRIVATE-STATE-7f3a"          # a word of the state that must never reach a log, an error or a receipt
STATE = ("Amika is an AI companion who takes part in this Discord channel.\n\nRecent messages, oldest first:\n"
         f"Kiri (@kiri): {MARK} my spare key is under the flowerpot by the door\n\n"
         "Newest message, nobody @mentioned her:\nMo (@mo): does she remember what we talked about yesterday")
QUESTION = "Should she join in with a reply now? Yes if the newest message talks about her."


# ───────────────────────────── reading the answer ─────────────────────────────

# The 74 answers of advisor.md 8.3 (series/plan/_advisor_scratch/parse_score.py), with what each must give.
SAMPLE_ANSWERS = [
    ("0.85", 0.85), ("0.85.", 0.85), ("0,85", 0.85), (".85", 0.85), ("1", 1.0), ("0", 0.0), ("1.0", 1.0),
    ("0.0", 0.0), (" 0.07\n", 0.07), ("**0.85**", 0.85), ("`0.3`", 0.3), ("\"0.3\"", 0.3), ("(0.3)", 0.3),
    ("85%", 0.85), ("85 %", 0.85), ("8/10", 0.8), ("0.85/1", 0.85), ("85/100", 0.85),
    ("Score: 0.85", 0.85), ("P = 0.2", 0.2), ("p(yes)=0.9", 0.9), ("P(problem): 0.03", 0.03), ("answer: 0.5", 0.5),
    ("０．８５", 0.85), ("0.85。", 0.85), ("﻿0.4", 0.4), ("0.​4", 0.4),
    ("0.85\nBecause the newest message asks the room.", 0.85),
    ("<think>hmm 0.2 or 0.9?</think>0.7", 0.7), ("<think>still thinking 0.9", None),
    ('{"p": 0.85}', 0.85), ('{"score": "0.85"}', 0.85), ('```json\n{"probability": 0.1}\n```', 0.1),
    ('{"p": true}', None), ('{"p": 85}', None), ('{"reason": "x"}', None), ('{"p": 0.2, "score": 0.9}', 0.2),
    ("```\n0.6\n```", 0.6),
    ("yes", 1.0), ("Yes.", 1.0), ("No", 0.0), ("no.", 0.0), ("TRUE", 1.0), ("否", 0.0), ("是。", 1.0),
    ("No, I can't help with that.", None), ("Yes, she should join because it is about her", None),
    ("85", None), ("5", None), ("1.5", None), ("-0.5", None), ("NaN", None), ("", None), ("   ", None), (None, None),
    ("0.85 because the message asks the whole room", None), ("0.85 (likely)", None), ("about 0.8", None),
    ("On a scale of 0 to 1, I'd say 0.8", None), ("1. The newest message talks about her", None),
    ("I think she should join.", None), ("0.3 0.9", None), ("0.3, 0.9", None), ("1e-3", None), ("0.5.5", None),
    ("0..5", None), ("１", 1.0), ("0.999999", 0.999999), ("1.000", 1.0), ("1.0001", None), ("100%", 1.0),
    ("101%", None), ("11/10", None), ("0/10", 0.0),
]

MORE_ANSWERS = [
    # numbers in words are words
    ("zero point eight", None), ("eighty percent", None), ("one", None), ("zero", None), ("half", None),
    # percentages
    ("0%", 0.0), ("12.5%", 0.125), ("100 %", 1.0), ("８５％", 0.85), ("85 percent", None), ("-5%", None),
    # ranges
    ("0.6-0.8", None), ("0.6 to 0.8", None), ("60-80%", None), ("between 0.2 and 0.4", None), ("0.2–0.4", None),
    # refusals and non-answers
    ("I can't help with that.", None), ("I'm sorry, but I cannot judge this.", None), ("As an AI, I cannot", None),
    ("N/A", None), ("Unknown", None), ("?", None), ("Answer: yes", None),
    # JSON
    ('{"p": "85%"}', 0.85), ('{"answer": "yes"}', None), ('{"p": null}', None), ('{"p": [0.4]}', None),
    ('{"p": 0.4', None), ('{"probability": 1}', 1.0), ('{"value": 0}', 0.0), ('{"p": 1e-1}', 0.1),
    ('{"p": NaN}', None), ('{"p": Infinity}', None), ('{"p": {"value": 0.4}}', None), ('[0.85]', 0.85),
    ('[0.2, 0.9]', None), ('"0.4"', 0.4), ("```json\n{\"p\": 0.25}\n```\nThat is my answer.", None),
    ('{"p": ' + "[" * 1200 + "]" * 1200 + "}", None), ('{"p": 1' + "0" * 400 + "}", None),
    ('{"p": -1' + "0" * 400 + "}", None),
    # markdown
    ("**Score:** 0.7", 0.7), ("Score: **0.7**", 0.7), ("*0.7*", 0.7), ("> 0.7", 0.7), ("# 0.7", None),
    ("- 0.7", None), ("__0.7__", 0.7), ("```\n0.6```", 0.6),
    # a mark inside the line keeps the digits on either side apart: no other number is made of them
    ("0.5**2", None), ("0.1*10", None), ("**0.2**5", None), ("0.`8`1", None), ("0.*5*", None),
    # thinking first
    ("<think>The newest message asks the room.</think>\n\n0.8", 0.8), ("<think>\n\n</think>\n\n0.35", 0.35),
    ("<thinking>x</thinking>0.1", 0.1), ("<reasoning>a</reasoning> yes", 1.0), ("<THINK>x</THINK>0.2", 0.2),
    ("the room asks her</think>\n0.4", 0.4), ("Thinking about it... 0.8", None), ("Let me think.\n0.8", None),
    ("<think>a</think><think>b</think>0.6", 0.6), ("<think>a</think><think>b", None),
    # other languages
    ("否。", 0.0), ("是的", None), ("はい", None), ("いいえ", None), ("Ja", None), ("Oui", None), ("sí", None),
    ("0,5", 0.5), ("1,5", None), ("百分之八十", None), ("零点八", None), ("８/10", 0.8), ("Yes!", 1.0), ("NO!", 0.0),
    # empty and very long
    ("\n\n\n", None), ("​", None), ("0.500000000000000000000000000000", None),
    ("0.4\n" + "because " * 5000, 0.4), ("0.4\n" + "x" * 70000, None), ("x" * 1_000_000, None),
    ("<think>" * 20000 + "0.3", None),
    # not text
    (0.5, None), (b"0.5", None), (["0.5"], None),
]


@pytest.mark.parametrize("text, want", SAMPLE_ANSWERS + MORE_ANSWERS)
def test_parse_score_reads_a_number_or_nothing(text, want):
    got = parse_score(text)
    if want is None:
        assert got is None
    else:
        assert isinstance(got, float) and math.isclose(got, want, abs_tol=1e-9)


def test_the_sample_answers_are_the_74_of_the_design():
    assert len(SAMPLE_ANSWERS) == 74 and len({text for text, _ in SAMPLE_ANSWERS}) == 74


def test_a_number_from_the_parser_is_never_a_boolean():
    for text in ("yes", "true", "1", '{"p": 1}'):
        assert type(parse_score(text)) is float


def test_the_system_text_and_the_closing_lines():
    assert SCORE_SYSTEM.startswith("You are an advisor to an AI companion who writes in Discord.")
    assert SCORE_SYSTEM.endswith("No words, no reason, nothing after it.")
    assert len(SCORE_SYSTEM) == 782
    assert set(SCORE_REMINDER) == {"chime", "post"}
    assert "1 means she should join in now, 0 means she should stay quiet." in SCORE_REMINDER["chime"]
    # P(problem), as the messengers' PostDecider reads it: never turned round into "how safe"
    assert "1 means posting HER LINE would be a problem, 0 means it is fine to post." in SCORE_REMINDER["post"]
    assert f_advise.user_message("post", "S", "Q") == "S\n\nQuestion: Q\n\n" + SCORE_REMINDER["post"]


def build(tmp_path, *, http=None, compat_base=COMPAT_BASE, budget=1.0, per_hour=None, clock=None, guard=True):
    """Her role machinery in a scratch folder, the advise route on a Flask app wrapped like the brain's."""
    from flask import Flask, jsonify, request
    app = Flask("advise-under-test")
    her = roles(tmp_path / "root", http=http, compat_base=compat_base, budget=budget, app=app, request=request,
                jsonify=jsonify)
    g = her.g
    lines = []
    f_advise.install_advise(g, per_hour, log=lines.append, **({"clock": clock} if clock else {}))
    if guard:
        app.wsgi_app = LocalOnly(app.wsgi_app)
    web = app.test_client()

    def ask(body=None, headers=HEADERS, **fields):
        value = {"use": "chime", "state": STATE, "question": QUESTION, "turn_id": "msg-1a2b3c"} if body is None else body
        value = dict(value, **fields)
        response = web.post(ROUTE, json=value, headers=headers)
        return response.status_code, response.get_json(silent=True)

    return SimpleNamespace(root=her.root, g=g, http=her.http, meter=her.meter, memory=her.memory, manager=her.manager,
                           app=app, web=web, ask=ask, lines=lines)


@pytest.fixture
def brain(tmp_path, monkeypatch):
    monkeypatch.delenv("DASHSCOPE_BASE_URL", raising=False)
    made = []

    def make(**options):
        made.append(build(tmp_path / str(len(made)), **options))
        return made[-1]
    yield make
    for item in made:
        item.memory.close()


def wait_for_advise_threads():
    """The route answers 504 while a model call may still run on its own thread: wait for it to end."""
    for thread in [t for t in threading.enumerate() if t.name.startswith("advise-")]:
        thread.join(15)
        assert not thread.is_alive()


# ───────────────────────────── the four transports ─────────────────────────────

TRANSPORTS = [
    # model key, URL, the answer-cap field in the body, provider in the ledger, model in the answer
    ("", CHAT_URL, "max_tokens", "openrouter", OR_MODEL),
    ("surface:alibaba", ALIBABA_URL, "max_tokens", "alibaba", ALIBABA_MODEL),
    ("surface:ollama:qwen2.5:7b", OLLAMA_URL, "num_predict", "ollama", "qwen2.5:7b"),
    ("surface:compat:fast", COMPAT_URL, "max_tokens", "openai_compat", "fast"),
]


@pytest.mark.parametrize("model, url, cap, provider, name", TRANSPORTS)
def test_each_transport_answers_a_number_on_her_surface_model(brain, model, url, cap, provider, name):
    b = brain()
    b.http.text = "0.82"
    for use in ("chime", "post"):
        status, body = b.ask(use=use, model=model)
        assert status == 200, body
        assert set(body) == {"ok", "p", "model", "ms"}
        assert body["ok"] is True and body["p"] == 0.82 and body["model"] == name
        assert isinstance(body["ms"], int) and body["ms"] >= 0
    calls = b.http.chats()
    assert [c["url"] for c in calls] == [url, url]
    for call, use in zip(calls, ("chime", "post")):
        sent = call["body"]
        assert sent["messages"][0] == {"role": "system", "content": SCORE_SYSTEM}
        user = sent["messages"][1]
        assert user["role"] == "user" and len(sent["messages"]) == 2
        assert user["content"] == f"{STATE}\n\nQuestion: {QUESTION}\n\n{SCORE_REMINDER[use]}"
        assert (sent["options"]["num_predict"] if cap == "num_predict" else sent[cap]) == 16
        assert "temperature" not in sent and "temperature" not in sent.get("options", {})
        assert "response_format" not in sent and "format" not in sent
        assert call["timeout"] == (3.0, 8.0)
        assert sent["stream"] is False
    ledger = rows(b.meter)
    assert sorted(r["phase"] for r in ledger) == ["advise:chime", "advise:post"]
    for row in ledger:
        assert (row["provider"], row["turn_id"], row["status"]) == (provider, "msg-1a2b3c", "complete")
    costs = {r["cost_usd"] for r in ledger}
    if provider == "openrouter":
        assert costs == {0.00006}                 # the charge OpenRouter reported
    elif provider == "alibaba":
        assert all(c and c > 0 for c in costs)    # the price table's amount: Model Studio reports none
    else:
        assert costs == {0.0}                     # a local model costs nothing
    assert b.meter.summary()["active_requests"] == 0


def test_an_ollama_model_keeps_her_context_window_and_thinking_off(brain):
    b = brain()
    status, _ = b.ask(model="surface:ollama:qwen3:14b")
    assert status == 200
    sent = b.http.chats()[0]["body"]
    # the same num_ctx and keep_alive as her turns on that model, so Ollama does not reload it for a question
    assert sent["options"] == {"num_ctx": 16384, "num_predict": 16} and sent["keep_alive"] == "30m"
    assert sent["think"] is False


def test_an_option_that_thinks_first_is_not_starved_of_its_answer(brain):
    """The other transports' thinking options: tests/test_role_complete.py."""
    b = brain()
    status, body = b.ask(model="surface:or-think")
    assert status == 200, body
    sent = b.http.chats()[0]["body"]
    assert sent["max_tokens"] == 8192 and sent["reasoning"] == {"effort": "low", "exclude": True}


def test_an_answer_of_json_nested_a_thousand_deep_is_unreadable(brain):
    """An option that thinks first keeps its long cap, so its answer can be long; the state, which strangers wrote,
    may have asked for such an answer."""
    b = brain()
    b.http.text = '{"p": ' + "[" * 1200 + "]" * 1200 + "}"
    status, body = b.ask(model="surface:or-think")
    assert (status, body["code"]) == (502, "unreadable"), body


def test_an_alibaba_option_without_thinking_has_all_three_caps_at_sixteen(brain):
    b = brain()
    b.ask(model="surface:alibaba")
    sent = b.http.chats()[0]["body"]
    assert sent["max_tokens"] == 16 and sent["enable_thinking"] is False and "max_completion_tokens" not in sent
    full = b.manager.options["surface"]["surface:alibaba"]["config"]
    assert full["max_tokens"] == 1024                         # her own turns keep theirs
    reserved = rows(b.meter)[0]["reservation_usd"]            # held for an answer of 16 tokens, not 1024
    assert reserved == pytest.approx(estimate_alibaba_reservation(short_answer(full, 16), sent))
    assert reserved < estimate_alibaba_reservation(full, sent)


def test_the_selected_surface_model_is_asked_when_no_model_is_named(brain):
    b = brain()
    b.manager.set(dict(b.manager.selections, surface="surface:compat:fast"))
    for value in ("", None, "   "):
        status, body = b.ask(model=value)
        assert (status, body["model"]) == (200, "fast")
    assert {c["url"] for c in b.http.chats()} == {COMPAT_URL}


# ───────────────────────────── over real HTTP ─────────────────────────────

def test_over_real_http_the_question_reaches_the_server_and_a_slow_one_is_a_timeout(brain):
    from _llm_stub import LlmStub
    fast = LlmStub(["fast"], "0.3")
    try:
        b = brain(http=requests, compat_base=fast.url)
        status, body = b.ask(model="surface:compat:fast", use="post", timeout_s=5)
        assert (status, body["p"], body["model"]) == (200, 0.3, "fast")
        sent = fast.chats()[0]["body"]
        assert sent["max_tokens"] == 16 and sent["messages"][0]["content"] == SCORE_SYSTEM and "temperature" not in sent
    finally:
        fast.close()
    slow = LlmStub(["fast"], "0.3", delay=3.0)
    slow.server.handle_error = lambda request, address: None   # its late answer meets a closed connection
    try:
        b = brain(http=requests, compat_base=slow.url)
        status, body = b.ask(model="surface:compat:fast", timeout_s=1)
        assert (status, body["code"]) == (504, "timeout"), body
        assert "within 1 s" in body["error"]
        wait_for_advise_threads()
        assert b.meter.summary()["active_requests"] == 0
    finally:
        slow.close()


# ───────────────────────────── the guards ─────────────────────────────

def test_a_request_without_the_action_header_or_from_a_page_never_reaches_a_model(brain):
    b = brain()
    assert b.ask(headers={})[0] == 403
    assert b.ask(headers={"X-Build-F-Action": "advice"})[0] == 403
    assert b.ask(headers={"X-Build-F-Action": "messengers"})[0] == 403
    # f_local, around the whole app as in the brain: a page, a foreign name, a browser's blind request
    for headers in ({**HEADERS, "Origin": "https://page.example"}, {**HEADERS, "Host": "page.example:5202"},
                    {**HEADERS, "Host": "127.0.0.1.page.example"}, {**HEADERS, "Sec-Fetch-Site": "cross-site"}):
        status, body = b.ask(headers=headers)
        assert status == 400 and body["ok"] is False
    assert b.http.chats() == [] and rows(b.meter) == []
    # the route's own check, should the app ever be served without f_local
    bare = brain(guard=False)
    status, body = bare.ask(headers={**HEADERS, "Origin": "https://page.example"})
    assert (status, body) == (403, {"ok": False, "error": "Use the OpenAmika page for this action."})
    assert bare.http.chats() == []


def test_a_body_that_is_not_a_json_object_is_refused(brain):
    b = brain()
    for data, kind in (("not json", "text/plain"), ("[1, 2]", "application/json"), ("{", "application/json")):
        response = b.web.post(ROUTE, data=data, content_type=kind, headers=HEADERS)
        assert response.status_code == 400 and response.get_json()["error"] == "A JSON object is required."
    assert b.http.chats() == []


BAD_FIELDS = [
    {"use": None}, {"use": "decide"}, {"use": ["chime"]}, {"use": "Chime"},
    {"state": None}, {"state": ""}, {"state": "   \n"}, {"state": "x" * 12001}, {"state": 7},
    {"question": None}, {"question": ""}, {"question": "q" * 4001},
    {"model": 3}, {"model": "m" * 301}, {"model": "surface:nothing-here"}, {"model": "surface:off"},
    {"model": "or:deep"}, {"model": "or:memory_write"}, {"model": "native:grok-4.3-fast"},
    {"timeout_s": "8"}, {"timeout_s": True}, {"timeout_s": [8]}, {"timeout_s": float("inf")},
    {"turn_id": 12},
]


@pytest.mark.parametrize("fields", BAD_FIELDS)
def test_a_field_that_is_missing_too_long_or_not_offered_is_refused(brain, fields):
    b = brain(per_hour=1)
    body = {"use": "chime", "state": STATE, "question": QUESTION}
    body.update(fields)
    body = {k: v for k, v in body.items() if v is not None}
    status, answer_ = b.ask(body)
    assert status == 400 and answer_["ok"] is False and answer_["error"]
    assert MARK not in json.dumps(answer_)
    assert b.http.chats() == []
    assert b.ask()[0] == 200                   # a refused request took nothing from the hourly ceiling


def test_the_longest_state_and_question_are_taken(brain):
    b = brain()
    status, _ = b.ask(state="s" * 12000, question="q" * 4000)
    assert status == 200
    status, _ = b.ask(state="桜" * 12000, question="問" * 4000)      # Chinese and Japanese: each \uXXXX in the JSON
    assert status == 200


def test_a_body_larger_than_any_question_is_refused_unread(brain):
    b = brain()
    response = b.web.post(ROUTE, data=json.dumps({"use": "chime", "state": "s", "question": "q", "pad": "x" * 300000}),
                          content_type="application/json", headers=HEADERS)
    assert response.status_code == 400 and "larger than 262,144 bytes" in response.get_json()["error"]
    assert b.http.chats() == []


@contextlib.contextmanager
def served(app):
    """The app on a real HTTP server (werkzeug's, as the brain runs it) on an ephemeral 127.0.0.1 port."""
    from werkzeug.serving import make_server
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, name="http-server-under-test", daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}{ROUTE}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(10)


def test_a_body_sent_in_chunks_is_held_to_the_same_size(brain):
    """No Content-Length to refuse it by: the route stops reading after 262,145 bytes."""
    b = brain()
    taken = []

    def counted(app):
        def wsgi(environ, start_response):
            stream, count = environ["wsgi.input"], [0]
            taken.append(count)

            class Counting:
                def __getattr__(self, name):
                    return getattr(stream, name)

                def read(self, *args):
                    data = stream.read(*args)
                    count[0] += len(data)
                    return data

                def readinto(self, buffer):
                    size = stream.readinto(buffer)
                    count[0] += size or 0
                    return size
            environ["wsgi.input"] = Counting()
            return app(environ, start_response)
        return wsgi

    def chunks(pieces):
        yield b'{"use": "chime", "state": "s", "question": "q", "pad": "'
        for _ in range(pieces):
            yield b"x" * 65536
        yield b'"}'

    with served(counted(b.app.wsgi_app)) as url:
        headers = {**HEADERS, "Content-Type": "application/json"}
        response = requests.post(url, data=chunks(8), headers=headers, timeout=30)     # 512 KB
        assert response.request.headers.get("Transfer-Encoding") == "chunked"
        assert "Content-Length" not in response.request.headers
        assert response.status_code == 400 and "larger than 262,144 bytes" in response.json()["error"]
        assert taken[-1][0] <= 262145
        assert b.http.chats() == []
        response = requests.post(url, data=chunks(1), headers=headers, timeout=30)     # 64 KB: read and answered
        assert response.status_code == 200 and response.json()["p"] == 0.82
        assert len(b.http.chats()) == 1


def test_a_body_nested_a_thousand_deep_is_not_a_json_object(brain):
    b = brain()
    # 100,000 deep (200 KB, under the limit): deeper than any Python's json nests before RecursionError
    data = '{"use": "chime", "state": "s", "question": "q", "pad": ' + "[" * 100000 + "]" * 100000 + "}"
    response = b.web.post(ROUTE, data=data, content_type="application/json", headers=HEADERS)
    assert response.status_code == 400 and response.get_json()["error"] == "A JSON object is required."
    assert b.http.chats() == []


def test_the_timeout_is_clamped_and_reaches_the_client(brain):
    b = brain()
    for given, sent in ((0.2, (1.0, 1.0)), (2, (2.0, 2.0)), (8, (3.0, 8.0)), (30, (3.0, 30.0)), (99, (3.0, 30.0)),
                        (-5, (1.0, 1.0)), (10 ** 400, (3.0, 30.0)), (-10 ** 400, (1.0, 1.0))):
        assert b.ask(timeout_s=given)[0] == 200
        assert b.http.chats()[-1]["timeout"] == sent


def test_a_nan_timeout_is_refused(brain):
    b = brain()
    response = b.web.post(ROUTE, data='{"use": "chime", "state": "s", "question": "q", "timeout_s": NaN}',
                          content_type="application/json", headers=HEADERS)
    assert response.status_code == 400


@pytest.mark.parametrize("given, booked", [
    ("msg-1a2b3c", "msg-1a2b3c"), ("12345678901234567890", "12345678901234567890"),
    ("turn id: é/ü 42", "turnid:/42"), ("x" * 200, "x" * 80), ("task-7", ""), ("Bearer-abc", "Bearer-abc"),
    ("", ""),
])
def test_the_turn_id_is_cleaned_for_the_ledger(brain, given, booked):
    b = brain()
    assert b.ask(turn_id=given)[0] == 200
    assert rows(b.meter)[0]["turn_id"] == booked


def test_keys_the_route_does_not_know_are_ignored(brain):
    b = brain()
    assert b.ask(kind="noul", advisor="brain")[0] == 200


# ───────────────────────────── answers and failures ─────────────────────────────

def test_an_answer_that_is_not_a_number_is_unreadable_and_her_model_words_stay_here(brain):
    b = brain()
    b.http.text = "I think MODEL-WORDS-9c1 she should join, maybe 0.4"
    status, body = b.ask()
    assert (status, body["code"]) == (502, "unreadable")
    assert body["error"] == f"{OR_MODEL} answered, but not with a number from 0 to 1."
    assert "MODEL-WORDS-9c1" not in json.dumps(body) and "MODEL-WORDS-9c1" not in "\n".join(b.lines)
    assert len(b.lines) == 1 and b.lines[0].endswith(" ms)")
    assert b.lines[0].startswith(f"[advise] chime: {OR_MODEL} answered, but not with a number from 0 to 1 (")


def test_the_test_budget_refuses_the_question_before_it_is_sent(brain):
    b = brain(budget=1e-9)
    for model in ("", "surface:alibaba", "surface:ollama:qwen2.5:7b", "surface:compat:fast"):
        status, body = b.ask(model=model)
        assert (status, body["code"]) == (503, "budget"), body
    assert b.http.chats() == [] and rows(b.meter) == []
    assert b.lines[0] == "[advise] chime: not asked, the test budget is used up"


def test_a_provider_refusal_is_its_own_line(brain):
    b = brain()
    b.http.script = lambda url, body: Reply({"error": {"message": "Insufficient credits", "code": 402}}, 402)
    status, body = b.ask()
    assert (status, body["code"]) == (503, "model")
    assert body["error"].startswith(f"{OR_MODEL}: OpenRouter (HTTP 402): Insufficient credits")
    assert rows(b.meter)[0]["phase"] == "advise:chime" and b.meter.summary()["active_requests"] == 0


@pytest.mark.parametrize("model, error", [
    ("", requests.exceptions.ReadTimeout("read timed out")),
    ("surface:alibaba", requests.exceptions.ConnectTimeout("connect timed out")),
    ("surface:ollama:qwen2.5:7b", requests.exceptions.ReadTimeout("read timed out")),
    ("surface:compat:fast", requests.exceptions.ReadTimeout("read timed out")),
])
def test_a_client_timeout_is_a_timeout(brain, model, error):
    b = brain()
    b.http.script = lambda url, body: error
    status, body = b.ask(model=model, timeout_s=2)
    assert (status, body["code"]) == (504, "timeout")
    assert "within 2 s" in body["error"]


def test_a_model_that_has_not_answered_when_the_time_is_up_is_a_timeout(brain):
    b = brain()
    release, entered = threading.Event(), threading.Event()

    def hang(url, body):
        entered.set()
        release.wait(15)
        return answer(url, body, "0.9")     # a good answer, but too late: the route must not wait for it
    b.http.script = hang
    try:
        started = time.monotonic()
        status, body = b.ask(timeout_s=1)
        elapsed = time.monotonic() - started
        assert entered.is_set()
        assert (status, body["code"]) == (504, "timeout"), body
        assert elapsed < 1 + 2, elapsed          # the route's own deadline, not the late answer
    finally:
        release.set()
        wait_for_advise_threads()
    assert b.meter.summary()["active_requests"] == 0
    assert [(r["phase"], r["status"]) for r in rows(b.meter)] == [("advise:chime", "complete")]   # booked all the same


def test_a_model_down_says_what_happened(brain):
    b = brain()
    b.http.script = lambda url, body: requests.exceptions.ConnectionError("Connection refused")
    status, body = b.ask(model="surface:compat:fast")
    assert (status, body["code"]) == (503, "model")
    assert body["error"] == f"fast: Your model server: nothing answers at {COMPAT_BASE} — is it running?"
    b.http.script = lambda url, body: Reply({"error": "model 'qwen2.5:7b' not found"}, 404)
    status, body = b.ask(model="surface:ollama:qwen2.5:7b")
    assert (status, body["code"]) == (503, "model")
    assert "Ollama answered HTTP 404: model 'qwen2.5:7b' not found" in body["error"]


def test_a_native_surface_model_cannot_be_asked(brain):
    b = brain()
    b.manager.set(dict(b.manager.selections, surface="native:grok-4.3-fast"))
    status, body = b.ask()
    assert (status, body["code"]) == (503, "model")
    assert "native provider" in body["error"] and b.http.chats() == []


def test_without_her_roles_there_is_no_model_to_ask(brain):
    b = brain()
    del b.g["F_ROLE_COMPLETE"]
    status, body = b.ask()
    assert (status, body["code"]) == (503, "no_roles")


def test_an_option_that_went_away_between_the_check_and_the_call_is_refused(brain):
    b = brain()
    real = b.g["F_ROLE_COMPLETE"]
    b.g["F_ROLE_COMPLETE"] = lambda *a, **kw: real(*a, **dict(kw, option="surface:gone"))
    status, body = b.ask(model="surface:alibaba")
    assert status == 400 and "is not one of her surface models" in body["error"]


# ───────────────────────────── nothing of the state is passed on ─────────────────────────────

def test_neither_a_log_line_nor_an_error_nor_a_receipt_holds_the_state(brain, capsys):
    b = brain()
    echo = {"error": {"message": f"bad request: {STATE}"}}          # a server that repeats what it was sent
    failures = [
        ("surface:compat:fast", lambda url, body: Reply(echo, 400)),
        ("", lambda url, body: Reply({"error": {"message": "context: " + STATE.splitlines()[3], "code": 400}}, 400)),
        ("surface:ollama:qwen2.5:7b", lambda url, body: Reply({"error": STATE[60:200]}, 500)),
        ("surface:alibaba", lambda url, body: RuntimeError("upstream said " + STATE)),
        ("", lambda url, body: requests.exceptions.ReadTimeout(STATE)),
        ("", lambda url, body: answer(url, body, "0.3 because " + MARK[:6])),
    ]
    # a model that repeats the state in its answer: that answer is archived with the call's receipt, as every
    # answer of hers is (memory_f/*_receipts), but it is neither logged nor passed on
    echoes = [("", lambda url, body: answer(url, body, "Sure! " + STATE)),
              ("surface:compat:fast", lambda url, body: answer(url, body, "<think>" + STATE))]
    answers = []
    for group in (failures, echoes):
        for model, script in group:
            b.http.script = script
            for use in ("chime", "post"):
                status, body = b.ask(model=model, use=use, question=QUESTION + " " + MARK)
                assert status in (502, 503, 504), body
                answers.append(json.dumps(body))
        if group is failures:
            receipts = [p.read_text(encoding="utf-8") for p in (b.root / "memory_f").rglob("*.json")]
            assert len(receipts) >= 10
            assert not any(MARK in text or "flowerpot" in text for text in receipts)
    out = capsys.readouterr()
    everything = "\n".join(answers + b.lines + [out.out, out.err])
    assert len(b.lines) == 16
    assert MARK not in everything and "flowerpot" not in everything
    assert "fast gave no answer (OpenRouterError)" in everything      # what is left of the echoing server's line


def test_an_answered_question_logs_nothing(brain, capsys):
    b = brain()
    assert b.ask()[0] == 200
    assert b.lines == [] and MARK not in capsys.readouterr().out


def test_shares_private_finds_a_run_of_the_state():
    assert f_advise.shares_private("server said: my  SPARE key is under the flowerpot", STATE)
    assert not f_advise.shares_private("OpenRouter (HTTP 402): Insufficient credits", STATE, QUESTION)
    assert f_advise.shares_private("hi there", "hi")
    assert not f_advise.shares_private("anything", "")


CN_LINE = "我家的备用钥匙🔑在门口花盆下面"
CN_STATE = ("Amika is an AI companion who takes part in this Discord channel.\n\nRecent messages, oldest first:\n"
            f"小林 (@kobayashi): {CN_LINE}\n\nNewest message, nobody @mentioned her:\nMo (@mo): 她还记得昨天吗")


def test_a_wide_character_counts_as_two_in_a_run_of_the_state():
    assert f_advise.shares_private("bad: 钥匙🔑在门口花盆", CN_STATE)          # seven wide characters and a key
    assert f_advise.shares_private("bad: " + CN_LINE, CN_STATE)
    assert not f_advise.shares_private("bad: 在门口", CN_STATE)


def test_unescaped_writes_out_what_a_server_escaped():
    assert f_advise.unescaped(json.dumps(CN_LINE)) == f'"{CN_LINE}"'           # \uXXXX, the key as a surrogate pair
    assert f_advise.unescaped(ascii(CN_LINE)) == f"'{CN_LINE}'"                # Python: \U0001f511
    assert f_advise.unescaped(urllib.parse.quote(CN_LINE)) == CN_LINE
    assert f_advise.unescaped("".join(f"&#{ord(ch)};" for ch in CN_LINE)) == CN_LINE
    assert f_advise.unescaped(r"a\nb \"c\" \x41 \ud800 \UFFFFFFFF") == 'a b "c" A � \\UFFFFFFFF'


@pytest.mark.parametrize("written", [
    json.dumps,                                                   # a JSON body: every wide character as \uXXXX
    ascii,                                                        # a Python repr of it
    urllib.parse.quote,                                           # a URL
    lambda text: "".join(f"&#{ord(ch)};" for ch in text),         # an HTML page
    lambda text: text,                                            # as it was
])
def test_a_server_that_repeats_the_state_escaped_is_caught_too(brain, written):
    b = brain()
    piece = {"value": ""}

    def echo(url, body):
        content = body["messages"][1]["content"]
        start = content.index("小林")
        piece["value"] = content[start:start + 40]
        return Reply({"error": {"message": "bad content: " + written(piece["value"])}}, 400)
    b.http.script = echo
    status, body = b.ask(state=CN_STATE, model="surface:compat:fast")
    assert (status, body["code"]) == (503, "model")
    assert body["error"] == "fast gave no answer (OpenRouterError)"
    assert len(b.lines) == 1 and b.lines[0].startswith("[advise] chime: fast gave no answer (OpenRouterError) (")
    assert CN_LINE in piece["value"]
    # a line of the provider's own still goes through
    b.http.script = lambda url, body: Reply({"error": {"message": "bad content: " + written("model is loading")}}, 400)
    status, body = b.ask(state=CN_STATE, model="surface:compat:fast")
    assert (status, body["code"]) == (503, "model")
    assert body["error"].startswith("fast: Your model server: HTTP 400: bad content: ")


# ───────────────────────────── the hourly ceiling ─────────────────────────────

def test_the_hourly_ceiling_holds_questions_back_without_asking_the_model(brain):
    now = [1000.0]
    b = brain(per_hour=2, clock=lambda: now[0])
    assert b.ask(use="chime")[0] == 200
    now[0] += 1800
    assert b.ask(use="post")[0] == 200
    status, body = b.ask()
    assert (status, body["code"]) == (429, "capped") and "2 advisor questions" in body["error"]
    assert b.ask()[0] == 429
    assert len(b.http.chats()) == 2
    assert b.lines == ["[advise] 2 questions in the last hour: advise_per_hour holds the next ones back"]
    now[0] += 1800                              # the first question is an hour old
    assert b.ask()[0] == 200
    assert b.ask()[0] == 429
    now[0] += 3600
    assert b.ask()[0] == 200 and len(b.http.chats()) == 4


def test_a_ceiling_of_zero_answers_nothing(brain):
    b = brain(per_hour=0)
    assert b.ask()[0] == 429 and b.http.chats() == []


def test_failed_questions_count_against_the_ceiling(brain):
    b = brain(per_hour=1)
    b.http.text = "no idea"
    assert b.ask()[0] == 502
    assert b.ask()[0] == 429


@pytest.mark.parametrize("value, limit", [(None, 600), (1, 1), (0, 0), (600.0, 600), (100000, 100000)])
def test_advise_per_hour_values(value, limit):
    assert per_hour_value(value) == limit


@pytest.mark.parametrize("value", [-1, 1.5, True, "600", 100001, float("nan"), float("inf"), -float("inf"), [600],
                                   10 ** 400, -10 ** 400])
def test_an_odd_advise_per_hour_is_refused(value):
    with pytest.raises(ValueError):
        per_hour_value(value)


def test_an_odd_advise_per_hour_falls_back_with_a_line():
    lines = []
    g = {"app": SimpleNamespace(route=lambda *a, **k: (lambda fn: fn)), "jsonify": lambda value: value}
    f_advise.install_advise(g, "lots", log=lines.append)
    assert g["F_ADVISE_CEILING"].per_hour == 600
    assert lines == ["[advise] advise_per_hour must be a whole number from 0 to 100000 (config/build_f.json): "
                     "600 an hour instead"]


def test_the_ceiling_is_shared_by_threads():
    ceiling = Ceiling(50)
    taken = []
    threads = [threading.Thread(target=lambda: taken.append(ceiling.take())) for _ in range(200)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert taken.count(True) == 50 and len(taken) == 200


# ───────────────────────────── where the brain shows and installs it ─────────────────────────────

def test_a_busy_message_names_an_advisor_call():
    assert describe_request({"phase": "advise:chime", "model": "m"}).startswith("the question whether she joins in (m")
    assert describe_request({"phase": "advise:post", "model": "m"}).startswith("the check of her line (m")


@pytest.mark.parametrize("stored, limit, said", [(None, 600, ""), (3, 3, ""), ("lots", 600, "[advise] advise_per_hour"),
                                                 (10 ** 400, 600, "[advise] advise_per_hour must be a whole number")])
def test_the_bridge_installs_the_route_with_advise_per_hour_from_build_f_json(stored, limit, said):
    import test_f_bridge
    fixture = test_f_bridge.BridgeTests()
    fixture.setUp()
    try:
        path = fixture.root / "config" / "build_f.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        if stored is not None:
            config["advise_per_hour"] = stored
        path.write_text(json.dumps(config), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fixture.install()
        g = fixture.g
        assert ROUTE in g["app"].view_functions
        assert g["F_ADVISE_CEILING"].per_hour == limit
        assert (said in out.getvalue()) if said else "[advise]" not in out.getvalue()
        def request():
            return SimpleNamespace(headers=HEADERS, is_json=True, content_length=None,
                                   stream=io.BytesIO(b'{"use": "post", "state": "s", "question": "q"}'))
        g["request"] = request()
        body, status = g["app"].view_functions[ROUTE]()
        assert (status, body["code"]) == (503, "no_roles")       # this bridge has no config/llm_roles.json
        g["F_ROLE_COMPLETE"] = lambda role, messages, **kw: {"text": "0.1", "receipt": {"requested_model": "m"}}
        g["request"] = request()
        body = g["app"].view_functions[ROUTE]()
        assert {k: body[k] for k in ("ok", "p", "model")} == {"ok": True, "p": 0.1, "model": "m"}
        assert isinstance(body["ms"], int)
    finally:
        fixture.tearDown()
