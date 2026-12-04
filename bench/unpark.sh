#!/bin/bash
# unpark.sh CONTAINER NAME -> load: remove gateway.parked marker, then serve-profile (native `hermes -p NAME gateway start`)
docker exec -u hermes $1 rm -f /opt/data/profiles/$2/gateway.parked && $(dirname $0)/hctl.sh $1 serve-profile $2
