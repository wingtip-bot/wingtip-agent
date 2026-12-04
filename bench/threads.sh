#!/bin/bash
# threads.sh CONTAINER SECS -> per-thread CPU seconds over the window (top 15), by thread name
docker exec -u hermes $1 sh -c '
p=$(pgrep -f "^/opt/hermes/.venv/bin/python.*gateway run" | head -1)
snap() { for t in /proc/$p/task/*; do printf "%s %s %s\n" "${t##*/}" "$(cat $t/comm | tr " " _)" "$(cut -d" " -f14,15 $t/stat 2>/dev/null | tr " " +)"; done; }
snap > /tmp/a; sleep '$2'; snap > /tmp/b
awk "NR==FNR {a[\$1]=\$3; next} {split(\$3,x,\"+\"); split(a[\$1],y,\"+\"); d=(x[1]+x[2])-(y[1]+y[2]); s[\$2]+=d; n[\$2]++} END {for (k in s) printf \"%7.2f s  %3d thr  %s\n\", s[k]/100, n[k], k}" /tmp/a /tmp/b | sort -rn | head -15'
