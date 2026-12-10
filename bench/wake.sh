#!/bin/bash
# wake.sh: time to wake a parked agent. 30 profiles, 1.5 CPU, mock model (mockllm.py on :9101). Each profile has
# its state from one earlier turn and is parked; then: load (unpark.sh, incl. ~0.2 s of docker exec) + first turn, and a
# warm turn right after. Extra on the first reply = load + (first turn - warm turn).
set -u
B=$(cd "$(dirname "$0")" && pwd); S=${WAKE_DIR:-/tmp/wake10}; D=$S/home; NAME=wake10; PORT=18742; IMG=${IMG:-hermes-wingtip:dev}; N=30
docker rm -f $NAME >/dev/null 2>&1; mkdir -p $S; docker run --rm -v $S:/x alpine rm -rf /x/home >/dev/null 2>&1
$B/gen_home.sh $D $N >/dev/null
docker run -d --name $NAME --cpus 1.5 -v $D:/opt/data -p $PORT:8642 $IMG gateway run >/dev/null
until curl -sf -m 2 localhost:$PORT/health >/dev/null; do sleep 1; done
until [ "$(grep -c 'Gateway running' $D/logs/gateway.log 2>/dev/null)" -ge 1 ] 2>/dev/null; do sleep 1; done
sleep 20
cd $B
for i in $(seq 1 $N); do ./turn.sh $PORT $i first >/dev/null; done      # every profile has its state
for i in $(seq 1 $N); do ./park.sh $NAME p$i >/dev/null; done           # all parked
sleep 30
echo "== $(date -Is) image=$IMG N=$N cpus=1.5"
for i in $(seq 1 $N); do
  s=$(date +%s.%N); ./unpark.sh $NAME p$i >/dev/null; m=$(date +%s.%N)
  c=$(./turn.sh $PORT $i cold); e=$(date +%s.%N); w=$(./turn.sh $PORT $i warm)
  # serve verb timed inside the container too (no docker exec overhead)
  echo "p$i load_s=$(echo "$m - $s" | bc) cold_turn=$c warm_turn=$w"
  ./park.sh $NAME p$i >/dev/null
done
docker logs $NAME 2>&1 | grep -i "serve" | tail -3
