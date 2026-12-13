"""A deep reply laid out as labelled sections must speak only its speech (2026-11-10, Gemma 4 26B)."""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _po_support import extract_webui, prepare_prompt_namespace  # noqa: E402,F401
import po_contract as pc                                          # noqa: E402  (brain copy)
import hane_parser as hp                                          # noqa: E402

spec = importlib.util.spec_from_file_location("speech_po_contract", ROOT / "speech" / "po_contract.py")
spc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(spc)

# Some cases give her quick line, which the repeat filter cuts: read a config/build_f.json that is not there (the
# filter on), whatever the checkout's own file says after a Setup save.
_PINS = [mock.patch.object(mod, "BUILD_F_FILE", Path(tempfile.gettempdir()) / "openamika-tests-no-build_f" / "build_f.json")
         for mod in (pc, spc)]


def setUpModule():
    for pin in _PINS:
        pin.start()


def tearDownModule():
    for pin in _PINS:
        pin.stop()

QUICK = "Oh, please. Don't start with the sad routine now."
THOUGHT = "看到他居然用这种‘我很伤心’的语气，我真的忍不住噗嗤一声笑了出来。"
ACTION = "我靠在枕头上，发出一声轻微的、带着笑意的叹息。"
SAID = ("'Sam' and 'sample'? Really? That is such a stretch, even for you! Now, stop the 'poor me' act and just "
        "go to sleep.")
# live 2026-11-10 (Gemma 4 26B): the deep laid out "speech, thoughts and actions" as labelled quoted sections
RAW = ('[register_emotion]"thought"\n"' + THOUGHT + '"\n\n[register_emotion]"action"\n"' + ACTION + '"\n\n'
       '[register_emotion]"speech"\n"' + QUICK + " " + SAID + '"')


def streamed(raw, blurt, step=5):
    ex = hp.DeepSpeechExtractor()
    ex.set_blurt(blurt)
    parts = []
    for i in range(0, len(raw), step):
        parts.extend(ex.feed(raw[i:i + step]))
    parts.extend(ex.flush())
    return " ".join("".join(t for _, t in parts).split()), ex.segments


class SectionLabelTests(unittest.TestCase):
    def test_labelled_sections_speak_only_the_speech(self):
        for mod in (pc, spc):
            deep = mod.extract_deep(RAW, QUICK)
            self.assertEqual(deep["speech"], SAID, mod.__name__)
            self.assertIn(THOUGHT, deep["thought"])
            self.assertIn(ACTION, deep["thought"])

    def test_the_stream_says_what_the_brain_posts(self):
        for step in (1, 5, 9):
            spoken, segments = streamed(RAW, QUICK, step)
            self.assertEqual(spoken, SAID, step)
            self.assertEqual(segments, pc.extract_deep(RAW, QUICK)["segments"], step)

    def test_speech_that_starts_like_a_label_is_kept(self):
        raw = '[casual_smile]"Thinking of you, as always."'
        self.assertEqual(pc.extract_deep(raw)["speech"], "Thinking of you, as always.")
        self.assertEqual(streamed(raw, None)[0], "Thinking of you, as always.")

    def test_an_echo_keeps_the_quote_that_opens_the_next_phrase(self):
        for mod in (pc, spc):
            self.assertEqual(mod.dedupe_blurt(QUICK + " " + SAID, QUICK), SAID, mod.__name__)
            self.assertEqual(mod.strip_echo_tail('." Next'), "Next")


def both(raw, blurt=None):
    """(brain speech, brain thought, brain segments) and the voice's speech and segments for chunks of 1, 3, 7, whole."""
    deep = pc.extract_deep(raw, blurt)
    voices = [streamed(raw, blurt, step) for step in (1, 3, 7, len(raw) or 1)]
    return deep, voices


class OneWordLineTests(unittest.TestCase):
    """2026-12 review: "Thinking." was read as a label, dropped, and the line after it went to her thought."""

    def assert_said(self, raw, want, blurt=None):
        deep, voices = both(raw, blurt)
        self.assertEqual(deep["speech"], want, raw)
        for spoken, segments in voices:
            self.assertEqual(spoken, want, raw)
            self.assertEqual(segments, deep["segments"], raw)
        return deep

    def test_a_one_word_line_and_the_line_after_it_are_said(self):
        after = "Okay, I have it: take the 9:15 train."
        for word in ("Thinking.", "Thoughts?", "Think!", "Action!", "Say.", "Reply…", "Thinking…", "思考。", "表情！",
                     "说话？", "Thinking", "Action", "思考", "表情", "内心", "说话", "Say", "Reply", "(Thinking.)", "*Action!*",
                     "- Thinking...", "Thinking~", "(thinking)", "— Action —"):
            deep = self.assert_said(f'[casual_neutral]"{word}"\n[casual_happy]"{after}"',
                                    f"{pc.sanitize_speech(word)} {after}")
            self.assertNotIn(after, deep["thought"], word)

    def test_a_label_with_a_colon_counts_alone(self):
        deep = self.assert_said('[casual_neutral]"Thought:"\n[casual_neutral]"He looks tired."\n[casual_caring]"Go to bed."',
                                "Go to bed.")
        self.assertIn("He looks tired.", deep["thought"])
        deep = self.assert_said('[casual_neutral]"动作："\n"我靠在枕头上。"\n[casual_caring]"晚安。"', "晚安。")
        self.assertIn("我靠在枕头上。", deep["thought"])

    def test_bare_labels_count_once_the_reply_has_two(self):
        deep = self.assert_said('[casual_neutral]"thought"\n"He is teasing me."\n\n[casual_happy]"speech"\n'
                                '[casual_happy]"Oh, stop it."', "Oh, stop it.")
        self.assertIn("He is teasing me.", deep["thought"])

    def test_labels_in_a_row(self):
        # brain and voice used to disagree: the voice never asked a muted segment whether it was a label
        deep = self.assert_said('[casual_neutral]"thought"\n[casual_neutral]"action"\n[casual_happy]"She smiles and waves."\n'
                                '[casual_happy]"speech"\n[casual_happy]"Hi there!"', "Hi there!")
        self.assertEqual(deep["thought"], "She smiles and waves.")
        deep = self.assert_said('[casual_neutral]"Thinking"\n[casual_neutral]"Action"\n[casual_happy]"Run!"', "")
        self.assertEqual(deep["thought"], "Run!")
        self.assert_said('[casual_neutral]"thought"\n"A."\n[casual_neutral]"action"\n"B."\n[casual_happy]"speech"\n"C."\n'
                         '[casual_happy]"D."', "C. D.")

    def test_lines_that_wait_on_a_bare_word_keep_their_order_and_tone(self):
        raw = ('[casual_neutral]"Thinking"\n[casual_happy]"I have it."\n[casual_shy]"Take the blue one."\n'
               '[casual_playful]"Or both!"')
        deep = self.assert_said(raw, "Thinking I have it. Take the blue one. Or both!")
        self.assertEqual([s["tone"] for s in deep["segments"]],
                         ["casual_neutral", "casual_happy", "casual_shy", "casual_playful"])

    def test_a_line_that_starts_like_a_label_streams(self):
        raw = '[casual_smile]"Thoughtful of you to bring snacks, honestly."'
        ex = hp.DeepSpeechExtractor()
        early = []
        for i in range(len(raw) - 10):
            early.extend(ex.feed(raw[i]))
        self.assertTrue("".join(t for _, t in early).startswith("Thoughtful of you"))

    def test_what_is_written_as_a_label(self):
        for text, want in (("thought", ("thought", False)), ("Inner thought", ("thought", False)),
                           ("Speech:", ("speech", True)), ("动作：", ("action", True)), (" ACTION ", ("action", False)),
                           ("speech", ("speech", True)), ("台词", ("speech", True)), ("Say", ("speech", False)),
                           ("(thought)", ("thought", False)), ("— Thought —", ("thought", False)),
                           ("# Thought", ("thought", False)), ("<speech>", ("speech", True)), ("（动作）", ("action", False)),
                           ("[Thought:]", ("thought", True)), ("(Thought):", ("thought", True)), ("_thought_", ("thought", False)),
                           ("Thought -", ("thought", False))):
            self.assertEqual(pc.section_label(text), want, text)
        for text in ("Thinking.", "Thoughts?", "Action!", "thought, then", "【Sigh】thought", "Thought: no", "", "Thinking of you",
                     "(Thinking.)", "Thinking~", "— Action! —", "(thought) He", "inner-thought", "( )"):
            self.assertIsNone(pc.section_label(text), text)

    def test_a_label_is_held_for_as_long_as_it_may_be_one(self):
        for text in ("(thought)", "— Thought —", "# Thought", "<speech>", "（动作）", "[Thought:]", "(Thought):", "Inner thought",
                     "**Thought:**", "_thought_", "Thought -", "动作：", "Speech:"):
            for i in range(len(text) + 1):
                self.assertTrue(pc.could_be_section_label(text[:i]), (text, text[:i]))
        for text in ("(thought) He", "Thought -x", "Action!", "Thinking.", "Thought: no", "(sighs)", "Thinking~"):
            self.assertFalse(pc.could_be_section_label(text), text)


class LabelFormTests(unittest.TestCase):
    """2026-12 review of the fixes: labels in brackets, dashes or markdown were said, her thought with them, and a bare
    "speech" label alone was said and held her voice until the reply ended."""

    FORMS = (("(thought)", "(speech)"), ("*thought*", "*speech*"), ("Thought -", "Speech -"), ("— Thought —", "— Speech —"),
             ("<thought>", "<speech>"), ("THOUGHT", "SPEECH"), ("Inner thought", "Spoken"), ("「心理」", "「台词」"),
             ("（动作）", "（台词）"), ("Thought:", "Speech:"), ("**Thought**", "**Speech**"), ("_thought_", "_speech_"),
             ("# Thought", "# Speech"), ("**Thought:**", "**Speech:**"))

    def test_wrapped_labels_keep_her_thought_out_of_her_voice(self):
        for thought_label, speech_label in self.FORMS:
            raw = (f'[casual_neutral]"{thought_label}"\n"He looks tired, I should be gentle."\n'
                   f'[casual_caring]"{speech_label}"\n[casual_caring]"Go to bed."')
            deep = OneWordLineTests.assert_said(self, raw, "Go to bed.")
            self.assertIn("He looks tired, I should be gentle.", deep["thought"], thought_label)

    def test_a_lone_speech_label_is_not_said_and_does_not_hold_her_voice(self):
        line = "Hi! I missed you. How was the trip? Tell me everything, from the start."
        for label in ("speech", "Speech", "(speech)", "台词", "Dialogue"):
            raw = f'[casual_happy]"{label}"\n[casual_happy]"{line}"\n\n我心想：他回来了，我好开心。'
            OneWordLineTests.assert_said(self, raw, line)
            ex = hp.DeepSpeechExtractor()
            said = ""
            for i, ch in enumerate(raw):
                said += "".join(t for _, t in ex.feed(ch))
                if "Hi" in said:
                    break
            self.assertLess(i, raw.index("from the start"), label)


if __name__ == "__main__":
    unittest.main()
