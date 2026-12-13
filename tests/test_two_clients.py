"""Two clients on one brain: the stage (the speech gateway, speech/api.py) and the messengers service
(messengers/service.py) talk to the same brain at once, and neither may disturb the other's turn.

The brain runs for real (brain/webui.py with the whole Build F layer: f_bridge, f_reset, f_controls), imported in a
separate interpreter from a scratch copy of brain/ and config/ (importing it writes her memory files), with every
outgoing connection refused but its own port and the model stream replaced by a stand-in. The stand-in records how
each prompt was built and can hold a stream at a named gate until the test opens it, so a turn is "still being
written" exactly as long as a test needs. Three Socket.IO clients connect over a real 127.0.0.1 socket: the stage
(sends messages without `channel`, protects after her first words), the messengers (sends `channel` and an
`origin`), and a control client that drives the stand-in.

What is checked (brain/PROTOCOL.md section 1): a message from the messengers that finds an unprotected turn of
the stage gets `busy` and creates nothing; a message from the stage still prunes as before; `protect` protects the
caller's own latest turn; the scene, the voice note and the chat rule of a turn are those of that turn; a public
turn leaves his reply language, his last client, the silence clock and the repeat hold alone.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("flask_socketio")
socketio = pytest.importorskip("socketio")
pytest.importorskip("websocket")

ROOT = Path(__file__).resolve().parents[1]
EVENTS = ("begin", "surface_chunk", "surface_done", "deep_chunk", "deep_done", "end", "error", "dropped", "busy")
WAIT_S = 30

PUBLIC = {"platform": "discord", "audience": "public:discord:555",
          "speaker": {"id": "9001", "name": "Lurker", "owner": False}}
SAY = "status: ok\ntone: casual_neutral\nmode: say\nreply: "
SAY_THINK = "status: ok\ntone: casual_neutral\nmode: say+think\nreply: "

# Run inside the scratch copy of brain/ (its working directory). argv[1]: where to write the port.
HARNESS = r'''
import errno, json, os, socket, sys, threading

PORT_FILE = sys.argv[1]
ALLOWED = set()
_tl = threading.local()
_connect, _connect_ex, _getaddrinfo, _socketpair = (socket.socket.connect, socket.socket.connect_ex,
                                                     socket.getaddrinfo, socket.socketpair)


def _ok(address):
    if getattr(_tl, "pair", False):
        return True                 # socket.socketpair on Windows connects to a listener of its own
    try:
        host, port = address[0], int(address[1])
    except Exception:
        return False
    return host in ("127.0.0.1", "::1", "localhost") and port in ALLOWED


def connect(self, address):
    if not _ok(address):
        raise ConnectionRefusedError(f"two-clients harness: no connection to {address!r}")
    return _connect(self, address)


def connect_ex(self, address):
    # a refused connection's own number on this system: 10061 (WSAECONNREFUSED) on Windows, 111 on Linux
    return _connect_ex(self, address) if _ok(address) else errno.ECONNREFUSED


def getaddrinfo(host, *args, **kwargs):
    if host not in ("127.0.0.1", "localhost", "::1", None):
        raise socket.gaierror(f"two-clients harness: no name lookup for {host!r}")
    return _getaddrinfo(host, *args, **kwargs)


def socketpair(*args, **kwargs):
    _tl.pair = True
    try:
        return _socketpair(*args, **kwargs)
    finally:
        _tl.pair = False


socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo, socket.socketpair = (
    connect, connect_ex, getaddrinfo, socketpair)
sys.path.insert(0, os.getcwd())
import webui                                    # noqa: E402
import f_tools                                  # noqa: E402  (installed by webui's f_bridge)

LOCK = threading.Lock()
PLANS, GATES, CALLS, CONTROL = {}, {}, [], {"sid": None}
DEFAULT = {"surface": [["text", "status: ok\ntone: casual_neutral\nmode: say\nreply: 嗯。"]],
           "deep": [["text", '[casual_gentle]"好呀。"\n我心想：嗯。']],
           "reflection": [["text", "通道: 提示\n[指导方式] 提示\n[指导内容]\n<提示>（无）</提示>\n[分析] 无"]]}


def gate(name):
    with LOCK:
        return GATES.setdefault(name, threading.Event())


def flags(parts):
    system = parts.get("system", "")
    scenes = webui._load_scenes()["deep"]      # the scenes of the audience of the turn being built

    def shown(table):
        return any(v in system for k, v in (table or {}).items() if not k.startswith("_") and isinstance(v, str))
    return {"text_scene": shown(scenes.get("text_scene")), "home_scene": shown(scenes.get("current_scene")),
            "room_scene": webui.ROOM_SCENE in system,
            "chat_rule": webui.CHAT_SPEECH_RULE in system, "voice_note": webui.VOICE_REPLY_NOTE in system}


def stream(parts, *args, **kwargs):
    record = {"sid": parts.get("conv_id"), "phase": parts.get("_f_phase") or "?", "turn": parts.get("_f_turn_id"),
              **flags(parts)}
    with LOCK:
        CALLS.append(record)
        plan = list(PLANS.get((record["sid"], record["phase"])) or DEFAULT.get(record["phase"]) or [["text", "嗯"]])
    if CONTROL["sid"]:
        webui.socketio.emit("_harness_call", record, to=CONTROL["sid"])

    def chunks():
        for kind, value in plan:
            if kind == "gate":
                gate(value).wait(60)
            else:
                yield value
    return chunks()


webui._pick_stream = stream


def history():
    with webui._hist_lock:
        return [{"turn_id": t.get("turn_id"), "protected": bool(t.get("protected")),
                 "audience": webui.f_origin.audience(t), "reply_lang": t.get("reply_lang"),
                 "reply_lang_reason": t.get("reply_lang_reason")}
                for t in webui.CONVERSATION_HISTORY]


@webui.socketio.on("_harness_reset")
def reset(data):
    with LOCK:
        for event in GATES.values():
            event.set()
        GATES.clear()
        PLANS.clear()
        CALLS.clear()
    with webui._ws_active_lock:
        busy = list(webui._ws_active)
    if busy:
        return {"ok": False, "active": busy}
    with webui._hist_lock:
        webui.CONVERSATION_HISTORY.clear()
    for name in ("_TURN_CLIENTS", "_CLIENT_CHANNEL", "_voice_pending"):
        table = getattr(webui, name, None)
        if isinstance(table, dict):
            table.clear()
    f_tools._RELAY_QUEUE.clear()
    f_tools._DELIVERIES.clear()
    CONTROL["sid"] = webui.request.sid
    webui._LAST_SID = data.get("last_sid")
    webui._idle_held = bool(data.get("idle_held"))
    webui._mark_activity()
    # the silence clock as if he had been quiet for a while: a restart of it shows however coarse the clock is
    webui._last_activity_ts -= 600
    return {"ok": True}


@webui.socketio.on("_harness_set")
def set_limits(data):
    # a test's own value of one of the brain's time limits (PROTECT_GRACE_S, VOICE_PROTECT_MAX_S): no test waits one out
    before = {name: getattr(webui, name) for name in data}
    for name, value in data.items():
        setattr(webui, name, value)
    return before


@webui.socketio.on("_harness_plan")
def plan(data):
    with LOCK:
        PLANS[(data["sid"], data["phase"])] = data["plan"]
    return {"ok": True}


@webui.socketio.on("_harness_open")
def open_gate(data):
    gate(data["gate"]).set()
    return {"ok": True}


@webui.socketio.on("_harness_calls")
def calls(_data=None):
    with LOCK:
        return list(CALLS)


@webui.socketio.on("_harness_state")
def state(_data=None):
    with webui._ws_active_lock:
        active = list(webui._ws_active)
    return {"last_sid": webui._LAST_SID, "idle_held": webui._idle_held, "last_activity": webui._last_activity_ts,
            "active": active, "history": history(), "voice_pending": sorted(webui._voice_pending)}


@webui.socketio.on("_harness_idle_due")
def idle_due(_data=None):
    # what the silence watch asks every few seconds (its thread is not started here)
    return {"due": bool(webui._idle_check_and_arm())}


@webui.socketio.on("_harness_reflect")
def reflect(_data=None):
    # what the silence watch does when the silence is due, waited for here: the reflection, then maybe her line
    entry = webui.run_thinking_once(deep_request=webui._idle_deep_request(webui.IDLE_TRIGGER_SECONDS))
    return {"open_turn_id": (entry or {}).get("open_turn_id")}


def relays():
    return {"queued": len(f_tools._RELAY_QUEUE), "started": [d["turn_id"] for d in f_tools._DELIVERIES]}


@webui.socketio.on("_harness_relay")
def relay(data):
    f_tools._relay(data["note"])                # a helper's result for her to tell him
    return relays()


@webui.socketio.on("_harness_drain")
def drain(_data=None):
    f_tools._drain_relays()                     # the tools poll's next tick
    return relays()


from werkzeug.serving import make_server        # noqa: E402

server = make_server("127.0.0.1", 0, webui.app, threaded=True)
ALLOWED.add(server.server_port)
with open(PORT_FILE + ".tmp", "w", encoding="utf-8") as handle:
    handle.write(str(server.server_port))
os.replace(PORT_FILE + ".tmp", PORT_FILE)
print(f"two-clients harness: brain on 127.0.0.1:{server.server_port}", flush=True)
server.serve_forever()
'''

# never copied into the scratch brain: secrets and private runtime data of a real install (.gitignore)
PRIVATE = shutil.ignore_patterns("__pycache__", ".env*", "*.env", "memories", "memory_f", "*.bak", "tools.json",
                                 "messengers.json", "seed.json", "ollama.json", "openai_compat.json", "voice_map.json")


class Client:
    """A Socket.IO client of the brain that keeps every event it gets."""

    def __init__(self, url, extra_events=()):
        # websocket-client sends an Origin header unless told not to, and the brain refuses one (f_local.py)
        self.sio = socketio.Client(reconnection=False, websocket_extra_options={"suppress_origin": True})
        self.events = []
        self.changed = threading.Condition()
        for name in EVENTS + tuple(extra_events):
            self.sio.on(name, self._keeper(name))
        self.sio.connect(url, transports=["websocket"], wait_timeout=WAIT_S)
        self.sid = self.sio.get_sid()

    def _keeper(self, name):
        def keep(data=None):
            with self.changed:
                self.events.append((name, dict(data or {})))
                self.changed.notify_all()
        return keep

    def clear(self):
        with self.changed:
            self.events.clear()

    def of(self, turn_id):
        with self.changed:
            return [name for name, data in self.events if data.get("turn_id") == turn_id]

    def wait_for(self, check, what):
        deadline = time.monotonic() + WAIT_S
        with self.changed:
            while not check(self.events):
                left = deadline - time.monotonic()
                assert left > 0, f"no {what} within {WAIT_S} s; got {self.events}"
                self.changed.wait(left)

    def wait(self, name, turn_id):
        self.wait_for(lambda events: any(n == name and d.get("turn_id") == turn_id for n, d in events),
                      f"{name} for {turn_id}")

    def call(self, name, data=None):
        return self.sio.call(name, data if data is not None else {}, timeout=WAIT_S)

    def close(self):
        self.sio.disconnect()


class Stage(Client):
    def say(self, text, turn_id):
        # speech/api.py HaneClient.send_message: no channel, no origin
        self.sio.emit("message", {"text": text, "turn_id": turn_id, "context": ""})


class Messengers(Client):
    def send(self, text, turn_id, origin=PUBLIC, channel="discord"):
        # messengers/service.py BrainLink.send
        data = {"text": text, "turn_id": turn_id, "context": "", "channel": channel}
        if origin:
            data["origin"] = origin
        self.sio.emit("message", data)


class Control(Client):
    def __init__(self, url):
        super().__init__(url, extra_events=("_harness_call",))

    def wait_call(self, sid, phase):
        self.wait_for(lambda events: any(n == "_harness_call" and d.get("sid") == sid and d.get("phase") == phase
                                         for n, d in events), f"a {phase} stream for {sid}")

    def plan(self, client, phase, *steps):
        self.call("_harness_plan", {"sid": client.sid, "phase": phase, "plan": [list(step) for step in steps]})

    def open(self, name):
        self.call("_harness_open", {"gate": name})

    def state(self):
        return self.call("_harness_state")

    def history(self):
        return self.state()["history"]

    def calls(self, client, phase):
        return [c for c in self.call("_harness_calls") if c["sid"] == client.sid and c["phase"] == phase]


@pytest.fixture(scope="module")
def brain(tmp_path_factory):
    work = tmp_path_factory.mktemp("two_clients")
    shutil.copytree(ROOT / "brain", work / "app" / "brain", ignore=PRIVATE)
    shutil.copytree(ROOT / "config", work / "app" / "config", ignore=PRIVATE)
    (work / "harness").mkdir()
    script = work / "harness" / "two_clients_harness.py"
    script.write_text(HARNESS, encoding="utf-8")
    port_file = work / "port.txt"
    env = {key: value for key, value in os.environ.items()
           if not re.search(r"(API_KEY|_KEY|_TOKEN|_SECRET)$", key, re.I) and not key.startswith(("HANE_", "AMIKA_"))}
    # unbuffered: a test reads what her console said while the brain runs (brain.log)
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    log = open(work / "brain.log", "w", encoding="utf-8")
    process = subprocess.Popen([sys.executable, "-B", str(script), str(port_file)], cwd=work / "app" / "brain",
                               env=env, stdout=log, stderr=subprocess.STDOUT)
    clients = []
    try:
        deadline = time.monotonic() + 180
        while not port_file.exists():
            assert process.poll() is None, (work / "brain.log").read_text(encoding="utf-8", errors="replace")[-4000:]
            assert time.monotonic() < deadline, "the brain did not start"
            threading.Event().wait(0.1)        # the subprocess writes the file once it serves
        url = f"http://127.0.0.1:{port_file.read_text(encoding='utf-8').strip()}"
        control = Control(url)
        clients.append(control)
        messengers = Messengers(url)
        clients.append(messengers)
        stage = Stage(url)
        clients.append(stage)
        yield {"control": control, "stage": stage, "messengers": messengers, "log": work / "brain.log"}
    finally:
        for client in clients:
            try:
                client.close()
            except Exception:
                pass
        process.kill()
        process.wait(30)
        log.close()


@pytest.fixture
def two(brain):
    """A brain with an empty history whose last client is the stage, and clients with no events."""
    control, stage = brain["control"], brain["stage"]
    deadline = time.monotonic() + WAIT_S
    while not control.call("_harness_reset", {"last_sid": stage.sid})["ok"]:
        assert time.monotonic() < deadline, "a turn of the previous test is still running"
        threading.Event().wait(0.05)
    for client in (control, stage, brain["messengers"]):
        client.clear()
    return brain


def test_a_message_from_the_messengers_waits_while_his_stage_turn_has_not_started_to_speak(two):
    control, stage, messengers = two["control"], two["stage"], two["messengers"]
    control.plan(stage, "surface", ("gate", "stage"), ("text", SAY + "嗯？怎么啦？"))
    stage.say("今天好累啊", "stage-1")
    control.wait_call(stage.sid, "surface")            # her quick line is being written: no voice yet, unprotected
    messengers.send("[Discord #lobby: Lurker (@lurker)] @Amika 你好", "msg-public")
    messengers.wait("busy", "msg-public")
    messengers.send("[Discord DM: Sam (@sam)] 在吗", "msg-his-dm", origin=None)   # his own DM waits as well
    messengers.wait("busy", "msg-his-dm")
    control.open("stage")
    stage.wait("end", "stage-1")
    assert "dropped" not in stage.of("stage-1")
    assert messengers.of("msg-public") == ["busy"] and messengers.of("msg-his-dm") == ["busy"]
    assert [t["turn_id"] for t in control.history()] == ["stage-1"]


def test_a_stage_turn_whose_voice_has_not_played_holds_a_message_back_past_the_protect_grace(two):
    """A slow voice (Setup lets her first words take up to 60 s): the stage protects its turn at her first words, which
    can come long after its text ended. While its voice has not played, the turn holds a message from a text channel
    back for VOICE_PROTECT_MAX_S after it ended, not only for PROTECT_GRACE_S; past that (a page closed while she
    spoke) it holds nothing back. Here PROTECT_GRACE_S is 0, as if its ten seconds were over."""
    control, stage, messengers = two["control"], two["stage"], two["messengers"]
    before = control.call("_harness_set", {"PROTECT_GRACE_S": 0})
    try:
        stage.say("今天好累啊", "stage-slow")
        stage.wait("end", "stage-slow")
        settled(control)
        assert control.state()["voice_pending"] == ["stage-slow"]
        messengers.send("[Discord #lobby: Lurker (@lurker)] @Amika 你好", "msg-slow")
        messengers.wait("busy", "msg-slow")
        assert [t["turn_id"] for t in control.history()] == ["stage-slow"]
        before.update(control.call("_harness_set", {"VOICE_PROTECT_MAX_S": 0}))      # as if the 65 s were over
        messengers.send("[Discord #lobby: Lurker (@lurker)] @Amika 你好", "msg-late")
        messengers.wait("end", "msg-late")
        settled(control)
        assert [t["turn_id"] for t in control.history()] == ["msg-late"]
    finally:
        control.call("_harness_set", before)


def test_a_message_sent_again_while_it_waits_is_said_once_on_her_console(two):
    """The messengers send a message answered busy again under the same turn id, at growing gaps, for as long as it
    may wait: the brain answers busy each time and prints its console line for the first time only."""
    control, stage, messengers = two["control"], two["stage"], two["messengers"]
    waits = "[Hane] a message from a text channel waits: "
    said = lambda: two["log"].read_text(encoding="utf-8", errors="replace").count(waits)
    before = said()
    control.plan(stage, "surface", ("gate", "stage"), ("text", SAY + "嗯？"))
    stage.say("等一下", "stage-busy")
    control.wait_call(stage.sid, "surface")
    for n in range(1, 4):
        messengers.send("[Discord #lobby: Lurker (@lurker)] @Amika 在吗", "msg-again")
        messengers.wait_for(lambda events, n=n: [e for e, d in events if d.get("turn_id") == "msg-again"] == ["busy"] * n,
                            f"busy number {n}")
    messengers.send("[Discord #lobby: Lurker (@lurker)] @Amika 还有我", "msg-other")       # another message: said again
    messengers.wait("busy", "msg-other")
    assert said() - before == 2
    control.open("stage")
    stage.wait("end", "stage-busy")


def test_a_message_from_the_stage_still_drops_an_unprotected_messenger_turn(two):
    control, stage, messengers = two["control"], two["stage"], two["messengers"]
    control.plan(messengers, "surface", ("gate", "room"), ("text", SAY + "嗨"))
    messengers.send("[Discord #lobby: Lurker (@lurker)] @Amika 你好", "msg-first")
    control.wait_call(messengers.sid, "surface")
    control.plan(stage, "surface", ("gate", "stage"), ("text", SAY + "我在呢。"))
    stage.say("你在干嘛呢", "stage-2")
    messengers.wait("dropped", "msg-first")            # he is speaking: her turn in the room is given up
    # what the messengers do next: the turn behind it goes to the brain at once, while his turn is unprotected
    messengers.send("[Telegram: Sam] 晚上好", "msg-next", origin=None, channel="telegram")
    messengers.wait("busy", "msg-next")
    control.open("stage")
    stage.wait("end", "stage-2")
    control.open("room")
    assert "dropped" not in stage.of("stage-2")
    assert [t["turn_id"] for t in control.history()] == ["stage-2"]


def test_his_turn_keeps_its_home_scene_and_voice_note_while_a_public_turn_is_answered(two):
    control, stage, messengers = two["control"], two["stage"], two["messengers"]
    control.plan(stage, "surface", ("text", SAY_THINK + "嗯，我在听。"), ("gate", "stage"))
    control.plan(messengers, "surface", ("text", SAY_THINK + "你好呀"))
    stage.say("我今天有点难过", "stage-3")
    stage.wait("surface_chunk", "stage-3")
    assert stage.call("protect") == {"ok": True}       # her first words are playing
    messengers.send("[Discord #lobby: Guest (@guest)] @Amika 在吗", "msg-room")
    messengers.wait("end", "msg-room")
    control.open("stage")                              # his deep prompt is built only now, after the room's turn
    stage.wait("end", "stage-3")
    his = control.calls(stage, "deep")
    room = control.calls(messengers, "deep")
    assert len(his) == 1 and len(room) == 1
    scene = ("home_scene", "text_scene", "room_scene", "voice_note", "chat_rule")
    assert tuple(his[0][k] for k in scene) == (True, False, False, True, False), his[0]
    # a public place gets the one scene that names no time of day (decision D15), and the chat rule
    assert tuple(room[0][k] for k in scene) == (False, False, True, False, True), room[0]
    assert [t["turn_id"] for t in control.history()] == ["stage-3", "msg-room"]


def test_protect_from_the_stage_protects_the_stage_turn_not_the_latest_turn(two):
    control, stage, messengers = two["control"], two["stage"], two["messengers"]
    stage.say("hi", "stage-4")
    stage.wait("end", "stage-4")
    assert stage.call("protect") == {"ok": True}
    control.plan(messengers, "surface", ("gate", "room"), ("text", SAY + "hello"))
    messengers.send("[Discord #lobby: Lurker (@lurker)] hey Amika", "msg-room")
    control.wait_call(messengers.sid, "surface")       # the room's turn is the latest one, and unprotected
    assert stage.call("protect") == {"ok": True}       # a late protect of the stage
    protected = {t["turn_id"]: t["protected"] for t in control.history()}
    assert protected == {"stage-4": True, "msg-room": False}
    control.open("room")
    messengers.wait("end", "msg-room")
    assert messengers.call("protect") == {"ok": True}
    assert all(t["protected"] for t in control.history())


def test_a_public_turn_in_japanese_leaves_his_reply_language_alone(two):
    control, stage, messengers = two["control"], two["stage"], two["messengers"]
    stage.say("Tell me about your day, I really want to hear about it.", "stage-5")
    stage.wait("end", "stage-5")
    stage.call("protect")
    messengers.send("[Discord #lobby: Lurker (@lurker)] こんにちは、今日は何をしていましたか", "msg-room")
    messengers.wait("end", "msg-room")
    messengers.call("protect")
    stage.say("👍", "stage-6")                         # nothing to tell a language by: it is inherited
    stage.wait("end", "stage-6")
    langs = {t["turn_id"]: (t["reply_lang"], t["reply_lang_reason"]) for t in control.history()}
    assert langs == {"stage-5": ("en", "detected"), "msg-room": ("ja", "detected"), "stage-6": ("en", "inherited")}


def test_a_public_message_leaves_his_last_client_the_silence_clock_and_the_repeat_hold_alone(two):
    control, stage, messengers = two["control"], two["stage"], two["messengers"]
    control.call("_harness_reset", {"last_sid": stage.sid, "idle_held": True})
    before = control.state()
    messengers.send("[Discord #lobby: Lurker (@lurker)] @Amika 你好", "msg-room")
    messengers.wait("end", "msg-room")
    after = control.state()
    assert (after["last_sid"], after["last_activity"], after["idle_held"]) == \
        (stage.sid, before["last_activity"], True)
    # his own DM is his conversation: she answers him there now
    messengers.send("[Discord DM: Sam (@sam)] 我出门了", "msg-his-dm", origin=None)
    messengers.wait("end", "msg-his-dm")
    mine = control.state()
    assert mine["last_sid"] == messengers.sid and mine["idle_held"] is False
    assert mine["last_activity"] > before["last_activity"]


def test_a_public_message_does_not_remove_a_turn_of_his_from_the_same_client(two):
    control, messengers = two["control"], two["messengers"]
    control.plan(messengers, "deep", ("gate", "his-note"), ("text", '[casual_gentle]"我在。"'))
    ack = messengers.call("inject", {"text": "（他刚发来一张照片。）", "turn_id": "note-his"})
    assert ack["ok"] is True
    control.wait_call(messengers.sid, "deep")          # a turn of his company on this client, still being written
    messengers.send("[Discord #lobby: Lurker (@lurker)] @Amika 你好", "msg-room")
    messengers.wait("busy", "msg-room")
    control.open("his-note")
    messengers.wait("end", "note-his")
    assert [t["turn_id"] for t in control.history()] == ["note-his"]


SPEAK_FIRST = "通道: 提示 开口\n[指导方式] 提示\n[指导内容]\n<提示>（无）</提示>\n<开口>说点轻松的</开口>\n[分析] 无"


def settled(control):
    """Waits until no turn is being written: a turn's own bookkeeping ends just after its `end` reached the client."""
    deadline = time.monotonic() + WAIT_S
    while control.state()["active"]:
        assert time.monotonic() < deadline, "a turn is still being written"
        threading.Event().wait(0.05)


def test_her_own_lines_wait_while_a_finished_public_turn_has_its_lines_checked(two):
    control, stage, messengers = two["control"], two["stage"], two["messengers"]
    messengers.send("[Discord #lobby: Lurker (@lurker)] @Amika 你好", "msg-checked")
    messengers.wait("end", "msg-checked")      # a checked public place posts it, and protects it, after the check
    settled(control)
    # he has been quiet for minutes, but a line of hers now would remove the room's turn from her history
    assert control.call("_harness_idle_due") == {"due": False}
    control.call("_harness_plan", {"sid": "hane-thinking", "phase": "reflection", "plan": [["text", SPEAK_FIRST]]})
    assert control.call("_harness_reflect") == {"open_turn_id": None}             # "speak first" waits this time
    assert control.call("_harness_relay", {"note": "（他要的东西办好了。）"}) == {"queued": 1, "started": []}
    assert messengers.call("protect") == {"ok": True}                            # the check passed: posted
    assert [t["turn_id"] for t in control.history()] == ["msg-checked"]
    # now she may: the silence is due, her line starts at home, and the helper's result follows it
    assert control.call("_harness_idle_due") == {"due": True}
    control.plan(stage, "deep", ("text", '[casual_gentle]"今天天气不错。"'))
    opened = control.call("_harness_reflect")["open_turn_id"]
    assert opened
    stage.wait("end", opened)
    assert stage.call("protect") == {"ok": True}
    settled(control)
    started = control.call("_harness_drain")
    assert started["queued"] == 0 and len(started["started"]) == 1
    stage.wait("end", started["started"][0])
    assert [t["turn_id"] for t in control.history()] == ["msg-checked", opened, started["started"][0]]
    assert "dropped" not in messengers.of("msg-checked")


def test_the_speech_done_of_a_public_turn_already_removed_leaves_her_voice_at_home_and_his_silence_alone(two):
    control, stage, messengers = two["control"], two["stage"], two["messengers"]
    messengers.send("[Discord #lobby: Lurker (@lurker)] @Amika 你好", "msg-gone")
    messengers.wait("end", "msg-gone")         # its lines are still being checked: no protect yet
    settled(control)
    stage.say("你在干嘛呢", "stage-7")          # he speaks: the room's unprotected turn is removed
    stage.wait("end", "stage-7")
    settled(control)
    assert [t["turn_id"] for t in control.history()] == ["stage-7"]
    before = control.state()
    assert before["voice_pending"] == ["stage-7"]    # her voice at home is still playing
    # the room's lines were posted after all, and the messengers report them as said
    assert messengers.call("speech_done", {"turn_id": "msg-gone"}) == {"ok": True}
    after = control.state()
    assert (after["voice_pending"], after["last_activity"]) == (["stage-7"], before["last_activity"])
