#!/usr/bin/env python3
"""Resource exhaustion under Wingtip's max_concurrent_runs: 0. p_a opens N concurrent slow turns
(mock LLM sleeps 40 s); we sample gateway threads/RSS and time p_b's quick turns meanwhile.

Run: HW_RES=results/flood HW_SLOWMCP=0 python3 -I tests/flood.py 200
"""
import os, sys, time
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_isolation_tests as T  # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 200
OUT = []


def say(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    OUT.append(s)


def stats():
    return T.in_container(T.GW_PID + 'grep -E "VmRSS|Threads" /proc/$G/status | tr "\\n" " "').strip()


def main():
    T.RES.mkdir(parents=True, exist_ok=True)
    try:
        T.write_homes(); T.start_mocks(); T.start_engine()
        T.turn("p_b", "warm", "sb-warm")
        say("before:", stats())
        pool = ThreadPoolExecutor(N + 5)
        futs = [pool.submit(T.turn, "p_a", f"SLEEP 40 flood {i}", f"sa-fl-{i}", None, 300) for i in range(N)]
        for k in range(6):
            time.sleep(5)
            c, _, dt = T.turn("p_b", f"quick {k}", f"sb-q{k}", None, 120)
            say(f"t+{5 * (k + 1)}s p_b HTTP {c} in {dt:.2f}s | gateway {stats()}")
        res = [f.result() for f in futs]
        codes = {}
        for c, _, _ in res:
            codes[c] = codes.get(c, 0) + 1
        say(f"p_a flood of {N}: codes {codes}; max p_a latency {max(r[2] for r in res):.1f}s")
        say("after:", stats())
    finally:
        (T.RES / "flood_output.txt").write_text("\n".join(OUT) + "\n")
        T.sh(["docker", "rm", "-f", T.ENGINE])
        for p in T.PROCS:
            p.terminate()


if __name__ == "__main__":
    main()
