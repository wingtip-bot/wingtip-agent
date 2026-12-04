#!/bin/bash
# park.sh CONTAINER NAME  -> unload: write gateway.parked marker, then unserve-profile (native CLI `hermes -p NAME gateway stop` does the same)
docker exec -u hermes $1 touch /opt/data/profiles/$2/gateway.parked && $(dirname $0)/hctl.sh $1 unserve-profile $2
