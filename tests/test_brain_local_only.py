"""The brain answers only OpenAmika's own programs on this PC (brain/f_local.py, wired in brain/webui.py).

Its clients are the speech gateway and the messengers service (python-socketio's AsyncClient over aiohttp, WebSocket
only) and the HTTP calls of the gateway and the launcher, all at http://127.0.0.1:<port> and without an Origin header
or any header a browser adds. A request from another machine, addressed to a name that is not this PC's (DNS
rebinding), carrying an Origin header (a page in a browser) or a header a browser adds to the requests it makes
(Sec-Fetch-*: an image, a link, a no-cors fetch; Sec-Purpose or Purpose: a prefetch) gets 400, on the routes and on
/socket.io alike; only GET / typed into a browser is answered (a redirect to her chat page). Socket.IO is offered over
WebSocket only, and nothing answers with CORS headers. Checked on a small Flask-SocketIO app wired the way webui.py
wires the brain (Flask's test client, then a real Werkzeug server on an ephemeral 127.0.0.1 port), and on the brain
itself, imported from a scratch copy in a separate interpreter with the network blocked.
"""
from __future__ import annotations

import asyncio
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("flask_socketio")
socketio_client = pytest.importorskip("socketio")
websocket = pytest.importorskip("websocket")
pytest.importorskip("aiohttp")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "brain") not in sys.path:
    sys.path.insert(0, str(ROOT / "brain"))

import f_local  # noqa: E402

PAGE = "https://pages.example"
# what a current browser sends with a page's <img src>, link or fetch(url, {mode: "no-cors"}) to the brain: no Origin
BLIND = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image"}
# an address typed into the browser (or a bookmark)
TYPED = {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document", "Sec-Fetch-User": "?1"}
# what Chromium sends for another site's speculation-rules prefetch of a brain URL: no Origin, Sec-Fetch-Site none
PREFETCH = {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document",
            "Sec-Purpose": "prefetch"}


def cors_headers(response):
    return sorted(name for name in response.headers.keys() if name.lower().startswith("access-control-"))


def build_app():
    """A brain in miniature: the redirect at /, one GET, one POST and a Socket.IO 'message' that answers begin/end to
    its sender."""
    from flask import Flask, jsonify, redirect, request
    from flask_socketio import SocketIO

    app = Flask("brain-guard-under-test")
    sio = SocketIO(app, cors_allowed_origins=f_local.refuse_any_origin, cors_credentials=False, async_mode="threading",
                   transports=["websocket"])
    app.wsgi_app = f_local.LocalOnly(app.wsgi_app)
    reached = []

    @app.route("/")
    def index():
        reached.append("index")
        return redirect("http://localhost:52000")

    @app.route("/api/evo/health")
    def health():
        reached.append("health")
        return jsonify({"app": "OpenAmika", "component": "brain", "status": "ok"})

    @app.route("/api/build_f/thing", methods=["POST"])
    def thing():
        reached.append("thing")
        return jsonify({"ok": True})

    @sio.on("message")
    def message(data):
        reached.append("message")
        turn = (data or {}).get("turn_id")
        sio.emit("begin", {"turn_id": turn}, to=request.sid)
        sio.emit("end", {"turn_id": turn}, to=request.sid)

    return app, sio, reached


# ───────────────────────────── the rule ─────────────────────────────

def test_only_the_names_of_this_pc_are_local():
    for host in ("127.0.0.1:5202", "localhost:5202", "[::1]:5202", "LOCALHOST:5202", "127.0.0.1", "localhost", "[::1]"):
        assert f_local.host_is_local(host), host
    for host in ("other.example", "other.example:5202", "localhost.:5202", "127.0.0.1.nip.io:5202", "mypc.tail1234.ts.net",
                 "0.0.0.0:5202", "127.0.0.2:5202", "192.168.1.20:5202", "::1", "[::1", ":5202", "", None):
        assert not f_local.host_is_local(host), host


def test_only_a_loopback_peer_is_this_pc():
    for address in ("127.0.0.1", "127.0.0.2", "::1", "::ffff:127.0.0.1"):
        assert f_local.peer_is_local(address), address
    for address in ("192.168.1.50", "100.64.0.7", "10.0.0.1", "0.0.0.0", "::", "::ffff:192.168.1.50", "fe80::1",
                    "localhost", "", None, "not an address"):
        assert not f_local.peer_is_local(address), address


def test_socketio_refuses_every_origin_and_its_check_stays_on():
    from flask import Flask
    from flask_socketio import SocketIO

    for origin in (PAGE, "null", "http://127.0.0.1:5202", None):
        assert f_local.refuse_any_origin(origin, {}) is False
    eio = SocketIO(Flask("policy"), cors_allowed_origins=f_local.refuse_any_origin, async_mode="threading").server.eio
    assert eio.cors_allowed_origins is f_local.refuse_any_origin
    assert eio.cors_allowed_origins != []           # [] would switch python-engineio's origin check off
    rebinding = {"HTTP_ORIGIN": "http://other.example:5202", "HTTP_HOST": "other.example:5202", "wsgi.url_scheme": "http"}
    assert eio._cors_allowed_origins(rebinding) == []   # not even an Origin that matches the Host


def test_a_request_without_a_host_never_reaches_the_app():
    calls, answers = [], []
    guard = f_local.LocalOnly(lambda environ, start_response: calls.append(environ) or [b"reached"])
    body = guard({"REQUEST_METHOD": "GET", "PATH_INFO": "/api/evo/health"},
                 lambda status, headers: answers.append((status, dict(headers))))
    assert calls == [] and answers[0][0].startswith("400")
    assert json.loads(b"".join(body))["ok"] is False


# ───────────────────────────── Flask test client ─────────────────────────────

def test_the_programs_of_this_pc_are_served():
    app, _, reached = build_app()
    client = app.test_client()
    for host in ("127.0.0.1:5202", "localhost:5202", "[::1]:5202"):
        response = client.get("/api/evo/health", headers={"Host": host})
        assert response.status_code == 200 and response.get_json()["component"] == "brain", host
        assert "Access-Control-Allow-Origin" not in response.headers
    response = client.post("/api/build_f/thing", json={}, headers={"Host": "127.0.0.1:5202", "X-Build-F-Action": "x"})
    assert response.status_code == 200 and reached == ["health"] * 3 + ["thing"]


def test_a_name_that_is_not_this_pcs_is_refused():
    app, _, reached = build_app()
    client = app.test_client()
    for host in ("other.example:5202", "localhost.:5202", "mypc.tail1234.ts.net", "192.168.1.20:5202"):
        for response in (client.get("/api/evo/health", headers={"Host": host}),
                         client.post("/api/build_f/thing", json={}, headers={"Host": host})):
            assert response.status_code == 400, host
            assert response.get_json() == {"ok": False, "error": response.get_json()["error"]}
            assert "this PC" in response.get_json()["error"]
    assert reached == []


def test_a_caller_on_another_machine_is_refused():
    """Only with HANE_HOST set by hand to an address other machines reach: the Host they send does not matter."""
    app, _, reached = build_app()
    client = app.test_client()
    for remote in ("192.168.1.50", "100.64.0.7", "::ffff:192.168.1.50"):
        for host in ("127.0.0.1:5202", "localhost:5202"):
            for response in (client.get("/api/evo/health", headers={"Host": host}, environ_base={"REMOTE_ADDR": remote}),
                             client.post("/api/build_f/thing", json={}, headers={"Host": host, "X-Build-F-Action": "x"},
                                         environ_base={"REMOTE_ADDR": remote})):
                assert response.status_code == 400, (remote, host)
                assert "programs on this PC" in response.get_json()["error"]
    assert reached == []
    for remote in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
        response = client.get("/api/evo/health", headers={"Host": "127.0.0.1:5202"}, environ_base={"REMOTE_ADDR": remote})
        assert response.status_code == 200, remote
    assert reached == ["health"] * 3


def test_a_request_from_a_web_page_is_refused():
    app, _, reached = build_app()
    client = app.test_client()
    local = {"Host": "127.0.0.1:5202"}
    for origin in (PAGE, "null", "http://127.0.0.1:5202", "http://localhost:53000"):
        posts = (client.post("/api/build_f/thing", data="{}", content_type="text/plain", headers={**local, "Origin": origin}),
                 client.post("/api/build_f/thing", json={}, headers={**local, "Origin": origin, "X-Build-F-Action": "x"}),
                 client.get("/api/evo/health", headers={**local, "Origin": origin}),
                 client.options("/api/evo/health", headers={**local, "Origin": origin,
                                                            "Access-Control-Request-Method": "POST"}))
        for response in posts:
            assert response.status_code == 400, origin
            assert "Origin header" in response.get_json()["error"]
            assert "Access-Control-Allow-Origin" not in response.headers
    assert reached == []


def test_a_pages_request_without_an_origin_is_refused_too():
    """An image, a link or a no-cors fetch on a page sends no Origin header, but the browser marks it with the
    Sec-Fetch-* headers; the programs of this PC send none of them."""
    app, _, reached = build_app()
    client = app.test_client()
    local = {"Host": "127.0.0.1:5202"}
    for site in ("cross-site", "same-site", "same-origin", "Cross-Site", "none", ""):
        for response in (client.get("/api/evo/health", headers={**local, **BLIND, "Sec-Fetch-Site": site}),
                         client.post("/api/build_f/thing", json={}, headers={**local, **BLIND, "Sec-Fetch-Site": site,
                                                                              "X-Build-F-Action": "x"})):
            assert response.status_code == 400, site
            assert "web pages" in response.get_json()["error"] and cors_headers(response) == []
    # any one of them on its own is enough (a browser that sends Sec-Fetch-Mode or -Dest but not -Site)
    for name, value in (("Sec-Fetch-Mode", "no-cors"), ("Sec-Fetch-Dest", "image"), ("Sec-Fetch-User", "?1"),
                        ("Sec-Fetch-Storage-Access", "none")):
        assert client.get("/api/evo/health", headers={**local, name: value}).status_code == 400, name
    # a script tag's JSONP polling handshake
    script = {**local, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "script"}
    assert client.get("/socket.io/?EIO=4&transport=polling&j=0", headers=script).status_code == 400
    assert reached == []


def test_only_the_address_typed_in_is_answered_and_a_prefetch_never():
    """GET / typed into a browser (Sec-Fetch-Site: none) is redirected to her chat page; every other route refuses even
    that, and a prefetch or prerender another site asks the browser for (Sec-Purpose, Purpose) is refused everywhere."""
    app, _, reached = build_app()
    client = app.test_client()
    local = {"Host": "127.0.0.1:5202"}
    typed = client.get("/", headers={**local, **TYPED})
    assert typed.status_code == 302 and typed.headers["Location"] == "http://localhost:52000"
    assert client.get("/?from=bookmark", headers={**local, "Sec-Fetch-Site": "None"}).status_code == 302
    assert reached == ["index", "index"]
    for path in ("/api/evo/health", "/socket.io/?EIO=4&transport=websocket"):
        assert client.get(path, headers={**local, **TYPED}).status_code == 400, path
    for method in ("POST", "HEAD", "PUT"):
        assert client.open("/", method=method, headers={**local, **TYPED}).status_code == 400, method
    for marks in (PREFETCH, {**PREFETCH, "Sec-Purpose": "prefetch;prerender"}, {"Sec-Fetch-Site": "none", "Purpose": "prefetch"},
                  {"Sec-Purpose": "prefetch"}, {"Purpose": "prefetch"}):
        for path in ("/", "/api/evo/health", "/socket.io/?EIO=4&transport=polling"):
            response = client.get(path, headers={**local, **marks})
            assert response.status_code == 400 and "web pages" in response.get_json()["error"], (marks, path)
    assert reached == ["index", "index"]


def test_a_refusal_is_logged_once_per_sender_and_escaped(capsys):
    app, _, _ = build_app()
    client = app.test_client()
    for _ in range(3):
        client.get("/api/evo/health", headers={"Host": "127.0.0.1:5202", "Origin": PAGE})
    client.get("/api/evo/%1b[2J", headers={"Host": "pagés.example:5202"})
    out = capsys.readouterr().out
    assert out.count(f"Origin '{PAGE}'") == 1
    assert "Host 'pag\\xe9s.example:5202'" in out and "'/api/evo/\\x1b[2J'" in out and out.isascii()


def test_a_socketio_handshake_from_a_page_or_another_name_is_refused():
    app, _, _ = build_app()
    client = app.test_client()
    path = "/socket.io/?EIO=4&transport=polling"
    for headers in ({"Host": "127.0.0.1:5202", "Origin": PAGE},
                    {"Host": "other.example:5202", "Origin": "http://other.example:5202"},     # DNS rebinding
                    {"Host": "other.example:5202"}):
        response = client.get(path, headers=headers)
        assert response.status_code == 400, headers
        assert "Access-Control-Allow-Origin" not in response.headers


def test_socketio_is_offered_over_websocket_only():
    """HTTP long-polling and its JSONP form (j=) are not served, not even to a program of this PC: her clients connect
    with transports=["websocket"]."""
    app, sio, reached = build_app()
    client = app.test_client()
    assert sio.server.eio.transports == ["websocket"]
    local = {"Host": "127.0.0.1:5202"}
    for query in ("EIO=4&transport=polling", "EIO=4&transport=polling&j=0", "EIO=3&transport=polling&b64=1",
                  "EIO=4&transport=polling&sid=whatever&j=1"):
        for response in (client.get("/socket.io/?" + query, headers=local),
                         client.post("/socket.io/?" + query, data="d=40", content_type="application/x-www-form-urlencoded",
                                     headers=local)):
            body = response.get_data(as_text=True)
            assert response.status_code == 400 and "0{" not in body and "___eio" not in body, query
            assert cors_headers(response) == []       # not even Socket.IO's Access-Control-Allow-Credentials
    assert reached == []


# ───────────────────────────── a real server ─────────────────────────────

@pytest.fixture
def served():
    """build_app() on a Werkzeug server bound to 127.0.0.1 on a free port (threaded, as socketio.run serves it)."""
    from werkzeug.serving import make_server

    app, _, reached = build_app()
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, reached
    finally:
        server.shutdown()
        server.server_close()


def http_get(port, path, host, extra=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("GET", path, headers={"Host": host, **(extra or {})})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def test_http_over_a_real_socket_follows_the_rule(served):
    port, _ = served
    for host in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"):
        assert http_get(port, "/api/evo/health", host)[0] == 200, host
    status, body = http_get(port, "/api/evo/health", f"other.example:{port}")
    assert status == 400 and json.loads(body)["ok"] is False
    status, body = http_get(port, "/api/evo/health", f"127.0.0.1:{port}", BLIND)       # a page's image
    assert status == 400 and "web pages" in json.loads(body)["error"]
    status, body = http_get(port, "/api/evo/health", f"127.0.0.1:{port}", PREFETCH)    # another site's prefetch
    assert status == 400 and "web pages" in json.loads(body)["error"]
    assert http_get(port, "/", f"127.0.0.1:{port}", TYPED)[0] == 302                    # the address typed in
    assert http_get(port, "/api/evo/health", f"127.0.0.1:{port}", TYPED)[0] == 400
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/evo/health", timeout=10) as response:   # the launcher
        assert response.status == 200 and json.loads(response.read())["app"] == "OpenAmika"


def test_the_gateways_socketio_client_connects_and_gets_her_events(served):
    port, reached = served

    async def talk(transports):
        client = socketio_client.AsyncClient(reconnection=False, logger=False, engineio_logger=False)
        events, done = [], asyncio.Event()

        @client.on("begin")
        async def begin(data=None):
            events.append(("begin", (data or {}).get("turn_id")))

        @client.on("end")
        async def end(data=None):
            events.append(("end", (data or {}).get("turn_id")))
            done.set()

        await client.connect(f"http://127.0.0.1:{port}", transports=transports, wait_timeout=10)
        try:
            await client.emit("message", {"text": "hello", "turn_id": "t1"})
            await asyncio.wait_for(done.wait(), 10)
        finally:
            await client.disconnect()
        return events

    assert asyncio.run(talk(["websocket"])) == [("begin", "t1"), ("end", "t1")]       # speech/api.py, messengers
    # python-socketio's default (polling first) is not served (aiohttp reports the 400 as a closed connection)
    with pytest.raises((socketio_client.exceptions.ConnectionError, RuntimeError)):
        asyncio.run(talk(["polling", "websocket"]))
    assert reached.count("message") == 1


def test_a_sync_client_connects_the_way_protocol_md_says(served):
    """brain/PROTOCOL.md tells a program with the sync socketio.Client how to connect without an Origin header: that
    line, run as it is written, completes a turn (websocket-client sends an Origin unless told not to)."""
    port, reached = served
    text = (ROOT / "brain" / "PROTOCOL.md").read_text(encoding="utf-8")
    line = re.search(r"`(socketio\.Client\(.*?\)\.connect\(.*?\))`", text).group(1)
    built, call = line.split(".connect(", 1)
    client = eval(built, {"socketio": socketio_client})                 # the document's own line, as written
    done = threading.Event()
    client.on("end", lambda data=None: done.set())
    eval("client.connect(" + call, {"client": client, "url": f"http://127.0.0.1:{port}"})
    try:
        client.emit("message", {"text": "hello", "turn_id": "t2"})
        assert done.wait(10)
    finally:
        client.disconnect()
    assert reached.count("message") == 1


def test_every_socketio_client_in_the_repo_connects_over_websocket_only():
    """The brain and the voice server serve Socket.IO over WebSocket only, so each python-socketio client in the repo
    (the gateway's brain and voice clients, the messengers service, setup_tts.py's self-test) must ask for it."""
    import ast

    found = []
    for path in sorted(ROOT.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith(("tests/", "envs/", "vendor/tts-engine/GPT_SoVITS", "vendor/tts-engine/.venv")) or "/." in rel:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if "socketio" not in text:
            continue
        tree = ast.parse(text)
        # setup_tts.py runs its self-test as a script it holds in a string: read that code too
        sources = [tree] + [ast.parse(node.value) for node in ast.walk(tree)
                            if isinstance(node, ast.Constant) and isinstance(node.value, str) and "socketio.AsyncClient" in node.value]
        for node in (node for source in sources for node in ast.walk(source)):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "connect"):
                continue
            receiver = ast.unparse(node.func.value)
            if not receiver.endswith("sio"):
                continue
            transports = next((k.value for k in node.keywords if k.arg == "transports"), None)
            found.append(rel)
            assert transports is not None and ast.literal_eval(transports) == ["websocket"], f"{rel}:{node.lineno}"
    assert sorted(found) == ["messengers/service.py", "scripts/setup_tts.py"] + ["speech/api.py"] * 3, found


def test_a_websocket_handshake_from_a_page_or_another_name_is_refused(served):
    port, reached = served
    url = f"ws://127.0.0.1:{port}/socket.io/?EIO=4&transport=websocket"
    for options in ({"origin": PAGE}, {"origin": "null"},
                    {"origin": f"http://other.example:{port}", "host": f"other.example:{port}"},    # DNS rebinding
                    {"suppress_origin": True, "host": f"other.example:{port}"},
                    {}):                       # websocket-client sends Origin http://127.0.0.1:<port> by default
        with pytest.raises(websocket.WebSocketBadStatusException) as refused:
            websocket.create_connection(url, timeout=10, **options)
        assert refused.value.status_code == 400, options
    conn = websocket.create_connection(url, timeout=10, suppress_origin=True)   # a program of this PC: no Origin
    try:
        assert conn.recv().startswith("0{")
    finally:
        conn.close()
    assert reached == []


# ───────────────────────────── the brain itself ─────────────────────────────

# Run in a fresh interpreter inside a scratch copy of brain/ and config/: importing webui installs the whole
# Build F layer (memory store, usage ledger, a health thread), which must not land in this repo or in this process.
BRAIN_CHECK = r'''
import json, os, re, socket, sys

def refused(*args, **kwargs):
    raise OSError("network blocked in this check")

socket.socket.connect = refused
socket.socket.connect_ex = lambda *args, **kwargs: 10061
socket.getaddrinfo = refused
sys.path.insert(0, os.getcwd())
import webui
import f_local

app, client = webui.app, webui.app.test_client()
local = {"Host": "127.0.0.1:5202"}
page = {"Host": "127.0.0.1:5202", "Origin": "https://pages.example"}
blind = {"Host": "127.0.0.1:5202", "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image"}
prefetch = {"Host": "127.0.0.1:5202", "Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document",
            "Sec-Purpose": "prefetch"}
typed = {"Host": "127.0.0.1:5202", "Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
eio = webui.socketio.server.eio
result = {"guard": type(app.wsgi_app).__module__ + "." + type(app.wsgi_app).__name__,
          "policy": getattr(eio.cors_allowed_origins, "__name__", repr(eio.cors_allowed_origins)),
          "credentials": eio.cors_credentials, "transports": eio.transports,
          "rules": sorted({rule.rule for rule in app.url_map.iter_rules()}), "with_origin": {}, "rebinding": {}, "blind": {},
          "prefetch": {}, "typed": {}, "peer": {}, "deleted": {}}
for rule in app.url_map.iter_rules():
    path = re.sub(r"<[^>]+>", "x", rule.rule)
    for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
        for content in ("text/plain", "application/json"):
            response = client.open(path, method=method, data="{}", content_type=content, headers=page)
            result["with_origin"][f"{method} {path} {content}"] = [response.status_code, (response.get_json(silent=True) or {}).get("error", ""),
                                                                    response.headers.get("Access-Control-Allow-Origin")]
        response = client.open(path, method=method, data="{}", content_type="application/json",
                               headers={"Host": "other.example:5202"})
        result["rebinding"][f"{method} {path}"] = response.status_code
        result["blind"][f"{method} {path}"] = client.open(path, method=method, headers=blind).status_code
        result["prefetch"][f"{method} {path}"] = client.open(path, method=method, headers=prefetch).status_code
        if path != "/":
            result["typed"][f"{method} {path}"] = client.open(path, method=method, headers=typed).status_code
        result["peer"][f"{method} {path}"] = client.open(path, method=method, data="{}", content_type="application/json",
                                                         headers=local, environ_base={"REMOTE_ADDR": "192.168.1.50"}).status_code
for path in ("/api/think", "/api/relationship_stage", "/api/surface_model", "/api/deep_model", "/api/thinking_model",
             "/api/reload", "/api/template"):
    result["deleted"][path] = [client.get(path, headers=local).status_code,
                               client.post(path, data="{}", content_type="text/plain", headers=local).status_code]
health = client.get("/api/evo/health", headers=local)
result["health"] = [health.status_code, health.get_json(), health.headers.get("Access-Control-Allow-Origin")]
result["polling"] = {}
for query in ("EIO=4&transport=polling", "EIO=4&transport=polling&j=0"):     # not served, not even to a program
    handshake = client.get("/socket.io/?" + query, headers=local)
    result["polling"][query] = [handshake.status_code, handshake.get_data(as_text=True)[:20],
                                sorted(k for k in handshake.headers.keys() if k.lower().startswith("access-control-"))]
result["handshake_page"] = client.get("/socket.io/?EIO=4&transport=websocket", headers=page).status_code
result["typed_root"] = client.get("/", headers=typed).status_code
print("RESULT " + json.dumps(result))
sys.stdout.flush()
os._exit(0)
'''

# never copied into the scratch brain: secrets and private runtime data of a real install (.gitignore)
PRIVATE = shutil.ignore_patterns("__pycache__", ".env*", "*.env", "memories", "memory_f", "*.bak", "tools.json",
                                 "messengers.json", "seed.json", "ollama.json", "openai_compat.json", "voice_map.json")


def test_the_brain_itself_is_wired_this_way(tmp_path):
    shutil.copytree(ROOT / "brain", tmp_path / "brain", ignore=PRIVATE)
    shutil.copytree(ROOT / "config", tmp_path / "config", ignore=PRIVATE)
    env = {key: value for key, value in os.environ.items()
           if not re.search(r"(API_KEY|_KEY|_TOKEN|_SECRET)$", key, re.I) and not key.startswith(("HANE_", "AMIKA_"))}
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    done = subprocess.run([sys.executable, "-B", "-c", BRAIN_CHECK], cwd=tmp_path / "brain", env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    lines = [line for line in done.stdout.splitlines() if line.startswith("RESULT ")]
    assert lines, done.stdout[-2000:] + done.stderr[-4000:]
    result = json.loads(lines[-1][len("RESULT "):])

    assert result["guard"] == "f_local.LocalOnly"              # outermost, after Build F installed its routes
    assert result["policy"] == "refuse_any_origin" and result["credentials"] is False
    assert any(path.startswith("/api/build_f/") for path in result["rules"]) and "/socket.io" not in result["rules"]
    # every route, whatever it is and however it is asked, refuses a page and a name that is not this PC's
    assert len(result["with_origin"]) > 40
    for request, (status, error, allow_origin) in result["with_origin"].items():
        assert status == 400 and "Origin header" in error and allow_origin is None, request
    assert result["rebinding"] and set(result["rebinding"].values()) == {400}, result["rebinding"]
    # and a page's image or link, which carries no Origin (the probes behind some GET routes never run for one)
    assert any(request.startswith("GET /api/build_f/") for request in result["blind"])
    assert set(result["blind"].values()) == {400}, result["blind"]
    # another site's prefetch of any route, any route but / typed in, and a caller on another machine
    assert "GET /" in result["prefetch"] and set(result["prefetch"].values()) == {400}, result["prefetch"]
    assert "GET /" not in result["typed"] and set(result["typed"].values()) == {400}, result["typed"]
    assert set(result["peer"].values()) == {400}, result["peer"]
    assert result["typed_root"] == 302                         # the brain's address typed in still leads to her page
    # the old console's routes are gone
    assert not {"/api/think", "/api/relationship_stage", "/api/surface_model", "/api/deep_model", "/api/thinking_model",
                "/api/reload", "/api/template"} & set(result["rules"])
    for path, statuses in result["deleted"].items():
        assert statuses == [404, 404], path
    # her own programs are still served, Socket.IO over WebSocket only, and nothing answers with CORS
    # and the health answer says it keeps audiences apart (the messengers open a public channel only then)
    assert result["health"] == [200, {"app": "OpenAmika", "component": "brain", "status": "ok",
                                      "features": ["origin"]}, None]
    assert result["transports"] == ["websocket"]
    for query, (status, body, cors) in result["polling"].items():
        assert status == 400 and not body.startswith(("0{", "___eio")) and cors == [], query
    assert result["handshake_page"] == 400
