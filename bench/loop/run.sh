#!/bin/bash
# run.sh LABEL PORTS NPROF C DUR CONTAINERS(comma) [newsession] -> loadgen line + CPU per turn (cgroup of containers, or pid list via PIDS env)
L=$1; PORTS=$2; N=$3; C=$4; DUR=$5; CTS=$6; NS=${7:-}
cpu() { t=0; if [ -n "${PIDS:-}" ]; then for p in $PIDS; do v=$(awk '{print ($14+$15)/100}' /proc/$p/stat); t=$(echo "$t+$v"|bc); done;
  else for c in ${CTS//,/ }; do id=$(docker inspect -f '{{.Id}}' $c); v=$(echo "scale=3; $(cat /sys/fs/cgroup/cpuacct/docker/$id/cpuacct.usage)/1000000000" | bc); t=$(echo "$t+$v"|bc); done; fi; echo $t; }
m0=$(curl -s localhost:9101/stats | sed 's/calls=\([0-9]*\).*/\1/')
a=$(cpu); out=$(taskset -c 0 $(dirname $0)/loadgenbin $PORTS $N $C $DUR $NS); b=$(cpu)
m1=$(curl -s localhost:9101/stats | sed 's/calls=\([0-9]*\).*/\1/')
ok=$(echo "$out" | sed 's/.*ok=\([0-9]*\).*/\1/')
echo "$L $out cpu_s=$(echo "$b-$a"|bc) cpu_per_turn_ms=$(echo "scale=1; ($b-$a)*1000/$ok"|bc) llm_calls_per_turn=$(echo "scale=2; ($m1-$m0)/$ok"|bc)"
