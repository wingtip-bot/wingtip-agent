"""Fake WhatsApp Cloud Graph API for the isolation suite: answers sends, uploads and media lookups, and logs which
access token (Authorization header) called which path.

Usage: python3 -I fakegraph.py PORT LOGFILE
"""
import json, sys, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

PORT, LOGFILE = int(sys.argv[1]), sys.argv[2]
LOCK = threading.Lock()


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _answer(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            body = json.loads(raw) if raw else {}
        except Exception:
            body = {"_raw": raw[:200].decode("latin-1")}
        auth = self.headers.get("Authorization", "")
        with LOCK, open(LOGFILE, "a") as f:
            f.write(json.dumps({"ts": time.time(), "auth": auth, "method": self.command, "path": self.path,
                                "body": body}) + "\n")
        if self.path.rstrip("/").endswith("/messages"):
            result = {"messaging_product": "whatsapp", "contacts": [{"input": str(body.get("to", "")),
                      "wa_id": str(body.get("to", ""))}], "messages": [{"id": f"wamid.{int(time.time()*1000)}"}]}
        else:
            result = {"success": True}
        data = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_DELETE = _answer


ThreadingHTTPServer(("172.17.0.1", PORT), H).serve_forever()
