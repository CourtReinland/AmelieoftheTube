"""Tiny real HTTP servers that speak just enough of the OpenAI chat protocol (and a decision server's /decide, and
her brain's POST /api/build_f/advise), so a test can prove which server a request reached and what it carried."""
import json
import math
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ADVISE = "/api/build_f/advise"


def advise_refusal(headers, body):
    """(status, answer) with which her brain's advise route refuses a request (brain/PROTOCOL.md, the series plan's
    interface.md 5.1), or None for one it takes: the action header, JSON, no Origin, `use` chime or post, `state`
    of 1-12000 and `question` of 1-4000 characters, `model` text, `timeout_s` a number, `turn_id` text."""
    if headers.get("X-Build-F-Action") != "advise" or "Origin" in headers:
        return 403, {"ok": False, "error": "Send the header X-Build-F-Action: advise, from this PC."}
    if not str(headers.get("Content-Type", "")).startswith("application/json") or not isinstance(body, dict):
        return 400, {"ok": False, "error": "A JSON object is required."}
    if body.get("use") not in ("chime", "post"):
        return 400, {"ok": False, "error": "use is chime or post."}
    for key, most in (("state", 12000), ("question", 4000)):
        if not isinstance(body.get(key), str) or not 1 <= len(body[key]) <= most:
            return 400, {"ok": False, "error": f"{key} is text of 1 to {most} characters."}
    if not isinstance(body.get("model", ""), str) or not isinstance(body.get("turn_id", ""), str):
        return 400, {"ok": False, "error": "model and turn_id are text."}
    timeout = body.get("timeout_s", 8)
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not math.isfinite(timeout):
        return 400, {"ok": False, "error": "timeout_s is a number."}
    return None


class LlmStub:
    def __init__(self, models=(), reply="ok", refuse=0, usage=None, host="127.0.0.1", delay=0.0):
        """refuse: an HTTP status to answer every request with (401 for a server that wants a key). usage: the usage
        object of every answer (default: 5 prompt tokens and 1 completion token, no charge). host: the one address
        it listens on ("::1" for a server on IPv6 only; OSError where the machine has none)."""
        self.requests, self.reply, self.logprobs = [], reply, None    # logprobs: the choice's logprobs.content
        self.decide = None                                            # the JSON a POST …/decide answers; None is a 503
        # What POST /api/build_f/advise answers a request the route takes: a JSON object (status 200), a
        # (status, JSON) pair, or a function of the request's body that gives one of those. None: p 0.1.
        self.advise = None
        self.redirect = None            # an address: every POST is answered 307 to it, and nothing else is done
        stub, stub_models = self, list(models)
        stub_usage = usage or {"prompt_tokens": 5, "completion_tokens": 1}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _record(self, body):
                stub.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body,
                                      "host": self.headers.get("Host"), "action": self.headers.get("X-Build-F-Action"),
                                      "origin": self.headers.get("Origin"),
                                      "content_type": self.headers.get("Content-Type")})

            def _json(self, payload, status=200):
                if refuse:
                    payload = {"error": {"message": "Unauthorized"}}
                data = json.dumps(payload).encode("utf-8")
                self.send_response(refuse or status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _advise(self, body):
                refused = advise_refusal(self.headers, body)
                if refused is not None:
                    self._json(refused[1], refused[0])
                    return
                answer = stub.advise(body) if callable(stub.advise) else stub.advise
                if answer is None:
                    answer = {"ok": True, "p": 0.1, "model": "stub/advisor", "ms": 3}
                status, answer = answer if isinstance(answer, tuple) else (200, answer)
                self._json(answer, status)

            def do_GET(self):
                self._record(None)
                self._json({"data": [{"id": name} for name in stub_models]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self._record(body)
                time.sleep(delay)
                if stub.redirect:
                    self.send_response(307)
                    self.send_header("Location", stub.redirect)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if self.path == ADVISE and not refuse:
                    self._advise(body)
                    return
                if self.path.endswith("/decide") and not refuse:
                    if stub.decide is None:
                        self.send_error(503)
                    else:
                        self._json(stub.decide)
                    return
                if refuse or not body.get("stream"):
                    choice = {"message": {"content": stub.reply}, "finish_reason": "stop"}
                    if stub.logprobs is not None:
                        choice["logprobs"] = {"content": stub.logprobs}
                    self._json({"model": body.get("model"), "choices": [choice], "usage": stub_usage})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                rows = [{"model": body["model"], "choices": [{"delta": {"content": stub.reply}, "finish_reason": None}]},
                        {"model": body["model"], "choices": [{"delta": {}, "finish_reason": "stop"}]},
                        {"choices": [], "usage": stub_usage}]
                for row in rows:
                    self.wfile.write(("data: " + json.dumps(row) + "\n\n").encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")

        family = socket.AF_INET6 if ":" in host else socket.AF_INET

        def handle_error(server, request, address):
            if not isinstance(sys.exc_info()[1], ConnectionError):   # a client that stopped reading an answer is fine
                ThreadingHTTPServer.handle_error(server, request, address)

        self.server = type("Server", (ThreadingHTTPServer,), {"address_family": family, "handle_error": handle_error})(
            (host, 0), Handler)
        self.host = f"http://{f'[{host}]' if ':' in host else host}:{self.server.server_address[1]}"
        self.url = self.host + "/v1"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def chats(self):
        return [r for r in self.requests if r["body"] is not None]


def unused_url():
    """An address nothing is listening on (the port was just free), for a server that is down."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}/v1"
