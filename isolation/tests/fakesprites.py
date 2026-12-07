"""Stand-in for Wingtip's Sprites gateway (wingtip/sandbox.py) in the isolation suite: it refuses every call, and logs
which key (Authorization header) asked for what. The suite checks that a profile's code, commands and file writes go
here with that profile's own key, and that none of them ever runs inside the engine.

Usage: python3 -I fakesprites.py PORT LOGFILE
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
        if n:
            self.rfile.read(n)
        with LOCK, open(LOGFILE, "a") as f:
            f.write(json.dumps({"ts": time.time(), "auth": self.headers.get("Authorization", ""),
                                "method": self.command, "path": self.path,
                                "upgrade": self.headers.get("Upgrade", "")}) + "\n")
        data = json.dumps({"error": "refused by the isolation suite"}).encode()
        self.send_response(403)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_DELETE = _answer


ThreadingHTTPServer(("172.17.0.1", PORT), H).serve_forever()
