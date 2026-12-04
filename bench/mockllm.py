import json, time, sys
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
CALLS = {"n": 0}
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self._json(200, {"object":"list","data":[{"id":"mock-model","object":"model","owned_by":"me","context_length":128000}]})
        self._json(200, {"ok": True})
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); body = json.loads(self.rfile.read(n) or b"{}")
        CALLS["n"] += 1
        msgs = body.get("messages", [])
        last = next((m for m in reversed(msgs) if m.get("role")=="user"), {})
        c = last.get("content"); c = c if isinstance(c,str) else json.dumps(c)
        reply = ("Resposta simulada. " * 40) + f"(eco: {c[:60]})"
        time.sleep(0.5)
        usage = {"prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200}
        if body.get("stream"):
            self.send_response(200); self.send_header("Content-Type","text/event-stream"); self.end_headers()
            for i in range(0, len(reply), 80):
                ch = {"id":"x","object":"chat.completion.chunk","created":0,"model":"mock-model","choices":[{"index":0,"delta":{"role":"assistant","content":reply[i:i+80]},"finish_reason":None}]}
                self.wfile.write(f"data: {json.dumps(ch)}\n\n".encode())
            end = {"id":"x","object":"chat.completion.chunk","created":0,"model":"mock-model","choices":[{"index":0,"delta":{},"finish_reason":"stop"}],"usage":usage}
            self.wfile.write(f"data: {json.dumps(end)}\n\ndata: [DONE]\n\n".encode()); return
        self._json(200, {"id":"x","object":"chat.completion","created":0,"model":"mock-model","choices":[{"index":0,"message":{"role":"assistant","content":reply},"finish_reason":"stop"}],"usage":usage})
ThreadingHTTPServer(("0.0.0.0", int(sys.argv[1])), H).serve_forever()
