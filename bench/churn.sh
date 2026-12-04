#!/bin/bash
# churn.sh CONTAINER PORT FIRST ROUNDS PER -> load(unpark)+turn+unload(park) PER profiles per round; reports load time and anon RAM per round
C=$1; PORT=$2; i=$3
for r in $(seq 1 $4); do
  tl=0; for k in $(seq 1 $5); do s=$(date +%s.%N); ./unpark.sh $C p$i >/dev/null; tl=$(echo "$tl + $(date +%s.%N) - $s" | bc); ./turn.sh $PORT $i churn >/dev/null; i=$((i+1)); done
  for k in $(seq 1 $5); do ./park.sh $C p$((i-k)) >/dev/null; done
  echo "round $r (up to p$((i-1))): mean_load_s=$(echo "scale=3; $tl / $5" | bc) after-unload $(./mem.sh $C)"
done
