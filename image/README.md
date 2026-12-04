# image/

`Dockerfile` builds on the pinned upstream image (see `../UPSTREAM`) with no source changes. It only:

- runs one foreground gateway (`HERMES_GATEWAY_NO_SUPERVISE=1`, `gateway run --no-supervise`);
- points the per-profile s6 slots at a directory nothing watches (`S6_PROFILE_GATEWAY_SCANDIR=/tmp/hermes-slots-unwatched`), because s6-svscan stops at about 500 services and the stock image then never starts;
- copies `bridge.py`, the control bridge Wingtip talks to.

Wingtip's production engine applies the same settings as container environment variables on the stock image (it ships the bridge with `python -c`), so building this image is optional.
