"""Reference Wingtip-side lazy profile controller + reverse proxy (stdlib only, zero Hermes patches).

Sits in front of ONE multiplexed Hermes gateway. Every profile directory is created with a
``gateway.parked`` marker, so the gateway never serves it at boot or on its 30 s rescan
(hermes_cli/profiles.py:1098-1124). On the first request to ``/p/<name>/...`` the proxy loads the
profile (remove marker + native ``serve-profile`` control verb), forwards the request, and tracks
in-flight count and last use. A sweeper unloads (marker + ``unserve-profile``) profiles idle longer
than ``--idle-ttl`` and enforces ``--max-loaded`` LRU. ``--pin`` profiles are loaded at start and
never unloaded (e.g. a Telegram long-poller).

Admin (Bearer --admin-key):
  GET  /admin/profiles                 -> loaded set, in-flight, idle seconds
  POST /admin/profiles/<name>/load     -> load now (e.g. right after creating it, to pay state.db init)
  POST /admin/profiles/<name>/unload   -> unload now (also before deleting the directory)
  POST /admin/profiles/<name>/reload   -> unserve + serve (adapters re-read config/.env now)

Usage:
  python3 -I lazyproxy.py --container hw-a-lazy --upstream 127.0.0.1:9130 --listen 9131 \
      --idle-ttl 120 --max-loaded 50 --admin-key secret [--pin p7 --pin p8]
"""
import argparse
import http.client
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
       "transfer-encoding", "upgrade", "content-length"}


class Bridge:
    """One long-lived ``docker exec -i -u hermes`` running bridge.py; requests are serialized."""

    def __init__(self, container):
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge.py")).read()
        self.proc = subprocess.Popen(
            ["docker", "exec", "-i", "-u", "hermes", container, "/opt/hermes/.venv/bin/python", "-I", "-u", "-c", src],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.lock = threading.Lock()

    def call(self, **msg):
        with self.lock:
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("bridge exited")
        return json.loads(line)


class Profiles:
    def __init__(self, bridge, ttl, max_loaded, pinned, log):
        self.b, self.ttl, self.max_loaded, self.pinned, self.log = bridge, ttl, max_loaded, set(pinned), log
        self.mu = threading.Lock()
        self.loaded = {}     # name -> last_used (monotonic)
        self.inflight = {}   # name -> count
        self.locks = {}      # name -> per-profile load/unload lock

    def _lock(self, name):
        with self.mu:
            return self.locks.setdefault(name, threading.Lock())

    def load(self, name):
        with self._lock(name):
            return self._load_locked(name)

    def _load_locked(self, name):
        with self.mu:
            if name in self.loaded:
                return True
        t = time.monotonic()
        r = self.b.call(op="load", name=name)
        res = (r.get("result") or {}).get("result") or {}
        deadline = time.monotonic() + 60
        # serve-profile answers {"pending": true} when the serve outlives its 5 s handler wait
        # (gateway/run_profile_reconcile.py:639-645), typically a first-ever serve creating state.db.
        # The serve keeps running; asking again blocks on the reconcile lock and then says "already served".
        while r.get("ok") and res.get("pending") and time.monotonic() < deadline:
            time.sleep(0.25)
            r = self.b.call(op="verb", verb="serve-profile", params={"name": name})
            res = (r.get("result") or {}).get("result") or {}
        ok = r.get("ok") and (res.get("served") == name or "already served" in str(res.get("error", "")))
        self.log(f"load {name} ok={bool(ok)} {time.monotonic() - t:.3f}s {'' if ok else r}")
        if ok:
            with self.mu:
                self.loaded[name] = time.monotonic()
        return bool(ok)

    def unload(self, name, why):
        with self._lock(name):
            with self.mu:
                if self.inflight.get(name) or name not in self.loaded:
                    return False
                del self.loaded[name]
            t = time.monotonic()
            r = self.b.call(op="unload", name=name)
            self.log(f"unload {name} ({why}) {time.monotonic() - t:.3f}s ok={r.get('ok')}")
            return True

    def enter(self, name):
        # Same per-profile lock as unload(): the sweeper can never unload between load and in-flight++.
        with self._lock(name):
            if not self._load_locked(name):
                return False
            with self.mu:
                self.inflight[name] = self.inflight.get(name, 0) + 1
                self.loaded[name] = time.monotonic()
        return True

    def leave(self, name):
        with self.mu:
            self.inflight[name] -= 1
            self.loaded[name] = time.monotonic()

    def sweep(self):
        now = time.monotonic()
        with self.mu:
            idle = [(ts, n) for n, ts in self.loaded.items() if n not in self.pinned and not self.inflight.get(n)]
            n_loaded = sum(1 for n in self.loaded if n not in self.pinned)
        idle.sort()
        for ts, n in idle:
            if now - ts >= self.ttl:
                self.unload(n, "idle-ttl")
                n_loaded -= 1
            elif n_loaded > self.max_loaded:
                self.unload(n, "max-loaded")
                n_loaded -= 1

    def snapshot(self):
        now = time.monotonic()
        with self.mu:
            return {n: {"idle_s": round(now - ts, 1), "inflight": self.inflight.get(n, 0), "pinned": n in self.pinned}
                    for n, ts in sorted(self.loaded.items())}


def make_handler(profiles, upstream, admin_key):
    host, port = upstream.split(":")

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _json(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _admin(self):
            if self.headers.get("Authorization", "") != f"Bearer {admin_key}":
                return self._json(401, {"error": "admin auth"})
            parts = self.path.strip("/").split("/")
            if self.command == "GET" and parts == ["admin", "profiles"]:
                return self._json(200, profiles.snapshot())
            if self.command == "POST" and len(parts) == 4 and parts[:2] == ["admin", "profiles"]:
                name, op = parts[2], parts[3]
                if op == "load":
                    return self._json(200 if profiles.load(name) else 502, {"loaded": name})
                if op == "unload":
                    return self._json(200, {"unloaded": profiles.unload(name, "admin")})
                if op == "reload":
                    return self._json(200, profiles.b.call(op="reload", name=name))
            return self._json(404, {"error": "unknown admin route"})

        def _proxy(self):
            if self.path.startswith("/admin/"):
                return self._admin()
            name = None
            if self.path.startswith("/p/"):
                name = self.path.split("/")[2].lower()
                if not profiles.enter(name):
                    return self._json(404, {"error": "Unknown or unconfigured profile", "code": "profile_unknown"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else None
                conn = http.client.HTTPConnection(host, int(port), timeout=600)
                hdrs = {k: v for k, v in self.headers.items() if k.lower() not in HOP and k.lower() != "host"}
                conn.request(self.command, self.path, body=body, headers=hdrs)
                resp = conn.getresponse()
                self.send_response(resp.status)
                for k, v in resp.getheaders():
                    if k.lower() not in HOP:
                        self.send_header(k, v)
                self.send_header("Connection", "close")  # close-delimited: works for SSE streams too
                self.end_headers()
                while True:
                    chunk = resp.read1(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
                self.close_connection = True
            finally:
                if name:
                    profiles.leave(name)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _proxy

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--container", required=True)
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--listen", type=int, required=True)
    ap.add_argument("--idle-ttl", type=float, default=300)
    ap.add_argument("--max-loaded", type=int, default=50)
    ap.add_argument("--sweep-every", type=float, default=5)
    ap.add_argument("--admin-key", required=True)
    ap.add_argument("--pin", action="append", default=[])
    a = ap.parse_args()

    def log(msg):
        print(time.strftime("%H:%M:%S"), msg, flush=True)

    profiles = Profiles(Bridge(a.container), a.idle_ttl, a.max_loaded, a.pin, log)
    # Adopt whatever the gateway already serves (proxy restart): those age out like any other.
    served = ((profiles.b.call(op="verb", verb="rescan-profiles").get("result") or {}).get("result") or {})
    for name in served.get("served_profiles") or []:
        if name != "default":
            profiles.loaded[name] = time.monotonic()
    for name in a.pin:
        profiles.load(name)

    def sweeper():
        while True:
            time.sleep(a.sweep_every)
            try:
                profiles.sweep()
            except Exception as exc:
                log(f"sweep error {exc}")

    threading.Thread(target=sweeper, daemon=True).start()
    log(f"lazyproxy :{a.listen} -> {a.upstream} ttl={a.idle_ttl}s max_loaded={a.max_loaded} pinned={a.pin}")
    ThreadingHTTPServer(("127.0.0.1", a.listen), make_handler(profiles, a.upstream, a.admin_key)).serve_forever()


if __name__ == "__main__":
    sys.exit(main())
