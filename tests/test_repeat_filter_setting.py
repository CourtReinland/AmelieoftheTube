"""Setup → You & Amika → "Skip what she just said": config/build_f.json "repeat_filter", saved through the brain's
/api/build_f/conversation (brain/f_controls.py) and the gateway's route of the same name (speech/api.py), and read by
po_contract.repeat_filter_on from her next reply. Offline: the brain's controls on a scratch folder, the gateway's two
functions lifted out of speech/api.py with a fake brain behind them."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import po_contract as pc  # noqa: E402
import test_f_bridge  # noqa: E402
import test_wipe_proxy_force as proxy  # noqa: E402


class Request:
    def __init__(self, method="GET", value=None):
        self.method, self.value = method, value
        self.headers = {"X-Build-F-Action": "conversation"}
        self.is_json = True

    def get_json(self, **kwargs):
        return self.value


class BrainRouteTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_f_bridge.BridgeTests()
        self.fixture.setUp()
        self.fixture.install()
        self.addCleanup(self.fixture.tearDown)
        self.g = self.fixture.g
        self.route = self.g["app"].view_functions["/api/build_f/conversation"]
        self.config = self.fixture.root / "config" / "build_f.json"

    def call(self, method="GET", value=None):
        self.g["request"] = Request(method, value)
        return self.route()

    def stored(self):
        return json.loads(self.config.read_text(encoding="utf-8"))

    def test_on_unless_the_file_says_false(self):
        self.assertIs(self.call()["repeat_filter"], True, "no key: on")
        for value, on in (("false", True), (0, True), (None, True), (False, False), (True, True)):
            document = self.stored()
            document["repeat_filter"] = value
            self.config.write_text(json.dumps(document), encoding="utf-8")
            self.assertIs(self.call()["repeat_filter"], on, value)

    def test_a_save_is_stored_and_read_on_her_next_reply(self):
        with mock.patch.object(pc, "BUILD_F_FILE", self.config):
            self.assertTrue(pc.repeat_filter_on())
            result = self.call("POST", {"repeat_filter": False})
            self.assertIs(result["repeat_filter"], False)
            self.assertIs(self.stored()["repeat_filter"], False)
            self.assertEqual(self.stored()["test_budget_usd"], 20, "the rest of build_f.json is kept")
            st = self.config.stat()
            os.utime(self.config, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))    # a new mtime within a tick
            self.assertFalse(pc.repeat_filter_on(), "her next reply reads it")
            self.assertEqual(pc.dedupe_blurt("Two new laptops. Can I try one?", "Two brand new laptops."),
                             "Two new laptops. Can I try one?", "off: only the echo of her quick line is cut")
            self.assertIs(self.call("POST", {"repeat_filter": True, "silence_remarks": "rare"})["repeat_filter"], True)
            self.assertTrue(pc.repeat_filter_on())
            self.assertEqual(self.g["SILENCE_REMARKS"], "rare")

    def test_anything_but_true_or_false_is_refused(self):
        for value in ("false", "off", 0, 1, None, [], {}):
            result = self.call("POST", {"repeat_filter": value})
            self.assertEqual(result[1], 400, value)
            self.assertEqual(result[0]["error"], "repeat_filter must be true or false.", value)
        self.assertNotIn("repeat_filter", self.stored())
        self.assertIn("repeat_filter", self.call("POST", {"x": 1})[0]["error"], "the refusal names what can be set")


class GatewayRouteTests(proxy.Gateway):
    def control(self, value):
        return proxy.Request(body=json.dumps(value).encode(), headers={"x-build-f-action": "conversation"})

    async def test_the_gateway_passes_it_both_ways(self):
        answer = {"ok": True, "silence_remarks": "normal", "choices": ["off", "rare", "normal"], "interval_s": 30,
                  "repeat_filter": False, "tts_first_audio_timeout_ms": 2000, "tts_sentence_timeout_ms": 10000}
        self.http.response = proxy.Response(data=answer)
        result = await self.ns["build_f_conversation_set"](self.control({"repeat_filter": False}))
        self.assertIs(result["repeat_filter"], False)
        self.assertEqual(self.http.calls[0][1]["json"], {"repeat_filter": False})
        self.http.response = proxy.Response(data=answer)
        self.assertIs((await self.ns["build_f_conversation_get"]())["repeat_filter"], False)


if __name__ == "__main__":
    unittest.main()
