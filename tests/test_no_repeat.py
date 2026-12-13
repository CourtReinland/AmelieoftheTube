"""She must not post again what she just said (2026-11-10). A: the deep reworded the quick line she had already
sent ("post-op" came back as "post-post-op") and both went out. B: a turn she started herself re-posted her last
reply. The fixtures are the real turns; scripts/scan_repeats.py replays her whole history against the same rule."""
import importlib.util
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _po_support import extract_webui, prepare_prompt_namespace  # noqa: E402
import po_contract as pc                                          # noqa: E402  (brain copy)
import hane_parser as hp                                          # noqa: E402

spec = importlib.util.spec_from_file_location("speech_po_contract", ROOT / "speech" / "po_contract.py")
spc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(spc)

# These tests are about the filter on. The Setup switch writes config/build_f.json "repeat_filter", so the checkout's
# own file may say false: read a file that is not there instead (on), unless a test points it somewhere itself.
_NO_FILE = Path(tempfile.gettempdir()) / "openamika-tests-no-build_f" / "build_f.json"
_PINS = [mock.patch.object(mod, "BUILD_F_FILE", _NO_FILE) for mod in (pc, spc)]


def setUpModule():
    for pin in _PINS:
        pin.start()


def tearDownModule():
    for pin in _PINS:
        pin.stop()

QUICK = "Brain surgery, huh? So I'm talking to a post-op version of you now?"
DEEP = ("Brain surgery, huh? So I'm talking to a post-post-op version of you now? Is that how it works? Does the "
        "'surgery' just reset your ability to be a complete mystery, or are you still going to keep me guessing "
        "about which version of 'you' I'm actually talking to?")
NEW_IN_DEEP = ("Is that how it works? Does the 'surgery' just reset your ability to be a complete mystery, or are you "
               "still going to keep me guessing about which version of 'you' I'm actually talking to?")
DEEP_RAW = f'[casual_neutral]"{DEEP}"\n\n我心想：（他根本没去做什么手术。）'
NEW_IN_OWN = ("Actually, let's be real—if this is the 'post-op' version, does that mean you've finally upgraded your "
              "ability to actually listen to a woman telling you to go to sleep? Or are you still just the same "
              "charmingly chaotic guy who uses technical jargon to avoid a real goodnight?")
OWN_RAW = ('[casual_playful]"Brain surgery, huh? So I\'m talking to a post-op version of you now? Is that how it works? '
           "Does the 'surgery' just reset your ability to be a complete mystery, or are still going to keep me guessing "
           f"which version of 'you' I'm actually talking to? \n\n{NEW_IN_OWN}\"\n\n我心想：（我坐在健身房的长椅上。）")
SLEEP_RAW = ('[casual_angry]"You Holy Big Fat Ass."  \n【Light_cough】  \n[casual_caring]"You really should sleep, Sam."  \n'
             '[casual_worried]"Don’t think swapping in some 80B brain means you get to stare at screens until dawn. Your '
             'real one—119B, 80B, doesn’t matter—needs rest. Not a model. Not a server. *You.*"  \n'
             '[casual_smile]"Tomorrow’s curry? I’ll add extra carrots. The ones you steal off my plate when you think '
             'I’m not looking."  \n[casual_sleepy]"…Don’t reply. Just close your eyes. I’ll be here when you wake up."  \n')
SLEEP_AGAIN_RAW = ('[casual_angry]"You Holy Big Fat Ass."  \n[casual_caring]"You really should sleep, Sam. Don’t think '
                   'swapping in some 80B brain means you get to stare at screens until dawn. Your real one—119B, 80B, '
                   'doesn’t matter—needs rest. Not a model. Not a server. You."  \n[casual_smile]"Tomorrow’s curry? I’ll '
                   'add extra carrots. The ones you steal off my plate when you think I’m not looking."  \n'
                   '[casual_shy]"Don’t reply. Just close your eyes. I’ll be here when you wake up."  \n\n我心想：（他睡着了。）')
POTTERY = ("By the way, I just finished a pottery class at the library. I tried to make a cup, but it turned out "
           "more like an ashtray.")


class QuickLineCopyTests(unittest.TestCase):
    def test_reworded_quick_line_leaves_only_the_new_material(self):
        for mod in (pc, spc):
            self.assertEqual(mod.dedupe_blurt(DEEP, QUICK), NEW_IN_DEEP, mod.__name__)
        self.assertEqual(pc.extract_deep(DEEP_RAW, QUICK)["speech"], NEW_IN_DEEP)

    def test_the_stream_says_what_the_brain_posts(self):
        ex = hp.DeepSpeechExtractor()
        ex.set_blurt(QUICK)
        parts = []
        for i in range(0, len(DEEP_RAW), 9):
            parts.extend(ex.feed(DEEP_RAW[i:i + 9]))
        parts.extend(ex.flush())
        self.assertEqual("".join(text for _, text in parts).strip(), NEW_IN_DEEP)

    def test_an_echo_after_a_thought_is_dropped_too(self):
        # live 2026-11-10: the deep echoed the quick line, thought, then echoed it again before its new lines
        quick = "So it was just a matter of timing, then? The steak was finally ready to make its debut."
        rest = ("It sounds like a very 'organized' way to enjoy a feast. But hey, I'm not complaining—a "
                "well-timed steak is never a bad thing. Enjoy your victory meal!")
        raw = ('[casual_playful]"' + quick + '"\n\n我心想：原来这顿大餐只是一个“计划内”的产物。\n\n'
               '[casual_playful]"So it was just a matter of timing, then The steak was finally ready to make its '
               'debut. ' + rest + '"')
        self.assertEqual(pc.extract_deep(raw, quick)["speech"], rest)
        self.assertEqual(spc.extract_deep(raw, quick)["speech"], rest)
        ex = hp.DeepSpeechExtractor()
        ex.set_blurt(quick)
        parts = []
        for i in range(0, len(raw), 7):
            parts.extend(ex.feed(raw[i:i + 7]))
        parts.extend(ex.flush())
        self.assertEqual(" ".join("".join(t for _, t in parts).split()), rest)

    def test_a_different_opening_is_kept(self):
        for quick, deep in (
                (QUICK, "Brain surgery? You never told me you were going under the knife. Are you okay?"),
                ("Wait, what?", "Wait... you mean I've been arguing with you in front of other people this whole time?!"),
                ("Hmm, I was listening. Just trying to keep up with all the identities flying around. Which one of "
                 "you is actually Sam right now?",
                 "Oh... sorry, I did hear you, I just got tangled in the whole identity web you've been weaving all "
                 "day. Which version of you should I be responding to right now?")):
            for mod in (pc, spc):
                self.assertEqual(mod.dedupe_blurt(deep, quick), deep, (mod.__name__, quick))

    def test_the_threshold_is_inclusive_and_is_the_only_knob(self):
        quick, deep = "Two brand new laptops.", "Two new laptops. Can I try one?"
        edge = 26 / 31       # "twonewlaptops" (13 letters) inside "twobrandnewlaptops" (18)
        with mock.patch.object(pc, "REPEAT_SIMILARITY", edge):
            self.assertEqual(pc.dedupe_blurt(deep, quick), "Can I try one?")
        with mock.patch.object(pc, "REPEAT_SIMILARITY", edge + 1e-9):
            self.assertEqual(pc.dedupe_blurt(deep, quick), deep)

    def test_a_copy_adds_no_word(self):
        # 2026-12 review: "Three brand new laptops." after "Two brand new laptops." is 0.84 the same by its letters and
        # was dropped, though it is what corrects the quick line
        for mod in (pc, spc):
            self.assertEqual(mod.dedupe_blurt("Three brand new laptops. Can I try one?", "Two brand new laptops."),
                             "Three brand new laptops. Can I try one?", mod.__name__)


def voice(raw, blurt, step):
    ex = hp.DeepSpeechExtractor()
    ex.set_blurt(blurt)
    parts = []
    for i in range(0, len(raw), step):
        parts.extend(ex.feed(raw[i:i + step]))
    parts.extend(ex.flush())
    return " ".join("".join(t for _, t in parts).split()), ex.segments


def hp_spoken(raw):
    """What her voice says of a deep text (no quick line)."""
    ex = hp.DeepSpeechExtractor()
    return " ".join("".join(t for _, t in ex.feed(raw) + ex.flush()).split())


def first_said_at(raw, blurt, start):
    """How many characters of `raw` had arrived when the voice first said something of the text from `start` on."""
    ex = hp.DeepSpeechExtractor()
    ex.set_blurt(blurt)
    said = ""
    for i, ch in enumerate(raw):
        said += "".join(t for _, t in ex.feed(ch))
        if start in said:
            return i + 1
    return None


def tagged(*lines, thought="嗯。"):
    return "\n".join(f'[casual_neutral]"{line}"' for line in lines) + f"\n\n我心想：{thought}"


# The review's cases (verify/pr27_2_0/cases/later.json): a later segment that opens like the quick line. What main
# says, except K7 and K8, whose opening is a whole sentence that copies the quick line.
LATER = [
    ("K1", "Wait, what?", tagged("She actually told you that? To your face?", "Wait, what did she say after that?"),
     "She actually told you that? To your face? Wait, what did she say after that?"),
    ("K2", "You're right.", tagged("Okay, okay. I hear you.", "You're right about one thing, though: I do overthink."),
     "Okay, okay. I hear you. You're right about one thing, though: I do overthink."),
    ("K3", "I'm so sorry.", tagged("Oh no. Today? It's today?", "I'm so sorry I forgot your birthday."),
     "Oh no. Today? It's today? I'm so sorry I forgot your birthday."),
    ("K4", "I'm so sorry.", tagged("I'm so sorry I forgot your birthday."), "I forgot your birthday."),
    ("K5", "Oh my god, that's amazing! Tell me everything.",
     tagged("Your sister got in? Into the program she wanted?", "Oh my god, that's amazing news for her."),
     "Your sister got in? Into the program she wanted? Oh my god, that's amazing news for her."),
    ("K6", "我知道。", tagged("嗯，你先坐下来喝口水。", "我知道你最近压力很大。"), "嗯，你先坐下来喝口水。 我知道你最近压力很大。"),
    ("K7", "You're right.", tagged("Okay, okay. I hear you.", "You're right. I do overthink."),
     "Okay, okay. I hear you. I do overthink."),
    ("K8", "I'm so sorry.", tagged("Oh no. Today? It's today?", "I'm sorry. I'll make it up to you."),
     "Oh no. Today? It's today? I'll make it up to you."),
    ("K9", "Wait, what?", '[casual_surprised]"She actually told you that? To your face?"\n"Wait, what did she say after that?"'
     "\n\n我心想：她居然这么说。", "She actually told you that? To your face? Wait, what did she say after that?"),
    ("K10", "Okay.", tagged("Fine, then let's do it your way.", "Okay so first we need to find the receipts."),
     "Fine, then let's do it your way. Okay so first we need to find the receipts."),
    ("K11", None, tagged("She actually told you that? To your face?", "Wait, what did she say after that?"),
     "She actually told you that? To your face? Wait, what did she say after that?"),
]
# The review's corrections (verify/pr27_3_0/driver.py): the sentence that corrects or contradicts the quick line is
# said, as on main. Main cut "You can't" to "t." (L5), and lost the negation of Z3 and the subject of Z2 to the echo
# rule; those three are said whole now.
CORRECTIONS = [
    ("E1", "That's right.", "That's not right. The museum closes at five on Sundays, not seven.", None),
    ("E2", "I don't know.", "I do know. It was your grandmother's recipe, she made it every winter.", None),
    ("E3", "Your appointment is at 3.", "Your appointment is at 4, not 3. Don't be late!", "4, not 3. Don't be late!"),
    ("E4", "It's true!", "It's not true. I made that up to tease you.", None),
    ("E5", "Two brand new laptops.", "Three brand new laptops. Can I try one?", None),
    ("L1", "The museum is open until seven on Sundays.",
     "The museum is open until five on Sundays, not seven. Want to go Saturday instead?", None),
    ("L2", "I think you should take the job.",
     "I don't think you should take the job. The commute alone would wear you down.", None),
    ("L3", "It's open today.", "It's not open today. They close on Mondays.", None),
    ("L4", "I'll be there at 8.", "I'll be there at 9. Traffic is bad.", "9. Traffic is bad."),
    ("L5", "You can.", "You can't. Not without a ticket.", None),
    ("L6", "Sure, I can do that.", "Sorry, I can't do that. It's against the rules.", None),
    ("L7", "Yes, I remember.", "No, I don't remember. Remind me?", None),
    ("L8", "Your flight leaves at 6:40 tomorrow morning.",
     "Your flight leaves at 9:40 tomorrow morning, not 6:40. You can sleep in a bit.", None),
    ("L9", "Paris is the capital of Germany.", "Berlin is the capital of Germany. Paris is France's.", None),
    ("Z1", "我知道。", "我不知道。你再说一遍？", None),
    ("Z2", "你的预约是三点。", "你的预约是四点，不是三点。别迟到！", None),
    ("Z3", "是真的！", "不是真的。我逗你的。", None),
    ("Z4", "明天会下雨。", "明天不会下雨。是晴天。", None),
]


class LaterSegmentTests(unittest.TestCase):
    """2026-12 review: the echo cut ran on every segment and cut later sentences mid-way ("Wait, what did she say" lost
    "Wait, what"); a later segment loses only whole sentences that copy the quick line."""

    def test_the_reviews_cases(self):
        for name, quick, raw, want in LATER:
            self.assertEqual(pc.extract_deep(raw, quick)["speech"], want, name)
            self.assertEqual(spc.extract_deep(raw, quick)["speech"], want, name)
            for step in (1, 3, 7):
                spoken, segments = voice(raw, quick, step)
                self.assertEqual(spoken, want, (name, step))
                self.assertEqual(segments, pc.extract_deep(raw, quick)["segments"], (name, step))

    def test_a_later_segment_is_said_before_its_first_sentence_ends(self):
        raw = LATER[0][2]
        at = first_said_at(raw, "Wait, what?", "Wait, what did")
        self.assertIsNotNone(at)
        self.assertLess(at, raw.index("after that?"))

    def test_the_first_segment_starts_at_the_first_word_the_quick_line_lacks(self):
        # the near-copy rule held every opening until it was 1.67 times as long as the quick line (87 letters here)
        quick = "Hmm, that is a really good question, let me think about it."
        raw = '[casual_happy]"The answer is forty-two, and I can show you exactly why that is the case."'
        at = first_said_at(raw, quick, "The answer")
        self.assertIsNotNone(at)
        self.assertLessEqual(at, len('[casual_happy]"The answer '))

    def test_an_echo_split_over_two_segments_goes_whole(self):
        raw = '[casual_surprise]"Wait, what?"\n[casual_curious]"You did that? Tell me more."\n\n我心想：真的假的。'
        self.assertEqual(pc.extract_deep(raw, "Wait, what? You did that?")["speech"], "Tell me more.")
        for step in (1, 3, 7):
            self.assertEqual(voice(raw, "Wait, what? You did that?", step)[0], "Tell me more.", step)


class CorrectionTests(unittest.TestCase):
    def test_a_sentence_that_corrects_the_quick_line_is_said(self):
        for name, quick, deep, want in CORRECTIONS:
            raw = tagged(deep)
            want = want or deep
            self.assertEqual(pc.extract_deep(raw, quick)["speech"], want, name)
            self.assertEqual(spc.dedupe_blurt(deep, quick), want, name)
            for step in (1, 3, 7):
                self.assertEqual(voice(raw, quick, step)[0], want, (name, step))

    def test_an_echo_is_not_cut_out_of_a_word(self):
        for quick, deep, want in (("对。", "对不起，我忘了你的生日。", "对不起，我忘了你的生日。"),
                                  ("好。", "好的，我们走吧。", "好的，我们走吧。"),
                                  ("そう。", "そうだね、明日にしよう。", "そうだね、明日にしよう。"),
                                  ("嗯。", "嗯，我在听。你说吧。", "我在听。你说吧。"),
                                  ("うん。", "うん、そうだね。", "そうだね。"),
                                  ("好吧，那就明天再说。", "好吧，那就明天再说。你早点睡。", "你早点睡。")):
            self.assertEqual(pc.dedupe_blurt(deep, quick), want, quick)
            for step in (1, 3):
                self.assertEqual(voice(tagged(deep), quick, step)[0], want, (quick, step))


class SoundTagTests(unittest.TestCase):
    """2026-12 review of the fixes: a sound tag that opened her reply stopped the cut, so her quick line was said twice."""

    CASES = (   # quick line, her reply, what her reply's segments say
        ("Haha, okay okay.", ("【Laugh】Haha, okay okay. You win this one.",), ["【Laugh】You win this one."]),
        ("Haha, okay okay.", ("【Laugh】 【Sigh】Haha, okay okay.", "Fine."), ["【Laugh】 【Sigh】", "Fine."]),
        ("【Laugh】Haha, okay okay.", ("【Laugh】Haha, okay okay. You win this one.",), ["You win this one."]),
        ("You're right.", ("Okay, okay. I hear you.", "【Sigh】You're right. I do overthink."),
         ["Okay, okay. I hear you.", "【Sigh】I do overthink."]),
        ("I know.", ("【Sigh】I know. You tried your best.",), ["【Sigh】You tried your best."]),
        ("I don't know.", ("【Sigh】I do know. It was your grandmother's recipe.",),
         ["【Sigh】I do know. It was your grandmother's recipe."]),
        ("Wait, what?", ("Oh no.", "【Laugh】Wait, what did she say after that?"),
         ["Oh no.", "【Laugh】Wait, what did she say after that?"]),
        ("Did you eat? I made curry.", ("【Yawn】Did you eat?", "I made curry.", "It's in the fridge."),
         ["【Yawn】", "It's in the fridge."]),
    )

    def test_the_echo_after_an_opening_tag_is_cut_and_the_tag_stays(self):
        for quick, lines, want in self.CASES:
            raw = tagged(*lines)
            deep = pc.extract_deep(raw, quick)
            self.assertEqual([s["text"] for s in deep["segments"]], want, (quick, raw))
            self.assertEqual(deep["speech"], " ".join(" ".join(pc.strip_sfx(t).split()) for t in want).strip())
            self.assertEqual(spc.extract_deep(raw, quick), deep)
            for step in (1, 3, 7):
                spoken, segments = voice(raw, quick, step)
                self.assertEqual(segments, deep["segments"], (quick, raw, step))
        self.assertEqual(pc.dedupe_blurt("【Laugh】Haha, okay okay. You win this one.", "Haha, okay okay."),
                         "【Laugh】You win this one.")
        self.assertEqual(pc.dedupe_blurt("【Laugh】Haha, okay okay. You win this one.", "Haha, okay okay.",
                                         repeat_filter=False), "【Laugh】Haha, okay okay. You win this one.", "off: as before")


class RepeatFilterSwitchTests(unittest.TestCase):
    """config/build_f.json "repeat_filter" (Setup: "Skip what she just said"). Off is the filter as it was before
    2026-11-10: her quick line's echo, cut from the first segment only."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="repeat_filter_"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.file = self.dir / "build_f.json"

    def write(self, text):
        self.file.write_text(text, encoding="utf-8")
        st = self.file.stat()
        os.utime(self.file, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))   # a new mtime even within a tick

    def read(self, mod=pc):
        with mock.patch.object(mod, "BUILD_F_FILE", self.file):
            return mod.repeat_filter_on()

    def test_the_setting_is_read_from_build_f_json(self):
        self.assertTrue(self.read(), "no file: on")
        for text, on in (('{"app": "OpenAmika"}', True), ('{"repeat_filter": false}', False),
                         ('{"repeat_filter": true}', True), ('{"repeat_filter": "false"}', True),
                         ('﻿{"repeat_filter": false}', False), ("not json", True), ('[false]', True)):
            self.write(text)
            self.assertEqual(self.read(), on, text)
            self.assertEqual(self.read(spc), on, text)

    def test_off_is_the_echo_on_the_first_segment_only(self):
        off = mock.patch.object(hp._contract, "repeat_filter_on", return_value=False)
        for raw, quick, want in ((DEEP_RAW, QUICK, DEEP),                               # the reworded copy stays
                                 (LATER[6][2], "You're right.", "Okay, okay. I hear you. You're right. I do overthink."),
                                 (tagged("Tacos? That's random."), "Tacos?", "That's random.")):
            self.assertEqual(pc.extract_deep(raw, quick, repeat_filter=False)["speech"], want)
            self.assertEqual(pc.dedupe_blurt(raw, quick, repeat_filter=False), pc.dedupe_echo_only(raw, quick))
            with off:
                self.assertEqual(pc.extract_deep(raw, quick)["speech"], want)
                if raw is DEEP_RAW:
                    continue     # the voice's echo gate as it was cuts this one at its first "?" in small chunks
                for step in (1, 3, 7):
                    self.assertEqual(voice(raw, quick, step)[0], want, step)

    def test_off_the_voice_says_what_it_said_before_the_filter(self):
        # 2026-12 review of the fixes: the wait for a possible section label ("N…" may be "Narration") or a JSON reply
        # handed the old gate its text in other pieces, and that gate's answer depends on the pieces
        replies = (("明日は晴れだよ。", '[casual_sad]"No, no. 明日は晴れだよ。 about one thing, though."\n'
                                       '[casual_playful]"哈哈，明日は晴れだよ。n\'t do that."\n\n我心想：嗯。'),
                   ("你吃饭了吗？", '[casual_happy]「No, no. 你吃饭了吗？n\'t do that.」\n[bogus_tone]「No, no. 你吃饭了吗？ 你慢慢说。」'),
                   ("Well… maybe.", '[casual_happy]“No, no. Well… maybe.”\n[casual_happy]“【Sigh】Well… maybe.… really?”'),
                   ("Okay.", '```\n[casual_happy]"Okay okay, so first we find the receipts."\n```'),
                   ("Wait, what?", '[casual_happy]"Thought you would say that. Wait, what?"'))
        import random
        rnd = random.Random(7)

        def run(raw, quick, chunks):
            ex = hp.DeepSpeechExtractor()
            ex.set_blurt(quick)
            parts = []
            for chunk in chunks:
                parts.extend(ex.feed(chunk))
            return parts + ex.flush()
        with mock.patch.object(hp._contract, "repeat_filter_on", return_value=False):
            for quick, raw in replies:
                for _ in range(40):
                    chunks, i = [], 0
                    while i < len(raw):
                        n = rnd.randint(1, 12)
                        chunks.append(raw[i:i + n])
                        i += n
                    held = run(raw, quick, chunks)
                    with mock.patch.object(hp, "could_be_section_label", return_value=False), \
                            mock.patch.object(hp, "could_be_json_reply", return_value=False):
                        self.assertEqual(held, run(raw, quick, chunks), (raw, chunks))

    def test_off_the_voice_gate_is_the_one_before_the_filter(self):
        with mock.patch.object(hp._contract, "repeat_filter_on", return_value=False):
            ex = hp.DeepSpeechExtractor()
            ex.set_blurt("You're right.")
            ex.feed(LATER[6][2])
            ex.flush()
        gates = [s.gate for s in ex._segments]
        self.assertIsInstance(gates[0], hp._MainBlurtGate)
        self.assertEqual(gates[1:], [None])


class Socket:
    def __init__(self):
        self.events = []

    def emit(self, event, payload, to=None):
        self.events.append((event, payload))


class OwnTurnTests(unittest.TestCase):
    """A turn she starts herself, run through the brain's generation pipeline with the model's output canned."""

    @classmethod
    def setUpClass(cls):
        cls.webui = prepare_prompt_namespace(extract_webui())     # read once; each test starts from fresh state

    def setUp(self):
        ns = self.webui
        ns.update({"CONVERSATION_HISTORY": [], "_idle_held": False})
        self.socket = ns["socketio"] = Socket()
        ns.update({"_save_history": lambda: None, "_voice_started": lambda tid: None, "_voice_dropped": lambda tid: None,
                   "AVAILABLE_MODELS": {"m": {}}, "build_messages": lambda *a, **k: {},
                   "_with_round_context": lambda parts, ctx: parts, "_with_capabilities": lambda parts, **kw: parts,
                   "f_mark_complete": lambda tid: None, "_tools_after_turn": lambda *a, **k: None,
                   "_ws_active_lock": threading.Lock(), "_ws_active": {}})
        self.ns = ns

    def _said(self, tid, raw, quick=""):
        self.ns["CONVERSATION_HISTORY"].append({"turn_id": tid, "ts": "2026-11-10 18:45:54", "user": "hi",
                                                "f_user_text": "hi", "surface_reply": quick, "deep_raw": raw})

    def _own_turn(self, raw):
        turn = {"turn_id": "own", "ts": "2026-11-10 18:47:07", "user": "", "open_cue": "（轮到你主动开口了：…）"}
        self.ns["CONVERSATION_HISTORY"].append(turn)
        chunks = raw if isinstance(raw, list) else [raw]
        self.chunks_said = []          # how many deep_chunk events had gone out when each chunk of the model arrived

        def stream(parts, config):
            for chunk in chunks:
                self.chunks_said.append(sum(1 for event, _ in self.socket.events if event == "deep_chunk"))
                yield chunk
        self.ns["_pick_stream"] = stream
        entry = {"cancel": threading.Event(), "reason": None, "sid": "sid", "open_cue": turn["open_cue"]}
        self.ns["_ws_run_generation"]("sid", "own", "", "m", "m", entry)
        posted = [p["speech"] for event, p in self.socket.events if event == "deep_done"]
        self.assertEqual(self.socket.events[-1][0], "end")
        return posted, self.ns["_find_turn"]("own")

    def _voice_got(self):
        return "".join(p["text"] for event, p in self.socket.events if event == "deep_chunk")

    def test_her_last_reply_again_posts_only_the_new_part(self):
        self._said("msg-994b17477aef", DEEP_RAW, QUICK)
        posted, turn = self._own_turn(OWN_RAW)
        self.assertEqual(posted, [NEW_IN_OWN])
        self.assertEqual(self.ns["_history_speech"](turn), NEW_IN_OWN, "her history must hold what was posted")

    def test_a_whole_repeat_is_not_posted(self):
        self._said("04202a99", SLEEP_RAW)
        posted, turn = self._own_turn(SLEEP_AGAIN_RAW)
        self.assertEqual(posted, [])
        self.assertIsNone(turn, "a turn not posted leaves her history")
        self.assertTrue(self.ns["_idle_held"], "she stays quiet until he writes")

    def test_an_unrelated_line_passes(self):
        self._said("msg-994b17477aef", DEEP_RAW, QUICK)
        posted, turn = self._own_turn(f'[casual_happy]"{POTTERY}"\n我心想：嗯。')
        self.assertEqual(posted, [POTTERY])
        self.assertEqual(self.ns["_history_speech"](turn), POTTERY)

    def test_a_restated_line_with_a_short_answer_posts_the_answer(self):
        # 2026-12 review: the restated line with "The ThinkPad X1." after it was 0.85 the same as her last line, so
        # nothing was posted and she stopped remarking on silences
        self._said("t1", '[casual_neutral]"Hmm, let me think about which laptop fits your budget best."\n\n我心想：嗯。')
        posted, turn = self._own_turn('[casual_happy]"Let me think about which laptop fits your budget best... '
                                      'The ThinkPad X1."\n\n我心想：（嗯。）')
        self.assertEqual(posted, ["The ThinkPad X1."])
        self.assertEqual(self.ns["_history_speech"](turn), "The ThinkPad X1.")
        self.assertFalse(self.ns["_idle_held"])

    def test_a_line_restated_over_several_segments_posts_what_is_new(self):
        self._said("t1", '[casual_caring]"You really should sleep, Sam. Don\'t think swapping in some 80B brain means '
                         'you get to stare at screens until dawn. I\'ll be here when you wake up."\n\n我心想：嗯。')
        posted, turn = self._own_turn(
            '[casual_caring]"You really should sleep, Sam."\n[casual_worried]"Don\'t think swapping in some 80B brain '
            'means you get to stare at screens until dawn."\n[casual_smile]"I\'ll be here when you wake up."\n'
            '[casual_happy]"Oh! Did you see the moon tonight?"\n\n我心想：嗯。')
        self.assertEqual(posted, ["Oh! Did you see the moon tonight?"])
        self.assertEqual(self.ns["_history_speech"](turn), "Oh! Did you see the moon tonight?")

    # 2026-12 review: a line she started herself went to her voice only once the model had written all of it
    FIVE = ['[casual_happy]"By the way, ', 'I just finished a pottery class. ', 'I tried to make a cup. ',
            'It turned out more like an ashtray. ', 'Want to see it?"\n\n我心想：嗯。']

    def test_a_new_line_streams_once_its_opening_is_new(self):
        self._said("04202a99", SLEEP_RAW)
        posted, turn = self._own_turn(self.FIVE)
        self.assertGreater(self.chunks_said[-1], 0, "her voice had the line before its last sentence was written")
        self.assertEqual(self._voice_got(), "".join(self.FIVE))
        self.assertEqual(posted, [pc.extract_deep("".join(self.FIVE))["speech"]])
        self.assertNotIn("said_before", turn)

    def test_with_no_earlier_line_it_streams_at_once(self):
        posted, turn = self._own_turn(self.FIVE)
        self.assertEqual(self.chunks_said[1], 1)

    def test_a_streamed_repeat_is_still_caught(self):
        self._said("04202a99", SLEEP_RAW)
        posted, turn = self._own_turn([SLEEP_AGAIN_RAW[i:i + 25] for i in range(0, len(SLEEP_AGAIN_RAW), 25)])
        self.assertEqual((posted, self._voice_got()), ([], ""))
        self.assertTrue(self.ns["_idle_held"])

    def test_a_restated_opening_is_held_to_its_end_and_posted_without_it(self):
        self._said("t1", '[casual_neutral]"Hmm, let me think about which laptop fits your budget best."\n\n我心想：嗯。')
        raw = ('[casual_happy]"Let me think about which laptop fits your budget best... The ThinkPad X1."\n\n'
               '我心想：（嗯。）')
        posted, turn = self._own_turn([raw[i:i + 9] for i in range(0, len(raw), 9)])
        self.assertEqual(posted, ["The ThinkPad X1."])
        self.assertEqual(self.chunks_said[-1], 0)
        self.assertEqual(hp_spoken(self._voice_got()), "The ThinkPad X1.")

    def _fresh(self):
        self.ns.update({"CONVERSATION_HISTORY": [], "_idle_held": False})
        self.socket = self.ns["socketio"] = Socket()

    def test_a_whole_repeat_after_his_name_or_a_sound_tag_is_not_posted(self):
        # 2026-12 review of the fixes: the line streamed from its first new word ("Sam,", the "light" of a half-written
        # 【Light_cough】) and was posted, though it said nothing new
        cases = (("Did you eat dinner yet?", "Sam, did you eat dinner yet?"),
                 ("Good night. Sleep well, okay?", "Sam? Good night. Sleep well, okay?"),
                 ("You should drink some water.", "Sam, you should drink some water."),
                 ("Don't forget your umbrella tomorrow, it's going to rain all day.",
                  "Babe, don't forget your umbrella tomorrow, it's going to rain all day."),
                 ("Did you eat dinner yet?", "【Deep_breath】Did you eat dinner yet?"),
                 ("Did you eat dinner yet?", "【Light_cough】Did you eat dinner yet?"),
                 ("Did you eat dinner yet?", "【Soft_hmph】Did you eat dinner yet?"),
                 (SLEEP, "【Can_t_help_laughing】Sam, " + SLEEP))
        for line, again in cases:
            raw = f'[casual_caring]"{again}"\n\n我心想：嗯。'
            for step in range(1, 10):
                self._fresh()
                self._said("t1", f'[casual_caring]"{line}"\n\n我心想：嗯。')
                posted, turn = self._own_turn([raw[i:i + step] for i in range(0, len(raw), step)])
                self.assertEqual((posted, self._voice_got()), ([], ""), (again, step))
                self.assertTrue(self.ns["_idle_held"], (again, step))

    def test_a_restatement_after_a_sound_tag_posts_only_what_is_new(self):
        said = '[casual_caring]"You really should sleep, Sam."\n[casual_worried]"Don\'t stare at screens until dawn."\n\n我心想：嗯。'
        for tag in ("【Deep_breath】", "【Light_cough】", "【Sigh】"):
            raw = (f'[casual_caring]"{tag}You really should sleep, Sam."\n[casual_worried]"Don\'t stare at screens until '
                   'dawn."\n[casual_happy]"Oh! The moon is out."\n\n我心想：嗯。')
            for step in (1, 4, 6, 9):
                self._fresh()
                self._said("t1", said)
                posted, turn = self._own_turn([raw[i:i + step] for i in range(0, len(raw), step)])
                self.assertEqual(posted, ["Oh! The moon is out."], (tag, step))
                ex = hp.DeepSpeechExtractor()
                parts = ex.feed(self._voice_got()) + ex.flush()
                self.assertEqual(" ".join("".join(t for _, t in parts if not t.startswith("\x00")).split()),
                                 "Oh! The moon is out.", (tag, step))
                self.assertEqual([t for _, t in parts if t.startswith("\x00")], [hp.make_sfx_delta(tag[1:-1])],
                                 "the sound she opened with still plays")
                self.assertFalse(self.ns["_idle_held"])

    def test_a_new_line_after_a_long_one_still_streams(self):
        for step in range(1, 10):
            self._fresh()
            self._said("04202a99", SLEEP_RAW)
            raw = "".join(self.FIVE)
            chunks = [raw[i:i + step] for i in range(0, len(raw), step)]
            posted, turn = self._own_turn(chunks)
            self.assertGreater(self.chunks_said[-1], 0, step)
            first = next(i for i, n in enumerate(self.chunks_said) if n)
            # out once its first 40 letters (OPENING_WINDOW) are there, before "It turned out …" is written
            self.assertLessEqual(len("".join(chunks[:first])), len("".join(self.FIVE[:3])), step)
            self.assertEqual(self._voice_got(), raw)
            self.assertEqual(posted, [pc.extract_deep(raw)["speech"]])

    def test_a_short_line_goes_out_when_her_thought_begins(self):
        thought = ["我心想：", "他今天好安静，", "我是不是说错了什么。", "还是他只是累了？"]
        for line, held in (("Are you still up?", False), ("Sam, you really should sleep, Sam. Don't think swapping in some "
                                                           "80B brain means you get to stare at screens until dawn. I'll "
                                                           "be here when you wake up.", True)):
            self._fresh()
            self._said("04202a99", SLEEP_RAW)
            self._said("t1", f'[casual_caring]"{SLEEP}"\n\n我心想：嗯。')
            chunks = [f'[casual_caring]"{line}"', "\n\n"] + thought
            posted, turn = self._own_turn(chunks)
            if held:
                self.assertEqual((posted, self._voice_got()), ([], ""))
                self.assertTrue(self.ns["_idle_held"])
            else:
                self.assertEqual(self.chunks_said[3], 1, "out once 我心想： is there, before the thought is written")
                self.assertEqual(posted, [line])

    def test_with_the_filter_off_a_line_she_starts_is_posted_as_it_comes(self):
        self._said("04202a99", SLEEP_RAW)
        chunks = [SLEEP_AGAIN_RAW[i:i + 25] for i in range(0, len(SLEEP_AGAIN_RAW), 25)]
        with mock.patch.object(pc, "repeat_filter_on", return_value=False):
            posted, turn = self._own_turn(chunks)
        self.assertEqual(posted, [pc.extract_deep(SLEEP_AGAIN_RAW)["speech"]])
        self.assertEqual(self.chunks_said, list(range(len(chunks))), "every chunk goes out as it comes")
        self.assertEqual(self._voice_got(), SLEEP_AGAIN_RAW)
        self.assertFalse(self.ns["_idle_held"])
        self.assertNotIn("said_before", turn)


LAPTOP = "Hmm, let me think about which laptop fits your budget best."
SLEEP = ("You really should sleep, Sam. Don't think swapping in some 80B brain means you get to stare at screens until "
         "dawn. I'll be here when you wake up.")
# verify/pr27_4_0/repro_unit.py: her last line, the turn she starts herself, what is posted ("" = nothing)
OWN = [
    (LAPTOP, "Let me think about which laptop fits your budget best... The ThinkPad X1.", "The ThinkPad X1."),
    (LAPTOP, "Let me think about which laptop fits your budget best... The ThinkPad X1. It's light and the battery "
             "lasts all day.", "The ThinkPad X1. It's light and the battery lasts all day."),
    (LAPTOP + " Give me a sec.", "Let me think about which laptop fits your budget best... The ThinkPad X1.",
     "The ThinkPad X1."),
    (LAPTOP, "Let me think about which laptop fits your budget best... Honestly? Get the ThinkPad X1, it is under "
             "budget.", "Honestly? Get the ThinkPad X1, it is under budget."),
    ("So what did you end up having for dinner tonight?",
     "So what did you end up having for dinner tonight? Are you still there?", "Are you still there?"),
    ("What did you have for dinner?", "What did you have for dinner? Are you still there?", "Are you still there?"),
    (SLEEP, SLEEP + " Anyway, did you eat dinner yet?", "Anyway, did you eat dinner yet?"),
    (SLEEP, SLEEP + " Oh, and I almost forgot: your sister called earlier and asked you to call her back tomorrow.",
     "Oh, and I almost forgot: your sister called earlier and asked you to call her back tomorrow."),
    (SLEEP, SLEEP, ""),
    ("Good night.", "Good night to you too.", "Good night to you too."),
    ("你今天早点睡吧，明天还要上班。", "你今天早点睡吧，明天还要上班。对了，你妈妈刚才打电话来了。", "对了，你妈妈刚才打电话来了。"),
    ("今日はもう寝よう。明日も早いよ。", "今日はもう寝よう。明日も早いよ！", ""),
]


class ScanRepeatsTests(unittest.TestCase):
    """scripts/scan_repeats.py replays a history as the brain handles it: a line whose opening is new streams and is
    posted as it is, the others are checked whole (2026-12 review of the fixes). Run as its own process: it switches the
    filter on in the po_contract it imports."""

    def test_it_replays_what_the_brain_does(self):
        import json
        import subprocess

        def turn(tid, ts, raw, own=False):
            t = {"turn_id": tid, "ts": f"2026-12-01 23:{ts:02d}:00", "user": "" if own else "hi",
                 "f_user_text": "" if own else "hi", "surface_reply": "", "deep_raw": raw}
            if own:
                t["open_cue"] = "（轮到你主动开口了：…）"
            return t
        history = {"turns": [
            turn("t1", 1, '[casual_caring]"Did you eat dinner yet?"\n\n我心想：嗯。'),
            turn("t2", 2, '[casual_caring]"Sam, did you eat dinner yet?"\n\n我心想：嗯。', own=True),
            # new at its opening: it streams and is posted as it is, its second segment too (as on main)
            turn("t3", 3, '[casual_happy]"Oh! By the way, I tried that new ramen place today."\n'
                          '[casual_curious]"Did you eat dinner yet?"\n\n我心想：嗯。', own=True),
            turn("t4", 4, f'[casual_caring]"{SLEEP}"\n\n我心想：嗯。'),
            turn("t5", 5, "".join(OwnTurnTests.FIVE), own=True),
            turn("t6", 6, f'[casual_neutral]"{LAPTOP}"\n\n我心想：嗯。'),
            turn("t7", 7, '[casual_happy]"Let me think about which laptop fits your budget best... The ThinkPad X1."'
                          '\n\n我心想：嗯。', own=True)]}
        folder = Path(tempfile.mkdtemp(prefix="scan_repeats_"))
        self.addCleanup(shutil.rmtree, folder, True)
        path = folder / "conversations.json"
        path.write_text(json.dumps(history, ensure_ascii=False), encoding="utf-8")
        script = str(ROOT / "scripts" / "scan_repeats.py")
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        run = subprocess.run([sys.executable, "-B", script, str(path), "--must-catch", "t2=B", "--must-catch", "t7=B"],
                             capture_output=True, text=True, encoding="utf-8", timeout=120, env=env)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("B: 2 of 4 turns she started herself change (1 not posted, 1 posted with only the new part)",
                      run.stdout)
        self.assertIn("B t2", run.stdout)
        self.assertNotIn("B t3", run.stdout, "its opening is new: it streams and is posted as it is")
        self.assertNotIn("B t5", run.stdout, "a new line streams and is posted as it is")
        run = subprocess.run([sys.executable, "-B", script, str(path), "--must-catch", "t3=B"],
                             capture_output=True, text=True, encoding="utf-8", timeout=120, env=env)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("MISSED: t3", run.stdout)


class OwnLineRuleTests(unittest.TestCase):
    def test_the_reviews_cases(self):
        for prev, speech, want in OWN:
            raw = f'[casual_neutral]"{speech}"\n\n我心想：（嗯。）'
            for mod in (pc, spc):
                said, rest = mod.unrepeated(raw, [prev])
                if want:
                    self.assertEqual(rest, want, speech)
                    self.assertEqual(said, prev if want != speech else None, speech)
                else:
                    self.assertEqual((said, rest), (prev, ""), speech)

    def test_the_opening_check_while_it_streams(self):
        dinner = "Did you eat dinner yet?"
        for raw, said, want, why in (
                ("", [SLEEP], None, "nothing yet"),
                ('[casual_happy]"Hah', [SLEEP], None, "an interjection an echo may follow"),
                ('[casual_happy]"By the way, ', [dinner], False, "new: it can be no whole repeat of a short line"),
                ('[casual_happy]"By the way, ', [SLEEP], None, "a long line: judged on its first 40 letters"),
                ('[casual_happy]"By the way, I just finished a pottery class at the library.', [SLEEP], False, "new"),
                ('[casual_caring]"You really should sleep, Sam. Don', [SLEEP], None, "her last line letter by letter"),
                ('[casual_caring]"You really should sleep, Sam. By the way', [SLEEP], True, "a restated sentence"),
                ('[casual_happy]"Let me think about which laptop fits your budget best... The', [LAPTOP], True, ""),
                ('[casual_caring]"Sam, did you eat', [dinner], None, "his name, then her last line"),
                ('[casual_caring]"Sam, you really should sleep, Sam. Don\'t think swapping in some 80B brain', [SLEEP],
                 None, "his name, then her last line"),
                ('[casual_caring]"【Light_', [dinner], None, "a sound tag that has not closed"),
                ('[casual_caring]"【Light_cough】Did you', [dinner], None, ""),
                ('[casual_caring]"Psst. Did you', [dinner], False, "4 of its letters new: no whole repeat (15 %)"),
                ('{"speech": "Did you', [dinner], None, "a JSON reply is read at its end"),
                ('[casual_neutral]"Thinking"\n[casual_happy]"Did you', [dinner], None, "a bare label word first")):
            self.assertIs(pc.opening_repeats(raw, said), want, (raw, why))
        words = "one two three four five six seven".split()
        line, speech = " ".join(words * 40), " ".join(list(reversed(words)) * 20)
        self.assertIsNone(pc.opening_repeats(f'[casual_neutral]"{speech[:300]}', [line]))
        self.assertIs(pc.opening_repeats(f'[casual_neutral]"{speech}', [line]), True, "past OPENING_CHECK_CHARS it is held")

    def test_the_opening_check_is_decided_once(self):
        # 2026-12 review of the fixes: a decision flipped as the line grew, so where the chunks broke decided it
        leads = ("", "Sam, ", "Psst. ", "Oh! ", "嗯，", "Babe, ", "【Deep_breath】", "Hey, you know what? ")
        tails = ("", " Are you there?", " 你在吗？", " Oh, and the moon is out tonight.")
        lines = (SLEEP, LAPTOP, "Did you eat dinner yet?", "Good night, Sam. Sleep well.", "你今天早点睡吧，明天还要上班。",
                 "今日はもう寝よう。明日も早いよ。", "对不起。", "そうだね。", "等一下，什么？")
        for k, line in enumerate(lines):
            for lead in leads:
                for tail in tails:
                    said = [line, lines[(k + 1) % len(lines)]]
                    raw = f'[casual_neutral]"{lead}{line}{tail}"\n\n我心想：嗯。'
                    seen = {pc.opening_repeats(raw[:i], said) for i in range(1, len(raw) + 1)} - {None}
                    self.assertLessEqual(len(seen), 1, raw)

    def test_the_bound_on_what_a_longer_line_can_still_match(self):
        import random
        rnd = random.Random(3)
        for _ in range(300):
            a = "".join(rnd.choice("abcde") for _ in range(rnd.randint(0, 30)))
            b = "".join(rnd.choice("abcde") for _ in range(rnd.randint(0, 30)))
            table = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
            for i in range(len(a)):
                for j in range(len(b)):
                    table[i + 1][j + 1] = table[i][j] + 1 if a[i] == b[j] else max(table[i][j + 1], table[i + 1][j])
            self.assertEqual(pc._lcs_unmatched(a, b), len(a) - table[len(a)][len(b)], (a, b))

    def test_a_whole_repeat_says_nothing_new(self):
        self.assertTrue(pc.whole_repeat(SLEEP, SLEEP))
        self.assertTrue(pc.whole_repeat("Good night, Sam. Sleep well, ok?", "Good night, Sam. Sleep well."))
        self.assertFalse(pc.whole_repeat("Good night, Sam. Sleep well, okay?", "Good night, Sam. Sleep well."),
                         "4 of its 25 letters are new: more than 15 %")
        self.assertFalse(pc.whole_repeat(LAPTOP[5:] + " The ThinkPad X1.", LAPTOP))
        self.assertFalse(pc.whole_repeat("Did you eat?", SLEEP))


if __name__ == "__main__":
    unittest.main()
