#!/usr/bin/env python3
"""Amelie of the Tube — Tier 1 Sensor Bridge (HLK-LD2450 mmWave Radar + Ambient Light).

Streams low-latency normalized gaze coordinates and presence state directly to the
Pepper's Ghost Tube UI over WebSocket (/ws/gaze), and optionally notifies OpenAmika's
brain when the user returns to an empty room.

Runs in two modes:
  - Hardware UART:  python server.py --port 8016 --serial /dev/ttyAMA0
  - Simulator:      python server.py --port 8016 --simulate

Endpoints:
  GET  /health        -> {"ok": true, "mode": ..., "present": ..., ...}
  GET  /api/state     -> live sensor state
  POST /api/simulate  -> override simulated target/lux {"present", "x_mm", "y_mm", "lux"}
  WS   /ws/gaze       -> JSON stream (~15 Hz) of {present, gaze_x, gaze_y, distance_m, brightness}
"""
from __future__ import annotations

import argparse
import json
import math
import threading
import time
from typing import Any, Dict, List, Optional

from flask import Flask, jsonify, request
from simple_websocket import ConnectionClosed, Server as WSServer

from ld2450 import (
    RadarTarget,
    extract_frames,
    lux_to_brightness,
    target_to_gaze,
)


class SensorState:
    def __init__(
        self,
        mode: str = "simulate",
        hold_s: float = 8.0,
        away_min_s: float = 300.0,
        smoothing: float = 0.22,
        invert_x: bool = False,
        on_presence_event=None,
    ) -> None:
        self.mode = mode
        self.hold_s = hold_s
        self.away_min_s = away_min_s
        self.smoothing = smoothing
        self.invert_x = invert_x
        self.on_presence_event = on_presence_event

        self._lock = threading.Lock()
        self.present = False
        self.gaze_x = 0.0
        self.gaze_y = 0.0
        self.distance_m: Optional[float] = None
        self.lux = 120.0
        self.brightness = lux_to_brightness(self.lux)
        self.targets: List[Dict[str, Any]] = []
        self._last_seen_ts = 0.0
        self._last_left_ts = 0.0
        self._manual_override: Optional[Dict[str, Any]] = None

    def update_from_targets(self, targets: List[RadarTarget], now: Optional[float] = None) -> Optional[str]:
        ts = time.monotonic() if now is None else now
        event: Optional[str] = None
        with self._lock:
            self.targets = [
                {"x_mm": t.x_mm, "y_mm": t.y_mm, "distance_m": t.distance_m}
                for t in targets
            ]
            if targets:
                closest = min(targets, key=lambda t: t.distance_m)
                tx, ty = target_to_gaze(closest, invert_x=self.invert_x)
                alpha = self.smoothing
                self.gaze_x = round(self.gaze_x * (1.0 - alpha) + tx * alpha, 4)
                self.gaze_y = round(self.gaze_y * (1.0 - alpha) + ty * alpha, 4)
                self.distance_m = closest.distance_m
                self._last_seen_ts = ts
                if not self.present:
                    self.present = True
                    away_dur = (ts - self._last_left_ts) if self._last_left_ts > 0 else self.away_min_s
                    if away_dur >= self.away_min_s:
                        event = "entered"
            else:
                if self.present and (ts - self._last_seen_ts) >= self.hold_s:
                    self.present = False
                    self._last_left_ts = ts
                    self.distance_m = None
                    event = "left"
                if not self.present:
                    # Gently drift gaze back to center when room is empty
                    self.gaze_x = round(self.gaze_x * 0.9, 4)
                    self.gaze_y = round(self.gaze_y * 0.9, 4)

        if event and self.on_presence_event:
            try:
                self.on_presence_event(event)
            except Exception:
                pass
        return event

    def set_lux(self, lux: float) -> None:
        with self._lock:
            self.lux = max(0.0, float(lux))
            self.brightness = lux_to_brightness(self.lux)

    def set_manual_override(self, payload: Optional[Dict[str, Any]]) -> None:
        with self._lock:
            self._manual_override = payload
            if payload and "lux" in payload and payload["lux"] is not None:
                self.lux = max(0.0, float(payload["lux"]))
                self.brightness = lux_to_brightness(self.lux)

    def get_manual_override(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return dict(self._manual_override) if self._manual_override else None

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "mode": self.mode,
                "present": self.present,
                "gaze_x": self.gaze_x,
                "gaze_y": self.gaze_y,
                "distance_m": self.distance_m,
                "lux": self.lux,
                "brightness": self.brightness,
                "targets": list(self.targets),
            }


def _start_simulator_thread(state: SensorState, stop_event: threading.Event) -> threading.Thread:
    def _loop():
        t0 = time.monotonic()
        while not stop_event.is_set():
            override = state.get_manual_override()
            if override is not None:
                if override.get("present", True):
                    x_mm = int(override.get("x_mm", 0))
                    y_mm = int(override.get("y_mm", 1200))
                    state.update_from_targets([RadarTarget(x_mm=x_mm, y_mm=y_mm, speed_cms=0, dist_res_mm=0)])
                else:
                    state.update_from_targets([])
            else:
                # Gentle natural figure-8 presence sweep for live desk testing
                dt = time.monotonic() - t0
                x_mm = int(math.sin(dt * 0.45) * 650)
                y_mm = int(1150 + math.cos(dt * 0.25) * 350)
                state.update_from_targets([RadarTarget(x_mm=x_mm, y_mm=y_mm, speed_cms=0, dist_res_mm=0)])
            stop_event.wait(0.066)  # ~15 Hz

    th = threading.Thread(target=_loop, daemon=True, name="ld2450-sim")
    th.start()
    return th


def _start_serial_thread(
    state: SensorState,
    serial_port: str,
    baudrate: int,
    stop_event: threading.Event,
) -> threading.Thread:
    def _loop():
        import serial  # pyserial (only needed in hardware UART mode)

        buf = bytearray()
        while not stop_event.is_set():
            try:
                with serial.Serial(serial_port, baudrate=baudrate, timeout=0.2) as ser:
                    while not stop_event.is_set():
                        chunk = ser.read(64)
                        if chunk:
                            buf.extend(chunk)
                            for targets in extract_frames(buf):
                                state.update_from_targets(targets)
            except Exception as exc:
                print(f"[tube-sensors] serial error on {serial_port}: {exc}; retrying in 2s")
                stop_event.wait(2.0)

    th = threading.Thread(target=_loop, daemon=True, name="ld2450-uart")
    th.start()
    return th


def _make_brain_notifier(brain_url: str):
    if not brain_url:
        return None
    import socketio

    def _notify(event: str) -> None:
        if event != "entered":
            return
        try:
            sio = socketio.Client(logger=False, engineio_logger=False)
            sio.connect(brain_url, wait_timeout=3)
            sio.emit(
                "inject",
                {
                    "text": "[Sensor: presence radar detected the user walking back into the room near your Tube.]",
                },
            )
            time.sleep(0.2)
            sio.disconnect()
        except Exception as exc:
            print(f"[tube-sensors] brain presence notify failed: {exc}")

    return _notify


def create_app(state: SensorState) -> Flask:
    app = Flask(__name__)

    @app.after_request
    def _cors(resp):
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        return resp

    @app.get("/health")
    @app.get("/api/state")
    def health():
        return jsonify(state.snapshot())

    @app.post("/api/simulate")
    def simulate():
        body = request.get_json(silent=True)
        if body is None or body == {}:
            state.set_manual_override(None)
            return jsonify({"ok": True, "override": None})
        state.set_manual_override(body)
        return jsonify({"ok": True, "override": body})

    @app.route("/ws/gaze", websocket=True)
    def ws_gaze():
        ws = WSServer.accept(request.environ)
        try:
            while True:
                ws.send(json.dumps(state.snapshot()))
                time.sleep(0.066)
        except ConnectionClosed:
            pass
        return ""

    return app


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Amelie of the Tube — Tier 1 Sensor Bridge")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8016)
    parser.add_argument("--serial", default="", help="UART device for HLK-LD2450 (e.g. /dev/ttyAMA0)")
    parser.add_argument("--baud", type=int, default=256000)
    parser.add_argument("--simulate", action="store_true", help="Run synthetic presence/gaze simulator")
    parser.add_argument("--invert-x", action="store_true", help="Invert horizontal gaze (e.g. Pepper's Ghost mirror)")
    parser.add_argument("--hold-s", type=float, default=8.0, help="Seconds before empty-room transition")
    parser.add_argument("--away-min-s", type=float, default=300.0, help="Min absence before greeting trigger")
    parser.add_argument("--brain-url", default="", help="Optional OpenAmika brain URL (e.g. http://127.0.0.1:5202)")
    args = parser.parse_args(argv)

    mode = "uart" if (args.serial and not args.simulate) else "simulate"
    notifier = _make_brain_notifier(args.brain_url)
    state = SensorState(
        mode=mode,
        hold_s=args.hold_s,
        away_min_s=args.away_min_s,
        invert_x=args.invert_x,
        on_presence_event=notifier,
    )
    stop_event = threading.Event()
    if mode == "uart":
        _start_serial_thread(state, args.serial, args.baud, stop_event)
    else:
        _start_simulator_thread(state, stop_event)

    app = create_app(state)
    print(f"[tube-sensors] mode={mode} listening on http://{args.host}:{args.port}")
    try:
        app.run(host=args.host, port=args.port, threaded=True, use_reloader=False)
    finally:
        stop_event.set()


if __name__ == "__main__":
    main()
