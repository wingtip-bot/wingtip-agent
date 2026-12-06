# hermes-wingtip:dev -- Hermes 0.23.5 plus the performance patches in ../patches (see ../PATCHES.md), and
# the container wiring for the lazy-profile setup described in ../README.md. Build from the repo root:
#   docker build -f image/Dockerfile -t hermes-wingtip:dev .
FROM nousresearch/hermes-agent@sha256:bc79a80fc9cb97521f4380c5d5b2ad88e2469e50fc1d5027339bbb42cc206854

# Run the ONE multiplexing gateway in the foreground instead of as the s6 slot gateway-default.
# container_boot.py:130-136 / :177 / :286 honour this. Needed because...
ENV HERMES_GATEWAY_NO_SUPERVISE=1
# ...02-reconcile-profiles registers one s6 service (s6-supervise + s6-log) per profile under the
# scandir s6-svscan watches (hermes_cli/container_boot.py:145-151). That costs ~3 processes per
# profile and s6-svscan's 500-service cap ("too many services") kills gateway-default at ~500
# profiles. Pointing the reconciler at a directory nobody scans (env read at container_boot.py:427)
# keeps the slots out of supervision; the foreground gateway does not need them.
ENV S6_PROFILE_GATEWAY_SCANDIR=/tmp/hermes-slots-unwatched

# Our patches, applied in order; the build fails if one does not apply. Test files are not in the image.
COPY patches/ /tmp/wingtip-patches/
RUN cd /opt/hermes && git apply --exclude='tests/*' /tmp/wingtip-patches/*.patch \
    && .venv/bin/python3 -m compileall -q $(git apply --numstat --exclude='tests/*' /tmp/wingtip-patches/*.patch 2>/dev/null | awk '{print $3}' | grep '\.py$' | sort -u) \
    && rm -rf /tmp/wingtip-patches

# WhatsApp Web (Baileys) bridge dependencies, installed once in the image instead of by the adapter at first
# connect (the install tree is root-owned, so Hermes would mirror the bridge into every profile home and run npm
# install there: ~one node_modules per WhatsApp agent). The stamp is the adapter's own freshness check
# (plugins/platforms/whatsapp/adapter.py _ensure_bridge_deps: first 16 hex of sha256(package.json)); with the dir
# owned by hermes, resolve_whatsapp_bridge_dir() uses it in place and every profile shares one copy.
RUN cd /opt/hermes/scripts/whatsapp-bridge \
    && npm ci --omit=dev --no-audit --no-fund --loglevel=error \
    && sha256sum package.json | cut -c1-16 > node_modules/.hermes-pkg-hash \
    && rm -rf /root/.npm \
    && chown -R hermes:hermes /opt/hermes/scripts/whatsapp-bridge

# Wingtip's control bridge (stdin/stdout JSON lines -> gateway control socket, as uid hermes).
COPY image/bridge.py /opt/wingtip/bridge.py

CMD ["gateway", "run", "--no-supervise"]
