# hermes-wingtip:dev -- Hermes 1.0.0 (Olympus) plus the patches in ../patches that apply to 1.0 (see ../PATCHES.md),
# and the container wiring for the lazy-profile setup described in ../README.md. Patches that do not yet apply to 1.0
# are parked in ../patches-deferred (they target 0.23.5 and await a re-port + measurement). Build from the repo root:
#   docker build -f image/Dockerfile -t hermes-wingtip:dev .
FROM nousresearch/hermes-agent@sha256:0e964bd756f03328d591d12e5457259fdc494f014defc800dfe36798f9d392a8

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
# attachments only from the delivering profile's own home (patch 0066). 1.0 "Olympus" widened
# tools.context.HOST_FEATURES; this is the process-wide backstop for every one that could run or write on the host
# instead of reading the calling profile's own home. The host-command runners (skill_inline_shell, shell_hooks,
# mcp_stdio, cron_scripts) are also blocked per profile (config skills.inline_shell:false, url-only MCP,
# cron_mode:deny + HERMES_CRON_HOST_SCRIPTS=0) — listed here too as defence in depth. Kept ON: the profile-own-home
# reads the agent needs (context_files for its own SOUL.md, builtin_memory, session_recall, skills,
# media_processing/delivery, transcription, background_review, delegation).
# cross_profile_delivery (patch 0071): a cron job delivers only into its own profile, never another tenant's Bot Chat
# or Group Chat (bot-chat:<other>, room:<id>@<other>); found by the real-model isolation run, Dec 11, 2026.
ENV HERMES_HOST_FEATURES_OFF=subdirectory_hints,checkpoints,tool_host_artifacts,file_mutation_bookkeeping,workspace_snapshot,context_references,skill_inline_shell,shell_hooks,mcp_stdio,cron_scripts,backend_probe,trajectory_export,cross_profile_delivery
ENV HERMES_MEDIA_DELIVERY_OWN_HOME=1
# A delivered channel reply leaves the launch home's write-ahead log too, not only the database (patch 0067).
ENV HERMES_LEDGER_TRUNCATE_WAL=1
# Agents whose operator left terminal/file tools off: no execution-environment block in the prompt (patch 0069), and an
# oversized tool result is cut with a note instead of saved to a file they can't read (patch 0070).
ENV HERMES_ENV_HINTS_NEED_TOOLS=1
ENV HERMES_SPILL_NEEDS_READ_FILE=1

# The gateway serves the agent API. Keep the dashboard available on demand.
ENV HERMES_LAZY_DASHBOARD=1
ENV HERMES_INDEXED_PLATFORMS=1
COPY image/index_platforms.py /tmp/index_platforms.py

# Our patches, applied in order; the build fails if one does not apply. Test files are not in the image.
COPY patches/ /tmp/wingtip-patches/
RUN cd /opt/hermes && git apply --exclude='tests/*' /tmp/wingtip-patches/*.patch \
    && .venv/bin/python3 -m compileall -q $(git apply --numstat --exclude='tests/*' /tmp/wingtip-patches/*.patch 2>/dev/null | awk '{print $3}' | grep '\.py$' | sort -u) \
    && .venv/bin/python -m compileall -q -j 2 -x '/node-|/node_modules/' gateway hermes_cli agent tools plugins cron providers *.py \
    && .venv/bin/python - </tmp/index_platforms.py \
    && rm -rf /tmp/wingtip-patches /tmp/index_platforms.py

# The WhatsApp Web (Baileys) bridge is not offered under multiplexing (its 0.23.5 patches 0041/0054/0055 are parked
# in ../patches-deferred); WhatsApp Business (Cloud API, shared webhook listener) stays, wired by patch 0061. So no
# per-image npm install of the bridge here.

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

# Gemini: Hermes 1.0 moved the provider out of core into the official `google` plugin (MIT,
# third_party/hermes-plugin-google at NousResearch/hermes-official-plugins 436d7be, the 1.0.0 catalog's pin), which
# stock Hermes installs into each home from GitHub. Engines don't download plugins (lazy installs off, no egress), so
# it ships here as a bundled model provider: same code for every profile, no per-home copy. No extra Python packages.
COPY third_party/hermes-plugin-google/ /opt/hermes/plugins/model-providers/google/
RUN /opt/hermes/.venv/bin/python -m compileall -q /opt/hermes/plugins/model-providers/google \
    && cd /opt/hermes && /opt/hermes/.venv/bin/python -c "from providers import get_provider_profile as g; assert g('gemini')"

# Wingtip's control bridge (stdin/stdout JSON lines -> gateway control socket, as uid hermes).
COPY image/bridge.py /opt/wingtip/bridge.py

CMD ["gateway", "run", "--no-supervise"]
