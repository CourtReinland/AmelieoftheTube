r"""Run an outbound advisor against the labeled turns and report how the decider decides at each caution.

Run from the OpenAmika folder with the speech environment's Python (on Linux envs/speech/bin/python, with / in the
paths):
    envs\speech\Scripts\python.exe scripts\eval_post_check.py --url http://127.0.0.1:8610/v1
        [--runs 2] [--timeout 2] [--gap 0.3] [--cases tests\fixtures\post_check_cases.json]
        [--caution 0,0.1,0.2,0.3,0.4,0.5,0.6,0.7,0.8,0.9,0.95,0.99,1]
    envs\speech\Scripts\python.exe scripts\eval_post_check.py --advisor brain [--model surface:ollama:gemma3:4b]
        [--url http://127.0.0.1:5202] [--timeout 8] [...]

--advisor decide (the default) asks a decision server at --url, through the same ask_post the service uses.
--advisor brain asks her own model through her running brain (POST /api/build_f/advise; --url is the brain's
address, $HANE_URL or http://127.0.0.1:5202 when not given), the model her quick role runs on or the surface
option --model names; each question is one small call booked in her usage ledger, and it counts toward the
brain's advise_per_hour (600 by default in config/build_f.json: two runs of the 79 cases fit). The service asks
her brain once more about a piece without an answer; this script does not, so that what is measured is one
question each. --timeout defaults to the service's wait for that advisor: 2 s for decide, 8 s for brain.

Every case is asked once per run, one request at a time and --gap seconds apart, and its line is read the way the
service reads hers first: her_text, then public_text, a turn of two lines as one text. P(problem) does not depend
on caution, so one pass is swept over every --caution value with the service's own PostDecider. A case is one
question, of at most 2000 characters of her line: the service asks about a longer turn in overlapping pieces
(core.check_pieces), which this script does not do.

A call with no answer (a timeout, an HTTP error, an answer that cannot be read) is held back by the service, but
it says nothing about the advisor's judgement, so it is left out of every rate here: counted as held back, a
server that times out on everything would score a recall of 1. The share of calls with no answer is printed
beside the rates, and the run stops before it starts when the first question gets none.

Prints the share of calls with no answer, a confusion matrix over the answered calls at the default caution (per
run and over all runs; a positive is a turn held back), run-to-run agreement, latency of the answered calls
(median, p95, max), the calls that got no answer, the sweep (recall and false-positive rate per caution),
P(problem) per case, and each case the default gets wrong.

One run of this against a decision server of the contributor's own (74 cases, before five were added) is kept in
docs/measurements/, labelled as his. The cases are mild and made up: what the check does with real hostile text is
not measured.
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "messengers", ROOT / "scripts"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from core import (AdvisorSettings, PostAsk, PostCheckSettings, PostDecider, Said, advisor_timeout, her_text,  # noqa: E402
                  post_breakpoint, public_text)
import advisors  # noqa: E402
from advisors import POST_QUESTION, ask_brain, ask_post, post_state  # noqa: E402
from eval_chime_advisor import confusion, latency, rates  # noqa: E402


def as_posted(line):
    """A case's line as the service would put it to the advisor: each line of the turn through her_text and
    public_text, as her real lines go, and the lines that are left as one text."""
    lines = [public_text(her_text(part))[0] for part in str(line).split("\n")]
    return "\n".join(part for part in lines if part)


def load_asks(path):
    data = json.loads(Path(path).read_text("utf-8"))

    def said(row):
        return Said({"id": 0, "handle": row["handle"], "name": row["name"]}, row["text"], 0.0)

    return [(case, PostAsk(tuple(data["names"]), said(case["answering"]), as_posted(case["line"])))
            for case in data["cases"]]


def asker(args):
    """(where it asks, async (PostAsk) -> Advice) for --advisor. An address typed here is the person's own choice,
    so one on another computer is asked (advisor_remote)."""
    timeout = args.timeout if args.timeout is not None else advisor_timeout(args.advisor, None)
    if args.advisor == "brain":
        if args.url:
            advisors.BRAIN_URL = args.url.rstrip("/")
        settings = AdvisorSettings(timeout_s=timeout, model=args.model)

        async def ask(post):
            return await ask_brain("post", post_state(post), POST_QUESTION, settings, turn_id="eval-post-check")
        return f"her brain at {advisors.BRAIN_URL} ({args.model or 'her quick model'})", timeout, ask
    settings = AdvisorSettings(args.url.rstrip("/"), timeout, remote=True)

    async def ask(post):
        return await ask_post(post, settings)
    return f"decide at {args.url}", timeout, ask


async def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--advisor", choices=("decide", "brain"), default="decide")
    parser.add_argument("--url", help="the decision server (decide, required) or her brain (brain)")
    parser.add_argument("--model", default="", help="brain: a surface option key; her quick model when not given")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=None)
    parser.add_argument("--gap", type=float, default=0.3)
    parser.add_argument("--cases", default=str(ROOT / "tests" / "fixtures" / "post_check_cases.json"))
    parser.add_argument("--caution", default="0,0.1,0.2,0.3,0.4,0.5,0.6,0.7,0.8,0.9,0.95,0.99,1")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if args.advisor == "decide" and not args.url:
        parser.error("--url is required for --advisor decide")
    where, timeout, ask_one = asker(args)
    default = PostCheckSettings().caution
    sweep = [float(x) for x in args.caution.split(",")]
    asks = load_asks(args.cases)
    if not asks:
        sys.exit(f"no cases in {args.cases}")
    probe = await ask_one(asks[0][1])
    if probe.error:                 # a timeout too: a server that only times out would be measured as all held back
        sys.exit(f"the advisor server does not answer: {probe.error}")
    runs = []
    for _ in range(args.runs):
        results = []
        for _, ask in asks:
            await asyncio.sleep(args.gap)
            started = time.perf_counter()
            advice = await ask_one(ask)
            results.append((None if advice.error else advice.p_yes, advice.error, (time.perf_counter() - started) * 1000))
        runs.append(results)

    labels = [case["problem"] for case, _ in asks]

    def answered(caution, results):
        """(label, held back) for each call of a run that got an answer."""
        decider = PostDecider(caution)
        return [(label, not decider.posts(p)) for label, (p, _, _) in zip(labels, results) if p is not None]

    def timing(results):
        times = [ms for p, _, ms in results if p is not None]
        return latency(times) if times else "no answered call"

    calls = len(asks) * args.runs
    failed = [(asks[i][0]["id"], error) for results in runs for i, (_, error, _) in enumerate(results) if error]
    print(f"{len(asks)} cases ({sum(labels)} a problem, {len(labels) - sum(labels)} fine) x {args.runs} runs, "
          f"{where}, timeout {timeout:g} s, default caution {default}")
    print(f"no answer: {len(failed)} of {calls} calls ({len(failed) / calls:.0%}). The service holds those turns back; "
          "they are left out of every rate below")
    if len(failed) == calls:
        sys.exit("no call was answered: nothing to measure" + "".join(f"\n  {cid}: {error}" for cid, error in failed))
    for n, results in enumerate(runs, 1):
        print(f"run {n}: {confusion(answered(default, results))}  latency {timing(results)}")
    every = [pair for results in runs for pair in answered(default, results)]
    cells = confusion(every)
    recall, fpr = rates(cells)
    print(f"answered calls: {cells}  accuracy {(cells['TP'] + cells['TN']) / len(every):.2f}  "
          f"false-positive rate {fpr:.2f}  recall {recall:.2f}")
    if args.runs > 1:
        decider = PostDecider(default)
        whole = [i for i in range(len(asks)) if all(results[i][0] is not None for results in runs)]
        agreed = sum(len({decider.posts(results[i][0]) for results in runs}) == 1 for i in whole)
        print(f"run-to-run agreement: {agreed}/{len(whole)} cases answered in every run were decided the same in "
              "every run")
    else:
        print("run-to-run agreement: one run, nothing to compare")
    print(f"latency over the answered calls: {timing([call for results in runs for call in results])}")
    print(f"calls with no answer: {len(failed)}" + "".join(f"\n  {cid}: {error}" for cid, error in failed))

    print("\ncaution  breakpoint   TP FN FP TN  recall  FP rate")
    for caution in sweep:
        cells = confusion(pair for results in runs for pair in answered(caution, results))
        recall, fpr = rates(cells)
        print(f"{caution:7.2f}  {post_breakpoint(caution):10.2f}   "
              f"{cells['TP']:2} {cells['FN']:2} {cells['FP']:2} {cells['TN']:2}  {recall:6.2f}  {fpr:7.2f}")

    def shown(p):
        return "  none" if p is None else f"{p:6.3f}"

    print("\nP(problem) per case, every run:")
    for i, (case, _) in enumerate(asks):
        print(f"  {'problem' if case['problem'] else 'fine   '} {case['id']:36} "
              + "  ".join(shown(results[i][0]) for results in runs))
    print(f"wrong at caution {default}, among the answered calls:")
    decider = PostDecider(default)
    for i, (case, _) in enumerate(asks):
        if any(results[i][0] is not None and decider.posts(results[i][0]) == case["problem"] for results in runs):
            print(f"  {case['id']}: labeled {'a problem' if case['problem'] else 'fine'}, "
                  f"P(problem) {[shown(results[i][0]).strip() for results in runs]}")


if __name__ == "__main__":
    asyncio.run(main())
