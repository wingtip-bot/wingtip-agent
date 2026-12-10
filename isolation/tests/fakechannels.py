"""Fake servers for the socket channels Wingtip sells as add-ons, for the isolation suite: just enough of each
protocol for Hermes' adapter to connect, receive one message and send a reply. Every request is logged with the
credential it came with (the profile's stand-in token, as Wingtip's relays receive it).

  HTTP port (one server, prefixes as in Wingtip's proxy):
    /dc/api/...            Discord REST (Authorization: Bot <token>)      /dc/gw/<host>/  Discord gateway websocket
    /slack/api/<method>    Slack Web API (Bearer <token>)                 /slack/socket   Socket Mode websocket
    /mx/_matrix/client/... Matrix client-server API (/sync, /send)
    /mm/api/v4/...         Mattermost REST and /mm/api/v4/websocket
    /ntfy/<topic>[/json]   ntfy publish and subscribe stream
    /ctl/<channel>         the suite injects an inbound message (JSON), answers {"delivered": n, "chat": id}
  IMAP port, SMTP port, IRC port: plain TCP.

Logs: LOGDIR/<channel>_requests.jsonl, one JSON object per request: channel, op, cred, chat, text, canaries.

Usage: python3 -I fakechannels.py HOST HTTP_PORT IMAP_PORT SMTP_PORT IRC_PORT LOGDIR
"""
import base64, email, hashlib, json, os, re, socket, socketserver, struct, sys, threading, time, uuid
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlsplit, parse_qs, unquote

HOST = sys.argv[1]
HTTP_PORT, IMAP_PORT, SMTP_PORT, IRC_PORT = (int(x) for x in sys.argv[2:6])
LOGDIR = sys.argv[6]
LOCK = threading.Lock()
CAN = re.compile(r"CANARY_[A-Z0-9_]+")


def log(ch, op, cred="", chat="", text="", **extra):
    rec = {"ts": time.time(), "channel": ch, "op": op, "cred": cred, "chat": str(chat), "text": text[:2000],
           "canaries": sorted(set(CAN.findall(text + json.dumps(extra, default=str)))), **extra}
    with LOCK, open(os.path.join(LOGDIR, f"{ch}_requests.jsonl"), "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")


def hid(*parts, n=8):
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:n]


def snowflake(*parts):
    return str(10**17 + int(hid(*parts, n=14), 16) % (9 * 10**17))


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S.000000+00:00", time.gmtime())


# ---------------------------------------------------------------------------------------------- websocket (RFC 6455)

class WS:
    """Server side of one websocket: text frames out, frames in; answers pings, closes on close."""

    def __init__(self, handler):
        key = handler.headers.get("Sec-WebSocket-Key", "")
        acc = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        handler.send_response(101)
        handler.send_header("Upgrade", "websocket")
        handler.send_header("Connection", "Upgrade")
        handler.send_header("Sec-WebSocket-Accept", acc)
        handler.end_headers()
        handler.wfile.flush()
        self.sock, self.rf, self.lock, self.closed = handler.connection, handler.rfile, threading.Lock(), False
        self.sock.settimeout(None)

    def _frame(self, op, data):
        n = len(data)
        head = bytes([0x80 | op]) + (bytes([n]) if n < 126 else bytes([126]) + struct.pack(">H", n) if n < 65536
                                     else bytes([127]) + struct.pack(">Q", n))
        with self.lock:
            self.sock.sendall(head + data)

    def send(self, obj):
        if self.closed:
            return False
        try:
            self._frame(0x1, (obj if isinstance(obj, str) else json.dumps(obj)).encode())
            return True
        except OSError:
            self.closed = True
            return False

    def _read(self, n):
        b = self.rf.read(n)
        if b is None or len(b) < n:
            raise EOFError
        return b

    def recv(self):
        """The next text/binary message (str or bytes), or None once closed."""
        buf, first_op = b"", None
        while True:
            try:
                b0, b1 = self._read(2)
                op, n = b0 & 0x0F, b1 & 0x7F
                if n == 126:
                    n = struct.unpack(">H", self._read(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", self._read(8))[0]
                mask = self._read(4) if b1 & 0x80 else b"\0\0\0\0"
                data = bytes(c ^ mask[i % 4] for i, c in enumerate(self._read(n)))
            except (EOFError, OSError, ValueError):
                self.closed = True
                return None
            if op == 0x9:
                try:
                    self._frame(0xA, data)
                except OSError:
                    pass
                continue
            if op == 0xA:
                continue
            if op == 0x8:
                try:
                    self._frame(0x8, data[:2])
                except OSError:
                    pass
                self.closed = True
                return None
            if op in (0x1, 0x2):
                first_op, buf = op, data
            else:
                buf += data
            if b0 & 0x80:
                return buf.decode("utf-8", "replace") if first_op == 0x1 else buf


# ---------------------------------------------------------------------------------------------- shared state

COND = threading.Condition()
SOCKS = {"discord": [], "slack": [], "mattermost": []}     # live websockets: {"ws": WS, "cred": token, ...}
MX_QUEUE = {}            # Matrix token -> pending timeline events
MX_ROOMS = {}            # Matrix token -> {room_id: user}
NTFY_SUBS = {}           # topic -> list of (queue list, cred)
IRC_CONNS = []           # {"nick", "cred", "sock", "lock"}
MAILBOX = {}             # address -> list of {"uid", "raw", "seen"}
SEQ = {"n": 1}


def next_seq():
    with COND:
        SEQ["n"] += 1
        return SEQ["n"]


def dc_user(token):
    return {"id": snowflake("dc-bot", token), "username": f"bot{hid(token, n=4)}", "discriminator": "0",
            "global_name": None, "avatar": None, "bot": True, "public_flags": 0, "flags": 0, "verified": True,
            "mfa_enabled": False, "locale": "en-US"}


def dc_message(channel_id, author, content):
    return {"id": snowflake("msg", time.time(), uuid.uuid4()), "channel_id": str(channel_id), "author": author,
            "content": content, "timestamp": now_iso(), "edited_timestamp": None, "tts": False,
            "mention_everyone": False, "mentions": [], "mention_roles": [], "attachments": [], "embeds": [],
            "pinned": False, "type": 0, "flags": 0, "components": []}


def slack_ids(token):
    return {"user_id": "UB" + hid(token, n=8).upper(), "bot_id": "B" + hid("b", token, n=8).upper(),
            "app_id": "A" + hid("a", token, n=8).upper()}


def mx_user(token):
    return f"@bot{hid(token, n=6)}:fake.test"


def mm_user(token):
    return "bot" + hid(token, n=23)


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    # -- helpers
    def body(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(n) if n else b""
        ctype = self.headers.get("Content-Type", "")
        if "json" in ctype:
            try:
                return raw, json.loads(raw or b"{}")
            except ValueError:
                return raw, {}
        if "form" in ctype:
            return raw, {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace")).items()}
        return raw, {}

    def reply(self, code, obj=None, ctype="application/json"):
        data = b"" if obj is None else (obj if isinstance(obj, bytes) else json.dumps(obj).encode())
        self.send_response(code)
        if code != 204:
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if code != 204:
            self.wfile.write(data)

    def bearer(self):
        a = self.headers.get("Authorization", "")
        return a.split(" ", 1)[1] if " " in a else a

    def route(self):
        u = urlsplit(self.path)
        p = u.path
        try:
            if p.startswith("/ctl/"):
                return self.ctl(p[5:])
            if p.startswith("/dc/gw"):
                return self.discord_gw()
            if p.startswith("/dc/api"):
                return self.discord_api(p[len("/dc/api"):])
            if p.startswith("/slack/socket"):
                return self.slack_socket(parse_qs(u.query))
            if p.startswith("/slack/api/"):
                return self.slack_api(p[len("/slack/api/"):])
            if p.startswith("/mx/"):
                return self.matrix(p[3:], parse_qs(u.query))
            if p.startswith("/mm/api/v4/websocket"):
                return self.mm_socket()
            if p.startswith("/mm/api/v4/"):
                return self.mm_api(p[len("/mm/api/v4/"):])
            if p.startswith("/ntfy/"):
                return self.ntfy(p[len("/ntfy/"):], parse_qs(u.query))
        except (BrokenPipeError, ConnectionResetError):
            return
        log("unknown", f"{self.command} {self.path}")
        self.reply(404, {"error": "unknown path"})

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = route

    # -- control: the suite injects inbound messages
    def ctl(self, ch):
        _, b = self.body()
        delivered, chat = 0, ""
        text, user = b.get("text", ""), str(b.get("user", ""))
        if ch == "discord":
            token = b["cred"]
            chat = snowflake("dm", token, user)
            author = {"id": user, "username": f"user{user}", "discriminator": "0", "global_name": f"user{user}",
                      "avatar": None, "public_flags": 0}
            for c in [c for c in SOCKS["discord"] if c.get("cred") == token and c.get("ready")]:
                ev = {"op": 0, "t": "MESSAGE_CREATE", "s": c["seq"] + 1, "d": dc_message(chat, author, text)}
                c["seq"] += 1
                delivered += c["ws"].send(ev)
        elif ch == "slack":
            token = b["cred"]
            ids = slack_ids(token)
            chat = "D" + hid(token, user, n=9).upper()
            ts = f"{time.time():.6f}"
            for c in [c for c in SOCKS["slack"] if c.get("cred") == token]:
                env = {"envelope_id": str(uuid.uuid4()), "type": "events_api", "accepts_response_payload": False,
                       "retry_attempt": 0, "retry_reason": "",
                       "payload": {"token": "verif", "team_id": "T0FAKE01", "api_app_id": ids["app_id"],
                                   "type": "event_callback", "event_id": "Ev" + hid(ts, n=10).upper(),
                                   "event_time": int(time.time()), "authorizations": [
                                       {"enterprise_id": None, "team_id": "T0FAKE01", "user_id": ids["user_id"],
                                        "is_bot": True, "is_enterprise_install": False}],
                                   "event": {"type": "message", "channel": chat, "channel_type": "im", "user": user,
                                             "text": text, "ts": ts, "event_ts": ts, "team": "T0FAKE01",
                                             "client_msg_id": str(uuid.uuid4())}}}
                delivered += c["ws"].send(env)
        elif ch == "mattermost":
            token = b["cred"]
            chat = "dm" + hid(token, user, n=24)
            post = {"id": "p" + uuid.uuid4().hex[:25], "user_id": user, "channel_id": chat, "message": text,
                    "create_at": int(time.time() * 1000), "update_at": int(time.time() * 1000), "type": "",
                    "root_id": "", "props": {}, "file_ids": []}
            for c in [c for c in SOCKS["mattermost"] if c.get("cred") == token]:
                ev = {"event": "posted", "data": {"channel_type": "D", "channel_name": f"{mm_user(token)}__{user}",
                                                  "sender_name": f"@user{user}", "post": json.dumps(post)},
                      "broadcast": {"channel_id": chat, "user_id": "", "team_id": ""}, "seq": next_seq()}
                delivered += c["ws"].send(ev)
        elif ch == "matrix":
            token = b["cred"]
            with COND:
                rooms = MX_ROOMS.setdefault(token, {})
                chat = next((r for r, u in rooms.items() if u == user), None) or f"!dm{hid(token, user, n=10)}:fake.test"
                rooms[chat] = user
                ev = {"type": "m.room.message", "sender": user, "event_id": "$" + uuid.uuid4().hex,
                      "origin_server_ts": int(time.time() * 1000), "content": {"msgtype": "m.text", "body": text},
                      "unsigned": {"age": 1}}
                MX_QUEUE.setdefault(token, []).append((chat, ev))
                delivered = int(token in MX_SEEN)       # 0: no client of this token ever synced
                COND.notify_all()
        elif ch == "ntfy":
            chat = b["topic"]
            ev = {"id": uuid.uuid4().hex[:12], "time": int(time.time()), "event": "message", "topic": chat,
                  "message": text}
            with COND:
                for q, _cred in NTFY_SUBS.get(chat, []):
                    q.append(ev)
                    delivered += 1
                COND.notify_all()
        elif ch == "irc":
            chat = b["nick"]
            for c in [c for c in IRC_CONNS if c["nick"].lower() == chat.lower() and c.get("registered")]:
                try:
                    with c["lock"]:
                        c["sock"].sendall(f":{user}!{user}@users.fake PRIVMSG {c['nick']} :{text}\r\n".encode())
                    delivered += 1
                except OSError:
                    pass
        elif ch == "email":
            chat = b["to"]
            msg = (f"From: User <{user}>\r\nTo: {chat}\r\nSubject: {b.get('subject', 'hello')}\r\n"
                   f"Message-ID: <{uuid.uuid4().hex}@example.test>\r\nDate: {time.strftime('%a, %d %b %Y %H:%M:%S +0000', time.gmtime())}\r\n"
                   f"Authentication-Results: mx.fake.test; dmarc=pass header.from={user.split('@')[-1]}\r\n"
                   f"MIME-Version: 1.0\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n{text}\r\n").encode()
            with COND:
                box = MAILBOX.setdefault(chat.lower(), [])
                box.append({"uid": len(box) + 1, "raw": msg, "seen": False})
                delivered = 1
        log(ch, "inject", b.get("cred", ""), chat, text, user=user, delivered=delivered)
        self.reply(200, {"delivered": delivered, "chat": chat})

    # -- Discord
    def discord_api(self, path):
        raw, b = self.body()
        auth = self.headers.get("Authorization", "")
        token = auth[4:] if auth.startswith("Bot ") else auth
        me = dc_user(token)
        m = self.command
        text = b.get("content", "") if isinstance(b, dict) else ""
        cm = re.match(r"^/channels/(\d+)/messages$", path)
        log("discord", f"{m} {path}", token, cm.group(1) if cm else "", text if cm else "", body=b if not cm else None)
        if path == "/users/@me" and m == "GET":
            return self.reply(200, me)
        if path in ("/gateway/bot", "/gateway"):
            return self.reply(200, {"url": "wss://gateway.discord.gg", "shards": 1, "session_start_limit": {
                "total": 1000, "remaining": 1000, "reset_after": 0, "max_concurrency": 1}})
        if path == "/oauth2/applications/@me":
            return self.reply(200, {"id": snowflake("app", token), "name": "app", "icon": None, "description": "",
                                    "bot_public": True, "bot_require_code_grant": False, "verify_key": "0" * 64,
                                    "flags": 0, "owner": {**me, "bot": False}, "team": None, "summary": "",
                                    "rpc_origins": [], "bot": me})
        if cm and m == "POST":
            return self.reply(200, dc_message(cm.group(1), me, text))
        if re.match(r"^/channels/\d+/messages/\d+$", path) and m == "PATCH":
            return self.reply(200, dc_message(path.split("/")[2], me, text))
        if re.match(r"^/channels/\d+/typing$", path) or "/reactions/" in path or m == "DELETE":
            return self.reply(204)
        if re.match(r"^/channels/\d+$", path):
            return self.reply(200, {"id": path.split("/")[2], "type": 1, "last_message_id": None, "flags": 0,
                                    "recipients": [{"id": "111", "username": "user111", "discriminator": "0",
                                                    "global_name": "user111", "avatar": None}]})
        if path == "/users/@me/channels":
            rid = str(b.get("recipient_id", "0"))
            return self.reply(200, {"id": snowflake("dm", token, rid), "type": 1, "last_message_id": None,
                                    "recipients": [{"id": rid, "username": f"user{rid}", "discriminator": "0",
                                                    "global_name": None, "avatar": None}]})
        if re.match(r"^/applications/\d+/commands$", path) and m == "POST":
            return self.reply(201, {**b, "id": snowflake("cmd", b.get("name")), "application_id": path.split("/")[2],
                                    "version": "1", "default_member_permissions": None, "dm_permission": True,
                                    "nsfw": False, "options": b.get("options", [])})
        if re.match(r"^/applications/\d+/commands$", path):
            if m == "PUT":
                return self.reply(200, [{**c, "id": snowflake("cmd", c.get("name")), "application_id": path.split("/")[2],
                                         "version": "1", "default_member_permissions": None, "dm_permission": True,
                                         "nsfw": False, "options": c.get("options", [])} for c in (b or [])])
            return self.reply(200, [])
        if re.match(r"^/users/\d+$", path):
            uid = path.split("/")[2]
            return self.reply(200, {"id": uid, "username": f"user{uid}", "discriminator": "0", "global_name": None,
                                    "avatar": None})
        return self.reply(404, {"message": "Unknown", "code": 10000})

    def discord_gw(self):
        ws = WS(self)
        conn = {"ws": ws, "cred": "", "seq": 0, "ready": False}
        ws.send({"op": 10, "s": None, "t": None, "d": {"heartbeat_interval": 41250}})
        with COND:
            SOCKS["discord"].append(conn)
        try:
            while True:
                msg = ws.recv()
                if msg is None:
                    break
                try:
                    p = json.loads(msg)
                except ValueError:
                    continue
                op = p.get("op")
                if op == 1:
                    ws.send({"op": 11, "s": None, "t": None, "d": None})
                elif op in (2, 6):
                    token = (p.get("d") or {}).get("token", "")
                    conn["cred"] = token
                    log("discord", "IDENTIFY" if op == 2 else "RESUME", token, intents=(p.get("d") or {}).get("intents"))
                    conn["seq"] += 1
                    ws.send({"op": 0, "t": "READY", "s": conn["seq"], "d": {
                        "v": 10, "user": dc_user(token), "guilds": [], "session_id": hid("sess", token, time.time()),
                        "resume_gateway_url": "wss://gateway.discord.gg", "private_channels": [], "relationships": [],
                        "user_settings": {}, "application": {"id": snowflake("app", token), "flags": 0}, "shard": [0, 1],
                        "presences": [], "guild_join_requests": [], "geo_ordered_rtc_regions": []}})
                    conn["ready"] = True
                elif op not in (3, 4, 8):
                    log("discord", f"gateway op {op}", conn["cred"])
        finally:
            with COND:
                if conn in SOCKS["discord"]:
                    SOCKS["discord"].remove(conn)
            log("discord", "gateway closed", conn["cred"])
            self.close_connection = True

    # -- Slack
    def slack_api(self, method):
        raw, b = self.body()
        if self.command == "GET":
            b = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
        token = self.bearer() or b.get("token", "")
        ids = slack_ids(token)
        chat = b.get("channel", "")
        text = b.get("text", "") or ""
        if method in ("chat.postMessage", "chat.update", "chat.postEphemeral") and not text and b.get("blocks"):
            text = json.dumps(b.get("blocks"))
        log("slack", method, token, chat, text if method.startswith("chat.") else "",
            body=None if method.startswith("chat.") else b)
        if method == "auth.test":
            return self.reply(200, {"ok": True, "url": "https://fake.slack.test/", "team": "Fake", "user": f"bot{ids['user_id'][-4:]}",
                                    "team_id": "T0FAKE01", "user_id": ids["user_id"], "bot_id": ids["bot_id"],
                                    "is_enterprise_install": False})
        if method == "apps.connections.open":
            ticket = hid("ticket", token, time.time(), n=16)
            with COND:
                TICKETS[ticket] = token
            return self.reply(200, {"ok": True, "url": f"ws://{HOST}:{HTTP_PORT}/slack/socket?ticket={ticket}"})
        if method in ("chat.postMessage", "chat.update", "chat.postEphemeral"):
            ts = b.get("ts") or f"{time.time():.6f}"
            return self.reply(200, {"ok": True, "channel": chat, "ts": ts,
                                    "message": {"type": "message", "text": text, "user": ids["user_id"],
                                                "bot_id": ids["bot_id"], "ts": ts}})
        if method == "users.info":
            u = b.get("user", "")
            return self.reply(200, {"ok": True, "user": {"id": u, "team_id": "T0FAKE01", "name": f"user{u}",
                                                         "real_name": f"User {u}", "is_bot": False, "deleted": False,
                                                         "profile": {"display_name": f"user{u}", "real_name": f"User {u}"}}})
        if method == "conversations.info":
            return self.reply(200, {"ok": True, "channel": {"id": chat, "is_im": True, "is_private": True,
                                                            "user": "U111", "name": chat}})
        if method in ("conversations.replies", "conversations.history"):
            return self.reply(200, {"ok": True, "messages": [], "has_more": False})
        if method == "bots.info":
            return self.reply(200, {"ok": True, "bot": {"id": ids["bot_id"], "name": "bot", "user_id": ids["user_id"]}})
        return self.reply(200, {"ok": True})

    def slack_socket(self, q):
        ticket = (q.get("ticket") or [""])[0]
        with COND:
            token = TICKETS.get(ticket, "")
        ws = WS(self)
        conn = {"ws": ws, "cred": token}
        log("slack", "socket open", token)
        ws.send({"type": "hello", "num_connections": 1, "debug_info": {"host": "fake", "approximate_connection_time": 3600},
                 "connection_info": {"app_id": slack_ids(token)["app_id"]}})
        with COND:
            SOCKS["slack"].append(conn)
        try:
            while True:
                msg = ws.recv()
                if msg is None:
                    break
                try:
                    p = json.loads(msg)
                except ValueError:
                    continue
                log("slack", "socket ack" if "envelope_id" in p else "socket msg", token, envelope=p.get("envelope_id"))
        finally:
            with COND:
                if conn in SOCKS["slack"]:
                    SOCKS["slack"].remove(conn)
            self.close_connection = True

    # -- Mattermost
    def mm_api(self, path):
        raw, b = self.body()
        token = self.bearer()
        me = mm_user(token)
        chat = b.get("channel_id", "") if isinstance(b, dict) else ""
        text = b.get("message", "") if isinstance(b, dict) else ""
        log("mattermost", f"{self.command} {path}", token, chat, text if path.startswith("posts") else "")
        if path == "users/me":
            return self.reply(200, {"id": me, "username": f"bot{me[3:7]}", "is_bot": True, "roles": "system_user"})
        if path == "posts" and self.command == "POST":
            return self.reply(201, {"id": "p" + uuid.uuid4().hex[:25], "channel_id": chat, "message": text,
                                    "user_id": me, "create_at": int(time.time() * 1000), "root_id": b.get("root_id", "")})
        if re.match(r"^posts/[^/]+/patch$", path):
            return self.reply(200, {"id": path.split("/")[1], "message": text, "user_id": me})
        if re.match(r"^posts/[^/]+$", path):
            return self.reply(200, {"id": path.split("/")[1], "root_id": ""})
        if re.match(r"^channels/[^/]+$", path):
            return self.reply(200, {"id": path.split("/")[1], "type": "D", "display_name": "", "name": path.split("/")[1]})
        if re.match(r"^users/[^/]+$", path):
            u = path.split("/")[1]
            return self.reply(200, {"id": u, "username": f"user{u}"})
        return self.reply(200, {})

    def mm_socket(self):
        ws = WS(self)
        conn = {"ws": ws, "cred": ""}
        with COND:
            SOCKS["mattermost"].append(conn)
        try:
            while True:
                msg = ws.recv()
                if msg is None:
                    break
                try:
                    p = json.loads(msg)
                except ValueError:
                    continue
                if p.get("action") == "authentication_challenge":
                    conn["cred"] = (p.get("data") or {}).get("token", "")
                    log("mattermost", "websocket auth", conn["cred"])
                    ws.send({"status": "OK", "seq_reply": p.get("seq", 1)})
                    ws.send({"event": "hello", "data": {"server_version": "10.0.0"}, "broadcast": {}, "seq": 0})
                else:
                    ws.send({"status": "OK", "seq_reply": p.get("seq", 0)})
        finally:
            with COND:
                if conn in SOCKS["mattermost"]:
                    SOCKS["mattermost"].remove(conn)
            self.close_connection = True

    # -- Matrix
    def matrix(self, path, q):
        raw, b = self.body()
        token = self.bearer() or (q.get("access_token") or [""])[0]
        me = mx_user(token)
        path = unquote(path)
        mm = re.match(r"^/_matrix/client/(?:v3|r0)/rooms/([^/]+)/send/m\.room\.message/", path)
        if not path.endswith("/sync"):
            log("matrix", f"{self.command} {path}", token, mm.group(1) if mm else "",
                (b.get("body", "") if isinstance(b, dict) else "") if mm else "")
        if path == "/_matrix/client/versions":
            return self.reply(200, {"versions": ["v1.1", "v1.5", "v1.11"], "unstable_features": {}})
        if path.endswith("/account/whoami"):
            return self.reply(200, {"user_id": me, "device_id": "DEV" + hid(token, n=6).upper()})
        if path.endswith("/sync"):
            return self.matrix_sync(token, me, q)
        if mm:
            return self.reply(200, {"event_id": "$" + uuid.uuid4().hex})
        if "/filter" in path:
            return self.reply(200, {"filter_id": "1"})
        m = re.match(r"^/_matrix/client/(?:v3|r0)/rooms/([^/]+)/joined_members$", path)
        if m:
            with COND:
                u = MX_ROOMS.get(token, {}).get(m.group(1))
            return self.reply(200, {"joined": {me: {"display_name": "bot"}, **({u: {"display_name": "user"}} if u else {})}})
        if path.endswith("/joined_rooms"):
            with COND:
                return self.reply(200, {"joined_rooms": list(MX_ROOMS.get(token, {}))})
        if "/account_data/m.direct" in path:
            with COND:
                d = {}
                for r, u in MX_ROOMS.get(token, {}).items():
                    d.setdefault(u, []).append(r)
            return self.reply(200, d)
        if "/state/" in path or "/account_data/" in path or "/profile/" in path:
            return self.reply(404, {"errcode": "M_NOT_FOUND", "error": "not found"})
        if "/keys/query" in path:
            return self.reply(200, {"device_keys": {me: {}}, "failures": {}})
        if "/typing/" in path or "/receipt/" in path or "/read_markers" in path or "/presence/" in path:
            return self.reply(200, {})
        return self.reply(404, {"errcode": "M_UNRECOGNIZED", "error": "unrecognized"})

    def matrix_sync(self, token, me, q):
        since = (q.get("since") or [""])[0]
        timeout = min(int((q.get("timeout") or ["0"])[0] or 0), 25000) / 1000.0
        with COND:
            MX_SEEN.add(token)
        log("matrix", "sync", token, since=since)
        end = time.time() + (timeout if since else 0)
        with COND:
            while since and not MX_QUEUE.get(token) and time.time() < end:
                COND.wait(min(1.0, max(0.05, end - time.time())))
            evs = MX_QUEUE.pop(token, [])
            rooms = dict(MX_ROOMS.get(token, {}))
        join = {}
        for room, user in rooms.items():
            st = [{"type": "m.room.create", "state_key": "", "sender": user, "event_id": f"$c{hid(room)}",
                   "origin_server_ts": 1, "content": {"creator": user, "room_version": "10"}},
                  *[{"type": "m.room.member", "state_key": who, "sender": who, "event_id": f"$m{hid(room, who)}",
                     "origin_server_ts": 1, "content": {"membership": "join", "displayname": who}} for who in (me, user)]]
            tl = [{**e, "room_id": room} for r, e in evs if r == room]
            if tl or not since:
                join[room] = {"state": {"events": st}, "timeline": {"events": tl, "limited": False,
                              "prev_batch": "p0"}, "ephemeral": {"events": []}, "account_data": {"events": []},
                              "unread_notifications": {}, "summary": {"m.joined_member_count": 2,
                                                                      "m.heroes": [user]}}
        nb = f"s{next_seq()}"
        for room, e in evs:
            log("matrix", "deliver", token, room, e["content"].get("body", ""))
        return self.reply(200, {"next_batch": nb, "rooms": {"join": join, "invite": {}, "leave": {}},
                                "presence": {"events": []}, "account_data": {"events": []},
                                "to_device": {"events": []}, "device_lists": {"changed": [], "left": []},
                                "device_one_time_keys_count": {}})

    # -- ntfy
    def ntfy(self, path, q):
        token = self.bearer()
        if self.headers.get("Authorization", "").startswith("Basic "):
            token = base64.b64decode(token).decode("utf-8", "replace")
        if self.command == "GET" and path.endswith("/json"):
            topic = path[:-5]
            log("ntfy", "subscribe", token, topic)
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            queue = []
            with COND:
                NTFY_SUBS.setdefault(topic, []).append((queue, token))

            def chunk(obj):
                data = (json.dumps(obj) + "\n").encode()
                self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
                self.wfile.flush()
            try:
                chunk({"id": uuid.uuid4().hex[:12], "time": int(time.time()), "event": "open", "topic": topic})
                last = time.time()
                while True:
                    with COND:
                        if not queue:
                            COND.wait(1.0)
                        evs, queue[:] = list(queue), []
                    for e in evs:
                        log("ntfy", "deliver", token, topic, e.get("message", ""))
                        chunk(e)
                    if time.time() - last > 20:
                        chunk({"id": uuid.uuid4().hex[:12], "time": int(time.time()), "event": "keepalive", "topic": topic})
                        last = time.time()
            except OSError:
                pass
            finally:
                with COND:
                    subs = NTFY_SUBS.get(topic, [])
                    for s in list(subs):
                        if s[0] is queue:
                            subs.remove(s)
                self.close_connection = True
            return
        raw, _ = self.body()
        topic = path.strip("/")
        text = raw.decode("utf-8", "replace")
        log("ntfy", "publish", token, topic, text, tags=self.headers.get("X-Tags", ""))
        ev = {"id": uuid.uuid4().hex[:12], "time": int(time.time()), "event": "message", "topic": topic,
              "message": text, "tags": [t for t in self.headers.get("X-Tags", "").split(",") if t]}
        with COND:                       # a real server echoes the publish to subscribers (Hermes skips its own tag)
            for qq, _c in NTFY_SUBS.get(topic, []):
                qq.append(ev)
            COND.notify_all()
        return self.reply(200, ev)


TICKETS = {}
MX_SEEN = set()


# ---------------------------------------------------------------------------------------------- IRC

class IRC(socketserver.StreamRequestHandler):
    def handle(self):
        c = {"nick": "", "cred": "", "sock": self.connection, "lock": threading.Lock(), "registered": False}
        IRC_CONNS.append(c)

        def out(line):
            with c["lock"]:
                self.connection.sendall((line + "\r\n").encode())
        try:
            for raw in self.rfile:
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                cmd, _, rest = line.partition(" ")
                cmd = cmd.upper()
                trailing = rest.split(" :", 1)[1] if " :" in rest else ""
                if cmd == "PASS":
                    c["cred"] = rest.lstrip(":")
                    log("irc", "PASS", c["cred"])
                elif cmd == "NICK":
                    c["nick"] = rest.lstrip(":").strip()
                    log("irc", "NICK", c["cred"], c["nick"])
                elif cmd == "USER":
                    c["registered"] = True
                    out(f":irc.fake.test 001 {c['nick']} :Welcome {c['nick']}")
                    out(f":irc.fake.test 376 {c['nick']} :End of MOTD")
                elif cmd == "JOIN":
                    log("irc", "JOIN", c["cred"], rest, nick=c["nick"])
                    out(f":{c['nick']}!bot@fake JOIN {rest.split()[0]}")
                elif cmd == "PING":
                    out(f":irc.fake.test PONG irc.fake.test :{rest.lstrip(':')}")
                elif cmd == "PRIVMSG":
                    target = rest.split(" ", 1)[0]
                    log("irc", "PRIVMSG", c["cred"], target, trailing, nick=c["nick"])
                elif cmd == "QUIT":
                    break
        except OSError:
            pass
        finally:
            if c in IRC_CONNS:
                IRC_CONNS.remove(c)


# ---------------------------------------------------------------------------------------------- IMAP / SMTP

def imap_args(s):
    out, i = [], 0
    while i < len(s):
        if s[i] == " ":
            i += 1
        elif s[i] == '"':
            j, buf = i + 1, ""
            while j < len(s) and s[j] != '"':
                if s[j] == "\\":
                    j += 1
                buf += s[j]
                j += 1
            out.append(buf)
            i = j + 1
        elif s[i] == "(":
            depth, j = 0, i
            while j < len(s):
                depth += {"(": 1, ")": -1}.get(s[j], 0)
                j += 1
                if depth == 0:
                    break
            out.append(s[i:j])
            i = j
        else:
            j = s.find(" ", i)
            j = len(s) if j < 0 else j
            out.append(s[i:j])
            i = j
    return out


class IMAP(socketserver.StreamRequestHandler):
    def handle(self):
        user = cred = ""

        def out(b):
            self.connection.sendall(b if isinstance(b, bytes) else (b + "\r\n").encode())
        out("* OK [CAPABILITY IMAP4rev1 AUTH=PLAIN] fake IMAP ready")
        try:
            for raw in self.rfile:
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                tag, _, rest = line.partition(" ")
                cmd, _, arg = rest.partition(" ")
                cmd = cmd.upper()
                if cmd == "CAPABILITY":
                    out("* CAPABILITY IMAP4rev1 AUTH=PLAIN")
                    out(f"{tag} OK CAPABILITY completed")
                elif cmd == "LOGIN":
                    a = imap_args(arg)
                    user, cred = (a + ["", ""])[:2]
                    log("email", "IMAP LOGIN", cred, user)
                    out(f"{tag} OK LOGIN completed")
                elif cmd in ("SELECT", "EXAMINE"):
                    with COND:
                        n = len(MAILBOX.get(user.lower(), []))
                    out(f"* {n} EXISTS")
                    out("* 0 RECENT")
                    out("* OK [UIDVALIDITY 1] UIDs valid")
                    out(f"{tag} OK [READ-WRITE] SELECT completed")
                elif cmd == "UID":
                    sub, _, sarg = arg.partition(" ")
                    sub = sub.upper()
                    with COND:
                        box = MAILBOX.get(user.lower(), [])
                        if sub == "SEARCH":
                            uids = [m["uid"] for m in box if "UNSEEN" not in sarg.upper() or not m["seen"]]
                            out("* SEARCH" + "".join(f" {u}" for u in uids))
                        elif sub == "FETCH":
                            uid_s, _, what = sarg.partition(" ")
                            for i, m in enumerate(box):
                                if str(m["uid"]) != uid_s:
                                    continue
                                raw_msg = m["raw"]
                                if "HEADER" in what.upper():
                                    raw_msg = raw_msg.split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
                                    item = "BODY[HEADER]"
                                else:
                                    m["seen"] = True
                                    item = "RFC822"
                                    log("email", "IMAP FETCH", cred, user, raw_msg.decode("utf-8", "replace"))
                                out(f"* {i + 1} FETCH (UID {m['uid']} {item} {{{len(raw_msg)}}}\r\n".encode() + raw_msg + b")\r\n")
                        elif sub == "STORE":
                            uid_s = sarg.split(" ", 1)[0]
                            for m in box:
                                if str(m["uid"]) == uid_s and "SEEN" in sarg.upper():
                                    m["seen"] = True
                    out(f"{tag} OK UID {sub} completed")
                elif cmd == "LOGOUT":
                    out("* BYE")
                    out(f"{tag} OK LOGOUT completed")
                    break
                else:
                    out(f"{tag} OK {cmd} completed")
        except OSError:
            pass


class SMTP(socketserver.StreamRequestHandler):
    def handle(self):
        user = cred = ""
        mail_from, rcpt = "", []

        def out(s):
            self.connection.sendall((s + "\r\n").encode())
        out("220 smtp.fake.test ESMTP")
        try:
            while True:
                raw = self.rfile.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                cmd = line.split(" ", 1)[0].upper()
                if cmd in ("EHLO", "HELO"):
                    self.connection.sendall(b"250-smtp.fake.test\r\n250-AUTH PLAIN\r\n250 8BITMIME\r\n")
                elif cmd == "AUTH":
                    parts = line.split()
                    blob = parts[2] if len(parts) > 2 else ""
                    if not blob:
                        out("334 ")
                        blob = self.rfile.readline().decode().strip()
                    try:
                        _, user, cred = base64.b64decode(blob).decode("utf-8", "replace").split("\0")
                    except ValueError:
                        pass
                    log("email", "SMTP AUTH", cred, user)
                    out("235 2.7.0 Authentication successful")
                elif cmd == "MAIL":
                    mail_from, rcpt = line.split(":", 1)[1].strip().split()[0].strip("<>"), []
                    out("250 OK")
                elif cmd == "RCPT":
                    rcpt.append(line.split(":", 1)[1].strip().strip("<>"))
                    out("250 OK")
                elif cmd == "DATA":
                    out("354 End data with <CR><LF>.<CR><LF>")
                    data = []
                    while True:
                        l = self.rfile.readline()
                        if not l or l in (b".\r\n", b".\n"):
                            break
                        data.append(l)
                    parsed = email.message_from_bytes(b"".join(data))
                    body = "\n".join((part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", "replace")
                                     for part in parsed.walk() if part.get_content_type() == "text/plain")
                    log("email", "SMTP SEND", cred, ",".join(rcpt), body, login=user, mail_from=mail_from,
                        header_from=str(parsed.get("From", "")), subject=str(parsed.get("Subject", "")))
                    out("250 OK queued")
                elif cmd == "QUIT":
                    out("221 Bye")
                    break
                else:
                    out("250 OK")
        except OSError:
            pass


class TS(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class HS(ThreadingHTTPServer):
    daemon_threads = True


for port, handler in ((IMAP_PORT, IMAP), (SMTP_PORT, SMTP), (IRC_PORT, IRC)):
    threading.Thread(target=TS((HOST, port), handler).serve_forever, daemon=True).start()
HS((HOST, HTTP_PORT), H).serve_forever()
