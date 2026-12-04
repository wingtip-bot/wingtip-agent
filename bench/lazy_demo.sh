#!/bin/bash
# lazy_demo.sh -> end-to-end through wingtip_lazy/lazyproxy.py (TTL 120 s) on container hw-a-lazy
C=hw-a-lazy; PX=9131; A='Authorization: Bearer adm-test-key'
echo "== lazy demo $(date -Is)"
echo "state: $(curl -s localhost:$PX/admin/profiles -H "$A")"
for i in $(seq 4 20); do echo "cold(first-ever) p$i via proxy: $(./turn.sh $PX $i cold)"; done
for i in $(seq 1 20); do echo "warm p$i via proxy: $(./turn.sh $PX $i warm)"; done
echo "loaded21 mem: $(./mem.sh $C)"; echo "loaded21 cpu_s_per_min(45s window): $(./idlecpu.sh $C 45)"
echo "waiting for TTL (120 s idle) ..."; sleep 150
echo "state after TTL: $(curl -s localhost:$PX/admin/profiles -H "$A")"
echo "after-TTL mem: $(./mem.sh $C)"; echo "after-TTL cpu_s_per_min: $(./idlecpu.sh $C 60)"
for i in 4 5 6 7 8; do echo "re-cold(state.db exists) p$i via proxy: $(./turn.sh $PX $i again)"; done
echo "== done $(date -Is)"
