"""f_roles.role_complete for a small side call (the built-in advisor's number): another option of the role, a short
answer cap that an option thinking first does not get, and a timeout of its own. On the real clients of the four
transports with a stand-in HTTP layer (tests/_role_transports.py). Offline."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "brain"))
sys.path.insert(0, str(ROOT / "tests"))

from _role_transports import (ALIBABA_MODEL, ALIBABA_URL, COMPAT_BASE, COMPAT_MODELS, COMPAT_URL, OLLAMA_MODELS,   # noqa: E402
                              OLLAMA_URL, OR_MODEL, pricing, roles, rows)
from f_compat import compat_role_config                              # noqa: E402
from f_ollama import ollama_role_config                              # noqa: E402
from f_openrouter import CHAT_URL, alibaba_role_config, load_alibaba_catalog, load_catalog, role_config   # noqa: E402
from f_roles import UnknownOption, short_answer                      # noqa: E402

MESSAGES = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]


@pytest.fixture
def her(tmp_path, monkeypatch):
    monkeypatch.delenv("DASHSCOPE_BASE_URL", raising=False)
    made = roles(tmp_path / "root")
    yield made
    made.memory.close()


@pytest.mark.parametrize("option, url, sent_cap", [
    ("or:surface", CHAT_URL, lambda b: b["max_tokens"]),
    ("surface:alibaba", ALIBABA_URL, lambda b: b["max_tokens"]),
    ("surface:ollama:qwen2.5:7b", OLLAMA_URL, lambda b: b["options"]["num_predict"]),
    ("surface:compat:fast", COMPAT_URL, lambda b: b["max_tokens"]),
])
def test_another_option_a_short_cap_and_a_timeout_of_its_own(her, option, url, sent_cap):
    result = her.g["F_ROLE_COMPLETE"]("surface", MESSAGES, option=option, max_tokens=16, timeout=(2, 5),
                                      phase="advise:post", turn_id="t-1")
    assert result["text"] == "0.82"
    call = her.http.chats()[-1]
    assert (call["url"], sent_cap(call["body"]), call["timeout"]) == (url, 16, (2, 5))
    assert [(r["phase"], r["turn_id"], r["status"]) for r in rows(her.meter)] == [("advise:post", "t-1", "complete")]
    # the option's own config is untouched: her turns on it keep their cap
    assert her.manager.options["surface"][option]["config"]["max_tokens"] > 16


def test_without_the_new_arguments_the_call_is_as_before(her):
    her.g["F_ROLE_COMPLETE"]("surface", MESSAGES)
    call = her.http.chats()[-1]
    assert (call["url"], call["body"]["max_tokens"], call["timeout"]) == (CHAT_URL, 1024, (10, 120))
    assert rows(her.meter)[0]["phase"] == "surface"
    her.manager.set(dict(her.manager.selections, surface="surface:ollama:qwen2.5:7b"))
    her.g["F_ROLE_COMPLETE"]("surface", MESSAGES, phase="tools")
    call = her.http.chats()[-1]
    assert (call["url"], call["body"]["options"]["num_predict"], call["timeout"]) == (OLLAMA_URL, 400, (10, 600))


@pytest.mark.parametrize("role, option", [("surface", "surface:nothing"), ("surface", "surface:off"),
                                          ("surface", "or:memory_write"), ("memory_write", "or:surface"),
                                          ("surface", "surface:ollama:not-detected")])
def test_an_option_its_role_does_not_offer_is_refused_before_any_call(her, role, option):
    with pytest.raises(UnknownOption):
        her.g["F_ROLE_COMPLETE"](role, MESSAGES, option=option)
    assert her.http.chats() == [] and rows(her.meter) == []


def test_a_native_option_cannot_make_the_call(her):
    with pytest.raises(RuntimeError, match="native provider"):
        her.g["F_ROLE_COMPLETE"]("surface", MESSAGES, option="native:grok-4.3-fast")
    assert her.http.chats() == []


@pytest.mark.parametrize("option, check", [
    ("surface:or-think", lambda b: b["max_tokens"] == 8192 and b["reasoning"] == {"effort": "low", "exclude": True}),
    ("surface:alibaba-think", lambda b: b["max_tokens"] == 1024 and b["enable_thinking"] is True
     and b["thinking_budget"] == 512),
    ("surface:compat:big-on", lambda b: b["max_tokens"] == 400 + 2048),
    ("surface:compat:reasoner", lambda b: b["max_tokens"] == 400),
])
def test_an_option_that_thinks_first_keeps_its_cap(her, option, check):
    her.g["F_ROLE_COMPLETE"]("surface", MESSAGES, option=option, max_tokens=16)
    assert check(her.http.chats()[-1]["body"])


def test_short_answer_shortens_only_an_option_that_does_not_think_first():
    catalog = load_catalog(ROOT / "config/openrouter_models.json")
    plain = role_config(catalog, OR_MODEL, "surface")
    thinking = role_config(catalog, OR_MODEL, "surface", reasoning_enabled=True)
    short = short_answer(plain, 16)
    assert short["max_tokens"] == 16 and plain["max_tokens"] == 1024 and short is not plain
    assert short_answer(thinking, 16) is thinking
    assert short_answer(plain, 5000)["max_tokens"] == 1024              # never raised
    for bad in (0, -1, True, 1.5, "16"):
        with pytest.raises(ValueError):
            short_answer(plain, bad)


def test_short_answer_on_model_studio_sets_all_three_caps():
    alibaba = load_alibaba_catalog(ROOT / "config/alibaba_models.json")
    off = alibaba_role_config(alibaba, ALIBABA_MODEL, "surface", pricing=pricing())
    assert {k: short_answer(off, 16)[k] for k in ("max_tokens", "request_max_tokens", "output_cap_total")} == \
        {"max_tokens": 16, "request_max_tokens": 16, "output_cap_total": 16}
    on = alibaba_role_config(alibaba, ALIBABA_MODEL, "surface", pricing=pricing(), reasoning_enabled=True)
    assert short_answer(on, 16) is on
    always = alibaba_role_config(alibaba, "alibaba/glm-5.3", "surface", pricing=pricing())     # it always thinks
    assert short_answer(always, 16) is always


def test_short_answer_on_an_openai_compatible_server_reads_its_thinking_tokens():
    compat = {"base_url": COMPAT_BASE, "models": COMPAT_MODELS}
    assert short_answer(compat_role_config(compat, "fast", "surface"), 16, compat)["max_tokens"] == 16
    for name in ("big-on", "reasoner"):
        config = compat_role_config(compat, name, "surface")
        assert short_answer(config, 16, compat) is config
    server_wide = dict(compat, thinking_tokens=512)
    config = compat_role_config(server_wide, "fast", "surface")
    assert short_answer(config, 16, server_wide) is config


def test_short_answer_on_ollama_keeps_the_context_window_and_a_thinking_cap():
    ollama = {"base_url": "http://127.0.0.1:11434", "num_ctx": 16384, "models": OLLAMA_MODELS}
    thinking = ollama_role_config(ollama, "qwen3:14b", "reflection", reasoning_enabled=True)
    assert short_answer(thinking, 16) is thinking
    plain = ollama_role_config(ollama, "qwen3:14b", "surface")
    short = short_answer(plain, 16)
    assert short["max_tokens"] == 16 and short["num_ctx"] == plain["num_ctx"] == 16384
    assert short["keep_alive"] == plain["keep_alive"]
