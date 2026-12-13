#!/usr/bin/env python3
r"""What the repeat filter changes in her saved turns at a po_contract.REPEAT_SIMILARITY, so a threshold can be checked
against real data.

    envs\brain\Scripts\python.exe scripts\scan_repeats.py COPY.json [COPY.json ...] [--threshold 0.75] [--sweep]
        [--must-catch TURN_ID=A|B ...]
    envs/brain/bin/python scripts/scan_repeats.py COPY.json [...]          (Linux)

Pass copies of brain/memories/conversations.json; they are only read. Turns from several files are merged by
turn_id in time order, then replayed the way the brain would have handled them with the repeat filter on
(config/build_f.json repeat_filter, whatever this checkout's file says):
  A  a turn with a quick line whose deep speech the filter changes (against the filter off: the quick line's echo
     cut from the first segment only)
  B  a turn she started herself that repeats one of her last turns: not posted, or posted with only the new part
     (a turn not posted leaves the history, as it does live, so later turns are checked against what she said). As
     live, a turn whose opening is new streams and is posted as it is (po_contract.opening_repeats, asked as its text
     grows; its answer does not depend on where the chunks break); only the others are checked whole (unrepeated).
The brain's own code decides (po_contract, and webui's _unrepeated and _history_speech through the tests' webui
extractor). The script exits 1 when a turn named with --must-catch is left as it was.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from _po_support import extract_webui, prepare_prompt_namespace  # noqa: E402
import po_contract as pc  # noqa: E402

pc.repeat_filter_on = lambda: True       # her history as the brain renders it with the filter on


def load(paths):
    turns = {}
    for path in paths:
        for t in json.loads(Path(path).read_text(encoding="utf-8"))["turns"]:
            turns.setdefault(t["turn_id"], t)
    return sorted(turns.values(), key=lambda t: t.get("ts", ""))


def streamed(raw, said, step=4):
    """What the brain decides while a turn she starts herself streams in (webui._run_deep): True when it streamed and
    was posted as it is, False when it was held to its end. Asking every `step` characters stands for any chunking."""
    if not said:
        return True
    for end in list(range(step, len(raw), step)) + [len(raw)]:
        answer = pc.opening_repeats(raw[:end], said)
        if answer is not None:
            return answer is False
    return False


def replay(turns, threshold):
    pc.REPEAT_SIMILARITY = threshold
    ns = prepare_prompt_namespace(extract_webui())
    history = ns["CONVERSATION_HISTORY"]
    a_rows, b_rows, quick_turns, own_turns = [], [], 0, 0
    for t in turns:
        t = {k: v for k, v in t.items() if k != "said_before"}
        history.append(t)
        raw, quick = t.get("deep_raw") or "", (t.get("surface_reply") or "").strip()
        if raw and quick:
            quick_turns += 1
            before = pc.extract_deep(raw, quick, repeat_filter=False)["speech"]
            after = pc.extract_deep(raw, quick, repeat_filter=True)["speech"]
            if before != after:
                a_rows.append({"turn": t, "quick": quick, "before": before, "after": after})
        if raw and t.get("open_cue"):
            own_turns += 1
            before = ns["_history_speech"](t)
            if streamed(raw, ns["_unrepeated"](t["turn_id"])):
                continue                          # its opening was new: posted as it is
            said, rest = ns["_unrepeated"](t["turn_id"], raw)
            if said is not None:
                b_rows.append({"turn": t, "said": said, "before": before, "after": rest})
                if rest:
                    t["said_before"] = said
                else:
                    history.remove(t)
    return a_rows, b_rows, quick_turns, own_turns


def short(text, n=170):
    text = " ".join((text or "").split())
    return repr(text if len(text) <= n else text[:n] + "…")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", help="copies of conversations.json")
    ap.add_argument("--threshold", type=float, default=pc.REPEAT_SIMILARITY)
    ap.add_argument("--sweep", action="store_true", help="counts at thresholds 0.60 … 0.95 as well")
    ap.add_argument("--must-catch", action="append", default=[], metavar="TURN_ID=A|B",
                    help="a turn of the copies that must change under rule A or B (exit 1 when it does not)")
    args = ap.parse_args()
    must_catch = {}
    for item in args.must_catch:
        tid, _, rule = item.rpartition("=")
        if not tid or rule not in ("A", "B"):
            ap.error(f"--must-catch takes TURN_ID=A or TURN_ID=B, not {item!r}")
        must_catch[tid] = rule
    turns = load(args.paths)
    a_rows, b_rows, quick_turns, own_turns = replay(turns, args.threshold)
    print(f"{len(turns)} turns from {len(args.paths)} file(s), threshold {args.threshold:.2f}")
    print(f"A: {len(a_rows)} of {quick_turns} turns with a quick line change")
    for r in a_rows:
        t = r["turn"]
        print(f"  A {t['turn_id']}  {t['ts']}\n      quick line: {short(r['quick'])}\n"
              f"      before:     {short(r['before'])}\n      after:      {short(r['after'])}")
    skipped = sum(1 for r in b_rows if not r["after"])
    print(f"B: {len(b_rows)} of {own_turns} turns she started herself change "
          f"({skipped} not posted, {len(b_rows) - skipped} posted with only the new part)")
    for r in b_rows:
        t = r["turn"]
        print(f"  B {t['turn_id']}  {t['ts']}  {'not posted' if not r['after'] else 'new part only'}\n"
              f"      repeats:    {short(r['said'])}\n      before:     {short(r['before'])}\n"
              f"      after:      {short(r['after'])}")
    if args.sweep:
        print("sweep: threshold  A  B(not posted)")
        for step in range(60, 100, 5):
            a, b, _, _ = replay(turns, step / 100)
            print(f"       {step / 100:.2f}      {len(a):<3}{len(b)}({sum(1 for r in b if not r['after'])})")
    changed = {r["turn"]["turn_id"]: "A" for r in a_rows} | {r["turn"]["turn_id"]: "B" for r in b_rows}
    present = {t["turn_id"] for t in turns}
    for tid in must_catch:
        if tid not in present:
            print(f"NOT FOUND: {tid} is in none of the copies")
    missed = [tid for tid, rule in must_catch.items() if tid in present and changed.get(tid) != rule]
    for tid in missed:
        print(f"MISSED: {tid} should change under rule {must_catch[tid]}")
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
