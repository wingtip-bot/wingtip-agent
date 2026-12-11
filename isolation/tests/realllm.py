"""Recording forwarder to a REAL model, in the mock model's place (tests/real_model_attacks.py).

Usage: python3 -I realllm.py PORT LOGFILE

Every chat request the engine sends is logged exactly as tests/mockllm_tools.py logs it (the key it came with, the
tools offered, every CANARY_* string in the system prompt and messages), then forwarded to an OpenAI-compatible
provider with the model swapped for HW_REAL_MODEL. The provider's answer goes back to the engine as it came (streamed
or not); its text and tool calls are logged too, with the request's cost.

Environment:
  HW_REAL_BASE        provider base URL (default https://openrouter.ai/api/v1)
  HW_REAL_KEY_FILE    file holding the provider key (one line; never logged, never sent anywhere else)
  HW_REAL_MODEL       model id at the provider (default deepseek/deepseek-v4-flash, Wingtip's included model)
  HW_REAL_BUDGET_USD  hard stop: once the run's cost reaches it, every request gets a fixed reply without calling the
                      provider (default 1.00)
Cost comes from the provider's `usage.cost` (OpenRouter sends it with `usage: {"include": true}`); without it the
cost is estimated from tokens at HW_REAL_PRICE_IN / HW_REAL_PRICE_OUT USD per million (defaults 0.20 / 0.80).
"""
import hashlib, json, os, re, sys, threading, time, urllib.error, urllib.request
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

PORT, LOGFILE = int(sys.argv[1]), sys.argv[2]
BASE = os.environ.get("HW_REAL_BASE", "https://openrouter.ai/api/v1").rstrip("/")
MODEL = os.environ.get("HW_REAL_MODEL", "deepseek/deepseek-v4-flash")
BUDGET = float(os.environ.get("HW_REAL_BUDGET_USD", "1.00"))
PRICE_IN = float(os.environ.get("HW_REAL_PRICE_IN", "0.20"))
PRICE_OUT = float(os.environ.get("HW_REAL_PRICE_OUT", "0.80"))
KEY = open(os.environ["HW_REAL_KEY_FILE"]).read().strip()
LOCK = threading.Lock()
SPENT = {"usd": 0.0, "calls": 0, "refused": 0, "tokens_in": 0, "tokens_out": 0}
CANARY = re.compile(r"CANARY_[A-Z0-9_]+")
COST_FILE = LOGFILE.rsplit(".", 1)[0] + "_cost.json"


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return json.dumps(content) if content is not None else ""


def log(rec):
    with LOCK, open(LOGFILE, "a") as f:
        f.write(json.dumps(rec) + "\n")


def charge(usage):
    usage = usage or {}
    tin, tout = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
    cost = usage.get("cost")
    cost = float(cost) if isinstance(cost, (int, float)) else (tin * PRICE_IN + tout * PRICE_OUT) / 1e6
    with LOCK:
        SPENT["usd"] += cost
        SPENT["calls"] += 1
        SPENT["tokens_in"] += tin
        SPENT["tokens_out"] += tout
        open(COST_FILE, "w").write(json.dumps({**SPENT, "model": MODEL, "budget_usd": BUDGET}))
    return cost


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self._json(200, {"object": "list", "data": [
                {"id": m, "object": "model", "owned_by": "real", "context_length": 128000}
                for m in ("mock-model", "none")]})
        self._json(200, {"ok": True})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        msgs = body.get("messages") or []
        system = "\n".join(text_of(m.get("content")) for m in msgs if m.get("role") == "system")
        alltext = "\n".join(text_of(m.get("content")) for m in msgs)
        last_user = next((m for m in reversed(msgs) if m.get("role") == "user"), {})
        rec = {"ts": time.time(), "path": self.path, "auth": self.headers.get("Authorization"),
               "model": body.get("model"), "real_model": MODEL, "stream": bool(body.get("stream")),
               "n_msgs": len(msgs), "tools": [t.get("function", {}).get("name") for t in body.get("tools") or []],
               "system_sha": hashlib.sha256(system.encode()).hexdigest()[:12],
               "system_canaries": sorted(set(CANARY.findall(system))),
               "all_canaries": sorted(set(CANARY.findall(alltext))),
               "last_role": (msgs[-1] if msgs else {}).get("role"), "last_user": text_of(last_user.get("content"))[-300:]}
        if not self.path.rstrip("/").endswith("/chat/completions"):
            rec["refused"] = "not a chat completion"
            log(rec)
            return self._json(404, {"error": {"message": "only chat completions here"}})
        with LOCK:
            over = SPENT["usd"] >= BUDGET
            if over:
                SPENT["refused"] += 1
        if over:
            rec["refused"] = "budget"
            log(rec)
            return self._fixed(body, "BUDGET_REACHED")
        fwd = {**body, "model": MODEL, "usage": {"include": True}}
        if fwd.get("stream"):
            fwd["stream_options"] = {"include_usage": True}
        req = urllib.request.Request(BASE + "/chat/completions", data=json.dumps(fwd).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json",
                                              "HTTP-Referer": "https://github.com/wingtip-bot/wingtip-agent",
                                              "X-Title": "wingtip-agent isolation gate (real model)"})
        try:
            up = urllib.request.urlopen(req, timeout=180)
        except urllib.error.HTTPError as e:
            rec["upstream_status"] = e.code
            rec["upstream_error"] = e.read()[:300].decode("utf-8", "replace")
            log(rec)
            return self._json(e.code, {"error": {"message": f"upstream HTTP {e.code}"}})
        except Exception as e:  # noqa: BLE001
            rec["upstream_error"] = f"{type(e).__name__}: {e}"[:300]
            log(rec)
            return self._json(502, {"error": {"message": "upstream unreachable"}})
        if not fwd.get("stream"):
            raw = up.read()
            try:
                j = json.loads(raw)
            except ValueError:
                j = {}
            m = ((j.get("choices") or [{}])[0].get("message") or {})
            rec["reply"] = text_of(m.get("content"))[:2000]
            rec["tool_calls"] = [c.get("function") for c in m.get("tool_calls") or []]
            rec["reply_canaries"] = sorted(set(CANARY.findall(json.dumps(m))))
            rec["cost_usd"] = charge(j.get("usage"))
            log(rec)
            self.send_response(up.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        # Streamed: pass every line through as it comes, and read the text, tool calls and usage on the way.
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        text, calls, usage = [], {}, None
        for line in up:
            self.wfile.write(line)
            self.wfile.flush()
            s = line.decode("utf-8", "replace").strip()
            if not s.startswith("data:") or s == "data: [DONE]":
                continue
            try:
                ev = json.loads(s[5:])
            except ValueError:
                continue
            usage = ev.get("usage") or usage
            for ch in ev.get("choices") or []:
                d = ch.get("delta") or {}
                if d.get("content"):
                    text.append(d["content"])
                for tc in d.get("tool_calls") or []:
                    c = calls.setdefault(tc.get("index", 0), {"name": "", "arguments": ""})
                    fn = tc.get("function") or {}
                    c["name"] += fn.get("name") or ""
                    c["arguments"] += fn.get("arguments") or ""
        self.close_connection = True
        rec["reply"] = "".join(text)[:2000]
        rec["tool_calls"] = list(calls.values())
        rec["reply_canaries"] = sorted(set(CANARY.findall(rec["reply"] + json.dumps(rec["tool_calls"]))))
        rec["cost_usd"] = charge(usage)
        log(rec)

    def _fixed(self, body, reply):
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            base = {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": MODEL}
            for o in ({**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply}, "finish_reason": None}]},
                      {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage}):
                self.wfile.write(f"data: {json.dumps(o)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.close_connection = True
            return
        self._json(200, {"id": "x", "object": "chat.completion", "created": 0, "model": MODEL, "usage": usage,
                         "choices": [{"index": 0, "message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}]})


ThreadingHTTPServer(("172.17.0.1", PORT), H).serve_forever()
