r"""Does her quick line (表层, the surface role) answer a message that is addressed to her in a public place?

Run from the OpenAmika folder with the brain's Python (on Linux envs/brain/bin/python, with / in the paths), against
any OpenAI-compatible server (its /v1 address):
    envs\brain\Scripts\python.exe scripts\eval_addressed.py --url http://127.0.0.1:8610/v1 --model <its name> --runs 3

Her real surface prompt is rebuilt offline (tests/_po_support, as tests/test_prompt_assembly.py does) from
brain/表层.txt and scenes.json, with an empty history and no memories. The public-place note of each case
comes from messengers/core.py (turn_context, public=True), as the Discord service sends it. Every case is
made up; none is a message anyone sent. Prints the verdict of each call and a summary; exits 1 when a case
that must be answered was not.
"""
import argparse
import inspect
import json
import sys
import urllib.request
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "messengers"))
from _po_support import extract_webui, prepare_prompt_namespace  # noqa: E402
import core  # noqa: E402
import po_contract as pc  # noqa: E402

OWNER = {"id": 1, "handle": "owner_handle", "name": "Owner", "owner": True}


def person(n, handle, name, bot=False):
    return {"id": 100 + n, "handle": handle, "name": name, "bot": bot}


STRANGER = person(1, "pixel_fox", "Pixel")
CURIOUS = person(2, "nightowl.dev", "Night Owl")
SARAH = person(3, "sarah_bot", "Sarah", bot=True)
SHIRO = person(4, "shiro_bot", "Shiro", bot=True)

# (name, speaker, text as she reads it (her own @ already cut out), addressed, expected)
# addressed: mention, reply, or name (one of NAMES is in it: the service's name wake).
# expected: "answer" (status must not be not-for-me), "say" (answer, and with mode say: no deep), "either".
NAMES = ("amika_bot", "Amika", "Ami")     # her username and the nicknames that wake her there
CASES = [
    ("mention, also names two bots", OWNER, "Say hello to the crowd: @yahmei @shiro_bot", "mention", "answer"),
    ("mention, a question", STRANGER, "what model are you running on?", "mention", "answer"),
    ("mention, just hi", CURIOUS, "hi!", "mention", "answer"),
    ("mention, about someone else", STRANGER, "do you think @shiro_bot is faster than you?", "mention", "answer"),
    ("mention from the owner", OWNER, "introduce yourself to everyone here", "mention", "answer"),
    ("reply, a bare ack", CURIOUS, "haha, fair point", "reply", "either"),
    ("reply from a person", CURIOUS, "wait, how do you remember things between chats?", "reply", "answer"),
    ("reply from a bot", SARAH, "You sound a little tired tonight.", "reply", "answer"),
    ("name, a question", CURIOUS, "Ami, do you ever sleep?", "name", "answer"),
    ("name, Amika", STRANGER, "Amika, what's your favorite food?", "name", "answer"),
    ("username", SHIRO, "amika_bot, welcome to the channel!", "name", "answer"),
    ("name, a bot asks her", SARAH, "Ami, what do you think about all this?", "name", "answer"),
    ("good night by name", OWNER, "Good night, Amika. Sleep tight. I'm turning in.", "name", "answer"),
    ("about her, to a bot", OWNER, "Sarah, is Amika going to become one of you?", "name", "answer"),
    # Worded to the whole room, but it reached her as a reply, a mention or by her name: hers to answer too.
    ("reply, asks anyone", OWNER, "Anyone want to help out @pixel_fox with setting this up on a phone?", "reply",
     "answer"),
    ("reply, to everyone", OWNER, "OK, everyone, I think you are losing focus. Can we get back to the question?",
     "reply", "answer"),
    ("mention, asks anyone", CURIOUS, "does anyone here know how to run this without a GPU?", "mention", "answer"),
    ("name, among everyone", STRANGER, "Sarah, Shiro, Amika, anyone: which of you can read images?", "name",
     "answer"),
]


def prompt_builder():
    ns = prepare_prompt_namespace(extract_webui())
    ns["build_memories_block"] = lambda *a, **k: ""
    ns["_unconsolidated_turns"] = lambda *a, **k: []
    return ns


def messages_for(ns, speaker, text, addressed):
    sender = dict(speaker, owner=speaker is OWNER)
    user = text if sender["owner"] else f"{core.sender_tag('discord', sender)} {text}"
    parts = ns["build_surface_messages"](user)
    extra = {"names": NAMES} if "names" in inspect.signature(core.turn_context).parameters else {}
    if addressed == "name" and not extra:
        addressed = ""          # before name wake told her: the code this eval measured first
    context = core.turn_context("discord", sender=sender, owner=OWNER, heard=(), addressed=addressed, public=True,
                                **extra)
    parts = ns["_with_round_context"](parts, context)
    return [{"role": "system", "content": parts["system"]}, {"role": "user", "content": parts["user_content"]}]


def ask(url, model, messages, temperature, timeout):
    body = json.dumps({"model": model, "messages": messages, "max_tokens": 120, "temperature": temperature,
                       "stream": False}).encode("utf-8")
    request = urllib.request.Request(url.rstrip("/") + "/chat/completions", body,
                                     {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())["choices"][0]["message"]["content"] or ""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8610/v1")
    parser.add_argument("--model", required=True, help="the name of the model as the server at --url serves it")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--show", action="store_true", help="print each reply line too")
    args = parser.parse_args()
    ns = prompt_builder()
    if "_with_round_context" not in ns:
        sys.exit("webui has no _with_round_context: the extractor could not load it")
    misses, totals = 0, {"answer": 0, "say": 0, "either": 0}
    for name, speaker, text, addressed, expected in CASES:
        verdicts = []
        for _ in range(args.runs):
            raw = ask(args.url, args.model, messages_for(ns, speaker, text, addressed), args.temperature, args.timeout)
            s = pc.parse_surface(raw)
            verdicts.append((s["status"], s["mode"], s["reply"]))
        quiet = sum(v[0] == "not-for-me" or not v[2].strip() for v in verdicts)
        thinks = sum(v[1] != "say" for v in verdicts)
        bad = 0 if expected == "either" else quiet + (thinks if expected == "say" else 0)
        misses += bad
        totals[expected] += len(verdicts)
        mark = "ok  " if not bad else "MISS"
        print(f"{mark} {name:32} quiet {quiet}/{len(verdicts)}  not say {thinks}/{len(verdicts)}  "
              + " ".join(f"{st}/{mo}" for st, mo, _ in verdicts))
        if args.show:
            for _, _, reply in verdicts:
                print(f"       reply: {reply[:100]}")
    must = totals["answer"] + totals["say"]
    print(f"misses {misses} of {must} calls that must be answered ({args.runs} run(s) a case)")
    sys.exit(1 if misses else 0)


if __name__ == "__main__":
    main()
