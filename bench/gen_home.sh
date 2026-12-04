#!/bin/bash
# gen_home.sh DIR NPROFILES [lazy]  -> writes a HERMES_HOME with default + p1..pN profiles (files only)
set -e
D=$1; N=$2; MODE=${3:-native}
mkdir -p "$D/profiles"
MODEL='model:
  default: mock-model
  provider: custom
  base_url: http://172.17.0.1:9101/v1
  api_key: dummy-key
_config_version: 54'
{
  echo "$MODEL"
  echo "gateway:"
  echo "  multiplex_profiles: true"
  echo "  api_server:"
  echo "    max_concurrent_runs: 0"
  if [ "$MODE" = lazy ]; then
    echo "  lazy_profiles:"
    echo "    enabled: true"
    echo "    idle_ttl_s: ${IDLE_TTL:-120}"
    echo "    max_loaded: ${MAX_LOADED:-50}"
  fi
} > "$D/config.yaml"
printf 'API_SERVER_ENABLED=true\nAPI_SERVER_HOST=0.0.0.0\nAPI_SERVER_KEY=bench-default-key-123456\n' > "$D/.env"
for i in $(seq 1 $N); do
  P="$D/profiles/p$i"; mkdir -p "$P"
  echo "$MODEL" > "$P/config.yaml"
  printf 'API_SERVER_KEY=key-profile-%03d-xyz\n' $i > "$P/.env"
  printf 'You are agent p%d.\n' $i > "$P/SOUL.md"
done
