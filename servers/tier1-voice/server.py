#!/usr/bin/env python3
"""Amelie of the Tube — Tier 1 Voice Activation & STT Daemon (port 8017).

Edge-ready voice activation service for RK3588 / Raspberry Pi 5 / macOS:
  - Runs the WakeGate ("Hey Amelie" + 25s active follow-up window)
  - Optional hardware mic capture (RMS VAD + sherpa-onnx / whisper-cli STT)
  - Exposes HTTP API so either a local mic loop OR the browser's Web Speech API
    can submit recognized speech through one unified wake-word gate and forward
    accepted utterances directly to tier1-gateway (/api/voice/utterance).

Endpoints:
  GET  /health            -> {"ok": true, "mode": ..., "window_remaining_s": ..., "wake_words": [...]}
  POST /api/voice/text    -> {"text": "Hey Amelie, what's up?"} -> evaluates WakeGate & forwards to gateway
  POST /api/voice/config  -> {"always_listen": bool, "active_window_s": float}
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import List, Optional

import requests
from flask import Flask, jsonify, request

from wake_gate import DEFAULT_WAKE_WORDS, WakeGate


class Tier1VoiceService:
    def __init__(
        self,
        gate: WakeGate,
        gateway_url: str = "http://127.0.0.1:53000",
        stt_engine: str = "none",
        whisper_model: str = "",
    ) -> None:
        self.gate = gate
        self.gateway_url = gateway_url.rstrip("/")
        self.stt_engine = stt_engine
        self.whisper_model = whisper_model or os.environ.get("WHISPER_MODEL", "")
        self._lock = threading.Lock()
        self.last_transcript = ""
        self.last_accepted = ""
        self.utterances_forwarded = 0

    def handle_transcript(self, raw_text: str, source: str = "voice") -> dict:
        with self._lock:
            self.last_transcript = raw_text
            res = self.gate.evaluate(raw_text)

        forwarded = False
        gateway_error = None
        if res.accepted:
            with self._lock:
                self.last_accepted = res.text
            try:
                r = requests.post(
                    f"{self.gateway_url}/api/voice/utterance",
                    json={
                        "text": res.text,
                        "source": source,
                        "wake_matched": res.wake_matched,
                        "reason": res.reason,
                    },
                    timeout=5,
                )
                forwarded = r.status_code == 200
                if forwarded:
                    with self._lock:
                        self.utterances_forwarded += 1
                else:
                    gateway_error = f"HTTP {r.status_code}"
            except Exception as exc:
                gateway_error = str(exc)

        return {
            "ok": True,
            "accepted": res.accepted,
            "text": res.text,
            "reason": res.reason,
            "wake_matched": res.wake_matched,
            "window_remaining_s": res.window_remaining_s,
            "forwarded": forwarded,
            "gateway_error": gateway_error,
        }

    def transcribe_wav(self, wav_path: str) -> str:
        if self.stt_engine == "whisper-cli":
            binary = shutil.which("whisper-cli") or shutil.which("whisper-cpp")
            if binary and self.whisper_model and Path(self.whisper_model).is_file():
                proc = subprocess.run(
                    [binary, "-m", self.whisper_model, "-f", wav_path, "-nt", "-l", "en"],
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                return proc.stdout.strip()
        return ""

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "ok": True,
                "stt_engine": self.stt_engine,
                "gateway_url": self.gateway_url,
                "always_listen": self.gate.always_listen,
                "active_window_s": self.gate.active_window_s,
                "window_remaining_s": self.gate.window_remaining(),
                "wake_words": self.gate.wake_words,
                "last_transcript": self.last_transcript,
                "last_accepted": self.last_accepted,
                "utterances_forwarded": self.utterances_forwarded,
            }


def _start_mic_vad_thread(
    service: Tier1VoiceService,
    stop_event: threading.Event,
    rms_threshold: float = 0.018,
    silence_ms: int = 900,
    sample_rate: int = 16000,
) -> Optional[threading.Thread]:
    """Optional hardware mic capture loop (requires `sounddevice` + `numpy`)."""
    try:
        import numpy as np
        import sounddevice as sd
    except Exception:
        print("[tier1-voice] sounddevice not installed; running in HTTP/browser-bridge mode.")
        return None

    def _loop():
        block_ms = 50
        block_frames = int(sample_rate * block_ms / 1000)
        silence_blocks = max(1, silence_ms // block_ms)
        voiced_chunks: List = []
        silent_count = 0
        speaking = False

        def _callback(indata, frames, time_info, status):
            nonlocal speaking, silent_count, voiced_chunks
            mono = indata[:, 0]
            rms = float(np.sqrt(np.mean(mono * mono)))
            if rms >= rms_threshold:
                speaking = True
                silent_count = 0
                voiced_chunks.append(mono.copy())
            elif speaking:
                voiced_chunks.append(mono.copy())
                silent_count += 1
                if silent_count >= silence_blocks:
                    audio = np.concatenate(voiced_chunks)
                    voiced_chunks = []
                    speaking = False
                    silent_count = 0
                    threading.Thread(
                        target=_process_audio,
                        args=(audio,),
                        daemon=True,
                    ).start()

        def _process_audio(audio):
            pcm16 = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                wav_path = tf.name
            try:
                with wave.open(wav_path, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(sample_rate)
                    wf.writeframes(pcm16)
                transcript = service.transcribe_wav(wav_path)
                if transcript:
                    service.handle_transcript(transcript, source="mic")
            finally:
                try:
                    os.unlink(wav_path)
                except OSError:
                    pass

        with sd.InputStream(samplerate=sample_rate, channels=1, blocksize=block_frames, callback=_callback):
            print("[tier1-voice] hardware mic VAD stream active")
            while not stop_event.is_set():
                stop_event.wait(0.25)

    th = threading.Thread(target=_loop, daemon=True, name="tier1-mic-vad")
    th.start()
    return th


def create_app(service: Tier1VoiceService) -> Flask:
    app = Flask(__name__)

    @app.after_request
    def _cors(resp):
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        return resp

    @app.get("/health")
    def health():
        return jsonify(service.snapshot())

    @app.post("/api/voice/text")
    def voice_text():
        body = request.get_json(silent=True) or {}
        raw = str(body.get("text") or "").strip()
        source = str(body.get("source") or "voice")
        return jsonify(service.handle_transcript(raw, source=source))

    @app.post("/api/voice/config")
    def voice_config():
        body = request.get_json(silent=True) or {}
        if "always_listen" in body:
            service.gate.always_listen = bool(body["always_listen"])
        if "active_window_s" in body:
            service.gate.active_window_s = max(0.0, float(body["active_window_s"]))
        if body.get("reset_window"):
            service.gate.reset_window()
        return jsonify(service.snapshot())

    return app


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Amelie of the Tube — Tier 1 Voice Activation Daemon")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8017)
    parser.add_argument("--gateway-url", default="http://127.0.0.1:53000")
    parser.add_argument("--wake-words", default=",".join(DEFAULT_WAKE_WORDS))
    parser.add_argument("--active-window-s", type=float, default=25.0)
    parser.add_argument("--always-listen", action="store_true")
    parser.add_argument("--mic", action="store_true", help="Enable hardware mic RMS-VAD capture loop")
    parser.add_argument("--stt-engine", default="none", choices=["none", "whisper-cli"])
    parser.add_argument("--whisper-model", default="")
    args = parser.parse_args(argv)

    words = [w.strip() for w in args.wake_words.split(",") if w.strip()]
    gate = WakeGate(
        wake_words=words,
        active_window_s=args.active_window_s,
        always_listen=args.always_listen,
    )
    service = Tier1VoiceService(
        gate=gate,
        gateway_url=args.gateway_url,
        stt_engine=args.stt_engine,
        whisper_model=args.whisper_model,
    )

    stop_event = threading.Event()
    if args.mic:
        _start_mic_vad_thread(service, stop_event)

    app = create_app(service)
    print(f"[tier1-voice] listening on http://{args.host}:{args.port} -> gateway {args.gateway_url}")
    try:
        app.run(host=args.host, port=args.port, threaded=True, use_reloader=False)
    finally:
        stop_event.set()


if __name__ == "__main__":
    main()
