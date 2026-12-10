#!/bin/sh
# Tenant-isolation gate for an engine image: runs the whole suite against IMAGE the way Wingtip runs the engine in
# production and exits 0 only if no profile's data reaches another profile and every control test worked.
#   isolation/bin/isolation-gate.sh hermes-wingtip:perf        # results in isolation/results/gate-<tag>-<time>/
# Needs Docker and free ports 9200-9210 on 172.17.0.1 (docker0) and 9211-9212 on 127.0.0.1 (HW_PORT_BASE moves them,
# HW_NAME the container names). HW_KNOWN=ID,ID accepts known findings (default none).
set -eu
IMAGE="${1:?usage: isolation-gate.sh IMAGE}"
cd "$(dirname "$0")/.."
TAG=$(printf %s "$IMAGE" | tr -c 'A-Za-z0-9._-' '_' | cut -c1-60)
export HW_IMAGE="$IMAGE" HW_PROD="${HW_PROD:-1}" HW_RES="results/gate-$TAG-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$HW_RES"
if python3 -I tests/run_isolation_tests.py > "$HW_RES/stdout.txt" 2>&1; then
  echo "isolation gate PASS for $IMAGE ($HW_RES/summary.json)"
else
  echo "isolation gate FAIL for $IMAGE: see $HW_RES/summary.json and $HW_RES/raw_output.txt" >&2
  tail -5 "$HW_RES/stdout.txt" >&2
  exit 1
fi
