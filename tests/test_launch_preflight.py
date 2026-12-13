"""launch.py pre-flight on a fresh checkout: it must never crash, and it must name what is missing and how to get it,
her voice and her Live2D model above all. Offline: nothing is started and no port of a running stack is touched."""
import ast
import contextlib
import http.server
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("openamika_launch_preflight", ROOT / "launch.py")
launch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launch)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def example_cfg(tmp_path):
    cfg = json.loads((ROOT / "settings.example.json").read_text("utf-8"))
    for holder, key in ((cfg, "brain_python"), (cfg, "speech_python"), (cfg["embedder"], "python"), (cfg["vision"], "python")):
        holder[key] = str(tmp_path / "envs" / "missing" / "python.exe")
    cfg["tts_url"] = f"http://127.0.0.1:{free_port()}"             # never the owner's voice server
    return cfg


@pytest.fixture()
def fresh(tmp_path, monkeypatch):
    """launch.py looking at an empty checkout: no environments, no voice, no models."""
    monkeypatch.setattr(launch, "TTS_ENGINE", tmp_path / "vendor" / "tts-engine")
    monkeypatch.setattr(launch, "AVATAR_MODELS", tmp_path / "avatar" / "models")
    monkeypatch.setattr(launch, "INSTANCE", tmp_path / "logs" / "instance.json")
    monkeypatch.setattr(launch, "listeners", lambda: {})
    monkeypatch.setattr(launch, "bind_state", lambda port, host="127.0.0.1": "")   # never this machine's own ports
    monkeypatch.delenv("HERMES_HOME", raising=False)                    # never this machine's own Hermes home
    monkeypatch.delenv("API_SERVER_KEY", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    monkeypatch.setenv("HOME", str(tmp_path / "Home"))
    return tmp_path


@contextlib.contextmanager
def serve(port, routes):
    """A stand-in on 127.0.0.1:port answering GET <path> with routes[path] (a dict as JSON, a str as text)."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = routes.get(self.path)
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            data = (json.dumps(body) if isinstance(body, dict) else body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def checks(report):
    return {c["name"]: (c["level"], c["detail"]) for c in report.checks}


def services_for(cfg, engine):
    cfg = json.loads(json.dumps(cfg))
    cfg["services"]["tts"]["cwd"] = str(engine)
    cfg["services"]["tts"]["command"][0] = str(engine / ".venv" / "Scripts" / "python.exe")
    return cfg, launch.start_plan(cfg, None)


def test_nothing_installed_is_named_with_its_fix_and_never_crashes(fresh):
    cfg, (services, held, agents) = services_for(example_cfg(fresh), fresh / "vendor" / "tts-engine")
    emb, vis = cfg["embedder"], {**cfg["vision"], "enabled": True}
    report = launch.preflight(cfg, emb, vis, None, None, services, agents, [], deep=True, held_iot=held)
    got = checks(report)
    # the setup as the person runs it on this system: the wrapper that finds Python 3.11 (README, "Install her")
    setup = ("run powershell -ExecutionPolicy Bypass -File scripts\\setup_windows.ps1 " if os.name == "nt" else
             "run ./scripts/setup_linux.sh " if sys.platform == "linux" else "run python3 scripts/setup_core.py ")
    python = "python" if os.name == "nt" else "python3"
    assert got["brain python"][0] == "err" and setup in got["brain python"][1]
    assert got["TTS (voice)"] == ("err", f"her voice server is not installed — run {python} " + str(Path("scripts/setup_tts.py")))
    assert got["her voice"][0] == "err" and "type yes to accept her license" in got["her voice"][1]
    assert got["Live2D model"][0] == "err" and "setup_tts.py" in got["Live2D model"][1]
    assert "embedder check" not in got and "vision check" not in got     # their python rows already say it


def test_a_missing_key_is_a_warning_the_wizard_can_fix(fresh, monkeypatch):
    monkeypatch.setattr(launch, "ROOT", fresh)                           # no brain/.env, default (OpenRouter) roles
    cfg, (services, held, agents) = services_for(example_cfg(fresh), fresh / "vendor" / "tts-engine")
    got = checks(launch.preflight(cfg, None, None, None, None, services, agents, [], held_iot=held))
    assert got["API keys"][0] == "warn" and "wizard" in got["API keys"][1]


def install_voice(engine, clips=2, missing_clip=False):
    voice = engine / "Speakers" / "MekaHime_Amika"
    (voice / "references").mkdir(parents=True)
    (voice / "character.json").write_text(json.dumps({"character_id": "MekaHime_Amika"}), "utf-8")
    for name in ("MekaHime_Amika.ckpt", "MekaHime_Amika.pth"):
        (voice / name).write_bytes(b"w")
    table = {f"tag{i}": {"audio": f"clip{i}.wav"} for i in range(clips)}
    (voice / "references" / "emotions.json").write_text(json.dumps(table), "utf-8")
    for i in range(clips - (1 if missing_clip else 0)):
        (voice / "references" / f"clip{i}.wav").write_bytes(b"RIFF")
    venv = engine / ".venv" / "Scripts"
    venv.mkdir(parents=True)
    (venv / "python.exe").write_bytes(b"")
    gsv = engine / "GPT-SoVITS" / "GPT_SoVITS"
    for rel in ["TTS_infer_pack/TTS.py", *("pretrained_models/" + p for p in launch.TTS_PRETRAINED)]:
        (gsv / rel).parent.mkdir(parents=True, exist_ok=True)
        (gsv / rel).write_bytes(b"x")


def install_model(models, name="Amika", role=None):
    folder = models / name
    folder.mkdir(parents=True)
    (folder / f"{name}V4.model3.json").write_text("{}", "utf-8")
    (folder / "idle1.motion3.json").write_text("{}", "utf-8")
    if role:
        (folder / "banks.json").write_text(json.dumps({"config": {"role": role}}), "utf-8")


def test_installed_voice_and_model_are_green(fresh):
    engine = fresh / "vendor" / "tts-engine"
    install_voice(engine)
    install_model(fresh / "avatar" / "models")
    cfg, (services, held, agents) = services_for(example_cfg(fresh), engine)
    got = checks(launch.preflight(cfg, None, None, None, None, services, agents, [], held_iot=held))
    assert got["TTS (voice)"][0] == "warn" and "will be started" in got["TTS (voice)"][1]
    assert got["her voice"] == ("ok", "MekaHime_Amika · 2/2 emotion clips")
    assert got["Live2D model"] == ("ok", "Amika (AmikaV4.model3.json, 1 motions)")


def test_an_incomplete_voice_server_and_an_agent_only_stage(fresh):
    engine = fresh / "vendor" / "tts-engine"
    install_voice(engine, missing_clip=True)
    (engine / "GPT-SoVITS" / "GPT_SoVITS" / "pretrained_models" / "sv" / "pretrained_eres2netv2w24s4ep4.ckpt").unlink()
    install_model(fresh / "avatar" / "models", "Host", role="agent")         # her helpers' stand-in is not her body
    cfg, (services, held, agents) = services_for(example_cfg(fresh), engine)
    got = checks(launch.preflight(cfg, None, None, None, None, services, agents, [], held_iot=held))
    assert got["TTS (voice)"][0] == "err" and "pretrained models missing" in got["TTS (voice)"][1]
    assert got["her voice"][0] == "warn" and "1/2 emotion clips" in got["her voice"][1]
    assert got["Live2D model"][0] == "err"


def test_a_voice_server_elsewhere_is_not_checked_for_files(fresh):
    cfg = example_cfg(fresh)
    del cfg["services"]["tts"]
    services, held, agents = launch.start_plan(cfg, None)
    got = checks(launch.preflight(cfg, None, None, None, None, services, agents, [], held_iot=held))
    assert got["TTS (voice)"][0] == "warn" and "her voice" not in got


def test_check_on_a_fresh_copy_prints_one_line_per_check_and_a_result(tmp_path):
    """The real command, on a copy of the checkout with settings.json and nothing installed."""
    for rel in ("launch.py", "brain/iot_disclaimer.py", "brain/embed_server.py", "config/build_f.json",
                "config/llm_roles.json", "config/word_replace.json"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, tmp_path / rel)
    cfg = example_cfg(tmp_path)
    for key, holder in (("brain_port", cfg), ("chat_port", cfg)):
        holder[key] = free_port()
    cfg["embedder"]["port"] = free_port()
    cfg["vision"]["port"] = free_port()
    cfg["messengers_port"] = free_port()
    (tmp_path / "settings.json").write_text(json.dumps(cfg), "utf-8")
    p = subprocess.run([sys.executable, "-B", "-X", "utf8", str(tmp_path / "launch.py"), "--check"], cwd=tmp_path,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
    out = p.stdout
    assert p.returncode == 1, out + p.stderr
    assert "could not start" not in out + p.stderr
    assert "  !! brain python" in out and "  !! her voice" in out and "  !! Live2D model" in out
    assert "  -- API keys" in out
    assert out.rstrip().endswith("result: fix the !! lines above (-- lines are informational)")
    assert (tmp_path / "logs" / "preflight.json").is_file()


def test_her_roles_on_ollama_need_it_running_with_their_models_pulled(fresh, monkeypatch):
    monkeypatch.setattr(launch, "ROOT", fresh)
    (fresh / "config").mkdir()
    picks = {role: f"{role}:ollama:gemma3:27b" for role in ("surface", "deep", "reflection")}
    picks["memory_write"] = "memory_write:ollama:qwen3:8b"
    (fresh / "config" / "llm_roles.json").write_text(json.dumps({"selections": picks}), "utf-8")
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    (fresh / "config" / "ollama.json").write_text(json.dumps({"base_url": base}), "utf-8")
    cfg, (services, held, agents) = services_for(example_cfg(fresh), fresh / "vendor" / "tts-engine")

    def run():
        return checks(launch.preflight(cfg, None, None, None, None, services, agents, [], held_iot=held))

    got = run()
    assert got["API keys"][0] == "ok"                                     # no key needed ...
    assert got["Ollama"][0] == "err" and f"not answering at {base} — start Ollama" in got["Ollama"][1]   # ... but Ollama
    with serve(port, {"/api/version": {"version": "0.12.6"}, "/api/tags": {"models": [{"name": "gemma3:27b"}]}}):
        got = run()
    assert got["Ollama"] == ("ok", f"0.12.6 at {base}")
    assert got["Ollama model gemma3:27b"] == ("ok", "pulled · surface, deep, reflection")
    assert got["Ollama model qwen3:8b"] == ("err", "not pulled — ollama pull qwen3:8b (memory_write runs on it)")


def test_no_ollama_rows_while_her_roles_run_on_openrouter(fresh):
    cfg, (services, held, agents) = services_for(example_cfg(fresh), fresh / "vendor" / "tts-engine")
    got = checks(launch.preflight(cfg, None, None, None, None, services, agents, [], held_iot=held))
    assert not [name for name in got if name.startswith("Ollama")]


def test_a_voice_server_without_her_voice_on_her_port_is_a_problem(fresh):
    port = free_port()
    cfg = example_cfg(fresh)
    cfg["tts_url"] = f"http://127.0.0.1:{port}"
    cfg, (services, held, agents) = services_for(cfg, fresh / "vendor" / "tts-engine")

    def run():
        return checks(launch.preflight(cfg, None, None, None, None, services, agents, [], held_iot=held))

    sakura = {"/ping": "ok", "/api/characters": {"characters": {"MekaHime_Sakura": {}}, "current": "MekaHime_Sakura"}}
    with serve(port, sakura):                                         # another voice server answers on her port
        level, detail = run()["TTS (voice)"]
    assert level == "err" and f"port {port} answers but has no voice MekaHime_Amika" in detail and "OpenSakura" in detail
    with serve(port, {"/ping": "ok"}):                                # not a voice server OpenAmika can use at all
        assert run()["TTS (voice)"][0] == "err"
    with serve(port, {"/ping": "ok", "/api/characters": {"characters": {"MekaHime_Amika": {}}}}):
        assert run()["TTS (voice)"] == ("ok", f"http://127.0.0.1:{port} answers · voice MekaHime_Amika")


def test_ports_held_by_this_openamika_are_fine_and_others_are_named(fresh, monkeypatch):
    cfg = example_cfg(fresh)
    monkeypatch.setattr(launch, "listeners", lambda: {cfg["brain_port"]: 101, cfg["chat_port"]: 202, 5215: 303})
    script = str(launch.ROOT / "brain" / "webui.py")
    procs = [{"pid": 101, "ppid": 1, "name": "python.exe", "exe": "python.exe",
              "cmd": f'python.exe -u "{script}"', "argv": ["python.exe", "-u", script]},    # this folder's brain
             {"pid": 202, "ppid": 1, "name": "python.exe", "exe": "python.exe",
              "cmd": "python.exe -u D:\\Other\\OpenAmika\\speech\\api.py"},                 # another checkout
             {"pid": 303, "ppid": 1, "name": "python.exe", "exe": "", "cmd": ""}]         # an administrator window
    got = checks(launch.preflight(cfg, None, None, None, None, [], [], procs))
    assert got["brain port"] == ("ok", f"{cfg['brain_port']} held by this OpenAmika (running)")
    assert got["web/speech port"][0] == "err" and "in use by pid 202" in got["web/speech port"][1]
    reason = "administrator" if os.name == "nt" else "in use by pid 303"
    assert got["messengers port"][0] == "err" and reason in got["messengers port"][1]


def test_the_messengers_port_comes_from_settings(fresh):
    cfg = example_cfg(fresh)
    assert launch.messengers_port(cfg) == 5215
    cfg["messengers_port"] = 5299
    cores = {s.name: s for s in launch.core_services(cfg, None, None)}
    assert cores["messengers"].health == "http://127.0.0.1:5299/health"
    assert cores["messengers"].env["AMIKA_MESSENGERS_PORT"] == "5299"
    assert cores["speech"].env["AMIKA_MESSENGERS_URL"] == "http://127.0.0.1:5299"


def test_her_clock_without_a_time_zone_database_is_a_problem(fresh, monkeypatch):
    monkeypatch.setattr(launch, "ROOT", fresh)
    (fresh / "config").mkdir()
    (fresh / "config" / "build_f.json").write_text(json.dumps({"timezone": "America/Los_Angeles"}), "utf-8")

    def no_database(key):                        # a python.org Python on Windows without the tzdata package
        raise KeyError(f"No time zone found with key {key}")

    level, detail = launch.her_clock(no_database)
    assert level == "err" and "tzdata" in detail and "brain cannot start" in detail
    tokyo = []

    def only_tokyo(key):                         # the database is there; the name is not a zone
        if key != "Asia/Tokyo":
            raise KeyError(f"No time zone found with key {key}")
        tokyo.append(key)
        return launch.datetime.now().astimezone().tzinfo

    (fresh / "config" / "build_f.json").write_text(json.dumps({"timezone": "Mars/Base"}), "utf-8")
    level, detail = launch.her_clock(only_tokyo)
    assert level == "warn" and "'Mars/Base'" in detail and "falls back to Asia/Tokyo" in detail and tokyo


# ── her helpers: the agents' start commands, Hermes's key, the paper doll ──

def tools_with(name, entry, enabled=True):
    return {"enabled": enabled, "mcpServers": {name: {"command": "python", "cwd": "../servers/openamika-agents",
                                                       "enabled": True, "kind": "agent", **entry}}}


def test_agent_start_commands_keep_quoted_paths_expand_variables_and_resolve_from_this_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("OA_TEST_APPDATA", str(tmp_path / "App Data"))
    port = free_port()
    spaced = launch.agent_services(tools_with("hermes", {"autostart": f'"{tmp_path / "My Apps" / "hermes.exe"}" gateway',
                                                         "env": {"HERMES_URL": f"http://127.0.0.1:{port}"}}))[0]
    assert spaced.cmd == [str(tmp_path / "My Apps" / "hermes.exe"), "gateway"]            # one path, spaces and all
    assert spaced.health == f"http://127.0.0.1:{port}/health" and spaced.log.name == "agent-hermes.log"
    var = launch.agent_services(tools_with("hermes", {"autostart": {
        "command": "%OA_TEST_APPDATA%/hermes/bin/hermes.exe", "args": ["gateway"], "cwd": "%OA_TEST_APPDATA%/hermes"}}))[0]
    assert var.cmd[0] == str(tmp_path / "App Data") + "/hermes/bin/hermes.exe"
    assert var.cwd == str(tmp_path / "App Data") + "/hermes"
    rel = launch.agent_services(tools_with("muse", {
        "args": ["-m", "openamika_agents", "nanomuse"], "env": {"NANOMUSE_URL": f"http://127.0.0.1:{port}"},
        "autostart": {"command": "Nanomuse/venv/Scripts/nanomuse.exe", "args": ["serve"], "cwd": "Nanomuse/data"}}))[0]
    assert rel.cmd == [str(launch.ROOT / "Nanomuse/venv/Scripts/nanomuse.exe"), "serve"]
    assert rel.cwd == str(launch.ROOT / "Nanomuse/data")
    assert rel.health == f"http://127.0.0.1:{port}/api/health"           # named "muse", but it runs the nanomuse bridge
    bare = launch.agent_services(tools_with("hermes", {"autostart": "hermes gateway"}))[0]
    assert bare.cmd == ["hermes", "gateway"]                              # a bare name is left to the PATH


def hermes_home_with(path, key):
    path.mkdir(parents=True, exist_ok=True)
    (path / ".env").write_text("# Hermes\nAPI_SERVER_ENABLED=true\n" + (f"API_SERVER_KEY={key}\n" if key is not None else ""),
                               "utf-8")
    return path


def test_hermes_key_is_checked_in_the_hermes_home_and_never_shown(fresh, monkeypatch):
    home = fresh / "hermes"
    good = "0123456789abcdef0123456789abcdef"
    port = free_port()

    def got(key, ours, autostart=None):
        hermes_home_with(home, key)
        entry = {"env": {"HERMES_URL": f"http://127.0.0.1:{port}", "HERMES_API_KEY": ours},
                 "autostart": autostart or {"command": str(home / "bin" / "hermes.exe"), "args": ["gateway"], "cwd": str(home)}}
        tools = tools_with("hermes", entry)
        cfg, (services, held, agents) = services_for(example_cfg(fresh), fresh / "vendor" / "tts-engine")
        agents = launch.agent_services(tools)
        report = checks(launch.preflight(cfg, None, None, tools, None, services, agents, [], held_iot=held))
        assert good not in json.dumps(report)                            # the key itself never appears
        return report

    rows = got(good, good)
    assert rows["hermes key"][0] == "ok" and str(home) in rows["hermes key"][1]
    assert rows["agent hermes"][0] == "err" and "start command does not exist" in rows["agent hermes"][1]
    assert got(good, "0123456789abcdef-something-else")["hermes key"][0] == "warn"
    assert "differs" in got(good, "0123456789abcdef-something-else")["hermes key"][1]
    assert "not set yet" in got(good, "PASTE-THE-API_SERVER_KEY-FROM-HERMES-.env")["hermes key"][1]
    assert "not set yet" in got(good, "<the API_SERVER_KEY from Hermes's .env>")["hermes key"][1]   # a doc's placeholder
    short = got("tooshort", "tooshort")["hermes key"]
    assert short[0] == "warn" and "shorter than 16 characters" in short[1]
    assert got(None, good)["hermes key"][0] == "warn"                   # no key: Hermes never opens its API server
    assert got("your_api_key_here_please_x_here", good)["hermes key"][0] == "warn"
    # a string autostart (no cwd): found by the folder above bin\hermes.exe
    assert got(good, good, autostart=f'"{home / "bin" / "hermes.exe"}" gateway')["hermes key"][0] == "ok"
    monkeypatch.setenv("API_SERVER_KEY", good)                          # set for the whole session, not in its .env
    assert got(None, good)["hermes key"][0] == "ok"


def test_hermes_key_check_finds_the_default_home_without_an_autostart(fresh, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(fresh / "Local"))
    monkeypatch.delenv("HERMES_HOME", raising=False)
    hermes_home_with(fresh / "Local" / "hermes", "0123456789abcdef0123456789abcdef")
    tools = tools_with("hermes", {"env": {"HERMES_URL": f"http://127.0.0.1:{free_port()}",
                                          "HERMES_API_KEY": "fedcba9876543210fedcba9876543210"}})
    assert launch.hermes_checks(tools["mcpServers"]["hermes"], None)[0][:2] == ("warn", "hermes key")
    monkeypatch.setenv("LOCALAPPDATA", str(fresh / "Elsewhere"))         # no Hermes home anywhere: nothing to compare
    assert launch.hermes_checks(tools["mcpServers"]["hermes"], None) == []


def test_a_helpers_row_names_its_address_by_scheme_host_and_port_only(fresh):
    """--check, logs/preflight.json, the diagnose zip and the dashboard show a helper's address: a user name, password,
    path or query written into HERMES_URL or NANOMUSE_URL never comes with it."""
    assert launch.shown_url("http://user:pw@127.0.0.1:8642/v1?token=x#y") == "http://127.0.0.1:8642"
    assert launch.shown_url("https://[::1]:9/x") == "https://[::1]:9"
    assert launch.shown_url("http://Agent.Example/p") == "http://agent.example"
    for odd in ("", "not an address", "http://[::1", "http://host:notaport/"):
        assert launch.shown_url(odd) == "its configured address", odd
    up, closed = free_port(), free_port()
    tools = {"enabled": True, "mcpServers": {
        **tools_with("hermes", {"env": {"HERMES_URL": f"http://127.0.0.1:{up}/PLANTED-path"}})["mcpServers"],
        **tools_with("nanomuse", {"env": {"NANOMUSE_URL": f"http://owner:PLANTED-password@127.0.0.1:{closed}"
                                                          "/PLANTED-path?key=PLANTED-query"}})["mcpServers"]}}
    cfg, (services, held, agents) = services_for(example_cfg(fresh), fresh / "vendor" / "tts-engine")
    with serve(up, {"/PLANTED-path/health": {"ok": True}}):
        report = launch.preflight(cfg, None, None, tools, None, services, [], [], held_iot=held)
    got = checks(report)
    assert got["agent hermes"] == ("ok", f"online at http://127.0.0.1:{up}")
    assert got["agent nanomuse"][0] == "err"
    assert got["agent nanomuse"][1].startswith(f"not running at http://127.0.0.1:{closed} and no autostart")
    assert "PLANTED" not in json.dumps(report.checks)
    started = tools_with("nanomuse", {"env": {"NANOMUSE_URL": f"http://owner:PLANTED-password@127.0.0.1:{closed}/PLANTED-path"},
                                      "autostart": "nanomuse serve"})
    agent = launch.agent_services(started)[0]
    assert agent.url == f"http://127.0.0.1:{closed}"                    # the dashboard row's address
    agent.state = "up"
    assert "PLANTED" not in agent.light(0)[2] and agent.light(0)[2].endswith(f"http://127.0.0.1:{closed}")


def test_the_paper_doll_row(fresh):
    cfg = example_cfg(fresh)
    models = fresh / "avatar" / "models"
    install_model(models)                                                # her own model
    hermes = tools_with("hermes", {"env": {"HERMES_URL": f"http://127.0.0.1:{free_port()}"}})
    assert launch.paper_doll(cfg, None) == (None, None)                  # no agent, no doll: nothing to say
    level, detail = launch.paper_doll(cfg, hermes)
    assert level == "warn" and '"role": "agent"' in detail and "setup_tts.py" in detail
    assert launch.paper_doll(cfg, {**hermes, "enabled": False}) == (None, None)    # the tool layer is off
    install_model(models, "Host", role="agent")
    assert launch.paper_doll(cfg, hermes) == ("ok", "Host · 1 motions — stands in for her helpers on the Use page")
    assert launch.paper_doll(cfg, None)[1].endswith("shown beside her while a task agent is switched on (Tools page)")
    services, held, agents = launch.start_plan(cfg, hermes)
    got = checks(launch.preflight(cfg, None, None, hermes, None, services, agents, [], held_iot=held))
    assert got["paper doll"][0] == "ok" and got["Live2D model"][1].startswith("Amika (")      # the doll is not her body


def test_the_shipped_tools_example_starts_the_helpers_from_their_documented_homes(fresh, monkeypatch):
    """config/tools.example.json, copied as it is and switched on: Hermes from its default home (%LOCALAPPDATA%/hermes,
    no path to edit), nanoMuse from the Nanomuse folder of an OpenAmika in C:/OpenAmika (README, docs/TOOLS.md), both
    through the bridge in servers/openamika-agents; the key placeholder is named as not set yet."""
    example = json.loads((ROOT / "config" / "tools.example.json").read_text("utf-8"))
    assert example["enabled"] is False and not any(s.get("enabled") for s in example["mcpServers"].values())
    for name in ("hermes", "nanomuse"):
        entry = example["mcpServers"][name]
        assert entry["kind"] == "agent" and entry["args"] == ["-m", "openamika_agents", name]
        assert (ROOT / "brain" / entry["cwd"] / "openamika_agents" / "adapters" / f"{name}.py").is_file()
        entry["enabled"] = True
    example["enabled"] = True
    monkeypatch.setenv("LOCALAPPDATA", str(fresh / "Local"))
    agents = {a.name: a for a in launch.agent_services(example)}
    assert agents["hermes"].cmd == [str(fresh / "Local") + "/hermes/bin/hermes.exe", "gateway"]
    assert agents["hermes"].cwd == str(fresh / "Local") + "/hermes"
    assert agents["hermes"].health == "http://127.0.0.1:8642/health"
    assert agents["nanomuse"].cmd[:4] == ["C:/OpenAmika/Nanomuse/venv/Scripts/nanomuse.exe", "serve", "--config",
                                          "C:/OpenAmika/Nanomuse/data/config.toml"]
    assert agents["nanomuse"].health == "http://127.0.0.1:8787/api/health"
    hermes_home_with(fresh / "Local" / "hermes", "0123456789abcdef0123456789abcdef")
    rows = launch.hermes_checks(example["mcpServers"]["hermes"], agents["hermes"])
    assert rows[0][0] == "warn" and "not set yet" in rows[0][2]
    assert launch.agents_switched_on(example) and not launch.agents_switched_on({**example, "enabled": False})


def test_resolve_keeps_windows_absolute_paths_untouched():
    assert launch.resolve(r"C:\OpenAmika\envs\brain\python.exe") == Path(r"C:\OpenAmika\envs\brain\python.exe")
    assert launch.resolve("C:/OpenAmika/Nanomuse/data") == Path("C:/OpenAmika/Nanomuse/data")
    assert launch.resolve(r"\\server\share\OpenAmika") == Path(r"\\server\share\OpenAmika")
    expected_rel = "envs/brain/Scripts/python.exe" if os.name != "nt" else r"envs\brain\Scripts\python.exe"
    assert launch.resolve(r"envs\brain\Scripts\python.exe") == launch.ROOT / expected_rel


def test_the_setup_the_launcher_names_is_the_entry_point_of_each_system():
    """A missing environment, a broken one and a missing settings.json send the person to the core setup: on Linux to
    the wrapper that finds Python 3.11 (Arch's python3 is newer than the setup accepts), as the README does."""
    assert launch.setup_core_command("nt", "win32") == "powershell -ExecutionPolicy Bypass -File scripts\\setup_windows.ps1"
    assert launch.setup_core_command("posix", "linux") == "./scripts/setup_linux.sh"
    assert launch.setup_core_command("posix", "darwin") == "python3 scripts/setup_core.py"
    assert launch.SETUP_CORE == launch.setup_core_command()
    for script in ("setup_windows.ps1", "setup_linux.sh", "setup_core.py"):
        assert (ROOT / "scripts" / script).is_file(), script
    readme = (ROOT / "README.md").read_text("utf-8")
    assert launch.setup_core_command("nt", "win32") in readme and launch.setup_core_command("posix", "linux") in readme


def imported_modules(*paths):
    """Every module the Python files under paths import, by its full name and each name above it (google.genai,
    google)."""
    found = set()
    for path in paths:
        for source in ([path] if path.is_file() else sorted(path.rglob("*.py"))):
            for node in ast.walk(ast.parse(source.read_text("utf-8-sig"))):
                names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
                if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                    names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
                for name in names:
                    parts = name.split(".")
                    found.update(".".join(parts[:i + 1]) for i in range(len(parts)))
    return found


QWEN = "Qwen/Qwen3-VL-2B-Instruct"
QWEN_FILES = {"config.json": b'{"model_type": "qwen3_vl"}', "model.safetensors": b"the pinned weights"}
QWEN_COMMIT = "89644892" * 5


@pytest.fixture()
def pinned_qwen(tmp_path, monkeypatch):
    """Her eyes switched on with their default model pinned to a small stand-in commit (scripts/setup_core.py as the
    launcher imports it), the Hugging Face cache in tmp_path, and vision/vlm_service.py --check answering as it does
    with every import in place. Returns (snapshot folder, not made yet, vision block)."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import setup_core
    pins = tmp_path / "pins.json"
    pins.write_text(json.dumps({"models": {QWEN: {"revision": QWEN_COMMIT, "files": {
        rel: [len(data), __import__("hashlib").sha256(data).hexdigest()] for rel, data in QWEN_FILES.items()}}}}),
        "utf-8")
    monkeypatch.setattr(setup_core, "MODEL_PINS", pins)
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(launch, "ROOT", tmp_path)                    # envs/vision/openamika-verified.json: none
    monkeypatch.setattr(launch, "listeners", lambda: {})
    monkeypatch.setattr(launch, "bind_state", lambda port, host="127.0.0.1": "")
    run = launch.subprocess.run

    def vision_python(cmd, **kw):
        if any(str(part).endswith("vlm_service.py") for part in cmd):
            return subprocess.CompletedProcess(cmd, 0, stdout="vision check: all importable (torch, transformers, cv2, "
                                                          "PIL, numpy, fastapi, uvicorn, websocket)\n", stderr="")
        return run(cmd, **kw)

    monkeypatch.setattr(launch.subprocess, "run", vision_python)
    cfg = example_cfg(tmp_path)
    return tmp_path / "hub" / "models--Qwen--Qwen3-VL-2B-Instruct" / "snapshots" / QWEN_COMMIT, cfg, {
        **cfg["vision"], "enabled": True, "python": sys.executable}


def vision_row(cfg, vis):
    report = launch.preflight(cfg, None, vis, None, None, [], [], [], deep=True)
    return next((c["level"], c["detail"]) for c in report.checks if c["name"] == "vision check")


OFFLINE = pytest.mark.parametrize("offline", ["", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"],
                                  ids=["online", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"])


@OFFLINE
def test_the_vision_row_says_what_a_start_finds_in_the_pinned_snapshot(pinned_qwen, monkeypatch, offline):
    """vlm_service.py --check looks at its imports only, so the launcher checks the pinned snapshot of her eyes' model
    itself, as embed_server.py --check does for the embedder: as pinned, the row is green; not there, or there with a
    file the pinned commit does not have, it says so, a warning that a start online puts right, a problem with
    HF_HUB_OFFLINE or TRANSFORMERS_OFFLINE set (that start would stop), named as it is set. Nothing in the cache is
    moved or written by it."""
    snap, cfg, vis = pinned_qwen
    if offline:
        monkeypatch.setenv(offline, "1")
    level, detail = vision_row(cfg, vis)
    assert level == ("err" if offline else "warn")
    assert detail.startswith(f"{QWEN} not cached yet: " + (f"{offline} is set, so the start cannot download it"
                                                           if offline else "the first start downloads it"))
    assert "(44 bytes); vision check: all importable" in detail
    if offline:
        assert detail.endswith(f"or start her once without {offline}")
    snap.mkdir(parents=True)
    for rel, data in QWEN_FILES.items():
        (snap / rel).write_bytes(data)
    assert vision_row(cfg, vis) == ("ok", "vision check: all importable (torch, transformers, cv2, PIL, numpy, fastapi, "
                                          "uvicorn, websocket)")
    (snap / "processor_config.json").write_bytes(b'{"chat_template": "{{ other }}"}')
    level, detail = vision_row(cfg, vis)
    assert level == ("err" if offline else "warn") and (snap / "processor_config.json").is_file()
    assert detail.startswith(f"{QWEN} is not as pinned in the Hugging Face cache, " + (
        f"and with {offline} set the start cannot put that right" if offline else "which the first start puts right")
        + ": its snapshot folder holds a file that the pinned commit does not have (processor_config.json); ")
    assert not (snap.parent.parent / "openamika-set-aside").exists()
    assert not (launch.ROOT / "envs").exists()


@OFFLINE
def test_the_vision_row_names_a_model_without_a_pin_that_is_not_cached(pinned_qwen, monkeypatch, offline):
    """A model chosen in settings.json has no pin: the row says whether it is in the cache, as the embedder's check
    does for such a model, since a start offline cannot download it."""
    _, cfg, vis = pinned_qwen
    if offline:
        monkeypatch.setenv(offline, "1")
    vis = {**vis, "model": "qwen3-vl-4b"}
    level, detail = vision_row(cfg, vis)
    assert level == ("err" if offline else "warn")
    assert detail.startswith("Qwen/Qwen3-VL-4B-Instruct not cached yet: " + (
        f"{offline} is set, so the start cannot download it" if offline else "the first start downloads it")
        + "; vision check: all importable")
    snap = launch.Path(launch.os.environ["HF_HUB_CACHE"]) / "models--Qwen--Qwen3-VL-4B-Instruct" / "snapshots" / "main1"
    snap.mkdir(parents=True)
    (snap / "config.json").write_text("{}", "utf-8")
    assert vision_row(cfg, vis) == ("ok", "vision check: all importable (torch, transformers, cv2, PIL, numpy, fastapi, "
                                          "uvicorn, websocket)")


def test_the_vision_row_is_a_problem_for_a_model_her_eyes_do_not_know(pinned_qwen):
    _, cfg, vis = pinned_qwen
    level, detail = vision_row(cfg, {**vis, "model": "qwen9-vl-1t"})
    assert level == "err" and "vision/vlm_service.py does not know" in detail


NOT_IMPORTED = {"tzdata": "the time-zone data zoneinfo reads", "socketio": "what flask_socketio runs on"}


def test_the_brain_environment_is_checked_for_the_modules_its_programs_import():
    """launch.py --check (its brain_python imports row) and the setup's brain row check that these modules import in
    envs/brain. Each is one that the programs run there import (the brain, the launcher, her pet window, the setup's
    scripts), or one that such a module needs (NOT_IMPORTED): a package nothing uses any more is not asked for."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import setup_core
    imported = imported_modules(ROOT / "brain", ROOT / "launch.py", ROOT / "pet.py", ROOT / "scripts")
    launcher = dict(launch.ENV_IMPORTS)["brain_python"]
    setup = setup_core.ENV_SPECS["brain"][3]
    assert set(launcher) <= set(setup)                       # the setup checks at least what the launcher checks
    assert [name for name in setup if name not in imported and name not in NOT_IMPORTED] == []


@pytest.mark.parametrize("own", [False, True], ids=["envs-speech", "a-python-of-its-own"])
def test_the_deep_check_warns_while_discord_is_on_and_speech_python_lacks_discord_py(fresh, monkeypatch, own):
    """The setup checks discord.py in envs/speech; launch.py --check, which an update by hand ends with, says so too
    while Discord is on with a token in config/messengers.json, in a warning row of its own: the rest of her runs
    without it, and a Telegram-only install never needs it. Update_OpenAmika.bat installs it into envs/speech only,
    so a speech_python of the install's own is told the pip line for that Python."""
    monkeypatch.setattr(launch, "ROOT", fresh)
    python = fresh / ("own-env" if own else "envs/speech") / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python.parent.mkdir(parents=True)
    python.write_bytes(b"")
    cfg = example_cfg(fresh)
    cfg["speech_python"] = str(python)
    run = launch.subprocess.run

    def speech_python(cmd, **kw):                            # an environment with everything but discord.py
        if cmd[0] == str(python):
            names = ast.literal_eval(cmd[-1].split("names=")[1].split("; missing")[0])
            return subprocess.CompletedProcess(cmd, 0, stdout=",".join(n for n in names if n == "discord") + "\n",
                                               stderr="")
        return run(cmd, **kw)

    monkeypatch.setattr(launch.subprocess, "run", speech_python)
    config = fresh / "config" / "messengers.json"
    config.parent.mkdir()
    for discord in (None, {"enabled": False, "token": "t"}, {"enabled": True, "token": " "}):
        if discord is not None:
            config.write_text(json.dumps({"discord": discord}), "utf-8")
        got = checks(launch.preflight(cfg, None, None, None, None, [], [], [], deep=True))
        assert got["speech_python imports"] == ("ok", "all importable")
        assert "speech_python discord.py" not in got
    config.write_text(json.dumps({"discord": {"enabled": True, "token": "t"}}), "utf-8")
    got = checks(launch.preflight(cfg, None, None, None, None, [], [], [], deep=True))
    assert got["speech_python imports"] == ("ok", "all importable")
    if os.name == "nt":
        assert got["speech_python discord.py"] == ("warn", (
            f'not installed in {python}, so Discord stays off, and Update_OpenAmika.bat installs it into envs\\speech '
            f'only: run "{python}" -m pip install -r messengers\\requirements.txt' if own
            else "not installed, so Discord stays off: stop OpenAmika and run Update_OpenAmika.bat"))
    else:                               # the path as it is written from her folder (launch.shown), quoted for the shell
        assert got["speech_python discord.py"] == ("warn", (
            "not installed in own-env/bin/python, so Discord stays off, and ./update_openamika.sh installs it into "
            "envs/speech only: run own-env/bin/python -m pip install -r messengers/requirements.txt" if own
            else "not installed, so Discord stays off: stop OpenAmika and run ./update_openamika.sh"))


def test_the_discord_py_row_names_the_update_and_the_paths_of_each_system(fresh, monkeypatch):
    """Windows keeps its words (Update_OpenAmika.bat, backslashes); Linux is told ./update_openamika.sh, as the README
    and main's launcher tell it (SETUP_CORE, STOP_STACK)."""
    monkeypatch.setattr(launch, "ROOT", fresh)
    ours = fresh / "envs" / "speech" / "bin" / "python"
    ours.parent.mkdir(parents=True)
    ours.write_bytes(b"")
    assert launch.discord_missing_row(ours, system="posix") == (
        "not installed, so Discord stays off: stop OpenAmika and run ./update_openamika.sh")
    windows = fresh / "envs" / "speech" / "Scripts" / "python.exe"
    windows.parent.mkdir(parents=True)
    windows.write_bytes(b"")
    assert launch.discord_missing_row(windows, system="nt") == (
        "not installed, so Discord stays off: stop OpenAmika and run Update_OpenAmika.bat")


@pytest.mark.skipif(sys.platform != "linux", reason="a venv's bin/python as Linux makes it: a link out of envs/speech")
def test_on_linux_the_speech_venvs_own_python_is_the_install_s_although_it_links_outside(fresh, monkeypatch):
    """python -m venv on Linux makes envs/speech/bin/python a link to the Python it was made from. Resolved whole,
    that path leaves envs/speech, and an install of the setup's own was told the pip line of an install on
    environments of its own: only the folders the link is in are resolved."""
    monkeypatch.setattr(launch, "ROOT", fresh)
    link = fresh / "envs" / "speech" / "bin" / "python"
    link.parent.mkdir(parents=True)
    link.symlink_to(sys.executable)
    assert launch.discord_missing_row(str(link)) == (
        "not installed, so Discord stays off: stop OpenAmika and run ./update_openamika.sh")
    own = fresh / "my envs" / "speech" / "bin" / "python"           # a speech_python of the person's own, in her folder
    own.parent.mkdir(parents=True)
    own.symlink_to(sys.executable)
    assert launch.discord_missing_row(str(own)) == (
        "not installed in my envs/speech/bin/python, so Discord stays off, and ./update_openamika.sh installs it into "
        "envs/speech only: run 'my envs/speech/bin/python' -m pip install -r messengers/requirements.txt")
