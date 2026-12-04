#!/bin/bash
# mem.sh CONTAINER -> Rss/Pss/Anonymous (MB) of the gateway python process (read in-container as hermes)
docker exec -u hermes $1 sh -c 'for p in $(pgrep -f "^/opt/hermes/.venv/bin/python.*gateway run"); do { awk "/^Rss|^Pss:|^Anonymous/ {v[\$1]=\$2} END {printf \"Rss=%dMB Pss=%dMB Anon=%dMB\n\", v[\"Rss:\"]/1024, v[\"Pss:\"]/1024, v[\"Anonymous:\"]/1024}" /proc/$p/smaps_rollup; break; }; done'
