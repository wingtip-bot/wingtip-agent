"""Fake Telegram Bot API for the isolation suite: answers every method a bot calls, and logs which bot token called
what (the token is in the path: /bot<token>/<method>).

Usage: python3 -I faketelegram.py PORT LOGFILE
"""
import json, re, sys, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs

PORT, LOGFILE = int(sys.argv[1]), sys.argv[2]
LOCK = threading.Lock()
PATH = re.compile(r"^(?:/tg)?/(?:file/)?bot([^/]+)/([A-Za-z]+)")   # /tg: the prefix Wingtip's relay uses


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _answer(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(n) if n else b""
        ctype = self.headers.get("Content-Type", "")
        try:
            body = json.loads(raw) if "json" in ctype else {k: v[0] for k, v in parse_qs(raw.decode()).items()}
        except Exception:
            body = {"_raw": raw[:200].decode("latin-1")}
        m = PATH.match(self.path)
        token, method = (m.group(1), m.group(2)) if m else ("", "")
        with LOCK, open(LOGFILE, "a") as f:
            f.write(json.dumps({"ts": time.time(), "token": token, "method": method, "body": body,
                                "canaries": sorted({c.decode() for c in re.findall(rb"CANARY_[A-Z0-9_]+", raw)}),
                                "bytes": len(raw)}) + "\n")
        bot_id = abs(hash(token)) % 10**9
        if method == "getMe":
            result = {"id": bot_id, "is_bot": True, "first_name": "bot", "username": f"bot{bot_id}",
                      "can_join_groups": True, "can_read_all_group_messages": False, "supports_inline_queries": False}
        elif method in ("sendMessage", "editMessageText"):
            chat = body.get("chat_id", 0)
            result = {"message_id": int(time.time() * 1000) % 10**9, "date": int(time.time()),
                      "chat": {"id": int(chat) if str(chat).lstrip("-").isdigit() else 0, "type": "private"},
                      "text": body.get("text", "")}
        elif method == "getWebhookInfo":
            result = {"url": "", "has_custom_certificate": False, "pending_update_count": 0}
        elif method in ("getMyCommands", "getUpdates"):
            result = []
        else:
            result = True
        data = json.dumps({"ok": True, "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = _answer


ThreadingHTTPServer(("172.17.0.1", PORT), H).serve_forever()
