#!/bin/bash
# scenario.sh MODE N PORT NAME IMAGE
#   MODE=native: N profiles, all served by stock multiplex.
#   MODE=parked: N profiles, each with a gateway.parked marker (cold); Wingtip loads with unpark.sh, unloads with park.sh.
# Prints raw measurements. Startup is measured on a warm restart (second boot) to exclude first-boot skills sync.
set -u
MODE=$1; N=$2; PORT=$3; NAME=$4; IMG=$5; LOADN=${LOADN:-20}
cd $(dirname $0)
D=/tmp/claude-1000/-home-jackson-code/a7df186e-f9a2-50e0-b44f-c2040cc9c5ba/scratchpad/$NAME
docker rm -f $NAME >/dev/null 2>&1; docker run --rm -v $(dirname $D):/x alpine rm -rf /x/$NAME >/dev/null 2>&1
./gen_home.sh $D $N
[ $MODE = parked ] && for i in $(seq 1 $N); do touch $D/profiles/p$i/gateway.parked; done
echo "== $MODE N=$N image=$IMG $(date -Is)"
waitrun() { # wait for the Nth "Gateway running" line
  until [ "$(grep -c 'Gateway running' $D/logs/gateway.log 2>/dev/null)" -ge $1 ] 2>/dev/null; do sleep 1; done; }
health() { t0=$1; until curl -sf -m 2 localhost:$PORT/health >/dev/null; do sleep 0.25; done; echo "$(date +%s.%N) - $t0" | bc; }
t0=$(date +%s.%N); docker run -d --name $NAME ${DOCKER_EXTRA:-} -v $D:/opt/data -p $PORT:8642 $IMG gateway run ${GW_ARGS:-} >/dev/null
echo "first boot: health_s=$(health $t0)"; waitrun 1; echo "first boot: gateway_running_s=$(echo "$(date +%s.%N) - $t0" | bc)"
sleep 30
t0=$(date +%s.%N); docker restart -t 60 $NAME >/dev/null; tr=$(echo "$(date +%s.%N) - $t0" | bc)
t1=$(date +%s.%N); h=$(health $t1); echo "warm restart: stop_s=$tr health_s=$h (from start)"
waitrun 2; echo "warm restart: gateway_running_s=$(echo "$(date +%s.%N) - $t1" | bc)"
# serving: first successful turn on p1 (parked mode: includes unpark)
s=$(date +%s.%N); [ $MODE = parked ] && ./unpark.sh $NAME p1 >/dev/null; r=$(./turn.sh $PORT 1 hello); echo "first p1 turn after running: $r total_s=$(echo "$(date +%s.%N) - $s" | bc)"
[ $MODE = parked ] && ./park.sh $NAME p1 >/dev/null
sleep 90
echo "idle0 mem: $(./mem.sh $NAME)"; echo "idle0 cpu_s_per_min: $(./idlecpu.sh $NAME 60) $(./idlecpu.sh $NAME 60)"
for i in $(seq 1 $LOADN); do
  s=$(date +%s.%N); [ $MODE = parked ] && ./unpark.sh $NAME p$i >/dev/null; m=$(date +%s.%N); r=$(./turn.sh $PORT $i cold)
  echo "cold p$i: load_s=$(echo "$m - $s" | bc) turn=$r total_s=$(echo "$(date +%s.%N) - $s" | bc)"
done
for i in $(seq 1 $LOADN); do echo "warm p$i: $(./turn.sh $PORT $i warm)"; done
sleep 60
echo "loaded$LOADN mem: $(./mem.sh $NAME)"; echo "loaded$LOADN cpu_s_per_min: $(./idlecpu.sh $NAME 60) $(./idlecpu.sh $NAME 60)"
if [ $MODE = parked ]; then
  s=$(date +%s.%N); for i in $(seq 1 $LOADN); do ./park.sh $NAME p$i >/dev/null; done; echo "unload $LOADN: total_s=$(echo "$(date +%s.%N) - $s" | bc)"
  sleep 60
  echo "unloaded mem: $(./mem.sh $NAME)"; echo "unloaded cpu_s_per_min: $(./idlecpu.sh $NAME 60) $(./idlecpu.sh $NAME 60)"
fi
echo "== done $(date -Is)"
