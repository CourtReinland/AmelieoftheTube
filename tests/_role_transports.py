"""Her four role transports with a stand-in HTTP layer, for tests that make real role calls offline.

roles() builds the role machinery (f_roles.install_roles, the real clients of OpenRouter, Alibaba Model Studio,
Ollama and an OpenAI-compatible server, a real usage ledger) in a scratch folder. HTTP answers each client the way
its server does, records every call, and can be scripted to fail. Nothing leaves the process."""
import contextlib
import copy
import json
import shutil
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "brain") not in sys.path:
    sys.path.insert(0, str(ROOT / "brain"))

from f_compat import save_compat_config                              # noqa: E402
from f_memory import MemoryRuntime                                   # noqa: E402
from f_ollama import save_ollama_config                              # noqa: E402
from f_openrouter import CHAT_URL                                    # noqa: E402
from f_roles import NATIVE_KEYS, ROLES, install_roles                # noqa: E402
from f_usage import UsageMeter                                       # noqa: E402

OR_MODEL = "deepseek/deepseek-v4-flash-0731"
ALIBABA_MODEL = "alibaba/qwen3.8-27b"
ALIBABA_URL = "https://ws-yourworkspaceid0.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1/chat/completions"
OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
COMPAT_BASE = "http://127.0.0.1:1234/v1"
COMPAT_URL = COMPAT_BASE + "/chat/completions"
OLLAMA_MODELS = [{"name": "qwen3:14b", "family": "qwen3", "parameter_size": "14.8B", "quantization": "Q4_K_M",
                  "size_gb": 9.3, "context_length": 40960, "thinking": True, "vision": False},
                 {"name": "qwen2.5:7b", "family": "qwen2", "parameter_size": "7.6B", "quantization": "Q4_K_M",
                  "size_gb": 4.7, "context_length": 32768, "thinking": False, "vision": False}]
COMPAT_MODELS = [{"name": "fast"},
                 {"name": "big-on", "chat_template_kwargs": {"enable_thinking": True}, "thinking_tokens": 2048},
                 {"name": "reasoner", "chat_template_kwargs": {"enable_thinking": True}}]


def pricing():
    return json.loads((ROOT / "config" / "pricing.json").read_text(encoding="utf-8-sig"))


class Reply:
    def __init__(self, data, status=200):
        self.status_code, self._data, self.encoding, self.headers = status, data, "utf-8", {}

    @property
    def text(self):
        return json.dumps(self._data)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Client Error", response=self)

    def json(self):
        return self._data

    def close(self):
        pass


def answer(url, body, text):
    """What each transport's server sends back for a non-streamed chat call."""
    choice = {"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
    if url == CHAT_URL:
        return Reply({"id": "gen-1", "model": body["model"], "provider": "DeepInfra", "choices": [choice],
                      "usage": {"prompt_tokens": 400, "completion_tokens": 3, "cost": 0.00006}})
    if url == ALIBABA_URL:
        return Reply({"id": "chatcmpl-1", "model": body["model"], "choices": [choice],
                      "usage": {"prompt_tokens": 400, "completion_tokens": 3}})
    if url == OLLAMA_URL:
        return Reply({"model": body["model"], "message": {"role": "assistant", "content": text}, "done": True,
                      "done_reason": "stop", "prompt_eval_count": 400, "eval_count": 3})
    if url == COMPAT_URL:
        return Reply({"model": body["model"], "choices": [choice], "usage": {"prompt_tokens": 400, "completion_tokens": 3}})
    raise AssertionError("no server here: " + url)


class HTTP:
    """requests as the clients use it: post() records each call and answers with `text`, or `script(url, body)`
    decides (a Reply, or an exception to raise)."""

    def __init__(self):
        self.calls, self.text, self.script = [], "0.82", None
        self.lock = threading.Lock()

    def post(self, url, **kwargs):
        body = copy.deepcopy(kwargs.get("json"))
        with self.lock:
            self.calls.append({"url": url, "body": body, "timeout": kwargs.get("timeout"),
                               "allow_redirects": kwargs.get("allow_redirects")})
        if self.script is not None:
            outcome = self.script(url, body)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        return answer(url, body, self.text)

    def chats(self):
        with self.lock:
            return list(self.calls)


def document():
    """Every role on OpenRouter; the surface role also offers a thinking option, Model Studio with and without
    thinking, and a disabled option. Ollama and OpenAI-compatible options come from their own config files."""
    doc = {"version": 1, "options": {}, "selections": {}}
    for role in ROLES:
        doc["options"][role] = [{"key": "native:" + NATIVE_KEYS[role], "native_key": NATIVE_KEYS[role], "name": "Native"},
                                {"key": "or:" + role, "model_id": OR_MODEL, "name": "Reviewed " + role}]
        doc["selections"][role] = "or:" + role
    doc["options"]["surface"] += [
        {"key": "surface:or-think", "model_id": OR_MODEL, "name": "Thinking", "reasoning_enabled": True},
        {"key": "surface:alibaba", "provider": "alibaba", "model_id": ALIBABA_MODEL, "name": "Model Studio"},
        {"key": "surface:alibaba-think", "provider": "alibaba", "model_id": ALIBABA_MODEL, "name": "Model Studio thinking",
         "reasoning_enabled": True},
        {"key": "surface:off", "model_id": OR_MODEL, "name": "Off", "disabled": True, "disabled_reason": "Not now"}]
    return doc


def scope_of(local):
    @contextlib.contextmanager
    def scope(phase, turn_id="", **kwargs):          # as f_bridge's: the ledger row gets this phase and turn id
        old = local.__dict__.copy()
        local.phase, local.turn_id = phase, turn_id
        try:
            yield
        finally:
            local.__dict__.clear()
            local.__dict__.update(old)
    return scope


def roles(root, *, http=None, compat_base=COMPAT_BASE, budget=1.0, **g_extra):
    """Her role machinery under `root` (call .memory.close() when done). g_extra joins the brain globals."""
    root = Path(root)
    (root / "config").mkdir(parents=True)
    for name in ("openrouter_models.json", "alibaba_models.json"):
        shutil.copyfile(ROOT / "config" / name, root / "config" / name)
    (root / "config" / "llm_roles.json").write_text(json.dumps(document()), encoding="utf-8")
    save_ollama_config(root, {"base_url": "http://127.0.0.1:11434", "num_ctx": 16384, "models": OLLAMA_MODELS,
                              "detected_at": "t"})
    save_compat_config(root, {"base_url": compat_base, "detected_at": "t", "models": COMPAT_MODELS})
    memory = MemoryRuntime(root / "memory_f/live", lambda events, chunk: {"native": True},
                           lambda texts, task: [[1.] + [0.] * 767 for t in texts])
    meter = UsageMeter(root / "memory_f/usage.sqlite", {"models": {}}, budget_usd=budget)
    local = threading.local()
    http = HTTP() if http is None else http
    g = {"AVAILABLE_MODELS": {key: {"name": key, "provider": "native", "model": key} for key in NATIVE_KEYS.values()},
         "_ws_active_lock": threading.RLock(), "_ws_active": {}, "_thinking_inflight": 0, "http_requests": http,
         "OPENROUTER_KEY": "fake-openrouter-key", "DASHSCOPE_KEY": "fake-dashscope-key",
         "_pick_stream": lambda p, c, **kw: iter(["native"]), "_openai_messages": lambda p, **kw: [], **g_extra}
    manager = install_roles(g, root, memory, meter, scope_of(local), local, pricing())
    return SimpleNamespace(root=root, g=g, http=http, meter=meter, memory=memory, manager=manager)


def rows(meter):
    return meter.summary(recent_limit=50)["recent_requests"]
