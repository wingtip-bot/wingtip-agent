"""Runs INSIDE the Hermes container as the hermes uid (``docker exec -i -u hermes <c> python -I -u bridge.py``).

The gateway control socket only accepts peers with the gateway's own uid
(gateway/control_socket.py:429-430), so Wingtip talks to it through this long-lived stdin/stdout
bridge instead of paying one ``docker exec`` per verb. One JSON object per line in, one per line out.

Ops (all zero-patch: they use the native park marker + native control verbs that
``hermes -p NAME gateway start|stop`` use, hermes_cli/gateway_profile_lifecycle.py:63-128):
  {"op": "load",   "name": N}  -> rm profiles/N/gateway.parked ; verb serve-profile
  {"op": "unload", "name": N}  -> touch profiles/N/gateway.parked ; verb unserve-profile
  {"op": "reload", "name": N}  -> verb unserve-profile ; verb serve-profile (marker untouched)
  {"op": "verb", "verb": V, "params": {...}}  -> any control verb (identify, rescan-profiles, ...)
"""
import json
import os
import socket
import sys

HOME = os.environ.get("HERMES_HOME", "/opt/data")
SOCK = os.path.join(HOME, "gateway.sock")
NAME_OK = set("abcdefghijklmnopqrstuvwxyz0123456789_-")


def verb(name, params=None, timeout=30.0):
    req = {"verb": name, "id": 1, "protocol": 1}
    if params:
        req["params"] = params
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(timeout)
        s.connect(SOCK)
        s.sendall(json.dumps(req).encode() + b"\n")
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    return json.loads(buf.partition(b"\n")[0] or b"{}")


def marker(name):
    if not name or name == "default" or not set(name) <= NAME_OK:
        raise ValueError("bad profile name")
    home = os.path.join(HOME, "profiles", name)
    if not os.path.isdir(home):
        raise FileNotFoundError(name)
    return os.path.join(home, "gateway.parked")


def handle(msg):
    op = msg.get("op")
    if op == "verb":
        return verb(msg["verb"], msg.get("params"))
    name = msg.get("name")
    if op == "load":
        try:
            os.unlink(marker(name))
        except FileNotFoundError:
            if not os.path.isdir(os.path.join(HOME, "profiles", name or "")):
                raise
        return verb("serve-profile", {"name": name})
    if op == "unload":
        open(marker(name), "a").close()  # persist intent first: the 30s rescan must not re-add it
        return verb("unserve-profile", {"name": name})
    if op == "reload":
        marker(name)
        first = verb("unserve-profile", {"name": name})
        return {"unserve": first, "serve": verb("serve-profile", {"name": name})}
    raise ValueError(f"unknown op {op!r}")


for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        out = {"ok": True, "result": handle(json.loads(line))}
    except Exception as exc:  # report, keep the bridge alive
        out = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()
