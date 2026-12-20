#!/usr/bin/env python3
"""Tier 1 Lightweight TTS Server for Amelie of the Tube.

Implements OpenAmika's exact Socket.IO + HTTP TTS contract (port 8002 by default)
using edge-friendly engines that fit comfortably on an RK3588 / Raspberry Pi 5
or Apple Silicon Mac without requiring a 2.5 GB GPU GPT-SoVITS stack:

  1. kokoro   — kokoro-onnx (~80 MB ONNX, natural English voice on ARM/x86 CPU)
  2. piper    — piper CLI (~60 MB ONNX, ultra-fast on ARM SBCs)
  3. say      — macOS built-in `say` (zero-download prototyping on Mac)
  4. espeak   — espeak-ng fallback on Linux
  5. silence  — valid silent WAV (CI / headless tests)

Contract (see docs/TTS.md):
  GET  /ping                     -> "ok"
  GET  /health                   -> {"ok": true, "engine": ..., "voice": ...}
  SIO  tts_request_gateway       -> emits "task_queued", then "audio_ready" (or "error")
"""
from __future__ import annotations

import argparse
import io
import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading
import wave
from pathlib import Path
from typing import Optional, Tuple

from flask import Flask, jsonify
from flask_socketio import SocketIO, emit

# Strips leading OpenAmika V1 emotion tags like "【happy2】." or V2 "[casual_happy]"
_EMOTION_PREFIX_RE = re.compile(
    r"^\s*(?:【(?P<v1>[^】]+)】\.?|\[(?P<v2>[a-zA-Z0-9_]+)\])\s*"
)
# Strips any inline SFX tags like "【Laugh】" that slipped through
_SFX_TAG_RE = re.compile(r"【[^】]+】")

# Subtle speed multipliers by emotion keyword (kept natural, never cartoonish)
_SPEED_HINTS = {
    "sleepy": 0.88,
    "tired": 0.90,
    "whisper": 0.92,
    "sad": 0.92,
    "very_sad": 0.88,
    "tearful": 0.90,
    "excited": 1.08,
    "very_happy": 1.06,
    "playful": 1.04,
    "angry": 1.06,
    "very_angry": 1.08,
}


def parse_tagged_text(raw_text: str) -> Tuple[str, str]:
    """Return (emotion_tag, clean_spoken_text)."""
    text = str(raw_text or "").strip()
    emotion = "neutral"
    m = _EMOTION_PREFIX_RE.match(text)
    if m:
        emotion = (m.group("v1") or m.group("v2") or "neutral").strip().lower()
        text = text[m.end():].strip()
    text = _SFX_TAG_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return emotion, text


def emotion_speed(emotion: str, base_speed: float = 1.0) -> float:
    emo = (emotion or "").lower()
    for key, mult in _SPEED_HINTS.items():
        if key in emo:
            return round(base_speed * mult, 3)
    return base_speed


def wav_duration_seconds(wav_bytes: bytes) -> float:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate() or 22050
        return round(frames / float(rate), 3)


def make_silence_wav(duration_s: float = 0.25, sample_rate: int = 22050) -> bytes:
    n_frames = max(1, int(duration_s * sample_rate))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)
    return buf.getvalue()


class Tier1Synthesizer:
    """Lightweight CPU TTS backend with automatic engine detection."""

    def __init__(
        self,
        engine: str = "auto",
        voice: str = "",
        kokoro_model: str = "",
        kokoro_voices: str = "",
        piper_model: str = "",
        base_speed: float = 1.0,
    ) -> None:
        self.base_speed = base_speed
        self.kokoro_model = kokoro_model or os.environ.get("KOKORO_MODEL", "")
        self.kokoro_voices = kokoro_voices or os.environ.get("KOKORO_VOICES", "")
        self.piper_model = piper_model or os.environ.get("PIPER_MODEL", "")
        self._kokoro = None
        self._lock = threading.Lock()

        self.engine = self._resolve_engine(engine)
        self.voice = voice or self._default_voice(self.engine)

    def _resolve_engine(self, requested: str) -> str:
        req = (requested or "auto").lower()
        if req != "auto":
            return req

        # 1. Kokoro ONNX if package + model files exist
        if self._can_use_kokoro():
            return "kokoro"
        # 2. Piper CLI if binary + model exist
        if shutil.which("piper") and self.piper_model and Path(self.piper_model).is_file():
            return "piper"
        # 3. macOS built-in `say`
        if platform.system() == "Darwin" and shutil.which("say"):
            return "say"
        # 4. Linux espeak-ng
        if shutil.which("espeak-ng") or shutil.which("espeak"):
            return "espeak"
        return "silence"

    def _can_use_kokoro(self) -> bool:
        if not (self.kokoro_model and self.kokoro_voices):
            return False
        if not (Path(self.kokoro_model).is_file() and Path(self.kokoro_voices).is_file()):
            return False
        try:
            import kokoro_onnx  # noqa: F401
            return True
        except Exception:
            return False

    @staticmethod
    def _default_voice(engine: str) -> str:
        if engine == "kokoro":
            return "af_bella"
        if engine == "say":
            return "Samantha"
        if engine == "espeak":
            return "en-us+f3"
        return "default"

    def _load_kokoro(self):
        if self._kokoro is None:
            from kokoro_onnx import Kokoro
            self._kokoro = Kokoro(self.kokoro_model, self.kokoro_voices)
        return self._kokoro

    def synthesize(self, text: str, emotion: str = "neutral") -> Tuple[bytes, float]:
        clean = (text or "").strip()
        if not clean:
            wav = make_silence_wav(0.1)
            return wav, 0.1

        speed = emotion_speed(emotion, self.base_speed)
        with self._lock:
            if self.engine == "kokoro":
                return self._synth_kokoro(clean, speed)
            if self.engine == "piper":
                return self._synth_piper(clean, speed)
            if self.engine == "say":
                return self._synth_macos_say(clean, speed)
            if self.engine == "espeak":
                return self._synth_espeak(clean, speed)
            wav = make_silence_wav(max(0.25, min(4.0, len(clean) * 0.04)))
            return wav, wav_duration_seconds(wav)

    def _synth_kokoro(self, text: str, speed: float) -> Tuple[bytes, float]:
        import numpy as np

        kokoro = self._load_kokoro()
        samples, sample_rate = kokoro.create(text, voice=self.voice, speed=speed, lang="en-us")
        pcm = np.clip(samples, -1.0, 1.0)
        pcm16 = (pcm * 32767.0).astype(np.int16).tobytes()
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(int(sample_rate))
            wf.writeframes(pcm16)
        wav = buf.getvalue()
        return wav, wav_duration_seconds(wav)

    def _synth_piper(self, text: str, speed: float) -> Tuple[bytes, float]:
        length_scale = round(1.0 / max(0.5, speed), 3)
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            out_path = tf.name
        try:
            subprocess.run(
                [
                    "piper",
                    "--model",
                    self.piper_model,
                    "--length_scale",
                    str(length_scale),
                    "--output_file",
                    out_path,
                ],
                input=text.encode("utf-8"),
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=30,
            )
            wav = Path(out_path).read_bytes()
            return wav, wav_duration_seconds(wav)
        finally:
            try:
                os.unlink(out_path)
            except OSError:
                pass

    def _synth_macos_say(self, text: str, speed: float) -> Tuple[bytes, float]:
        rate_wpm = int(round(185 * speed))
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            out_path = tf.name
        try:
            cmd = [
                "say",
                "-v",
                self.voice,
                "-r",
                str(rate_wpm),
                "--file-format=WAVE",
                "--data-format=LEI16@22050",
                "-o",
                out_path,
                text,
            ]
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30)
            wav = Path(out_path).read_bytes()
            return wav, wav_duration_seconds(wav)
        finally:
            try:
                os.unlink(out_path)
            except OSError:
                pass

    def _synth_espeak(self, text: str, speed: float) -> Tuple[bytes, float]:
        binary = shutil.which("espeak-ng") or shutil.which("espeak")
        rate_wpm = int(round(170 * speed))
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            out_path = tf.name
        try:
            subprocess.run(
                [binary, "-v", self.voice, "-s", str(rate_wpm), "-w", out_path, text],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=30,
            )
            wav = Path(out_path).read_bytes()
            return wav, wav_duration_seconds(wav)
        finally:
            try:
                os.unlink(out_path)
            except OSError:
                pass


def create_app(synth: Tier1Synthesizer) -> Tuple[Flask, SocketIO]:
    app = Flask(__name__)
    socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

    @app.get("/ping")
    def ping():
        return "ok", 200

    @app.get("/health")
    def health():
        return jsonify(
            {
                "ok": True,
                "engine": synth.engine,
                "voice": synth.voice,
                "status": "ready",
            }
        )

    @socketio.on("tts_request_gateway")
    def handle_tts_request(data):
        payload = data if isinstance(data, dict) else {}
        task_id = payload.get("task_id", "")
        turn_id = payload.get("turn_id", "")
        raw_text = payload.get("text", "")

        emit("task_queued", {"task_id": task_id, "turn_id": turn_id})
        try:
            emotion, clean_text = parse_tagged_text(raw_text)
            wav_bytes, duration = synth.synthesize(clean_text, emotion=emotion)
            emit(
                "audio_ready",
                {
                    "task_id": task_id,
                    "turn_id": turn_id,
                    "audio": wav_bytes,
                    "audio_format": "wav",
                    "audio_duration": duration,
                    "text": clean_text,
                    "is_final": True,
                },
            )
        except Exception as exc:
            emit(
                "error",
                {
                    "task_id": task_id,
                    "turn_id": turn_id,
                    "error": str(exc),
                },
            )

    return app, socketio


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Amelie of the Tube — Tier 1 Lightweight TTS Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8002)
    parser.add_argument("--engine", default="auto", choices=["auto", "kokoro", "piper", "say", "espeak", "silence"])
    parser.add_argument("--voice", default="")
    parser.add_argument("--character", default="Amelie", help="Ignored alias for OpenAmika launcher compatibility")
    parser.add_argument("--kokoro-model", default="")
    parser.add_argument("--kokoro-voices", default="")
    parser.add_argument("--piper-model", default="")
    parser.add_argument("--speed", type=float, default=1.0)
    args = parser.parse_args(argv)

    synth = Tier1Synthesizer(
        engine=args.engine,
        voice=args.voice,
        kokoro_model=args.kokoro_model,
        kokoro_voices=args.kokoro_voices,
        piper_model=args.piper_model,
        base_speed=args.speed,
    )
    app, socketio = create_app(synth)
    print(f"[tier1-tts] engine={synth.engine} voice={synth.voice} listening on http://{args.host}:{args.port}")
    socketio.run(app, host=args.host, port=args.port, allow_unsafe_werkzeug=True)


if __name__ == "__main__":
    main()
