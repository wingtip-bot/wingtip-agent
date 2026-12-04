#!/bin/bash
# hctl.sh CONTAINER VERB [PROFILE] -> sends one native control-socket verb (serve-profile, unserve-profile,
# rescan-profiles, identify) to the gateway, as the hermes uid (the socket only accepts its own uid).
docker exec -u hermes -i $1 /opt/hermes/.venv/bin/python -I -c '
import json,socket,sys
verb=sys.argv[1]; name=sys.argv[2] if len(sys.argv)>2 else None
req={"verb":verb,"id":1,"protocol":1}
if name: req["params"]={"name":name}
s=socket.socket(socket.AF_UNIX); s.settimeout(30); s.connect("/opt/data/gateway.sock")
s.sendall(json.dumps(req).encode()+b"\n"); buf=b""
while b"\n" not in buf:
    c=s.recv(65536)
    if not c: break
    buf+=c
print(buf.decode().strip())' "$2" "$3"
