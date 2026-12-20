#!/usr/bin/env python3
"""Amelie of the Tube — Tier 1 Lightweight Stage Gateway (port 53000).

Zero-PyTorch, edge-ready replacement for speech/api.py's heavy GPU stack:
  - Serves ui/use.html (including Pepper's Ghost Tube Mode: ?tube=1&mirror=1)
  - Serves Live2D Cubism 4 models from avatar/models/ with /api/avatar/models registry
  - Bridges WS /ws/dialog directly to local Ollama (e.g. gemma3:4b) with Amelie's
    live persona (brain/例子.txt + brain/scenes.json) and Tier 1 TTS (:8002)
  - Drives Live2D lip-sync, 69 emotion keys, subtitles, and works seamlessly with
    ui/tube-sensors.js (:8016) for mmWave gaze tracking & nighttime dimming.
"""
from __future__ import annotations

import argparse
import base64
import datetime
import json
import queue
import re
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import requests
import socketio as sio_client
from flask import Flask, Response, jsonify, request, send_from_directory
from simple_websocket import ConnectionClosed, Server as WSServer

ROOT = Path(__file__).resolve().parents[2]
UI_DIR = ROOT / "ui"
AVATAR_MODELS_DIR = ROOT / "avatar" / "models"
BRAIN_DIR = ROOT / "brain"

if str(BRAIN_DIR) not in sys.path:
    sys.path.insert(0, str(BRAIN_DIR))

try:
    import po_contract
    V2_EMOTIONS = sorted(po_contract.VALID_EMOTIONS) if hasattr(po_contract, "VALID_EMOTIONS") else [
        "casual_neutral", "casual_happy", "casual_playful", "casual_shy", "casual_angry",
        "casual_caring", "casual_worried", "intimate_smile", "intimate_sleepy", "serious_protective",
    ]
except Exception:
    V2_EMOTIONS = [
        "casual_neutral", "casual_happy", "casual_playful", "casual_shy", "casual_angry",
        "casual_caring", "casual_worried", "intimate_smile", "intimate_sleepy", "serious_protective",
    ]

_SEG_RE = re.compile(r'\[([a-zA-Z0-9_]+)\]\s*"([^"]+)"')
_ALLOWED_MODEL_EXTS = {".json", ".moc3", ".png", ".jpg", ".jpeg", ".webp", ".wav", ".mp3", ".ogg"}


def _time_slot_key(now: datetime.datetime) -> str:
    day_kind = "weekend" if now.weekday() >= 5 else "weekday"
    h = now.hour
    if 5 <= h < 8:
        slot = "清晨"
    elif 8 <= h < 11:
        slot = "上午"
    elif 11 <= h < 14:
        slot = "中午"
    elif 14 <= h < 17:
        slot = "下午"
    elif 17 <= h < 20:
        slot = "傍晚"
    elif 20 <= h < 23:
        slot = "晚上"
    elif h >= 23 or h < 2:
        slot = "深夜"
    else:
        slot = "凌晨"
    return f"{day_kind}/{slot}"


def _build_amelie_system_prompt(user_name: str, city: str, history: List[Dict[str, str]]) -> str:
    template = (BRAIN_DIR / "例子.txt").read_text(encoding="utf-8")
    scenes = json.loads((BRAIN_DIR / "scenes.json").read_text(encoding="utf-8"))
    now = datetime.datetime.now()
    slot_key = _time_slot_key(now)
    weekday = now.strftime("%A")
    yesterday = (now - datetime.timedelta(days=1)).strftime("%A")

    daily_list = scenes["deep"]["daily_context"].get(slot_key, [""])
    idx = (now.toordinal() + hash(slot_key)) % max(1, len(daily_list))
    daily_ctx = daily_list[idx].replace("{weekday}", weekday).replace("{weekday_yesterday}", yesterday)
    cur_scene = scenes["deep"]["current_scene"].get(slot_key, "")
    static = scenes["deep"]["static"]
    rel = static["relationship_stages"][1]["content"]

    hist_lines = []
    for turn in history[-10:]:
        who = user_name if turn["role"] == "user" else "Amelie"
        hist_lines.append(f"{who}: {turn['content']}")

    filled = (
        template
        .replace("{user_name}", user_name)
        .replace("{city}", city)
        .replace("{recent_mood}", static["recent_mood"])
        .replace("{current_action}", static["current_action"])
        .replace("{relationship_context}", rel)
        .replace("{communication_style}", static["communication_style"])
        .replace("{daily_context}", daily_ctx)
        .replace("{current_scene}", cur_scene)
        .replace("{current_time}", now.strftime("%A %H:%M"))
        .replace("{conversation_history}", "\n".join(hist_lines))
        .replace("{memories_block}", "")
        .replace("{pending_mind}", "")
        .replace("{blurt_block}", "")
        .replace("{say_marker}", "")
        .replace("{deep_instruction}", "Reply naturally in 1-3 short spoken sentences as Amelie, then your 我心想： line.")
        .replace("{language_line}", "Respond in English.")
    )
    return filled


def _parse_segments(raw: str) -> List[Tuple[str, str]]:
    spoken_part = raw.split("我心想")[0].strip()
    segs = _SEG_RE.findall(spoken_part)
    if segs:
        return [(emo.strip(), txt.strip()) for emo, txt in segs if txt.strip()]
    clean = re.sub(r"\[[^\]]+\]", "", spoken_part).strip().strip('"').strip()
    return [("casual_neutral", clean)] if clean else []


def _synthesize_tts(tts_url: str, text: str, emotion: str) -> Optional[Tuple[bytes, float]]:
    if not tts_url:
        return None
    client = sio_client.Client(logger=False, engineio_logger=False)
    result: Dict[str, Any] = {}

    @client.on("audio_ready")
    def _on_audio(data):
        if isinstance(data, dict):
            result.update(data)

    @client.on("error")
    def _on_err(data):
        result["error"] = data

    try:
        client.connect(tts_url, wait_timeout=3)
        client.emit(
            "tts_request_gateway",
            {
                "task_id": str(uuid.uuid4()),
                "turn_id": f"t-{int(time.time() * 1000)}",
                "text": f"[{emotion}] {text}",
                "character_id": "Amelie",
                "audio_format": "wav",
            },
        )
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline and "audio" not in result and "error" not in result:
            time.sleep(0.05)
    except Exception:
        return None
    finally:
        try:
            client.disconnect()
        except Exception:
            pass

    if "audio" in result and isinstance(result["audio"], (bytes, bytearray)):
        return bytes(result["audio"]), float(result.get("audio_duration", 1.0))
    return None


def _avatar_model3(d: Path) -> Optional[Path]:
    hits = sorted(d.glob("*.model3.json"))
    if hits:
        return hits[0]
    hits = sorted(d.rglob("*.model3.json"))
    return hits[0] if hits else None


def _avatar_banks_doc(d: Path) -> Dict[str, Any]:
    p = d / "banks.json"
    if p.is_file():
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(doc, dict):
                doc.setdefault("config", {})
                doc.setdefault("banks", {})
                return doc
        except Exception:
            pass
    return {
        "config": {
            "display_name": d.name,
            "mouth_open_param": "ParamMouthOpenY",
            "mouth_form_param": "ParamMouthForm",
            "scale": 0.92,
            "nx": 0.5,
            "ny": 0.52,
            "head_y": 0.34,
        },
        "banks": {},
    }


def create_app(
    ollama_url: str = "http://127.0.0.1:11434/v1/chat/completions",
    model_name: str = "gemma3:4b",
    tts_url: str = "http://127.0.0.1:8002",
    brain_url: str = "http://127.0.0.1:5201",
    user_name: str = "Court",
    city: str = "your city",
) -> Flask:
    app = Flask(__name__)
    clients_lock = threading.Lock()
    client_queues: List[queue.Queue] = []

    def _run_turn(ws: WSServer, history: List[Dict[str, str]], user_text: str) -> None:
        ws.send(json.dumps({"type": "commit", "text": user_text}))
        ws.send(json.dumps({"type": "ai_begin"}))
        sys_prompt = _build_amelie_system_prompt(user_name, city, history)
        try:
            r = requests.post(
                ollama_url,
                json={
                    "model": model_name,
                    "messages": [
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": user_text},
                    ],
                    "temperature": 0.8,
                    "max_tokens": 220,
                },
                timeout=60,
            )
            raw_reply = r.json()["choices"][0]["message"]["content"].strip()
        except Exception as exc:
            ws.send(json.dumps({"type": "ai_end", "error": str(exc)}))
            return

        history.append({"role": "user", "content": user_text})
        history.append({"role": "assistant", "content": raw_reply})

        segs = _parse_segments(raw_reply)
        ws.send(json.dumps({"type": "ai_deep_done", "text": raw_reply}))
        for emo, spoken in segs:
            tts = _synthesize_tts(tts_url, spoken, emo)
            if tts:
                wav_bytes, dur = tts
                ws.send(
                    json.dumps(
                        {
                            "type": "tts_audio",
                            "audio_b64": base64.b64encode(wav_bytes).decode("ascii"),
                            "audio_format": "wav",
                            "duration": dur,
                            "emotion": emo,
                            "text": spoken,
                            "pause_after": 0.15,
                        }
                    )
                )
        ws.send(json.dumps({"type": "ai_end"}))

    @app.get("/")
    def index():
        return send_from_directory(str(UI_DIR), "use.html")

    @app.get("/use")
    def use_page():
        return send_from_directory(str(UI_DIR), "use.html")

    @app.get("/setup")
    def setup_page():
        return send_from_directory(str(UI_DIR), "setup.html")

    @app.get("/ui/<path:filename>")
    def ui_static(filename: str):
        return send_from_directory(str(UI_DIR), filename)

    @app.get("/avatar_models/<model_id>/<path:relpath>")
    def avatar_asset(model_id: str, relpath: str):
        model_dir = (AVATAR_MODELS_DIR / model_id).resolve()
        if not model_dir.is_dir() or AVATAR_MODELS_DIR.resolve() not in model_dir.parents:
            return Response("not found", status=404)
        target = (model_dir / relpath).resolve()
        if not target.is_file() or (model_dir not in target.parents and target != model_dir):
            return Response("not found", status=404)
        if target.suffix.lower() not in _ALLOWED_MODEL_EXTS:
            return Response("not found", status=404)
        return send_from_directory(str(target.parent), target.name)

    @app.get("/api/avatar/models")
    def avatar_models():
        models = []
        if AVATAR_MODELS_DIR.is_dir():
            for d in sorted(AVATAR_MODELS_DIR.iterdir()):
                if not d.is_dir():
                    continue
                m3 = _avatar_model3(d)
                if not m3:
                    continue
                rel = m3.relative_to(d).as_posix()
                doc = _avatar_banks_doc(d)
                cfg = doc["config"]
                models.append({
                    "id": d.name,
                    "name": cfg.get("display_name") or d.name,
                    "model3_url": f"/avatar_models/{quote(d.name, safe='')}/{rel}",
                    "motions_url": f"/api/avatar/models/{quote(d.name, safe='')}/motions",
                    "banks_url": f"/api/avatar/models/{quote(d.name, safe='')}/banks",
                    "assets_prefix": f"/avatar_models/{quote(d.name, safe='')}/",
                    "mouth_open_param": cfg.get("mouth_open_param", "ParamMouthOpenY"),
                    "mouth_form_param": cfg.get("mouth_form_param", "ParamMouthForm"),
                    "role": "agent" if cfg.get("role") == "agent" else "character",
                    "stage": {
                        "scale": cfg.get("scale", 0.92),
                        "nx": cfg.get("nx", 0.5),
                        "ny": cfg.get("ny", 0.52),
                        "head_y": cfg.get("head_y", 0.34),
                    },
                })
        return jsonify({"ok": True, "models": models, "emotions": V2_EMOTIONS})

    @app.get("/api/avatar/models/<model_id>/motions")
    def avatar_motions(model_id: str):
        d = (AVATAR_MODELS_DIR / model_id).resolve()
        if not d.is_dir():
            return jsonify([])
        out = []
        for p in sorted(d.rglob("*.motion3.json")):
            rel = p.relative_to(d).as_posix()
            out.append({
                "type": "motion",
                "name": p.name[:-len(".motion3.json")],
                "file": p.name,
                "path": f"/avatar_models/{quote(model_id, safe='')}/{quote(rel)}",
            })
        for p in sorted(d.rglob("*.exp3.json")):
            rel = p.relative_to(d).as_posix()
            out.append({
                "type": "expression",
                "name": p.name[:-len(".exp3.json")],
                "file": p.name,
                "path": f"/avatar_models/{quote(model_id, safe='')}/{quote(rel)}",
            })
        return jsonify(out)

    @app.get("/api/avatar/models/<model_id>/banks")
    def avatar_banks(model_id: str):
        d = (AVATAR_MODELS_DIR / model_id).resolve()
        if not d.is_dir():
            return jsonify({"config": {}, "banks": {}})
        return jsonify(_avatar_banks_doc(d))

    @app.get("/api/health")
    @app.get("/health")
    def health():
        with clients_lock:
            n_clients = len(client_queues)
        return jsonify({
            "ok": True,
            "mode": "tier1-gateway",
            "model": model_name,
            "tts_url": tts_url,
            "active_stages": n_clients,
        })

    @app.post("/api/voice/utterance")
    def voice_utterance():
        body = request.get_json(silent=True) or {}
        text = str(body.get("text") or "").strip()
        if not text:
            return jsonify({"ok": False, "error": "empty text"}), 400
        with clients_lock:
            targets = list(client_queues)
        for q in targets:
            q.put(text)
        return jsonify({"ok": True, "dispatched": len(targets), "text": text})

    @app.get("/api/stage")
    def api_stage():
        return jsonify({"ok": True, "mode": "tier1", "background": None})

    @app.get("/sfx_manifest")
    def sfx_manifest():
        return jsonify({"ok": True, "files": {}})

    @app.get("/api/pet")
    def api_pet():
        return jsonify({"ok": True, "running": False, "available": False})

    @app.get("/api/tts_probe")
    def api_tts_probe():
        try:
            r = requests.get(f"{tts_url}/ping", timeout=2)
            return jsonify({"ok": r.status_code == 200, "url": tts_url})
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc)})

    @app.get("/api/preflight")
    def api_preflight():
        return jsonify({"ok": True, "warnings": [], "failures": []})

    @app.get("/api/build_f/persona")
    def api_persona():
        return jsonify({"ok": True, "persona_name": "Amelie"})

    @app.get("/api/build_f/models")
    def api_models():
        return jsonify({"ok": True, "active": model_name, "provider": "ollama"})

    @app.get("/api/build_f/messengers")
    def api_messengers():
        return jsonify({"ok": True, "enabled": False})

    @app.get("/api/build_f/openrouter_key")
    def api_or_key():
        return jsonify({"ok": True, "has_key": False})

    @app.get("/api/build_f/openrouter/catalog")
    def api_or_catalog():
        return jsonify({"ok": True, "models": []})

    @app.get("/api/build_f/status")
    def proxy_status():
        try:
            r = requests.get(f"{brain_url}/api/build_f/status", timeout=2)
            data = r.json()
            data["onboarded"] = True
            return jsonify(data)
        except Exception:
            return jsonify({"ok": True, "onboarded": True, "persona_name": "Amelie"})

    @app.get("/api/build_f/tools")
    def proxy_tools():
        return jsonify({"ok": True, "enabled": False, "servers": [], "agents": []})

    @app.get("/api/vision/status")
    def vision_status():
        return jsonify({"ok": True, "enabled": False})

    @app.route("/ws/dialog", websocket=True)
    def ws_dialog():
        ws = WSServer.accept(request.environ)
        history: List[Dict[str, str]] = []
        inbox: queue.Queue = queue.Queue()
        stop_ev = threading.Event()

        with clients_lock:
            client_queues.append(inbox)

        def _drain_inbox():
            while not stop_ev.is_set():
                try:
                    utterance = inbox.get(timeout=0.2)
                except queue.Empty:
                    continue
                try:
                    _run_turn(ws, history, utterance)
                except Exception:
                    break

        worker = threading.Thread(target=_drain_inbox, daemon=True)
        worker.start()

        ws.send(json.dumps({"type": "ready", "model": model_name, "persona": "Amelie"}))
        try:
            while True:
                raw_msg = ws.receive()
                if raw_msg is None:
                    break
                if isinstance(raw_msg, bytes):
                    continue
                try:
                    msg = json.loads(raw_msg)
                except Exception:
                    continue

                mtype = msg.get("type", "")
                if mtype in ("text", "chat", "user_text"):
                    user_text = str(msg.get("text") or "").strip()
                    if user_text:
                        inbox.put(user_text)
                elif mtype == "ping":
                    ws.send(json.dumps({"type": "pong"}))
        except ConnectionClosed:
            pass
        finally:
            stop_ev.set()
            with clients_lock:
                if inbox in client_queues:
                    client_queues.remove(inbox)
        return ""

    return app


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Amelie of the Tube — Tier 1 Stage Gateway")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=53000)
    parser.add_argument("--model", default="gemma3:4b")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434/v1/chat/completions")
    parser.add_argument("--tts-url", default="http://127.0.0.1:8002")
    parser.add_argument("--brain-url", default="http://127.0.0.1:5201")
    parser.add_argument("--user", default="Court")
    parser.add_argument("--city", default="your city")
    args = parser.parse_args(argv)

    app = create_app(
        ollama_url=args.ollama_url,
        model_name=args.model,
        tts_url=args.tts_url,
        brain_url=args.brain_url,
        user_name=args.user,
        city=args.city,
    )
    print(f"[tier1-gateway] model={args.model} listening on http://{args.host}:{args.port}")
    print(f"[tier1-gateway] Standard Stage:      http://{args.host}:{args.port}/")
    print(f"[tier1-gateway] Pepper's Ghost Tube: http://{args.host}:{args.port}/?tube=1&mirror=1&subtitles=1")
    app.run(host=args.host, port=args.port, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
