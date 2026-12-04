#!/bin/bash
# start.sh NAME PORT DIR IMAGE -> starts gateway container, prints seconds to /health, to p1 served (GET /p/p1/v1/models 200)
NAME=$1; PORT=$2; DIR=$3; IMG=$4
docker rm -f $NAME >/dev/null 2>&1
t0=$(date +%s.%N)
docker run -d --name $NAME -v $DIR:/opt/data -p $PORT:8642 $IMG gateway run >/dev/null
h=""; s=""
for i in $(seq 1 3600); do
  now=$(date +%s.%N)
  if [ -z "$h" ] && curl -sf -m 2 localhost:$PORT/health >/dev/null; then h=$(echo "$now - $t0" | bc); echo "health ${h}s"; fi
  if [ -n "$h" ] && [ -z "$s" ]; then
    c=$(curl -s -m 30 -o /dev/null -w '%{http_code}' localhost:$PORT/p/p1/v1/models -H 'Authorization: Bearer key-profile-001-xyz')
    if [ "$c" = 200 ]; then s=$(echo "$(date +%s.%N) - $t0" | bc); echo "p1-models-200 ${s}s"; break; fi
  fi
  sleep 0.5
done
