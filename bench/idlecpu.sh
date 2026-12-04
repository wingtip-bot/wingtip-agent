#!/bin/bash
# idlecpu.sh CONTAINER [SECS=60] -> CPU seconds consumed per minute over the window
S=${2:-60}; a=$(./cpu.sh $1); sleep $S; b=$(./cpu.sh $1); echo "scale=2; ($b-$a)*60/$S" | bc
