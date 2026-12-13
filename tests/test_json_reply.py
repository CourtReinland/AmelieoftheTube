"""A deep reply written as one JSON object of sections speaks only its speech (2026-11-10, Gemma 4 26B)."""
import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _po_support import extract_webui, prepare_prompt_namespace  # noqa: E402,F401
import po_contract as pc                                          # noqa: E402  (brain copy)
import hane_parser as hp                                          # noqa: E402

spec = importlib.util.spec_from_file_location("speech_po_contract", ROOT / "speech" / "po_contract.py")
spc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(spc)

THOUGHT = "我看着屏幕上他那句带点挑衅又带点调皮的提问，忍不住轻笑出声。"
ACTION = "I lean back against my pillow, letting out a soft, amused breath."
LINES = ["Oh, is that the real question now?", "Now, go to bed. For real this time. Goodnight!"]
RAW = json.dumps({"thought": THOUGHT, "action": ACTION,
                  "speech": f'[casual_playful]"{LINES[0]}" [casual_smirking]"{LINES[1]}"'}, ensure_ascii=False, indent=2)


def streamed(raw, step):
    ex = hp.DeepSpeechExtractor()
    parts = []
    for i in range(0, len(raw), step):
        parts.extend(ex.feed(raw[i:i + step]))
    parts.extend(ex.flush())
    return " ".join("".join(t for _, t in parts).split()), ex.segments


class JsonReplyTests(unittest.TestCase):
    def test_json_sections_speak_only_the_speech(self):
        for mod in (pc, spc):
            deep = mod.extract_deep(RAW)
            self.assertEqual(deep["speech"], " ".join(LINES), mod.__name__)
            self.assertIn(THOUGHT, deep["thought"])
            self.assertIn(ACTION, deep["thought"])
            self.assertNotIn('"thought"', deep["thought"])

    def test_the_stream_says_what_the_brain_posts(self):
        for step in (1, 7):
            spoken, segments = streamed(RAW, step)
            self.assertEqual(spoken, " ".join(LINES), step)
            self.assertEqual(segments, pc.extract_deep(RAW)["segments"], step)

    def test_plain_speech_in_json_gets_the_default_tone(self):
        raw = json.dumps({"speech": "Goodnight, Sam.", "thought": "他终于要睡了。"}, ensure_ascii=False)
        deep = pc.extract_deep(raw)
        self.assertEqual(deep["speech"], "Goodnight, Sam.")
        self.assertEqual(deep["segments"][0]["tone"], pc.DEFAULT_EMOTION)

    def test_a_reply_that_is_not_json_is_unchanged(self):
        raw = '[casual_smile]"{curly} is fine."'
        self.assertEqual(pc.normalize_deep_raw(raw), raw)


# Replies that open with a brace or a fence but are no object of sections the brain rewrites. The voice used to hold
# each one whole and then call itself on the unchanged text until Python's recursion limit (2026-12 review): she said
# nothing and her loading emote stayed on.
NOT_SECTIONS = [
    '```\n[casual_happy]"Sure, here it is."\n```',
    '```python\nprint(1)\n```\n[casual_happy]"That prints one."',
    '{laughs} [casual_happy]"Okay, okay."',
    '{"speech": "Hi there", ',
    '{"text": "Hi there"}',
    '{"speech": ""}',
    '  \n{ "speech" [casual_happy]"Nope."',
]
SECTIONS = [
    json.dumps({"speech": '{giggles} [casual_happy]"You came back!"'}),
    '```json\n' + json.dumps({"thought": "他回来了。", "speech": "Welcome back."}, ensure_ascii=False) + '\n```',
    '{"speech": "Hi there."}',
]


def voice(raw, step):
    ex = hp.DeepSpeechExtractor()
    chunks = [raw] if step is None else [raw[i:i + step] for i in range(0, len(raw), step)]
    parts = []
    for chunk in chunks:
        parts.extend(ex.feed(chunk))
    parts.extend(ex.flush())
    return " ".join("".join(t for _, t in parts).split()), ex


class BraceAndFenceTests(unittest.TestCase):
    def test_the_voice_says_what_the_brain_posts(self):
        for raw in NOT_SECTIONS + SECTIONS:
            want = pc.extract_deep(raw)
            for step in (1, 3, 7, None):
                with self.assertNoLogs("yumeha", "ERROR"):
                    spoken, ex = voice(raw, step)
                self.assertTrue(ex._finished, (raw, step))
                self.assertEqual(spoken, want["speech"], (raw, step))
                self.assertEqual(ex.segments, want["segments"], (raw, step))

    def test_what_the_brain_reads(self):
        self.assertEqual(pc.extract_deep(NOT_SECTIONS[0])["speech"], "Sure, here it is.")
        self.assertEqual(pc.extract_deep(NOT_SECTIONS[2])["speech"], "Okay, okay.")
        self.assertEqual(pc.extract_deep(SECTIONS[0])["speech"], "You came back!")
        self.assertEqual(pc.extract_deep(SECTIONS[1])["speech"], "Welcome back.")
        self.assertIn("他回来了。", pc.extract_deep(SECTIONS[1])["thought"])

    def test_a_reply_that_only_opens_with_a_fence_streams(self):
        raw = NOT_SECTIONS[0]
        ex = hp.DeepSpeechExtractor()
        early = ex.feed("```\n")
        for i in range(4, raw.index("\n```")):
            early.extend(ex.feed(raw[i]))
        self.assertIn("Sure, here it is.", "".join(t for _, t in early), "spoken before the closing fence arrives")

    def test_a_brace_that_opens_no_object_streams(self):
        raw = '{laughs} [casual_happy]"Okay, okay, you win this one."'
        ex = hp.DeepSpeechExtractor()
        early = []
        for i in range(0, len(raw) - 12):
            early.extend(ex.feed(raw[i]))
        self.assertIn("Okay, okay", "".join(t for _, t in early))

    def test_what_could_still_be_an_object(self):
        for head in ("", " ", "`", "``", "```", "```js", "```json\n", "{", "{ ", '{"', '{"spee', '{"speech"', '{"speech":',
                     '{"a\\"b"', "{}"):
            self.assertTrue(pc.could_be_json_reply(head), head)
        for head in ("[", "Hi", "```\n[", "```python\nprint", "{l", "{ laughs", '{"speech" [', "``x", "``` {x"):
            self.assertFalse(pc.could_be_json_reply(head), head)

    def test_deep_nesting_does_not_raise(self):
        raw = '{"speech": ' + "[" * 5000 + "]" * 5000 + "}"
        self.assertEqual(pc.normalize_deep_raw(raw), raw)
        self.assertEqual(pc.extract_deep(raw)["speech"], "")
        self.assertEqual(spc.normalize_deep_raw(raw), raw)
        for step in (None, 97):
            with self.assertNoLogs("yumeha", "ERROR"):
                spoken, ex = voice(raw, step)
            self.assertEqual(spoken, "")
            self.assertTrue(ex._finished)


if __name__ == "__main__":
    unittest.main()
