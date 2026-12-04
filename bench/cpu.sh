#!/bin/bash
# cpu.sh CONTAINER -> cumulative utime+stime seconds of the gateway python process
pid=$(docker top $1 -eo pid,args | awk '/gateway run/ && /python/ {print $1; exit}')
awk '{printf "%.2f\n", ($14+$15)/100}' /proc/$pid/stat
