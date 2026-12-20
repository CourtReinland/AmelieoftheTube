"""Tests for Amelie of the Tube Tier 1 Edge services (TTS + HLK-LD2450 sensor bridge)."""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestTier1TTS(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tts = _load_module("tier1_tts_server", ROOT / "servers" / "tier1-tts" / "server.py")

    def test_parse_tagged_text(self):
        emo, text = self.tts.parse_tagged_text("【happy2】.Oh, please.【Laugh】Like I'd buy that.")
        self.assertEqual(emo, "happy2")
        self.assertEqual(text, "Oh, please. Like I'd buy that.")

        emo2, text2 = self.tts.parse_tagged_text("[casual_playful] Awake already?")
        self.assertEqual(emo2, "casual_playful")
        self.assertEqual(text2, "Awake already?")

    def test_http_and_socketio_contract(self):
        synth = self.tts.Tier1Synthesizer(engine="silence")
        app, sio = self.tts.create_app(synth)

        client = app.test_client()
        resp = client.get("/ping")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_data(as_text=True), "ok")

        health = client.get("/health").get_json()
        self.assertTrue(health["ok"])
        self.assertEqual(health["engine"], "silence")

        sio_client = sio.test_client(app)
        sio_client.emit(
            "tts_request_gateway",
            {
                "task_id": "t-1",
                "turn_id": "turn-1-0",
                "text": "【playful】.Hey, don't ignore me.",
                "character_id": "Amelie",
                "audio_format": "wav",
            },
        )
        received = sio_client.get_received()
        names = [pkt["name"] for pkt in received]
        self.assertIn("task_queued", names)
        self.assertIn("audio_ready", names)

        audio_pkt = next(p for p in received if p["name"] == "audio_ready")["args"][0]
        self.assertEqual(audio_pkt["task_id"], "t-1")
        self.assertEqual(audio_pkt["audio_format"], "wav")
        self.assertTrue(audio_pkt["audio"].startswith(b"RIFF"))
        self.assertGreater(audio_pkt["audio_duration"], 0.0)
        self.assertEqual(audio_pkt["text"], "Hey, don't ignore me.")
        sio_client.disconnect()


class TestLD2450AndSensorBridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sensor_dir = str(ROOT / "servers" / "openamika-tube-sensors")
        if sensor_dir not in sys.path:
            sys.path.insert(0, sensor_dir)
        cls.ld = _load_module("ld2450", ROOT / "servers" / "openamika-tube-sensors" / "ld2450.py")
        cls.srv = _load_module("tube_sensors_server", ROOT / "servers" / "openamika-tube-sensors" / "server.py")

    def test_frame_roundtrip_and_stream_extraction(self):
        frame = self.ld.build_ld2450_frame([(-420, 1250, -15, 320), (600, 2100, 10, 400)])
        self.assertEqual(len(frame), 30)

        targets = self.ld.parse_ld2450_frame(frame)
        self.assertIsNotNone(targets)
        self.assertEqual(len(targets), 2)
        self.assertEqual(targets[0].x_mm, -420)
        self.assertEqual(targets[0].y_mm, 1250)
        self.assertEqual(targets[0].speed_cms, -15)
        self.assertEqual(targets[1].x_mm, 600)

        # Noisy prefix + complete frame + partial trailing frame
        buf = bytearray(b"\x01\x02\x99" + frame + frame[:10])
        extracted = self.ld.extract_frames(buf)
        self.assertEqual(len(extracted), 1)
        self.assertEqual(len(buf), 10)

    def test_gaze_and_lux_mapping(self):
        t_left = self.ld.RadarTarget(x_mm=-1000, y_mm=1000, speed_cms=0, dist_res_mm=0)
        gx, gy = self.ld.target_to_gaze(t_left, fov_deg=60.0)
        self.assertLess(gx, 0.0)
        self.assertGreaterEqual(gx, -1.0)
        self.assertGreaterEqual(gy, -0.2)

        gx_inv, _ = self.ld.target_to_gaze(t_left, fov_deg=60.0, invert_x=True)
        self.assertAlmostEqual(gx_inv, -gx, places=4)

        self.assertAlmostEqual(self.ld.lux_to_brightness(0.0), 0.22, places=2)
        self.assertAlmostEqual(self.ld.lux_to_brightness(200.0), 1.0, places=2)

    def test_sensor_state_and_http_api(self):
        events = []
        state = self.srv.SensorState(hold_s=5.0, away_min_s=10.0, on_presence_event=events.append)
        t = self.ld.RadarTarget(x_mm=300, y_mm=1000, speed_cms=0, dist_res_mm=0)

        self.assertEqual(state.update_from_targets([t], now=100.0), "entered")
        self.assertTrue(state.present)
        # Brief dropout under hold_s should keep present=True
        self.assertIsNone(state.update_from_targets([], now=103.0))
        self.assertTrue(state.present)
        # Past hold_s should emit "left"
        self.assertEqual(state.update_from_targets([], now=106.0), "left")
        self.assertFalse(state.present)
        self.assertEqual(events, ["entered", "left"])

        app = self.srv.create_app(state)
        client = app.test_client()
        r1 = client.post("/api/simulate", json={"present": True, "x_mm": -300, "y_mm": 900, "lux": 10})
        self.assertEqual(r1.status_code, 200)
        snap = client.get("/health").get_json()
        self.assertTrue(snap["ok"])
        self.assertEqual(snap["lux"], 10.0)
        self.assertLess(snap["brightness"], 0.7)


if __name__ == "__main__":
    unittest.main()
