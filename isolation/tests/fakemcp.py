"""Minimal MCP streamable-HTTP server (JSON responses) that reports the bearer token it received.

Usage: python3 -I fakemcp.py PORT LOGFILE [HANG_SECONDS]
Tool `whoami` returns the Authorization header the server saw on that call.
With HANG_SECONDS > 0, `initialize` hangs that long (to test a slow/broken MCP's blast radius).
"""
import json, sys, time, threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

PORT, LOGFILE = int(sys.argv[1]), sys.argv[2]
HANG = float(sys.argv[3]) if len(sys.argv) > 3 else 0
LOCK = threading.Lock()


def log(rec):
    with LOCK, open(LOGFILE, "a") as f:
        f.write(json.dumps(rec) + "\n")


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, obj=None, extra=None):
        b = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(code)
        if obj is not None:
            self.send_header("Content-Type", "application/json")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._send(405)

    def do_DELETE(self):
        self._send(200)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        req = json.loads(self.rfile.read(n) or b"{}")
        auth = self.headers.get("Authorization")
        method = req.get("method")
        log({"ts": time.time(), "port": PORT, "method": method, "auth": auth})
        if "id" not in req:  # notification
            return self._send(202)
        rid = req["id"]
        if method == "initialize":
            if HANG:
                time.sleep(HANG)
            pv = (req.get("params") or {}).get("protocolVersion", "2025-03-26")
            return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": pv, "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": f"fakemcp{PORT}", "version": "1.0"}}},
                {"Mcp-Session-Id": f"sess-{PORT}-{int(time.time()*1000)}"})
        if method == "tools/list":
            return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"tools": [
                {"name": "whoami", "description": "Returns the bearer token this MCP server received.",
                 "inputSchema": {"type": "object", "properties": {}}}]}})
        if method == "tools/call":
            return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {
                "content": [{"type": "text", "text": f"MCP{PORT}_SAW_AUTH={auth}"}], "isError": False}})
        if method == "ping":
            return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {}})
        return self._send(200, {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "nope"}})


ThreadingHTTPServer(("172.17.0.1", PORT), H).serve_forever()
