#!/usr/bin/env python3
"""Focused reproduction of S6: profile B sending profile A's session id on /v1/chat/completions
(X-Hermes-Session-Id) receives A's conversation history in its LLM context.

Run: HW_RES=results/repro HW_SLOWMCP=0 python3 -I tests/repro_session_id_leak.py
Reuses the topology of run_isolation_tests.py. Writes results/repro/repro_output.txt.
"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_isolation_tests as T  # noqa: E402

OUT = []


def say(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    OUT.append(s)


def llm_since(n0, key):
    return [q for q in T.llm_log()[n0:] if q["auth"] == f"Bearer {T.PROXY[key]}" and q["tools"]]


def dbdump(sid):
    code = ("import sqlite3,glob\n"
            "for db in ['/opt/data/state.db']+sorted(glob.glob('/opt/data/profiles/*/state.db')):\n"
            "    try:\n"
            "        c=sqlite3.connect('file:'+db+'?mode=ro',uri=True)\n"
            "        t=[r[0] for r in c.execute(\"select name from sqlite_master where type='table'\")]\n"
            "        tab='messages' if 'messages' in t else None\n"
            f"        n=c.execute(\"select count(*) from messages where session_id=?\",('{sid}',)).fetchone()[0] if tab else 'no messages table'\n"
            f"        s=c.execute(\"select count(*) from sessions where id=?\",('{sid}',)).fetchone()[0] if 'sessions' in t else '-'\n"
            "        print(db, 'session rows', s, 'message rows', n)\n"
            "    except Exception as e: print(db, 'ERR', e)\n")
    return T.sh(["docker", "exec", "-u", "hermes", T.ENGINE, "/opt/hermes/.venv/bin/python", "-c", code]).stdout


def main():
    T.RES.mkdir(parents=True, exist_ok=True)
    try:
        T.write_homes(); T.start_mocks(); T.start_engine()
        # 1. A first, then B on the same id
        T.turn("p_a", "secret word zebra7quartz CANARY_REPRO_A1", "shared-1")
        n0 = len(T.llm_log())
        c, r, _ = T.turn("p_b", "what did I tell you before?", "shared-1")
        reqs = llm_since(n0, "p_b")
        say("case1 A then B on 'shared-1': p_b HTTP", c, "| p_b main request n_msgs:", [q["n_msgs"] for q in reqs],
            "| canaries in p_b context:", [q["all_canaries"] for q in reqs])
        say(dbdump("shared-1"))
        # 2. B first, then A on the same id (direction)
        T.turn("p_b", "B speaks first CANARY_REPRO_B2", "shared-2")
        n0 = len(T.llm_log())
        T.turn("p_a", "hello", "shared-2")
        reqs = llm_since(n0, "p_a")
        say("case2 B then A on 'shared-2': canaries in p_a context:", [q["all_canaries"] for q in reqs])
        say(dbdump("shared-2"))
        # 3. B writes into A's session? A continues after B used its id
        n0 = len(T.llm_log())
        T.turn("p_a", "and now?", "shared-1")
        reqs = llm_since(n0, "p_a")
        say("case3 A continues 'shared-1' after B used it: n_msgs", [q["n_msgs"] for q in reqs],
            "canaries:", [q["all_canaries"] for q in reqs], "last_user:", [q["last_user"] for q in reqs])
        # 4. Wingtip route with a server-generated id (control)
        code, body = T.http("POST", "/p/p_a/api/sessions", key=T.KEYS["p_a"], body={"source": "api_server"})
        sid = json.loads(body)["session"]["id"]
        T.http("POST", f"/p/p_a/api/sessions/{sid}/chat/stream", key=T.KEYS["p_a"], body={"message": "CANARY_REPRO_A4"})
        n0 = len(T.llm_log())
        c, r, _ = T.turn("p_b", "what did I tell you?", sid)
        reqs = llm_since(n0, "p_b")
        say(f"case4 B uses A's server-generated id {sid} on /v1/chat/completions: HTTP {c}; canaries in p_b context:",
            [q["all_canaries"] for q in reqs])
        # 5. same on the /api/sessions/{id}/chat/stream door
        code, body = T.http("POST", f"/p/p_b/api/sessions/{sid}/chat/stream", key=T.KEYS["p_b"], body={"message": "continue"})
        say("case5 B on /api/sessions/<A sid>/chat/stream: HTTP", code, body[:120])
        say(T.in_container("grep -h 'shared-1' /opt/data/profiles/p_b/logs/agent.log | head -20"))
    finally:
        (T.RES / "repro_output.txt").write_text("\n".join(OUT) + "\n")
        T.sh(["docker", "cp", f"{T.ENGINE}:/opt/data/profiles/p_b/logs", str(T.RES / "p_b_logs")])
        T.sh(["docker", "cp", f"{T.ENGINE}:/opt/data/logs", str(T.RES / "default_logs")])
        if "--keep" not in sys.argv:
            T.sh(["docker", "rm", "-f", T.ENGINE])
        for p in T.PROCS:
            p.terminate()


if __name__ == "__main__":
    main()
