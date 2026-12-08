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
# @file/@folder/@diff/@url references in a message are expanded against the launch home, which under multiplexing
# holds every profile's home: off for the process (patch 0064), so a message to one agent can't read another's files.
ENV HERMES_CONTEXT_REFERENCES=0
# Cron jobs carry a prompt; no script, monitor script or workdir runs or is read on the host (patch 0065).
ENV HERMES_CRON_HOST_SCRIPTS=0
# Host features that act on this host for paths a model names (another profile's, under multiplexing), and media
# attachments only from the delivering profile's own home (patch 0066).
ENV HERMES_HOST_FEATURES_OFF=subdirectory_hints,checkpoints,tool_host_artifacts,file_mutation_bookkeeping,workspace_snapshot,context_references
ENV HERMES_MEDIA_DELIVERY_OWN_HOME=1
# A delivered channel reply leaves the launch home's write-ahead log too, not only the database (patch 0067).
ENV HERMES_LEDGER_TRUNCATE_WAL=1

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

# Code sandbox: Nous Research's Sprites terminal backend (MIT, third_party/hermes-plugin-sprites at upstream
# 3cdcff1) as a bundled plugin, with one change (plugin-patches/): the Sprites API base comes from SPRITES_API_URL,
# so a deployment can point it at a gateway that holds the real token (Wingtip's proxy) and give the engine only a
# stand-in. Its SDK and that SDK's one extra dependency, pinned by hash.
COPY third_party/hermes-plugin-sprites/ /opt/hermes/plugins/sprites/
COPY plugin-patches/ /tmp/plugin-patches/
RUN cd /opt/hermes && git apply --directory=plugins/sprites /tmp/plugin-patches/sprites-0001-api-url-from-env.patch \
    && rm -rf /tmp/plugin-patches \
    && /opt/hermes/.venv/bin/python -m ensurepip >/dev/null \
    && printf 'sprites-py==0.5.1 --hash=sha256:d98cab60d94d32a4f7d6ffed8b5893c915827f6864c98ad3d4c2fd2112e6cb38\nclient-signals==0.5.0 --hash=sha256:bd04dcf9aaeb44af11cc83cef79e80353abc88c9fa2af81d7d07291ec9605e29\n' > /tmp/sprites-req.txt \
    && /opt/hermes/.venv/bin/python -m pip install -q --no-deps --require-hashes --disable-pip-version-check -r /tmp/sprites-req.txt \
    && /opt/hermes/.venv/bin/python -m pip uninstall -q -y pip \
    && rm -f /tmp/sprites-req.txt \
    && /opt/hermes/.venv/bin/python -m compileall -q /opt/hermes/plugins/sprites \
    && /opt/hermes/.venv/bin/python -c "import sprites, client_signals"

# Wingtip's control bridge (stdin/stdout JSON lines -> gateway control socket, as uid hermes).
COPY image/bridge.py /opt/wingtip/bridge.py

CMD ["gateway", "run", "--no-supervise"]
