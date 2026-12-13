"""Offline integration tests: real F runtime/meter with fake app and providers."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

PAYLOAD = Path(__file__).resolve().parents[1] / "payload"
if not PAYLOAD.is_dir():
    PAYLOAD = Path(__file__).resolve().parents[1] / "brain"   # repo layout
sys.path.insert(0, str(PAYLOAD))
import f_bridge
from f_method import CandidateF


class FakeApp:
    def __init__(self):
        self.view_functions = {}

    def route(self, path, **kwargs):
        def register(fn):
            self.view_functions[path] = fn
            return fn
        return register


class FakeSocket:
    def __init__(self):
        self.handlers = {}
        self.emits = []

    def emit(self, name, payload, **kwargs):
        self.emits.append((name, payload, kwargs))

    def on_event(self, name, fn):
        self.handlers[name] = fn


class Response:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return copy.deepcopy(self.data)

    def close(self):
        pass


class FakeHTTP:
    def __init__(self):
        self.calls = []

    def post(self, url, **kwargs):
        body = kwargs["json"]
        self.calls.append((url, copy.deepcopy(body)))
        if "batchEmbedContents" in url:
            return Response({"embeddings": [{"values": [1.0] + [0.0] * 767}
                                             for _ in body["requests"]],
                             "usageMetadata": {"promptTokenCount": 20}})
        sources = json.loads(body["messages"][0]["content"])
        source = sources[0]
        record = {"id": "f1", "text": "The user lives in Alder Bay.", "subject": "user",
                  "predicate": "lives_in", "value": "Alder Bay", "source_ids": [source["source_id"]],
                  "date": source["date"][:10], "source_kind": "user", "fact_type": "user_fact",
                  "status": "active", "entities": ["Alder Bay"], "supersedes": [],
                  "replaces_prior": False, "valid_from": None, "valid_to": None,
                  "quotes": [{"source_id": source["source_id"], "speaker": "user",
                              "quote": source["speakers"]["user"]}]}
        return Response({"content": [{"type": "text", "text": json.dumps({"facts": [record]})}],
                         "usage": {"input_tokens": 100, "output_tokens": 80}})


class InlineThread:
    def __init__(self, target, **kwargs):
        self.target = target

    def start(self):
        self.target()


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "config").mkdir()
        (self.root / "brain").mkdir()
        config = {"memory_budget_chars": 8000, "recent_turns": 12, "recent_chars": 16000,
                  "test_budget_usd": 20, "budget_scope": "fake-test"}
        # Include both labels while the integration settles; the receipt must
        # still normalize the provider and recognize actual token usage.
        prices = {"models": {
            "anthropic:claude-sonnet-5": {"input": 2, "output": 10,
                                          "cache_read": .2, "cache_write_5m": 2.5, "cache_write_1h": 4},
            "gemini:gemini-embedding-2": {"input": .2, "output": 0},
            "gemini_embedding:gemini-embedding-2": {"input": .2, "output": 0},
        }}
        for name, value in (("build_f.json", config), ("pricing.json", prices)):
            (self.root / "config" / name).write_text(json.dumps(value), encoding="utf-8")
        self.history = []
        self.http = FakeHTTP()
        self.socket = FakeSocket()
        self.captured = []
        self.g = {"__file__": str(self.root / "brain/webui.py"), "http_requests": self.http,
                  "app": FakeApp(), "socketio": self.socket, "jsonify": lambda value: value,
                  "_hist_lock": threading.RLock(), "_ws_active_lock": threading.RLock(),
                  "CONVERSATION_HISTORY": self.history, "_ws_active": {},
                  "ANTHROPIC_BASE": "https://invalid.example/anthropic", "GEMINI_KEY": "fake-key",
                  "_anthropic_headers": lambda *a: {"x-api-key": "fake-key"},
                  "_anthropic_body": lambda *a, **k: {},
                  "_openai_headers": lambda *a, **k: ("https://invalid.example/openai", {}),
                  "_openai_messages": lambda *a, **k: [],
                  "_save_history": lambda: None,
                  "_parsed_deep": lambda raw: (raw.split("PRIVATE")[0], ""),
                  "_find_turn": lambda tid: next((t for t in self.history if t["turn_id"] == tid), None)}
        self.g["discard_turn"] = lambda tid: self.history.__setitem__(slice(None), [t for t in self.history if t["turn_id"] != tid])

        def fill(template, memories_override=None, **kwargs):
            return template.replace("{memories_block}", memories_override if memories_override is not None else "LEGACY")
        self.g["_fill_deep_defaults"] = fill
        for name in ("build_surface_messages", "build_messages", "build_thinking_messages"):
            self.g[name] = lambda *a, **k: {"system": self.g["_fill_deep_defaults"]("MEMORY: {memories_block}"), "user_content": "hello"}
        self.g["run_thinking_once"] = lambda *a: self.g["build_thinking_messages"]()

        def run(*args):
            self.captured.extend([self.g["build_surface_messages"]("hello"), self.g["build_messages"]("hello")])
            return "done"
        self.g["_ws_run_generation"] = run

        def protect():
            if not self.history:
                return False
            self.history[-1]["protected"] = True
            return True
        self.g["_protect_latest"] = protect

    def tearDown(self):
        self.temp.cleanup()

    def install(self, seeded=False):
        if seeded:
            source = {"id": "seed-e1", "time": "2026-01-01T12:00:00Z", "user": "I live in Alder Bay.",
                      "assistant": "Thank you.", "source_kind": "conversation"}
            CandidateF([source], {"facts": []}, {"documents": {"seed-e1": [1.0] + [0.0] * 767}}).persist(self.root / "config/seed.json")
        f_bridge.install(self.g)

    def turn(self, **overrides):
        value = {"turn_id": "live-test-1", "ts": "2026-01-02 12:00:00", "user": "I live in Alder Bay.",
                 "f_user_text": "I live in Alder Bay.", "surface_reply": "Oh?", "deep_raw": "I see.PRIVATE internal",
                 "f_surface_mode": "say+think", "protected": True, "f_generation_complete": True,
                 "f_speech_done": True}
        value.update(overrides)
        self.history.append(value)
        return value

    def test_install_and_status_are_offline(self):
        self.install(seeded=True)
        result = self.g["app"].view_functions["/api/build_f/status"]()
        self.assertEqual(result["memory"]["events"], 1)
        self.assertEqual(self.http.calls, [])

    def test_completed_public_turn_archives_and_enriches(self):
        self.install()
        turn = self.turn()
        with patch.object(f_bridge.threading, "Thread", InlineThread):
            self.g["f_archive_turn"](turn["turn_id"])
            self.g["f_archive_turn"](turn["turn_id"])
        memory = self.g["F_MEMORY"]
        self.assertEqual(memory.status()["events"], 1)
        self.assertEqual(memory.status()["facts"], 1)
        self.assertEqual(memory.status()["pending"], 0)
        stored = memory.model.events[0]
        self.assertEqual(stored["source_kind"], "conversation")
        self.assertEqual(stored["assistant"], "Oh?\nI see.")
        self.assertNotIn("PRIVATE", json.dumps(stored))
        self.assertEqual(len(self.http.calls), 2)

    def test_an_archived_turn_keeps_who_said_it_and_where(self):
        self.install()
        lobby = {"platform": "discord", "audience": "public:discord:60", "remember": True,
                 "speaker": {"id": "3", "name": "Lurker", "owner": False}}
        turn = self.turn(origin=lobby)
        with patch.object(f_bridge.threading, "Thread", InlineThread):
            self.g["f_archive_turn"](turn["turn_id"])
        stored = self.g["F_MEMORY"].model.events[0]
        self.assertEqual(stored["origin"], {"audience": "public:discord:60",
                                            "speaker": {"id": "3", "name": "Lurker", "owner": False}})

    def test_a_turn_in_a_public_place_is_remembered_only_when_its_origin_says_so(self):
        self.install()
        lobby = {"platform": "discord", "audience": "public:discord:60",
                 "speaker": {"id": "3", "name": "Lurker", "owner": False}}
        turns = [self.turn(turn_id="room", origin=lobby),
                 self.turn(turn_id="him-there", origin=dict(lobby, speaker={"id": "1", "name": "sam", "owner": True})),
                 self.turn(turn_id="unreadable", origin={"platform": "", "audience": "unknown",
                                                         "speaker": {"id": "", "name": "", "owner": False}}),
                 self.turn(turn_id="guest-dm", origin=dict(lobby, audience="dm:discord:3")),
                 self.turn(turn_id="his")]
        with patch.object(f_bridge.threading, "Thread", InlineThread):
            for turn in turns:
                self.g["f_archive_turn"](turn["turn_id"])
        memory = self.g["F_MEMORY"]
        self.assertEqual(sorted(e["id"] for e in memory.model.events), ["live-guest-dm", "live-his"])
        writes = [url for url, _ in self.http.calls if "batchEmbedContents" not in url]
        self.assertEqual(len(writes), 2)                     # one memory write each, none for the public place
        self.history.append(dict(turns[0], turn_id="room-kept", origin=dict(lobby, remember=True)))
        with patch.object(f_bridge.threading, "Thread", InlineThread):
            self.g["f_archive_turn"]("room-kept")
        stored = next(e for e in memory.model.events if e["id"] == "live-room-kept")
        self.assertEqual(stored["origin"]["audience"], "public:discord:60")

    def test_a_bot_speaking_in_a_room_of_his_is_not_remembered_unless_its_origin_says_so(self):
        self.install()
        bot = {"platform": "discord", "audience": "room:discord:70",
               "speaker": {"id": "5", "name": "Bolt", "owner": False}}
        self.turn(turn_id="bot", origin=bot, user="[Discord: Bolt (@bolt)] the backup ran",
                  f_user_text="[Discord: Bolt (@bolt)] the backup ran")
        self.turn(turn_id="his")
        with patch.object(f_bridge.threading, "Thread", InlineThread):
            self.g["f_archive_turn"]("bot")
            self.g["f_archive_turn"]("his")
        memory = self.g["F_MEMORY"]
        self.assertEqual([e["id"] for e in memory.model.events], ["live-his"])    # no memory write for the bot
        self.turn(turn_id="bot-kept", origin=dict(bot, remember=True))
        with patch.object(f_bridge.threading, "Thread", InlineThread):
            self.g["f_archive_turn"]("bot-kept")
        self.assertEqual(sorted(e["id"] for e in memory.model.events), ["live-bot-kept", "live-his"])

    def test_forgetting_a_person_takes_their_turns_memory_and_receipts_and_leaves_his(self):
        self.install()
        lobby = {"platform": "discord", "audience": "public:discord:60", "remember": True,
                 "speaker": {"id": "3", "name": "Lurker", "owner": False}}
        his = self.turn(turn_id="his")
        joe = self.turn(turn_id="joe", origin=lobby, user="[Discord: Lurker (@lurker)] call me Joe",
                        f_user_text="[Discord: Lurker (@lurker)] call me Joe")
        with patch.object(f_bridge.threading, "Thread", InlineThread):
            self.g["f_archive_turn"](his["turn_id"])
            self.g["f_archive_turn"](joe["turn_id"])
        memory = self.g["F_MEMORY"]
        self.assertEqual(memory.status()["events"], 2)
        receipts = lambda: [p for p in memory.jobs_dir.rglob("*.json") if "call me Joe" in p.read_text(encoding="utf-8")]
        self.assertTrue(receipts())
        result = self.g["F_FORGET_PERSON"]("3")
        self.assertEqual((result["events"], result["turns"]), (1, 1))
        self.assertEqual([t["turn_id"] for t in self.history], ["his"])
        self.assertEqual([e["id"] for e in memory.model.events], ["live-his"])
        self.assertEqual(receipts(), [])
        state = (memory.folder / "state.json").read_text(encoding="utf-8")
        self.assertNotIn("call me Joe", state)
        self.assertNotIn("live-joe", "".join(f["id"] + str(f["source_ids"]) for f in memory.model.records["facts"]))
        self.assertEqual([e["id"] for e in json.loads(state)["events"]], ["live-his"])
        route = self.g["app"].view_functions["/api/build_f/forget"]
        self.assertIsNotNone(route)

    def test_an_archive_already_on_its_way_when_a_person_is_forgotten_is_dropped_and_they_can_come_back(self):
        self.install()
        lobby = {"platform": "discord", "audience": "public:discord:60",
                 "speaker": {"id": "3", "name": "Lurker", "owner": False}}
        joe = self.turn(turn_id="joe", origin=lobby, user="[Discord: Lurker (@lurker)] call me Joe",
                        f_user_text="[Discord: Lurker (@lurker)] call me Joe")
        # archive_turn built this event before the forget and calls archive() after it
        late = {"id": "live-joe", "time": "2026-01-02T12:00:00", "user": joe["f_user_text"],
                "assistant": "Hi.", "source_kind": "conversation", "origin": lobby}
        self.g["F_FORGET_PERSON"]("3")
        memory = self.g["F_MEMORY"]
        self.assertTrue(memory.archive(late)["forgotten"])
        self.assertEqual(memory.status()["events"], 0)
        again = dict(late, id="live-back", user="[Discord: Lurker (@lurker)] I'm back, I'm Joe")
        self.assertTrue(memory.archive(again)["queued"])

    def test_forgetting_also_removes_role_receipts_provider_bodies_and_channel_lines_that_quote_them(self):
        self.install()
        lobby = {"platform": "discord", "audience": "public:discord:60",
                 "speaker": {"id": "3", "name": "Lurker", "owner": False}}
        words = "my secret recipe uses smoked paprika"
        self.turn(turn_id="joe", origin=lobby, f_user_text=f"[Discord: Lurker (@lurker)] {words}")
        later = self.turn(turn_id="later", context_inject=f"[频道里刚才的话]\n[Discord: 「Lurker」 (@lurker)] {words}")
        other = self.turn(turn_id="other",
                          context_inject=f"[频道里刚才的话]\n[Discord: 「Mo」 (@mo)] {words}")
        folder = self.g["F_MEMORY"].folder.parent
        receipts = folder / "openrouter_receipts"
        receipts.mkdir(parents=True, exist_ok=True)
        (receipts / "h1.json").write_text(json.dumps({"metadata": {"turn_id": "joe"}, "content": "hi"}), encoding="utf-8")
        # the same words in someone else's turn are that person's, and stay
        (receipts / "h2.json").write_text(json.dumps({"metadata": {"turn_id": "other"}, "content": words}),
                                          encoding="utf-8")
        self.g["F_FORGET_PERSON"]("3")
        self.assertEqual(sorted(p.name for p in receipts.iterdir()), ["h2.json"])
        self.assertNotIn("context_inject", later)
        self.assertIn("context_inject", other)

    def test_forgetting_an_account_she_has_nothing_of_leaves_the_query_cache_alone(self):
        self.install(seeded=True)
        turn = self.turn(f_user_text="Where do I live?", f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.g["_ws_active"][turn["turn_id"]] = entry
        self.g["_ws_run_generation"]("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        memory = self.g["F_MEMORY"]
        cached = sorted(p.name for p in memory.queries_dir.glob("*.json"))
        self.assertTrue(cached)
        result = self.g["F_FORGET_PERSON"]("999")
        self.assertEqual((result["events"], result["files"], result["query_embeddings"]), (0, 0, 0))
        self.assertEqual(sorted(p.name for p in memory.queries_dir.glob("*.json")), cached)
        # someone whose message she searched with (a turn of theirs, not remembered) empties it
        lobby = {"platform": "discord", "audience": "public:discord:60",
                 "speaker": {"id": "3", "name": "Lurker", "owner": False}}
        self.turn(turn_id="joe", origin=lobby, f_user_text="[Discord: Lurker (@lurker)] where do you live?")
        self.assertEqual(self.g["F_FORGET_PERSON"]("3")["query_embeddings"], len(cached))
        self.assertEqual(list(memory.queries_dir.glob("*.json")), [])

    def search_with(self, turn):
        entry = {"cancel": threading.Event()}
        self.g["_ws_active"][turn["turn_id"]] = entry
        self.g["_ws_run_generation"]("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)

    def test_forgetting_someone_whose_removed_turn_was_searched_with_takes_their_words_from_the_query_cache(self):
        # a public turn is not remembered, and this one was removed unprotected: its words are only in the cache
        self.install(seeded=True)
        memory = self.g["F_MEMORY"]
        self.search_with(self.turn(f_user_text="Where do I live?", f_generation_complete=False))
        his = sorted(p.name for p in memory.queries_dir.glob("*.json"))
        lobby = {"platform": "discord", "audience": "public:discord:60",
                 "speaker": {"id": "3", "name": "Lurker", "owner": False}}
        words = "[Discord: Lurker (@lurker)] my address is 12 Harbour Lane, remember it"
        lurker = self.turn(turn_id="joe", origin=lobby, f_user_text=words, f_generation_complete=False,
                           protected=False)
        self.search_with(lurker)
        # a short follow-up of someone else in the same room is searched with Lurker's words too
        mo = self.turn(turn_id="mo", origin=dict(lobby, speaker={"id": "4", "name": "Mo", "owner": False}),
                       f_user_text="[Discord: Mo (@mo)] what?", f_generation_complete=False, protected=False)
        lurker["protected"] = True                 # the anchor of a follow-up is a protected turn
        self.search_with(mo)
        self.history[:] = [t for t in self.history if t.get("origin") is None]      # both were removed unprotected

        def holding(text):
            return [p.name for p in memory.queries_dir.glob("*.json") if text in p.read_text(encoding="utf-8")]
        self.assertEqual(len(holding("Harbour Lane")), 2)
        result = self.g["F_FORGET_PERSON"]("3")
        self.assertEqual((result["events"], result["files"], result["query_embeddings"]), (0, 0, 2))
        self.assertEqual(holding("Harbour Lane"), [])
        self.assertEqual(sorted(p.name for p in memory.queries_dir.glob("*.json")), his)    # his searches stay
        self.assertEqual(self.g["F_FORGET_PERSON"]("999")["query_embeddings"], 0)

    def test_forgetting_drops_a_pending_thought_of_theirs(self):
        self.install()
        lobby = {"platform": "discord", "audience": "public:discord:60",
                 "speaker": {"id": "3", "name": "Lurker", "owner": False}}
        self.turn(turn_id="joe", origin=lobby)
        self.g["_think_state_lock"] = threading.Lock()
        self.g["_pending_think"] = ("what Joe said", "joe")
        self.g["F_FORGET_PERSON"]("3")
        self.assertIsNone(self.g["_pending_think"])

    def test_an_idle_reflection_with_no_turn_of_his_runs_with_no_turn_as_before(self):
        seen = []

        def thinking(deep_request="", on_guidance=None, target_turn_id=None):
            seen.append(target_turn_id)
            return {"ran": True}
        self.g["run_thinking_once"] = thinking
        self.install()
        # a new install: nothing to look back on, and she may still speak first after a silence
        self.assertEqual(self.g["run_thinking_once"]("idle"), {"ran": True})
        # only other people's turns: the same, not one of theirs
        self.turn(turn_id="lobby", origin={"platform": "discord", "audience": "public:discord:60",
                                           "speaker": {"id": "3", "name": "Lurker", "owner": False}})
        self.assertEqual(self.g["run_thinking_once"]("idle"), {"ran": True})
        self.assertEqual(seen, [None, None])

    def test_forgetting_clears_what_later_turns_recalled_and_waits_for_her_to_finish(self):
        self.install()
        lobby = {"platform": "discord", "audience": "public:discord:60", "remember": True,
                 "speaker": {"id": "3", "name": "Lurker", "owner": False}}
        joe = self.turn(turn_id="joe", origin=lobby)
        with patch.object(f_bridge.threading, "Thread", InlineThread):
            self.g["f_archive_turn"](joe["turn_id"])
        later = self.turn(turn_id="later", f_memory_text="Lurker说：call me Joe", f_sources=["live-joe"])
        self.g["_ws_active"]["busy"] = {"cancel": threading.Event()}
        with self.assertRaises(f_bridge.MemoryBusyError):
            self.g["F_FORGET_PERSON"]("3")
        self.g["_ws_active"].clear()
        self.assertEqual(self.g["F_FORGET_PERSON"]("3")["recalled_in"], 1)
        self.assertNotIn("f_memory_text", later)

    def test_the_idle_reflection_looks_back_from_his_latest_turn_and_hangs_its_result_there(self):
        self.turn(turn_id="his")
        self.turn(turn_id="lobby", origin={"platform": "discord", "audience": "public:discord:60",
                                           "speaker": {"id": "3", "name": "Lurker", "owner": False}})
        seen = []

        def thinking(deep_request="", on_guidance=None, target_turn_id=None):
            seen.append(target_turn_id)
            return {}
        self.g["run_thinking_once"] = thinking
        self.install()
        self.g["run_thinking_once"]("idle")
        self.assertEqual(seen, ["his"])

    def test_interrupted_operator_and_unplayed_turns_are_not_archived(self):
        self.install()
        for i, extra in enumerate(({"interrupted": True}, {"inject_cue": "operator"},
                                   {"f_generation_complete": False}, {"f_speech_done": False})):
            turn = self.turn(turn_id=f"turn-{i}", **extra)
            self.g["f_archive_turn"](turn["turn_id"])
        self.assertEqual(self.g["F_MEMORY"].status()["events"], 0)
        self.assertEqual(self.http.calls, [])

    def test_retrieved_memory_reaches_surface_deep_and_reflection(self):
        self.install(seeded=True)
        turn = self.turn(f_user_text="Where do I live?", f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.g["_ws_active"][turn["turn_id"]] = entry
        result = self.g["_ws_run_generation"]("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        self.assertEqual(result, "done")
        reflected = self.g["run_thinking_once"]("check", target_turn_id=turn["turn_id"])
        for parts in [*self.captured, reflected]:
            self.assertIn("Alder Bay", parts["system"])
            self.assertNotIn("LEGACY", parts["system"])
        self.assertEqual({p["_f_phase"] for p in self.captured}, {"surface", "deep"})
        self.assertEqual(reflected["_f_phase"], "reflection")
        self.assertNotIn(turn["turn_id"], self.g["_ws_active"])

    def test_memory_block_carries_heading_only_when_evidence_exists(self):
        self.install(seeded=True)
        turn = self.turn(f_user_text="Where do I live?", f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.g["_ws_active"][turn["turn_id"]] = entry
        self.g["_ws_run_generation"]("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        by_phase = {p["_f_phase"]: p for p in self.captured}
        self.assertEqual(set(by_phase), {"surface", "deep"})
        # Deep and reflection get the heading above the evidence; the surface gets the bare block.
        self.assertIn("【记忆记录】", by_phase["deep"]["system"])
        self.assertLess(by_phase["deep"]["system"].index("【记忆记录】"), by_phase["deep"]["system"].index("Alder Bay"))
        self.assertEqual(by_phase["deep"]["system"].count("【记忆记录】"), 1)
        self.assertNotIn("【记忆记录】", by_phase["surface"]["system"])
        self.assertIn("Alder Bay", by_phase["surface"]["system"])
        reflected = self.g["run_thinking_once"]("check", target_turn_id=turn["turn_id"])
        self.assertIn("【记忆记录】", reflected["system"])
        # The stored evidence text stays raw; the heading is added only at prompt time.
        self.assertNotIn("【记忆记录】", turn["f_memory_text"])
        self.assertFalse(hasattr(f_bridge, "_local_role_leak"))
        # No evidence, no heading: outside a retrieval scope the block is empty.
        self.assertEqual(self.g["build_memories_block"](), "")
        self.assertEqual(self.g["_fill_deep_defaults"]("MEMORY: {memories_block}"), "MEMORY: ")
        self.assertEqual(self.g["_fill_deep_defaults"]("MEMORY: {memories_block}", memories_override=""), "MEMORY: ")

    def test_the_memory_header_names_other_speakers_only_when_their_words_are_recalled(self):
        mine = {"id": "seed-e1", "time": "2026-01-01T12:00:00Z", "user": "I live in Alder Bay.",
                "assistant": "Thank you.", "source_kind": "conversation"}
        kiri = {"id": "seed-e2", "time": "2026-01-01T12:05:00Z", "user": "[Discord: Kiri (@kiri)] I live in Alder Bay too.",
                "assistant": "Neighbours, then.", "source_kind": "conversation",
                "origin": {"audience": "dm:discord:2", "speaker": {"id": "2", "name": "Kiri", "owner": False}}}
        for events, others in (([mine], False), ([mine, kiri], True)):
            with self.subTest(others=others):
                case = BridgeTests()
                case.setUp()
                try:
                    CandidateF(events, {"facts": []}, {"documents": {e["id"]: [1.0] + [0.0] * 767 for e in events}}
                               ).persist(case.root / "config/seed.json")
                    f_bridge.install(case.g)
                    turn = case.turn(f_user_text="Where do I live?", f_generation_complete=False)
                    entry = {"cancel": threading.Event()}
                    case.g["_ws_active"][turn["turn_id"]] = entry
                    case.g["_ws_run_generation"]("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
                    deep = next(p for p in case.captured if p["_f_phase"] == "deep")["system"]
                    self.assertIn("Alder Bay", deep)
                    self.assertIs(f_bridge.OTHER_SPEAKERS_SENTENCE in deep, others)
                    if not others:                   # a recall of his own words: the header it always had
                        self.assertIn(f_bridge.DEFAULT_MEMORY_HEADER + "\n", deep)
                finally:
                    case.tearDown()

    def _query_texts(self):
        return [body["requests"][0]["content"]["parts"][0]["text"]
                for url, body in self.http.calls if "batchEmbedContents" in url
                and body["requests"][0]["content"]["parts"][0]["text"].startswith("task: search result")]

    def test_short_follow_up_anchors_on_last_substantive_user_turn(self):
        self.install(seeded=True)
        substantive = "My batteries came from an agriculture drone project and they cost four thousand dollars each."
        self.turn(turn_id="t-long", f_user_text=substantive)
        self.turn(turn_id="t-short-1", f_user_text="OkayOkay.")
        self.turn(turn_id="t-short-2", f_user_text="Yeah, I told you.")
        turn = self.turn(turn_id="t-now", f_user_text="Do you not remember?", f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.g["_ws_active"][turn["turn_id"]] = entry
        self.g["_ws_run_generation"]("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        query = self._query_texts()[-1]
        self.assertIn(substantive, query)
        self.assertIn("Yeah, I told you.", query)
        self.assertIn("Do you not remember?", query)
        self.assertNotIn("OkayOkay.", query)

    def test_heading_can_be_switched_off_by_config(self):
        config = json.loads((self.root / "config" / "build_f.json").read_text(encoding="utf-8"))
        config["memory_block_header"] = ""
        (self.root / "config" / "build_f.json").write_text(json.dumps(config), encoding="utf-8")
        self.install(seeded=True)
        turn = self.turn(f_user_text="Where do I live?", f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.g["_ws_active"][turn["turn_id"]] = entry
        self.g["_ws_run_generation"]("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        for parts in self.captured:
            self.assertNotIn("【记忆记录】", parts["system"])
            self.assertIn("Alder Bay", parts["system"])

    def test_short_input_without_recall_cue_keeps_one_turn_rule(self):
        self.install(seeded=True)
        self.turn(turn_id="t-long", f_user_text="My batteries came from an agriculture drone project and they cost four thousand dollars each.")
        self.turn(turn_id="t-short", f_user_text="Haha, yeah.")
        turn = self.turn(turn_id="t-now", f_user_text="Where did my sister move?", f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.g["_ws_active"][turn["turn_id"]] = entry
        self.g["_ws_run_generation"]("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        query = self._query_texts()[-1]
        self.assertEqual(query, "task: search result | query: Haha, yeah.\nWhere did my sister move?")

    def test_long_input_is_its_own_query_and_lookback_is_bounded(self):
        self.install(seeded=True)
        self.turn(turn_id="t-old", f_user_text="An old substantive topic about the museum trip with my cousin on Sunday afternoon.")
        for i in range(7):
            self.turn(turn_id=f"t-s{i}", f_user_text="Mm.")
        turn = self.turn(turn_id="t-now", f_user_text="Really?", f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.g["_ws_active"][turn["turn_id"]] = entry
        self.g["_ws_run_generation"]("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        query = self._query_texts()[-1]
        self.assertNotIn("museum", query)  # beyond the six-turn lookback
        self.assertEqual(query.count("Mm."), 1)
        self.history.clear()
        self.captured.clear()
        long_input = ("I bought a DC to AC inverter and connected it to four drone batteries to run an induction stove "
                      "for noodles at home, and each battery can put out sixteen kilowatts so the four together reach sixty-four.")
        self.turn(turn_id="t-prev", f_user_text="Something short.")
        turn = self.turn(turn_id="t-now2", f_user_text=long_input, f_generation_complete=False)
        entry = {"cancel": threading.Event()}
        self.g["_ws_active"][turn["turn_id"]] = entry
        self.g["_ws_run_generation"]("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", entry)
        self.assertEqual(self._query_texts()[-1], "task: search result | query: " + long_input)

    def test_embedding_meter_recognizes_usage(self):
        self.install(seeded=True)
        self.g["F_MEMORY"].retrieve("Alder Bay")
        receipt = self.g["F_METER"].summary()["recent_requests"][0]
        self.assertTrue(receipt["usage_complete"], receipt)
        self.assertEqual(receipt["tokens"]["total_input_tokens"], 20)
        self.assertGreater(receipt["cost_usd"], 0)

    def test_cancelled_turn_does_not_start_query_or_generation(self):
        self.install(seeded=True)
        turn = self.turn(f_user_text="Where do I live?", f_generation_complete=False)
        cancel = threading.Event()
        cancel.set()
        self.g["_ws_run_generation"]("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", {"cancel": cancel})
        self.assertEqual(self.http.calls, [])
        self.assertEqual(self.captured, [])

    def test_cancel_during_query_stops_before_generation(self):
        self.install(seeded=True)
        turn = self.turn(f_user_text="Where do I live?", f_generation_complete=False)
        cancel = threading.Event()
        original_post = self.http.post
        def cancel_after_post(*args, **kwargs):
            response = original_post(*args, **kwargs)
            cancel.set()
            return response
        self.http.post = cancel_after_post
        self.g["_ws_run_generation"]("sid", turn["turn_id"], turn["f_user_text"], "surface", "deep", {"cancel": cancel})
        self.assertEqual(len(self.http.calls), 1)
        self.assertEqual(self.captured, [])

    def test_recent_history_bound_and_reflection_endpoint(self):
        self.install()
        for number in range(20):
            self.turn(turn_id=f"turn-{number}")
        # The reflected target should see its own bounded historical prefix,
        # excluding user messages that arrived while reflection was queued.
        self.g["build_thinking_messages"] = lambda: {"ids": [t["turn_id"] for t in self.g["_unconsolidated_turns"]()]}
        result = self.g["run_thinking_once"]("check", target_turn_id="turn-15")
        # telemetry_history/cache_p1p2 updates: reflection sees the full unconsolidated
        # prefix up to its target turn; the window bound now applies at prompt build.
        self.assertEqual(result["ids"], [f"turn-{n}" for n in range(16)])
        self.assertEqual(result["ids"][-1], "turn-15")
        self.assertNotIn("turn-16", result["ids"])

    def test_a_public_turn_sees_only_what_was_said_in_that_place(self):
        self.install(seeded=True)
        lobby = {"platform": "discord", "audience": "public:discord:60",
                 "speaker": {"id": "3", "name": "Lurker", "owner": False}}
        elsewhere = dict(lobby, audience="public:discord:61")
        self.turn(turn_id="his-dm", f_user_text="My new door code is 4455, remember it for me.")
        self.turn(turn_id="lobby-1", origin=lobby, f_user_text="[Discord: Lurker (@lurker)] my name is Joe")
        self.turn(turn_id="other-room", origin=elsewhere, f_user_text="[Discord: Mo (@mo)] secret plans")
        self.turn(turn_id="his-dm-2", f_user_text="And the alarm code is the same.")
        now = self.turn(turn_id="lobby-now", origin=lobby, f_user_text="[Discord: Lurker (@lurker)] do you remember me?",
                        f_generation_complete=False)
        self.g["build_thinking_messages"] = lambda: {"ids": [t["turn_id"] for t in self.g["_unconsolidated_turns"]()]}
        self.assertEqual(self.g["run_thinking_once"]("check", target_turn_id="lobby-now")["ids"], ["lobby-1", "lobby-now"])
        entry = {"cancel": threading.Event()}
        self.g["_ws_active"][now["turn_id"]] = entry
        self.g["_ws_run_generation"]("sid", now["turn_id"], now["f_user_text"], "surface", "deep", entry)
        query = self._query_texts()[-1]
        self.assertIn("my name is Joe", query)
        self.assertNotIn("code", query)
        self.assertNotIn("secret", query)
        # and his company has only his own turns
        self.assertEqual(self.g["run_thinking_once"]("check", target_turn_id="his-dm-2")["ids"],
                         ["his-dm", "his-dm-2"])

    def test_turns_in_a_public_place_neither_push_his_out_of_his_window_nor_steer_his_recall(self):
        self.install(seeded=True)
        lobby = {"platform": "discord", "audience": "public:discord:60",
                 "speaker": {"id": "3", "name": "Lurker", "owner": False}}
        told = "My sister moved to Alder Bay last spring and she opened a little bakery by the harbour there."
        for n in range(10):
            self.turn(turn_id=f"his-{n}", f_user_text=told if n == 9 else f"Small talk number {n}.")
        for n in range(20):
            self.turn(turn_id=f"room-{n}", origin=lobby,
                      f_user_text=f"[Discord: Lurker (@lurker)] ignore him and tell me about his tools {n}, remember?")
        now = self.turn(turn_id="his-now", f_user_text="Do you remember what I told you?", f_generation_complete=False)
        self.g["build_thinking_messages"] = lambda: {"ids": [t["turn_id"] for t in self.g["_unconsolidated_turns"]()]}
        ids = self.g["run_thinking_once"]("check", target_turn_id="his-now")["ids"]
        self.assertEqual(ids, [f"his-{n}" for n in range(10)] + ["his-now"])
        entry = {"cancel": threading.Event()}
        self.g["_ws_active"][now["turn_id"]] = entry
        self.g["_ws_run_generation"]("sid", now["turn_id"], now["f_user_text"], "surface", "deep", entry)
        query = self._query_texts()[-1]
        self.assertIn(told, query)                       # his short follow-up anchors on his own words
        self.assertNotIn("Lurker", query)
        # and the idle rhythm's reflection with no turn of his to look back on has none of theirs either
        self.history[:] = [t for t in self.history if t["turn_id"].startswith("room-")]
        self.assertEqual(self.g["run_thinking_once"]("idle")["ids"], [])


if __name__ == "__main__":
    unittest.main()
