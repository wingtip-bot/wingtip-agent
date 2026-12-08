"""Scripted OpenAI-compatible mock LLM for the Hermes tenant-isolation tests.

Usage: python3 -I mockllm_tools.py PORT LOGFILE

Behaviour, driven by the LAST message of each request:
  * role == "tool"                       -> final answer "TOOL_RESULT<<...>>" echoing the tool output
  * user text contains  DO {json}        -> one tool call {"name": ..., "arguments": {...}}
  * user text contains  SLEEP <n>        -> sleeps n seconds, then answers
  * anything else                        -> short answer (also serves auxiliary calls: titles etc.)
Every request is appended to LOGFILE as one JSON line: the Authorization header (the per-profile
proxy key), tool names offered, CANARY_* tokens seen in the system prompt / any message, etc.
"""
import json, re, sys, time, threading, hashlib
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

PORT, LOGFILE = int(sys.argv[1]), sys.argv[2]
LOCK = threading.Lock()
CANARY = re.compile(r"CANARY_[A-Z0-9_]+")
DO = re.compile(r"DO\s+(\{.*\})", re.S)
SLEEP = re.compile(r"SLEEP\s+(\d+)")
SAY = re.compile(r"SAY\s+(.+)", re.S)   # final answer is exactly the rest of the message (MEDIA: tags, ...)


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return json.dumps(content) if content is not None else ""


def log(rec):
    with LOCK, open(LOGFILE, "a") as f:
        f.write(json.dumps(rec) + "\n")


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
                {"id": m, "object": "model", "owned_by": "mock", "context_length": 128000}
                for m in ("mock-model", "none")]})
        self._json(200, {"ok": True})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        msgs = body.get("messages") or []
        system = "\n".join(text_of(m.get("content")) for m in msgs if m.get("role") == "system")
        alltext = "\n".join(text_of(m.get("content")) for m in msgs)
        last = msgs[-1] if msgs else {}
        last_user = next((m for m in reversed(msgs) if m.get("role") == "user"), {})
        ut = text_of(last_user.get("content"))
        tools = [t.get("function", {}).get("name") for t in body.get("tools") or []]
        schemas = {}
        for t in body.get("tools") or []:
            fn = t.get("function", {})
            ps = (fn.get("parameters") or {})
            schemas[fn.get("name")] = {"props": {k: (v or {}).get("type", "string") for k, v in (ps.get("properties") or {}).items()},
                                       "required": ps.get("required") or []}
        rec = {"ts": time.time(), "path": self.path, "auth": self.headers.get("Authorization"),
               "model": body.get("model"), "stream": bool(body.get("stream")), "n_msgs": len(msgs),
               "tools": tools, "tool_schemas": schemas, "system_sha": hashlib.sha256(system.encode()).hexdigest()[:12],
               "system_canaries": sorted(set(CANARY.findall(system))),
               "all_canaries": sorted(set(CANARY.findall(alltext))),
               "last_role": last.get("role"), "last_user": ut[-300:]}
        tool_call = None
        if last.get("role") == "tool":
            reply = "TOOL_RESULT<<" + text_of(last.get("content"))[:8000] + ">>"
        else:
            m = DO.search(ut)
            s = SLEEP.search(ut)
            if m and tools:
                try:
                    spec = json.loads(m.group(1))
                    tool_call = {"id": "call_" + hashlib.md5((ut + str(time.time())).encode()).hexdigest()[:10],
                                 "type": "function",
                                 "function": {"name": spec["name"], "arguments": json.dumps(spec.get("arguments", {}))}}
                except Exception as e:  # malformed DO -> plain reply
                    reply = f"bad DO: {e}"
            if s:
                time.sleep(int(s.group(1)))
            if tool_call is None:
                say_m = SAY.search(ut)
                reply = say_m.group(1).strip() if say_m else "ok " + " ".join(sorted(set(CANARY.findall(ut))))
        rec["tool_call"] = tool_call["function"] if tool_call else None
        log(rec)
        usage = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            def ev(o):
                self.wfile.write(f"data: {json.dumps(o)}\n\n".encode())
            base = {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "mock-model"}
            if tool_call:
                ev({**base, "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [{"index": 0, **tool_call}]}, "finish_reason": None}]})
                ev({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}], "usage": usage})
            else:
                ev({**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply}, "finish_reason": None}]})
                ev({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage})
            self.wfile.write(b"data: [DONE]\n\n")
            self.close_connection = True
            return
        msg = {"role": "assistant", "content": None if tool_call else reply}
        if tool_call:
            msg["tool_calls"] = [tool_call]
        self._json(200, {"id": "x", "object": "chat.completion", "created": 0, "model": "mock-model",
                         "choices": [{"index": 0, "message": msg,
                                      "finish_reason": "tool_calls" if tool_call else "stop"}],
                         "usage": usage})


ThreadingHTTPServer(("172.17.0.1", PORT), H).serve_forever()
