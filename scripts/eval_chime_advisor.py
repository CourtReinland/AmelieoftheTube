r"""Run a chime-in advisor against the labeled cases and report how the decider decides at each eagerness.

Run from the OpenAmika folder with the speech environment's Python (on Linux envs/speech/bin/python, with / in the
paths):
    envs\speech\Scripts\python.exe scripts\eval_chime_advisor.py [--url http://127.0.0.1:8613/v1]
        [--runs 2] [--timeout 2] [--gap 0.3] [--cases tests\fixtures\chime_cases.json]
        [--eagerness 0,0.1,0.2,0.3,0.4,0.5,0.6,0.7,0.8,0.9,0.95,0.99,1]
    envs\speech\Scripts\python.exe scripts\eval_chime_advisor.py --advisor brain [--model surface:ollama:gemma3:4b]
        [--url http://127.0.0.1:5202] [--timeout 8] [...]

--advisor decide (the default) asks a decision server at --url, through the same ask_decide the service uses.
--advisor brain asks her own model through her running brain (POST /api/build_f/advise; --url is the brain's
address, $HANE_URL or http://127.0.0.1:5202 when not given), the model her quick role runs on or the surface
option --model names: one small call per question, booked in her usage ledger, counted toward the brain's
advise_per_hour. --timeout defaults to the service's wait for that advisor: 2 s for decide, 8 s for brain.

Every case is asked once per run, one request at a time and --gap seconds apart. P(YES) does not depend on
eagerness, so one pass is swept over every --eagerness value with the service's own ChimeDecider. Prints a
confusion matrix at the default eagerness (per run and over all calls), run-to-run agreement, latency (median,
p95, max), the calls that got no answer, the sweep (recall and false-positive rate per eagerness), P(YES) per
case, and each case the default gets wrong.
"""
import argparse
import asyncio
import dataclasses
import json
import math
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "messengers"))

from core import AdvisorSettings, ChimeAsk, ChimeDecider, ChimeSettings, Said, advisor_timeout, chime_breakpoint  # noqa: E402
import advisors  # noqa: E402
from advisors import QUESTION, ask_brain, ask_decide, chime_state  # noqa: E402


def load_asks(path):
    data = json.loads(Path(path).read_text("utf-8"))
    people = {handle: {"id": i, "handle": handle, "name": name} for i, (handle, name) in enumerate(data["people"].items(), 1)}

    def said(row, at):
        return Said(people[row[0]], row[1], float(at))

    return [(case, ChimeAsk(tuple(data["names"]), tuple(said(r, i) for i, r in enumerate(case["lines"])),
                            said(case["said"], len(case["lines"])))) for case in data["cases"]]


def confusion(pairs):
    cells = {"TP": 0, "FP": 0, "FN": 0, "TN": 0}
    for label, join in pairs:
        cells[("T" if label == join else "F") + ("P" if join else "N")] += 1
    return cells


def rates(cells):
    return cells["TP"] / max(1, cells["TP"] + cells["FN"]), cells["FP"] / max(1, cells["FP"] + cells["TN"])


def percentile(values, q):
    """The nearest-rank percentile: the smallest value with at least q of the values at or below it."""
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(round(q * len(ordered), 9)) - 1))]


def latency(values):
    return f"median {statistics.median(values):.0f} ms, p95 {percentile(values, 0.95):.0f} ms, max {max(values):.0f} ms"


def asker(args, settings):
    """(where it asks, async (ChimeAsk) -> Advice) for --advisor. An address typed here is the person's own choice,
    so one on another computer is asked (advisor_remote)."""
    advisor = settings.advisor_settings
    if args.advisor == "brain":
        if args.url:
            advisors.BRAIN_URL = args.url.rstrip("/")

        async def ask(chime):
            return await ask_brain("chime", chime_state(chime), QUESTION, advisor, turn_id="eval-chime")
        return f"her brain at {advisors.BRAIN_URL} ({args.model or 'her quick model'})", ask
    advisor = AdvisorSettings(advisor.url, advisor.timeout_s, remote=True)

    async def ask(chime):
        return await ask_decide(chime, advisor)
    return f"decide at {advisor.url}", ask


async def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--advisor", choices=("decide", "brain"), default="decide")
    parser.add_argument("--url", help="the decision server (decide; http://127.0.0.1:8613/v1 when not given) or her "
                                      "brain (brain)")
    parser.add_argument("--model", default="", help="brain: a surface option key; her quick model when not given")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=None)
    parser.add_argument("--gap", type=float, default=0.3)
    parser.add_argument("--cases", default=str(ROOT / "tests" / "fixtures" / "chime_cases.json"))
    parser.add_argument("--eagerness", default="0,0.1,0.2,0.3,0.4,0.5,0.6,0.7,0.8,0.9,0.95,0.99,1")
    args = parser.parse_args(argv)
    url = "" if args.advisor == "brain" else (args.url or "http://127.0.0.1:8613/v1").rstrip("/")
    settings = ChimeSettings(enabled=True, advisor=args.advisor, advisor_url=url, advisor_model=args.model,
                             advisor_timeout_s=args.timeout)
    timeout = advisor_timeout(args.advisor, args.timeout)
    where, ask_one = asker(args, settings)
    sweep = [float(x) for x in args.eagerness.split(",")]
    asks = load_asks(args.cases)
    probe = await ask_one(asks[0][1])
    if probe.error and probe.error != "timeout":
        sys.exit(f"the advisor server does not answer: {probe.error}")
    runs = []
    for _ in range(args.runs):
        results = []
        for case, ask in asks:
            await asyncio.sleep(args.gap)
            started = time.perf_counter()
            advice = await ask_one(ask)
            results.append((advice, (time.perf_counter() - started) * 1000))
        runs.append(results)

    labels = [case["join"] for case, _ in asks]
    def decide(eagerness):
        decider = ChimeDecider(dataclasses.replace(settings, eagerness=eagerness))
        return [[decider.joins(v.p_yes, ask.said) for (v, _), (_, ask) in zip(results, asks)] for results in runs]

    joins = decide(settings.eagerness)
    print(f"{len(asks)} cases ({sum(labels)} join, {len(labels) - sum(labels)} stay quiet) x {args.runs} runs, "
          f"{where}, timeout {timeout:g} s, default eagerness {settings.eagerness}")
    for n, (results, run) in enumerate(zip(runs, joins), 1):
        print(f"run {n}: {confusion(zip(labels, run))}  latency {latency([ms for _, ms in results])}")
    every = [(label, join) for run in joins for label, join in zip(labels, run)]
    cells = confusion(every)
    recall, fpr = rates(cells)
    print(f"all calls: {cells}  accuracy {(cells['TP'] + cells['TN']) / len(every):.2f}  "
          f"false-positive rate {fpr:.2f}  recall {recall:.2f}")
    agreed = sum(len({run[i] for run in joins}) == 1 for i in range(len(asks)))
    print(f"run-to-run agreement: {agreed}/{len(asks)} cases answered the same in every run")
    print(f"latency over all calls: {latency([ms for results in runs for _, ms in results])}")
    failed = [(asks[i][0]["id"], v.error) for results in runs for i, (v, _) in enumerate(results) if v.error]
    print(f"calls with no answer (P(YES) 0): {len(failed)}"
          + "".join(f"\n  {cid}: {error}" for cid, error in failed))

    print("\neagerness  breakpoint   TP FN FP TN  recall  FP rate")
    for eagerness in sweep:
        cut = chime_breakpoint(eagerness)
        cells = confusion((label, join) for run in decide(eagerness) for label, join in zip(labels, run))
        recall, fpr = rates(cells)
        print(f"{eagerness:9.2f}  {cut:10.2f}   "
              f"{cells['TP']:2} {cells['FN']:2} {cells['FP']:2} {cells['TN']:2}  {recall:6.2f}  {fpr:7.2f}")

    print("\nP(YES) per case, every run:")
    for i, (case, _) in enumerate(asks):
        ps = [runs[r][i][0].p_yes for r in range(len(runs))]
        print(f"  {'join ' if case['join'] else 'quiet'} {case['id']:34} "
              + "  ".join(f"{p:6.3f}" for p in ps))
    print(f"wrong at eagerness {settings.eagerness}:")
    for i, (case, _) in enumerate(asks):
        if any(run[i] != case["join"] for run in joins):
            print(f"  {case['id']}: labeled {'join' if case['join'] else 'quiet'}, "
                  f"P(YES) {[f'{runs[r][i][0].p_yes:.3f}' for r in range(len(runs))]}")


if __name__ == "__main__":
    asyncio.run(main())
