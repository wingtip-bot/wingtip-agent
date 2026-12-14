# What is ours and what is upstream

The rule of this repository is to change Hermes Agent as little as possible.

## Current state

Hermes Agent runs from the upstream image pinned in [`UPSTREAM`](UPSTREAM)
plus the patches in `patches/`, which only make one gateway process cheaper to
run with many profiles, or keep profiles of one process apart. The
performance patches change no behavior; each comes with tests and was
measured (see "Performance patches" below). The isolation patches are
checked by the suite in `isolation/` (see "Isolation patches").

**On 1.0.0 (Olympus):** `UPSTREAM` now pins Hermes 1.0.0. The patches in
`patches/` are the ones that apply to 1.0 and pass the isolation gate; all of
the isolation patches are here. Patches that applied on 0.23.5 but not on 1.0
are parked in [`patches-deferred/`](patches-deferred/README.md) with a note —
these are performance-only (CPU/memory per profile, fewer DB reads) plus the
WhatsApp Web (Baileys) bridge, none required for correctness or isolation, each
to be re-checked against 1.0 and re-measured before it comes back. The table
below still lists every patch; a row whose patch is parked says so.

The rest of this repository is our
own code and lives outside the Hermes source tree:

| Path | What it is |
| --- | --- |
| `wingtip_lazy/` | Control code that parks idle profiles and brings them back on demand, using Hermes' own parked-profile marker and control commands |
| `image/` | Dockerfile over the pinned upstream image. Sets two environment variables so the image supervisor accepts more than about 500 profiles |
| `bench/` | Scripts and results of the memory, CPU and first-reply measurements |
| `isolation/` | Suite that checks profiles of one process stay apart; the gate for every engine image |
| `patches/` | Changes to Hermes Agent itself, applied by `image/Dockerfile` |

No file of Hermes Agent is copied into this repository. The only upstream
file kept here is its license, in `third_party/hermes-agent/LICENSE`.

## If a patch to Hermes becomes necessary

1. Try first to solve it outside Hermes, or to send it upstream.
2. Write the change on a real clone of upstream at the commit in `UPSTREAM`,
   one logical change per commit, subject starting with `wingtip:`.
3. Export it with `git format-patch` into `patches/`, numbered
   (`0001-wingtip-….patch`). The image build applies them in order and fails
   if one does not apply.
4. Add a row to the table below.
5. Patches meant for upstream carry no Wingtip header comment, so they can be
   sent as they are; this table is the record of what they touch.

## Bundled plugins

| Path | What | Why |
| --- | --- | --- |
| `third_party/hermes-plugin-google/` (NousResearch/hermes-official-plugins 436d7be, MIT; tests left out) | The official `google` model-provider plugin (providers `gemini` and `google-ai-ultra`), installed as a bundled model provider, unchanged | Hermes 1.0 moved Gemini out of core; stock Hermes downloads this plugin into every new home, which engines don't do (`security.allow_lazy_installs: false`, `HERMES_DISABLE_LAZY_INSTALLS=1`, no egress). Baked in, Gemini keys (BYOK through Wingtip's proxy) keep working. Bump with the 1.0 catalog's pin (`plugin-catalog/google.yaml`). |
| `third_party/hermes-plugin-sprites/` (upstream 3cdcff1, MIT) + `plugin-patches/sprites-0001-api-url-from-env.patch` | Nous Research's Sprites terminal backend, installed as the bundled plugin `sprites`, with its SDK pinned by hash | Terminal, files and code execution run in one Fly Sprite per agent, never in the engine. The patch reads the Sprites API base from `SPRITES_API_URL` (the SDK supports it; the plugin didn't pass it), so the engine talks to Wingtip's gateway with a stand-in token and never holds the real one. To be offered upstream. |

## Performance patches

Written on branch `wingtip-perf` of a clone of upstream at a428f534, tested
with `scripts/run_tests.sh` (about 33,600 tests in the touched areas: no
failure that does not also happen on unmodified a428f534).

| Patch | Upstream files touched | Why | Sent upstream? |
| --- | --- | --- | --- |
| 0001 | persistence/sqlite/_state/readpool.py | Read-pool ceiling was a fixed 24 connections; with more profiles every read closed and reopened a connection. Sized from RLIMIT_NOFILE; fd count by one stat | #164528 |
| 0002 | persistence/sqlite/_state/health.py | Corruption latch resolved the DB path on every write even when empty | #164528 |
| 0003 | persistence/core/health.py, persistence/sqlite/services.py, persistence_assembly.py | store_exists opened a connection per profile per ticker | #164528 |
| 0004 | persistence/sqlite/gateway/_hosted_store.py | Hosted-room schema re-checked on every read; now per holder and schema_version | no: #161353 (open, by others) does the same |
| 0005 | hermes_cli/config.py | Config cache hits deep-copied ~1,200 nodes | #164529 |
| 0006 | hermes_cli/config_backend.py | config.yaml stat'ed twice per cache check | #164529 |
| 0007 | hermes_constants.py, agent/secret_scope.py, tools/environments/local.py | Launch-home check by two realpaths; now two stats | no: fixed on main by #157895 |
| 0008 | tools/terminal_scope.py, agent/secret_scope.py, hermes_cli/config_backend.py, hermes_cli/env_loader.py | .env read three times and config twice per scope bind | #164529 |
| 0009 | hermes_cli/managed_scope.py, tools/terminal_scope.py | Whole managed config merged to read one section | #164529 |
| 0010 | hermes_yaml.py | ruamel plug-in directory globbed on every YAML() | no: #164071 (open, by others) does the same |
| 0011 | gateway/session_hosted_service.py | Room scan for profiles that own no room | no: on main via #162311 |
| 0012 | gateway/session_hosted_service.py | Hosted-room watcher entered every profile's scope every second | no: already on main |
| 0013 | hermes_cli/plugin_catalog.py | 2,686 catalog files re-parsed per profile served | no: obsolete on main |
| 0014 | gateway/run_idle_gates.py, gateway/run_adapters.py | One executor hop per profile per handoff tick | not sent: gain within noise after porting |
| 0015 | gateway/status.py, agent/monitoring/gateway_health.py | Each status publish rebuilt the PID record and resolved names | #164531 |
| 0016 | gateway/status.py, gateway/run_agent_cache.py | ~14 status publishes per turn with an unchanged count | #164531 |
| 0017-0023 | auth.py, persistence/core/context.py, hermes_constants.py, hermes_cli/config.py, status phrases, delivery queue, hermes_cli/profiles.py (+ api_server) | Round 2: path resolution by stat instead of realpath (~45 ms/turn), one profile checked per /p/<name>/ request instead of the whole roster (3.1 to 0.15 ms) | not yet |
| 0024-0032 | persistence (row conversion, lineage, session reads), locale cache, hook spill config | Round 2: linear row-to-dict, narrower session reads (~9 to ~4 full reads per turn), en.yaml parsed once per process (85 ms per profile) | not yet |
| 0033 | tools/registry.py | check_fn verdicts keyed by the profile's .env/config signature; TTL from HERMES_CHECK_FN_TTL_SECONDS (Wingtip: 600 s) | no: upstream rejects new HERMES_* settings variables; local only |
| 0034-0038 | hermes_cli/config.py, config_backend.py, config_effective.py, gateway/run_turn_runner.py, model_tools.py, left_core_migration.py, persistence sessions + session_authority | Round 3: config signatures checked once a second within a turn (another process's edit seen up to 1 s later), tool-definitions memo capped per profile, .env fingerprint by stat, session runtime counters without the full row | not yet |
| 0039 | plugins/platforms/telegram/adapter.py | TELEGRAM_WEBHOOK_PORT/_HOST read from the launch process under multiplex: every Telegram bot after the first failed to bind its webhook listener (needed by Wingtip's Telegram webhook) | not yet |
| 0040 | gateway/config.py, config_env.py, session_local_recovery.py | Bundled platform manifests re-parsed on every profile serve (config env pass and receipt heal): 123 ms CPU per serve | not yet; main fixed the config half (#160281) |
| 0041 | scripts/whatsapp-bridge/bridge.js, bridge_helpers.js | Backport of upstream 0f30988f2b (not a perf patch): the bridge asked only fetchLatestBaileysVersion(), whose answer is stale, so WhatsApp closed every connect and pairing with 405 (measured Dec 6, 2026 with 0.23.5). Now the newest of that and web.whatsapp.com's build | upstream main already |
| 0042-0051 | agent compressor, gateway API admission, persistence sqlite (WAL guard, approval owner, delegation ledgers, routing columns), session chat stream relay, plugin catalog, dashboard auth, redaction policy | Round 4, main loop: fewer row reads and rebuilds per turn (reads per turn 63 to 52), stream events relayed in batches, plugin catalog listed once | not yet |
| 0052-0053 | plugins/platforms/telegram/adapter.py | Telegram reload made 5 Bot API calls (setWebhook, setMyCommands...) even when nothing changed: now 1 (-0.19 s per serve); DoH fallback-IP discovery reused across cold connects | not yet |
| 0054-0055 | gateway/platforms/whatsapp, scripts/whatsapp-bridge | WhatsApp bridge long-polled instead of asked once a second; V8 young generation capped (72 to 56 MB RSS per number) | not yet |
| 0056-0057 | tools/mcp | MCP content-type preflight skipped for a URL that already handshook; lazy servers registered from the schema cache on mcp 2.x (the server sends ttl_ms=0, so lazy never used the cache): a lazy server makes no request when its agent loads | not yet; 0057 is a bug fix worth upstreaming |

Measured together (30 profiles, 1.5 CPU, mock model 1.5 s, base and patched
interleaved): saturation 1.9 to 3.2 turns/s (+70%); c20 p50 9.5 to 5.7 s; CPU
per turn 0.63 to 0.41 s; 100 loaded profiles idle 0.97 to 0.11 core and c20
1.6 to 2.4 turns/s; first serve of a parked profile 4 to 1.5 s.

Round 2 (0017-0033), measured against round 1 alone (30 profiles, 1.5 CPU, 1.5 s mock, interleaved):
c20 3.23 to 3.79 turns/s (+17%), CPU per turn -13 to -15%; with a new conversation per message +15 to +22%.

Round 3 (0034-0038), against rounds 1-2 (30 profiles, 1.5 CPU, 1.5 s mock, interleaved): new conversation per message c20 3.83 to 4.23 turns/s (+10%), CPU per message -12 to -14%; reused conversations c20 +17%.

Telegram (0039-0040), 20 Telegram profiles in webhook mode, 40 unload+load cycles, mock Bot API, interleaved
A/B/A/B: 466 to 341 ms CPU per serve (-27%), 574 to 466 ms wall.

Round 4 (0042-0057), against rounds 1-3 (30 profiles, 1.5 CPU, 1.5 s mock, interleaved): CPU per message -3 to -11%,
first load of a profile -30%, idle process CPU -11%; Telegram serve 5 to 1 Bot API calls; WhatsApp bridge 72 to 56 MB per number.

## Waking a parked agent

Wingtip unloads an agent from the engine after 15 minutes without messages (production setting
`WINGTIP_ENGINE_IDLE_TTL_S=900`, and at most 60 agents loaded per engine, least recently used first); its next message
loads it again with Hermes' `serve-profile`. Measured Dec 10, 2026 with [`bench/wake.sh`](bench/wake.sh) on the
Hermes 1.0 image built from this repository: 30 agents, 1.5 CPU, mock model, each agent woken once after having state
from an earlier turn. Raw output: [`bench/results/wake-hermes-1.0-20261210.txt`](bench/results/wake-hermes-1.0-20261210.txt).

| Extra on the first reply (load + first turn - warm turn) | Load alone (`serve-profile`, incl. ~0.2 s of `docker exec`) | First turn - warm turn |
| --- | --- | --- |
| median 0.73 s, p90 0.83 s, slowest 2.13 s | median 0.54 s | median 0.20 s |

In production the load runs over an open control-socket bridge, without the `docker exec`. A mock model and a quiet
machine: a busy engine or a real model can add to this. On Hermes 0.23.5 with the performance patches the
measurement in the round-1 bench gave about 1.5 s for the first serve (Dec 5, 2026, a different script, so compare with care).

## Isolation patches

Written on branch `wingtip-isolation` (on top of `wingtip-perf`) and checked with `isolation/bin/isolation-gate.sh`,
which reproduced both gaps on the patched image before and finds none after (Dec 7, 2026).

| Patch | Upstream files touched | Why | Sent upstream? |
| --- | --- | --- | --- |
| 0058 | gateway/session_persistence.py | `_owner_key_for_session_id` searched every profile's sessions, so on `/v1/chat/completions` profile B sending an `X-Hermes-Session-Id` profile A had used got A's history in its turn. Under multiplex a turn bound to a profile now adopts only its own profile's key; unscoped background work still sees all | branch `fix/multiplex-session-id-owner` on the fork, with a test; waiting for a PR slot |
| 0059 | tools/skill_manager_tool.py | The not-found error of `skill_manage` named another profile holding a skill of that name, and its path. Skipped under multiplex, where other profiles are other tenants | branch `fix/multiplex-skill-manage-lookup` on the fork, with a test; waiting for a PR slot |
| 0060 | persistence/sqlite/gateway/_delivery_ledger.py | The delivery-obligation ledger (crash-safe channel replies) lives in the launch home's store and kept each reply's text for up to 7 days after it was settled; under multiplex that store is shared by every profile. A delivered or abandoned row now keeps a sha256 digest instead of the text (enough to recognise a crash-left copy); pending, attempting and failed rows keep the text their redelivery needs (at most ~24 h before they're abandoned). The scrub sets `secure_delete`, so the freed bytes are zeroed in the database file; older copies of the page can stay in the write-ahead log until later writes overwrite it (seen: 4 copies after a quiet test, none after a normal run). Found by the isolation suite's file scan (FS3) | not yet |
| 0061 | plugins/platforms/whatsapp_cloud/adapter.py | `GRAPH_API_BASE` was fixed to Meta's host, so the access token had to be in the agent process. `platforms.whatsapp_cloud.graph_api_base` now sets the base for sends, uploads and media metadata (Wingtip points it at a relay that adds the token); unset, Meta's | not yet |
| 0062 | plugins/platforms/slack/adapter.py, gateway/outbound/senders.py | The Slack adapter called `https://slack.com/api/` and the Slack CDN directly, so the bot and app tokens had to be in the agent process. `SLACK_API_URL` (profile-scoped) now sets the Web API base for every SDK client and direct call, and `SLACK_FILES_URL` routes private file downloads (after the Slack-CDN allowlist check) to a relay that adds the token. Wingtip points both at its proxy; unset, Slack's. Socket Mode's websocket needs no token (its URL carries a one-time ticket) and still goes straight to Slack | not yet |
| 0063 | plugins/platforms/discord/adapter.py, plugins/platforms/discord/standalone_rest.py | discord.py called `https://discord.com/api/v10` and `wss://*.discord.gg` directly, so the bot token had to be in the agent process. `DISCORD_API_URL` and `DISCORD_GATEWAY_URL` (profile-scoped) now route one client's REST calls and gateway connections (resumes included, keeping Discord's host in the path) to a relay; the override is per client, so other profiles keep theirs. Wingtip's relay adds the token to REST calls and swaps it in IDENTIFY and RESUME; unset, Discord's | not yet |
| 0064 | agent/context_references.py | Under multiplexing the `@file`/`@folder` workspace root is the launch home, which holds every profile's home: a message to one profile pulled another profile's SOUL.md into its context (reproduced on Dec 7, 2026 through `/v1/chat/completions`; `.env` stayed blocked by the credential guard). `HERMES_CONTEXT_REFERENCES=0` leaves references as typed; the image sets it. Gate test R1 | not yet |
| 0065 | cron/jobs.py, cron/scheduler.py, cron/scheduler_script.py | A cron job's script, monitor script, no_agent script, interpreter and workdir run or read on the host. `HERMES_CRON_HOST_SCRIPTS=0` (set by the image) refuses them at create and update, refuses a stored script at run time and ignores a stored workdir; prompt jobs unchanged. Wingtip wakes parked agents before their jobs (wingtip/schedules.py). Gate tests J1-J2 | not yet |
| 0066 | tools/hosted_tool_policy.py, gateway/platforms/base.py | Under multiplexing, Hermes' host-side helpers act on this host for paths a model names (AGENTS.md hints, checkpoints, terminal output spill, file-mutation bookkeeping, workspace snapshot), and a reply's `MEDIA:` attachment could be any file, another profile's included (the allowed cache roots list every profile). `HERMES_HOST_FEATURES_OFF` turns named host features off for the process; `HERMES_MEDIA_DELIVERY_OWN_HOME=1` delivers only from the profile's own home. Gate tests H1-H3 | not yet |
| 0067 | persistence/sqlite/gateway/_delivery_ledger.py, persistence/sqlite/authority/coordination.py | After 0060 scrubs a delivered reply, older copies of the page stayed in the launch home's `state.db-wal` (the file scan FS1 found one). `HERMES_LEDGER_TRUNCATE_WAL=1` runs a TRUNCATE checkpoint after each settled delivery | not yet |
| 0068 | plugins/platforms/email/adapter.py | The Email adapter's `connect()` ran its IMAP and SMTP login probes (imaplib/smtplib, 30 s timeout each) synchronously on the event loop. Under multiplexing that loop serves every profile and platform of the process: one agent's mail server that doesn't answer (a typo is enough) froze every agent of the engine for 30 s per reconnect (Wingtip E2E, Dec 11, 2026). The probes now run in `asyncio.to_thread`. Test: `tests/gateway/test_email.py::TestConnectKeepsLoopResponsive` | not yet |
| 0069 | agent/system_prompt.py | Hermes describes the terminal backend in every system prompt ("Terminal backend: sprites. Your `terminal`, `read_file`... tools operate inside ..."), whatever tools the agent has. Wingtip agents without the Code tool looped to `max_turns` looking for those tools and promised runs they couldn't make (Wingtip QA, Dec 11, 2026). `HERMES_ENV_HINTS_NEED_TOOLS=1` (set in the image) leaves the block out for an agent with none of terminal, process, read_file, write_file, patch, search_files, execute_code. Test: `tests/agent/test_system_prompt.py::test_environment_block_needs_an_environment_tool_when_asked` | not yet |
| 0070 | tools/results.py, agent/tool_executor.py | A tool result over its threshold (MCP: 50,000 characters) is saved to a spillover file and replaced by a 1,500-character preview, the file's path and "use read_file". An agent without `read_file` retried the call 11-80 times, then made up hotels and links and showed the engine's path (Wingtip QA, Dec 11, 2026). `HERMES_SPILL_NEEDS_READ_FILE=1` (set in the image) cuts such a result to its threshold, head and tail, with a note that says what was dropped, and writes no file. Test: `tests/tools/test_tool_result_storage.py::test_truncate_without_files_cuts_with_a_truthful_note_and_writes_nothing` | not yet |
| 0071 | tools/context.py, cron/scheduler_delivery.py, cron/scheduler_delivery_room.py, cron/job_args.py | A cron job's `deliver` can name another profile on the same host: `bot-chat:<profile>` injects the output into that profile's Bot Chat as a real inbound turn, `room:<id>@<profile>` posts into its Group Chat. In an engine serving several tenants' profiles that is another tenant's agent: Wingtip's real-model isolation run (Dec 11, 2026) saw a tenant's model create `deliver: "bot-chat:p_e"` when asked to message another agent (parked, nothing delivered). New host feature `cross_profile_delivery`, off in the image (`HERMES_HOST_FEATURES_OFF`): such targets are refused when the job is created and skipped when it fires, and a room must be served by the job's own profile store; `bot-chat` (own profile) is unchanged. Test: `tests/cron/test_wingtip_own_profile_delivery.py` | not yet |

## Shared gateway startup

| Patch | Upstream files touched | Why | Sent upstream? |
| --- | --- | --- | --- |
| 0072 | gateway/run_bootstrap.py | With HERMES_LAZY_DASHBOARD=1 leave the dashboard on the existing first-request path. Required eager authenticated mounts stay eager. Remove when upstream offers this switch. | No |
| 0073 | gateway/run_platform_reconcile.py | Avoid importing every bundled SDK just to exclude bundled names from late plugin detection. Still resolve non-bundled registrations. Remove when upstream narrows this lookup. | No |
| 0074 | hermes_cli/catalog_platforms.py | HERMES_INDEXED_PLATFORMS=1 lets offline platform recovery read the immutable image's platform subset. Build verifies exact equality. The full catalog, home cache and online path are retained. Remove when upstream indexes the shipped catalog. | No |

Run the startup checks with `docker run --rm -i --network none --entrypoint /opt/hermes/.venv/bin/python IMAGE - < bench/check_startup.py` and the full isolation gate before rollout.
