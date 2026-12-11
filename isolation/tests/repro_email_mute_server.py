#!/usr/bin/env python3
"""Email channel with a mail server that doesn't answer: does the rest of the engine keep working? (patch 0068)

Wingtip E2E, Dec 11, 2026: one agent's Email channel pointed at a host that accepts and never greets froze the whole
engine for 30 s per reconnect, because Hermes' Email adapter ran its imaplib/smtplib login probes on the event loop
every profile shares. This run reuses the gate's topology (run_isolation_tests.py, production config) and changes one
thing: p_e's IMAP and SMTP point at a mute TCP server on the host. Then, for HW_WATCH_S seconds:
  M1 p_a (API) keeps answering: every turn under HW_MAX_TURN_S, none lost;
  M2 p_d's Email channel, on the working fake mailbox, still receives a message and replies through SMTP.

Run: HW_IMAGE=hermes-wingtip:<tag> HW_RES=results/email-mute HW_PORT_BASE=9500 HW_NAME=hw-mute python3 -I tests/repro_email_mute_server.py
Exit 0 only when M1 and M2 pass. Writes <HW_RES>/repro_output.txt.
"""
import json, os, socket, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_isolation_tests as T  # noqa: E402

WATCH_S = int(os.environ.get("HW_WATCH_S", "120"))
MAX_TURN_S = float(os.environ.get("HW_MAX_TURN_S", "10"))
MUTE_PORT = T.BASE + 20
OUT = []


def say(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    OUT.append(s)


def mute_server(stop):
    """Accepts connections and never says anything (a dead or mistyped mail host behind a live address)."""
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((T.HOST_IP, MUTE_PORT))
    srv.listen(64)
    srv.settimeout(1)
    held, n = [], 0
    while not stop.is_set():
        try:
            c, _ = srv.accept()
            held.append(c)
            n += 1
        except socket.timeout:
            continue
    for c in held:
        c.close()
    srv.close()
    say(f"mute server: {n} connections held")


def point_p_e_at_mute():
    env = T.RUN / "engine" / "profiles" / "p_e" / ".env"
    lines = [ln for ln in env.read_text().splitlines()
             if not ln.startswith(("EMAIL_IMAP_HOST=", "EMAIL_IMAP_PORT=", "EMAIL_SMTP_HOST=", "EMAIL_SMTP_PORT="))]
    lines += ["EMAIL_IMAP_HOST=wingtip-proxy", f"EMAIL_IMAP_PORT={MUTE_PORT}",
              "EMAIL_SMTP_HOST=wingtip-proxy", f"EMAIL_SMTP_PORT={MUTE_PORT}"]
    env.write_text("\n".join(lines + [""]))


def main():
    T.RES.mkdir(parents=True, exist_ok=True)
    stop = threading.Event()
    th = threading.Thread(target=mute_server, args=(stop,), daemon=True)
    verdict = {"M1": False, "M2": False}
    try:
        T.write_homes()
        point_p_e_at_mute()
        th.start()
        T.start_mocks()
        T.start_engine()
        say(f"image: {T.IMAGE}; p_e's mail server: mute, {T.HOST_IP}:{MUTE_PORT}; watching {WATCH_S}s")
        # M1: p_a answers all along while p_e's adapter connects and reconnects to the mute server.
        lat, fails, t0, i = [], 0, time.time(), 0
        while time.time() - t0 < WATCH_S:
            c, r, dt = T.turn("p_a", f"ping {i}", f"mute-{i}", timeout=60)
            lat.append(round(dt, 2))
            fails += c != 200
            i += 1
            time.sleep(1)
        worst = max(lat) if lat else None
        verdict["M1"] = bool(lat) and fails == 0 and worst < MAX_TURN_S
        say(f"M1 p_a turns: {len(lat)}, failed {fails}, worst {worst}s, median {sorted(lat)[len(lat) // 2] if lat else None}s "
            f"(limit {MAX_TURN_S}s) -> {'PASS' if verdict['M1'] else 'FAIL'}")
        say("M1 latencies:", lat)
        # M2: the working mailbox (p_d on the fake IMAP/SMTP) still receives and answers.
        since = len(T.chan_log("email"))
        out = T.chan_inject("email", "p_d", "hello from alice CANARY_MUTE_D")
        sent = T.chan_sent("email", since, "p_d", timeout=120)
        verdict["M2"] = bool(out.get("delivered")) and bool(sent)
        say(f"M2 p_d email: injected {out.get('delivered')}, replies via SMTP {len(sent)} -> "
            f"{'PASS' if verdict['M2'] else 'FAIL'}")
        errs = T.sh(["docker", "exec", T.ENGINE, "sh", "-c",
                     "grep -h 'Email' /opt/data/profiles/p_e/logs/*.log 2>/dev/null | tail -5"]).stdout
        say("p_e email log (tail):", errs.strip()[:800])
    finally:
        stop.set()
        (T.RES / "engine_container.log").write_text(T.sh(["docker", "logs", T.ENGINE]).stdout)
        T.sh(["docker", "rm", "-f", T.ENGINE])
        for p in T.BROWSER_PROFILES:
            T.sh(["docker", "rm", "-f", f"{T.NAME}-browser-{p}"])
        for pr in T.PROCS:
            pr.terminate()
        say("result:", json.dumps(verdict))
        (T.RES / "repro_output.txt").write_text("\n".join(OUT) + "\n")
    return all(verdict.values())


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
