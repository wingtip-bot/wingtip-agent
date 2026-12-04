# hermes-wingtip: lazy profiles on one Hermes gateway

Goal: one Hermes 0.23.5 gateway process (`gateway.multiplex_profiles`) serves many Wingtip agents
(Hermes "profiles"), but only the profiles in use cost CPU and RAM.

Baseline: `nousresearch/hermes-agent@sha256:bc79a80fc9cb97521f4380c5d5b2ad88e2469e50fc1d5027339bbb42cc206854`,
`/opt/hermes` extracted into `src/` and committed unchanged (commit `cd43fd3`). All `file:line`
references below are into `src/`.

## Decision: zero patches to Hermes

Following the product-owner directive (change upstream as little as possible), I first looked for
existing Hermes mechanisms. There is one that does the whole job: **parked profiles** plus the
**serve-profile / unserve-profile control verbs**. Lazy loading lives in Wingtip, outside Hermes.
`src/` has **no diff** from the image.

* A `gateway.parked` file in a profile directory removes the profile from
  `profiles_to_serve()` (`hermes_cli/profiles.py:1086-1124`, the filter is at `:1123`). That
  function decides what the gateway loads at boot (`gateway/run_bootstrap.py:903`, frozen at
  `:930`), what the 30 s rescan serves (`gateway/run_profile_reconcile.py:191`), and which
  `/p/<name>/` prefixes the API server accepts (`gateway/platforms/api_server_profile_prefix.py:72-83`).
* `serve-profile {name}` loads one profile in the running process: it reserves the profile's home,
  builds its session authority, starts its adapters and runs MCP discovery under that profile's
  scope (`gateway/run_profile_reconcile.py:607-659`, registered at `gateway/run_bootstrap.py:403-406`).
* `unserve-profile {name}` unloads it: `_unserve_profile` (`gateway/run_profile_reconcile.py:499-604`)
  runs inside the owning profile's `_profile_runtime_scope`. It stops adapters, evicts that
  profile's cached agents (memory providers flush and shut down under their own scope), closes
  its stores and the holographic memory store, shuts down its scoped MCP servers, releases its log
  handlers and finally its reservation. This is the teardown that `gateway/AGENTS.md`, section
  "Profile scope", requires. Wingtip does not need to reimplement it.
* `hermes -p NAME gateway stop|start` runs these same two steps (marker file + verb)
  (`hermes_cli/gateway_profile_lifecycle.py:63-128`). Wingtip does the same thing without starting
  a Python CLI each time.

The broad patch in the original plan (lazy LRU inside the API server middleware) is therefore not
needed. Nothing changes for single-profile use, because nothing in Hermes changed.

Options I checked and did not pick (directive items 1b and 1c):
* **Moving directories in and out of `profiles/`** works too: the API's prefix check reads the
  directory on every request, and the 30 s watcher serves or unserves the profile. It is worse
  than the marker. A newly added directory waits up to 30 s unless someone sends `serve-profile`
  anyway, and moving a directory that is still served races with open handles. Its one advantage
  is the per-request prefix cost (see risk 3). The same measurement takes 22 ms per request with
  101 directories and 65 ms with 501.
* **Config knobs for idle CPU per profile:** there are none. The scan interval is a constant
  (`gateway/run_profile_reconcile.py:36`, 30 s). Each served profile's pollers have hard-coded
  intervals (listed below). The only lever is to not serve the profile, which is what parking does.

## Where the cost comes from in native multiplex (task item 2)

Boot. Every step loops over the served set, `_multiplex_profile_homes` (`gateway/run.py:1630`):
1. Store prewarm and one `SessionAuthority` per profile, each with its own state.db
   (`gateway/run_runtime.py:38-90`).
2. MCP discovery runs **sequentially**, one profile at a time, at about 0.45 s each
   (`gateway/run.py:1851-1876`, called from `run_bootstrap.py:804`).
3. Adapters for each secondary profile (`gateway/run_adapters.py:1040-1085`, called from
   `run_startup.py:1394`). This is the long phase: 100 profiles took 3.6 min, 500 took about 21 min.
4. The cron ticker gets every served home (`run_bootstrap.py:466`, `gateway/run.py:1641`,
   `cron/scheduler_provider.py:545-620`).
5. Container boot, before Python starts. `02-reconcile-profiles` registers one s6 service
   (s6-supervise + s6-log) per profile (`hermes_cli/container_boot.py:145-151`). s6-svscan stops at
   500 services ("too many services"), so with ~500 profiles **stock `gateway run` does not start
   at all** (see `bench/results/s6-500-profiles-failure.txt`). The test image works around this
   with two environment variables (see Build).

Periodic work per served profile (native-100 idle: 37 s CPU per minute). Per-thread attribution
is in `bench/results/native-100-threads.txt`:
* `hosted-room-driver-supervisor`: **one thread per served profile**, polling its store every 5 s
  (`tui_gateway/hosted_room_service.py:43,241-251`, `tui_gateway/hosted_room_driver.py:177-187,624-640`).
  11.8 s/min with 100 profiles.
* Handoff watcher: every 2 s, one executor hop and one SQLite probe per served profile
  (`gateway/run_adapters.py:545,612-626`, `gateway/run.py:1705-1735`, `gateway/run_idle_gates.py:56-66`).
  Loop-wakeup watcher: every 15 s per profile (`gateway/run_goals.py:549-600`). Async-delegation
  watcher: every 2 s (`gateway/run_notifications.py:1642`). Together these account for the
  executor (`hermes-gateway-hk*`), `asyncio_*` and main-loop CPU (about 25 s/min with 100 profiles).
* Profile rescan every 30 s (`gateway/run_profile_reconcile.py:114-135`). For each served profile
  it hashes `config.yaml` and `.env` (`:51-66`, `:241`) and checks the shell-hook allowlist
  (`:137-170`). For each profile that is not served and not parked, it probes whether that profile
  runs its own gateway (`:200-228`).
* Housekeeping every 60 s, run under each served profile's scope (`gateway/run.py:4416-4431`,
  `gateway/run_profile_reconcile.py:690-723`): curator, state.db maintenance, plugin update
  check, MCP config reconcile.
* Cron ticker: one tick per served home every 60 s.

How the API server routes `/p/<profile>/...`:
* Every route is registered twice, once bare and once as `/p/{profile}<path>`, plus a catch-all
  `/p/{profile}/{tail}` (`gateway/platforms/api_server.py:3940-3946`, route table at `:1564`).
* Middleware (`api_server.py:1548-1562`) resolves the prefix with `resolve_request_profile`. That
  function reads `profiles_to_serve()` from disk **on every request**: it accepts any live profile
  that is not parked, whether or not it is served (`api_server_profile_prefix.py:56-83`). A parked
  or missing profile gets `404 {"code":"profile_unknown"}`. The middleware then runs the handler
  inside `_profile_runtime_scope(profiles/<name>)`.
* Auth (`api_server.py:1405-1450`): a named profile accepts **only its own** `API_SERVER_KEY` from
  its own `.env`, through the secret scope, and that key must be at least 16 characters. If the
  key is missing, the request fails closed with 401. The default profile's key gets 401 on
  `/p/<name>`. Measured: another profile's key gives 401, the default key gives 401, the profile's
  own key gives 200.
* The API server builds the agent per request (`gateway/AGENTS.md`, "api_server rebuilds the agent
  per request"). So `config.yaml`, `.env` and `SOUL.md` edits apply to the next request with no
  reload. Measured: after rotating the key in `.env` on a loaded profile, the old key gets 401 and
  the new key gets 200 right away.

## Build and run

```
docker build -t hermes-wingtip:dev image/      # FROM the pinned digest; no Hermes file is replaced
docker run -d --name hw -v /data/hermes:/opt/data -p 8642:8642 --restart unless-stopped hermes-wingtip:dev
```

`image/Dockerfile` adds only container wiring:
* `HERMES_GATEWAY_NO_SUPERVISE=1` and CMD `gateway run --no-supervise`: the multiplexer runs in
  the foreground (`hermes_cli/container_boot.py:130-136,177,286`).
* `S6_PROFILE_GATEWAY_SCANDIR=/tmp/hermes-slots-unwatched`: the per-profile s6 slots go to a
  directory that s6-svscan does not watch (env read at `container_boot.py:427`). This removes about
  3 processes per profile and the 500-service limit. A crashed gateway now ends the container, so
  use a Docker restart policy.
* `/opt/wingtip/bridge.py`, the control bridge described below.

Bench (the mock LLM runs on the host at :9101, containers on ports 9110-9131, data on tmpfs): `bench/gen_home.sh` (writes profiles as plain files), `bench/scenario.sh` and
`bench/scenario2.sh` (full runs), `bench/mem.sh` (anonymous memory of the gateway process),
`bench/cpu.sh`, `bench/idlecpu.sh`, `bench/threads.sh`, `bench/churn.sh`, `bench/lazy_demo.sh`.
Mock LLM: `python3 -I bench/mockllm.py 9101` (0.5 s per reply). Raw output is in `bench/results/`.

## Measurements (host: 28 cores, 121 GB; same pinned image; `--no-supervise` wiring for every run except `results/parked-100-s6supervised.txt`)

"native" means every profile is served (stock multiplex). "lazy" means every profile directory
carries `gateway.parked` and Wingtip loads profiles on demand. Startup numbers are for a warm
restart (second boot), so they exclude the first boot's skills sync. RAM is the gateway process's
`Anonymous` memory from smaps_rollup. CPU is utime+stime per minute.

| | native 100 | lazy 100 | native 500 | lazy 500 |
|---|---|---|---|---|
| restart → `/health` | 78.4 s | 16.2 s | 367.8 s | 23.1 s |
| restart → "Gateway running" (all served) | 297 s | 17.2 s | 1486.8 s (24.8 min) | 24.1 s |
| first boot → `/health` / running | 83.8 s / 346 s | 22.3 s / 23.3 s | 374.7 s / 1672.6 s | 30.2 s / 31.2 s (29.9 / 30.4 for `hermes-wingtip:dev`) |
| idle RAM, nothing used | 587 MB (100 loaded) | 287 MB (0 loaded) | 1703 MB (500 loaded) | 294 MB (0 loaded) |
| idle CPU, nothing used | 37.5 / 36.9 s/min | 0.68 / 0.67 s/min | 188 s/min (~3.1 cores), then **crash**: event-loop watchdog exit 75 at +3.5 min | 0.82 / 0.80 s/min |
| 20 profiles used (1 turn each), idle | 616 MB, 37.2 / 38.0 s/min | 436 MB, 5.56 / 5.42 s/min | not measurable (crashed) | 438 MB, 5.94 / 5.72 s/min |
| RAM per loaded profile (with 1 turn) | ~2.9 MB served + turn caches | 7.4 MB | | 7.2 MB |
| idle CPU per loaded profile | ~0.37 s/min | ~0.24 s/min | | ~0.25 s/min |
| cold request, profile never served before (load + turn) | n/a (preloaded at boot) | 4.4-6.2 s (load 3.4-5.2 s) | n/a | 4.8-6.0 s (load 3.7-4.9 s); 4.3-6.4 s through the proxy |
| cold request, state.db already exists (load + turn) | n/a | 1.45 s (p1: load 0.52 s incl. docker exec + turn 0.93 s) | n/a | 1.27-1.41 s through the proxy (load 0.32-0.38 s) |
| first turn on a preloaded but unused profile | 0.85-2.7 s | — | | — |
| warm turn (min / median / max of 20) | 0.78 / 0.98 / 2.10 s | 0.85 / 0.97 / 1.01 s | not measured (crashed) | 0.86 / 1.01 / 1.19 s (0.89 / 1.00 / 1.71 s through the proxy) |
| unload one profile | — | 0.34 s incl. docker exec (20 in 6.9 s) | — | 0.05-0.10 s through the bridge |
| after 20 unloaded (TTL) | — | 405 MB, 0.7-1.1 s/min | — | 403 MB, 1.06 s/min |

Notes:
* The lazy-500 TTL figures come from `bench/results/lazy-demo-500.txt`, run through
  `wingtip_lazy/lazyproxy.py` with a 120 s TTL. 21 profiles were loaded (20 plus pinned `p500`):
  474 MB and 6.6 s/min. All 20 unpinned profiles were unloaded by the TTL sweep (log in
  `results/lazyproxy.log`), after which the process sat at 403 MB and 1.06 s/min. `p500` stayed
  loaded.
* After unloading, RAM drops only part of the way. The rest stays in the process; see risk 1.
* The first request after a boot includes about 5 s of one-time warm-up in both modes (first p1
  turn: 5.3-5.9 s).
* The lazy-mode load times in `scenario*.sh` include about 0.2-0.3 s of `docker exec` per verb.
  The proxy keeps one bridge open, so its load times do not include that.
* Per-request prefix resolution cost: 2 ms with no prefix, 22 ms with 101 profile directories,
  65 ms with 501 (see risk 3).
* Native 500 (`results/native-500.txt`): about 3.5 min after "Gateway running" (warm boot) the
  gateway logged `Gateway event loop missed 3 consecutive liveness probes ... exiting with code 75`,
  preceded by `read pool at capacity (8)` warnings on many profiles' state.db. Under a restart
  policy it would loop: 25 min boot, then crash. Stock multiplex is not viable at 500 profiles on
  this machine. The lazy setup idles at 0.8 s/min with the same 500 directories.
* Churn (`results/parked-500-churn.txt`), with 20 distinct new profiles per round: anon RAM after
  unloading grows by about 47 MB per round (543, 592, 647, 685, 733, 778 MB). Cycling the
  **same** 20 profiles four times stays flat (760, 767, 758, 756 MB).

## HTTP interface for Wingtip

Hermes, unchanged:
* `GET /health` (no auth): the process is up. `GET /health/detailed` also exists.
* `ANY /p/<profile>/<api route>`: every API server route, for example `/p/<p>/v1/chat/completions`,
  `/p/<p>/v1/responses`, `/p/<p>/v1/models`, `/p/<p>/api/sessions[/{id}[/chat|/chat/stream|/messages]]`,
  `/p/<p>/v1/runs...` and `/p/<p>/api/jobs...`.
  Header: `Authorization: Bearer <API_SERVER_KEY from profiles/<p>/.env>`, at least 16 characters,
  different for each profile. Optional `X-Hermes-Session-Id`.
* A parked, missing or deleted profile gets `404 {"error":"Unknown or unconfigured profile","code":"profile_unknown"}`.
  Wingtip must load the profile **before** it forwards the request.
* The bare routes (no `/p/`) belong to the `default` profile and use the default `.env`'s
  `API_SERVER_KEY`. Treat the default profile as the operator's, not a tenant.

Profile lifecycle (files plus native control verbs):
* **Create:** write `profiles/<name>/` with `config.yaml`, `.env` (`API_SERVER_KEY=...`), `SOUL.md`
  **and an empty `gateway.parked`**, owned by uid 10000 (`hermes`). The name must match
  `^[a-z0-9][a-z0-9_-]{0,63}$`. Then optionally run load + unload once, so the 3.5-4 s first-ever
  state.db and MCP setup happens at creation instead of on the user's first request.
* **Load:** `{"op":"load","name":N}` removes the marker and sends `serve-profile`. It answers
  `{"served":N}`, or `{"error":"... already served"}`, which also counts as loaded. A first-ever
  load can take longer than the verb's 5 s wait and then answers `{"pending":true}`. In that case,
  repeat `serve-profile` until it says `served` or `already served`; `lazyproxy.py` does this.
* **Unload:** `{"op":"unload","name":N}` writes the marker first, so the rescan will not reload the
  profile, then sends `unserve-profile`. **Never unload a profile that has a request in flight.**
  Unserve retires the authority and stops running turns. The proxy counts requests in flight per
  profile and uses a per-profile lock.
* **Reload:** you do not need one for the API path, because config, `.env` and `SOUL.md` are read
  per request (measured). For pinned profiles with adapters, the native 30 s rescan already
  rebuilds adapters when `config.yaml` or `.env` change (`run_profile_reconcile.py:241`). To apply
  a change immediately, send `{"op":"reload","name":N}` (unserve, then serve).
* **Delete:** unload, `rm -rf profiles/<name>`, then send the `purge-profile-identity {name}` verb
  (`run_profile_reconcile.py:776-805`). The verb drops the `agent:<name>:*` routing rows that the
  multiplexer keeps in memory. The route returns 404 as soon as the directory is gone.
* **Always-on** (for example Telegram long-polling): do not write the marker. The profile is then
  served at boot and by the rescan, exactly like stock multiplex, adapters included. `--pin` in the
  proxy only makes sure the sweeper never unloads it.
* **Transport to the verbs:** the control socket `/opt/data/gateway.sock` accepts only peers with
  the gateway's uid (`gateway/control_socket.py:423-430`). Wingtip has two options. It can keep one
  `docker exec -i -u hermes <c> python -I -u /opt/wingtip/bridge.py` open (JSON lines on stdin and
  stdout; about 0.05 s per unload and 0.35 s per load). Or it can run its controller as uid 10000
  with the volume mounted and speak the socket protocol directly: one line of
  `{"verb":V,"id":1,"protocol":1,"params":{...}}` per request, one JSON line back. The `identify`
  and `rescan-profiles` verbs report `served_profiles`, which a restarted controller can adopt.

Reference controller: `wingtip_lazy/lazyproxy.py` (stdlib reverse proxy). It provides idle TTL,
max-loaded LRU, `--pin`, in-flight tracking, `pending` handling, adoption of already-served
profiles on restart, and these admin routes: `GET /admin/profiles`, `POST
/admin/profiles/<n>/load|unload|reload`, protected by `--admin-key`. Tested here: TTL unload,
`max_loaded=5` eviction, a profile created at runtime and served on its first request with no
restart, and a deleted profile returning 404.

## Known risks

1. **RAM kept per distinct profile ever loaded**, about 2.4 MB each, measured with churn. It is not
   per load cycle. Some of it is SQLite handles that stay open: 8 of 120 unloaded profiles still
   had `state.db` open, most of them the last profile of each churn round, which was unloaded right
   after its turn. The rest is Python-level caches keyed by profile home. Total memory is bounded
   by (profiles loaded since start) × 2.4 MB. Mitigation: restart the container in a quiet window
   when anon RAM passes a threshold. A lazy restart reaches running in 17-24 s, and only pinned
   profiles reload.
2. **The first-ever load is slow** (3.5-5.7 s, state.db schema and FTS setup plus MCP discovery)
   and can exceed the verb's 5 s wait. Pre-warm when the profile is created. Reloads take about
   0.35 s.
3. **Prefix resolution cost grows with the number of profiles.** Each `/p/` request enumerates
   `profiles/` (about 0.12 ms per profile directory: 65 ms per request at 500, about 250 ms at
   2000). Parked directories count too. If Wingtip grows past about 1000 profiles per process,
   there are two options. One is a one-function upstream patch: check only the named profile in
   `resolve_request_profile`. The other is to keep cold profiles outside `profiles/` and move them
   in on load.
4. **Parked profiles do nothing in the background.** No cron jobs, `/loop` wakeups, handoffs,
   kanban or hosted rooms run for them; all of these iterate the served set. Profiles with
   scheduled jobs must be pinned, or Wingtip must schedule them and load the profile at fire time.
5. **Unloading during a turn kills the turn.** Wingtip must gate unloads on its own in-flight
   count. Asynchronous work that keeps running after the HTTP response (background delegations)
   is not visible to the proxy, so use a TTL that is comfortably long (minutes).
6. The bridge serializes verbs, so one slow first-ever load delays other loads. Run several
   bridges, or pre-warm.
7. With `--no-supervise`, the s6 supervisor no longer restarts the gateway in-container. Rely on
   Docker's restart policy. `hermes -p X gateway start` inside the container now finds no s6 slot.
   Do not use it; use the verbs.
8. The 30 s rescan still runs. With the profiles parked it only stats them: the whole process idles
   at 0.7-0.8 s/min with 500 parked profiles.
9. The default profile is always served and its bare routes are live. Keep its key private.
