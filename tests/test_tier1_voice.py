"""Tests for Amelie of the Tube Tier 1 Voice Activation (WakeGate + HTTP bridge)."""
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


class TestTier1VoiceActivation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        vdir = str(ROOT / "servers" / "tier1-voice")
        if vdir not in sys.path:
            sys.path.insert(0, vdir)
        cls.wg = _load_module("wake_gate", ROOT / "servers" / "tier1-voice" / "wake_gate.py")
        cls.srv = _load_module("tier1_voice_server", ROOT / "servers" / "tier1-voice" / "server.py")

    def test_wake_word_and_active_window(self):
        gate = self.wg.WakeGate(active_window_s=20.0)

        # Ignored without wake word
        r0 = gate.evaluate("pass me the screwdriver", now=100.0)
        self.assertFalse(r0.accepted)
        self.assertEqual(r0.reason, "no_wake_word")

        # Triggered by "Hey Amelie" and strips leading wake phrase
        r1 = gate.evaluate("Hey Amelie, what are you doing?", now=105.0)
        self.assertTrue(r1.accepted)
        self.assertTrue(r1.wake_matched)
        self.assertEqual(r1.text, "what are you doing?")

        # Follow-up within 20s active window accepted without wake word
        r2 = gate.evaluate("Tell me more about that.", now=118.0)
        self.assertTrue(r2.accepted)
        self.assertFalse(r2.wake_matched)
        self.assertEqual(r2.reason, "active_window")

        # Expired after 20s window
        r3 = gate.evaluate("Just talking to myself now.", now=150.0)
        self.assertFalse(r3.accepted)
        self.assertEqual(r3.reason, "no_wake_word")

    def test_always_listen_and_http_config(self):
        gate = self.wg.WakeGate(active_window_s=15.0)
        svc = self.srv.Tier1VoiceService(gate=gate, gateway_url="http://127.0.0.1:1")
        app = self.srv.create_app(svc)
        client = app.test_client()

        h = client.get("/health").get_json()
        self.assertTrue(h["ok"])
        self.assertFalse(h["always_listen"])

        cfg = client.post("/api/voice/config", json={"always_listen": True}).get_json()
        self.assertTrue(cfg["always_listen"])

        res = client.post("/api/voice/text", json={"text": "No wake word needed"}).get_json()
        self.assertTrue(res["accepted"])
        self.assertEqual(res["reason"], "always_listen")


if __name__ == "__main__":
    unittest.main()
