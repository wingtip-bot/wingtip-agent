# wingtip-agent

The engine behind [Wingtip](https://wingtip.bot): one [Hermes Agent](https://github.com/NousResearch/hermes-agent)
process serving many agents at once, each one a Hermes profile with its own memory, conversations, skills,
keys and tools. This is the code that runs in production, published so that anyone can see what changed in
Hermes, why, and how we check that agents sharing a process stay apart.

This is an unofficial, independent project. It is not affiliated with, sponsored by or endorsed by Nous Research.

## How one process serves many agents

Hermes has a multiplexed gateway mode (`gateway.multiplex_profiles: true`): one gateway process loads several
profiles and routes `/p/<profile>/...` to each, every profile with its own `HERMES_HOME` (config, `.env`,
`state.db`, memories, skills, logs) and its own API key. Per-turn state lives in a context variable, so a turn
of agent A and a turn of agent B can run at the same time in the same process without seeing each other's data.

Wingtip runs agents that way, plus three things from this repository:

- **Parking.** Profiles with no message in progress carry Hermes' own `gateway.parked` marker and are not loaded; a
  message loads its agent with the `serve-profile` control verb, and a timer unloads it after a quiet spell
  (`wingtip_lazy/`). Memory follows the
  agents in use, not the agents that exist.
- **Patches.** Upstream multiplexing works, but it was built for a handful of profiles, not thousands. The
  patches in [`patches/`](patches) make one process cheaper per profile and close the isolation gaps we found while testing (0058-0060, 0064, 0066, 0067; 0065 closes host scripts in scheduled tasks before they could become one). They are
  applied on top of the pinned upstream image by [`image/Dockerfile`](image/Dockerfile).
- **An isolation suite.** [`isolation/`](isolation) starts the engine the way production does and tries to read
  one agent's data from another, including many agents taking turns at once. It is the gate for every new
  engine image.

What one process does not separate: it is one Unix user, one heap and one CPU budget. Wingtip therefore never lets
code run in the engine. Hermes' managed config, which a profile cannot override, turns off delegation, computer use
and the other host tools, and sends terminal, file and code tools to a per-agent sandbox VM (Fly Sprites) instead of
the engine; Wingtip also leaves those three off in each customer agent's own tool list until the sandbox opens.
Scheduled tasks are on, but only as prompts: scripts and working directories on the host are refused (patch 0065).
Provider keys never enter the engine (agents
call models through a proxy with a per-agent key); and on the production host a firewall lets the engine reach only that proxy
and the public internet. The browser tool drives a Chromium in a separate container per agent.

## The patches

Every patch is listed with the files they touch, the reason and their upstream status in
[`PATCHES.md`](PATCHES.md). In short:

| Patches | What they do |
| --- | --- |
| 0001-0038, 0040, 0042-0057 | Performance: per-profile work Hermes repeated on every read, turn or tick (SQLite connections reopened, config re-read and deep-copied, paths resolved, status published, catalogs re-parsed, pollers per profile). Measured together on 30 profiles with a mock model: +70% throughput at saturation, -35% CPU per turn, 100 loaded profiles with no message in progress from 0.97 to 0.11 core, first load of a parked profile from 4 to 1.5 s; later rounds added roughly another 10-20%. |
| 0039 | Telegram: under multiplexing, every bot after the first failed to bind its webhook listener (read the port from the process, not the profile). |
| 0041 | Backport of an upstream WhatsApp bridge fix (WhatsApp closed connections with 405). |
| 0058 | Isolation: on `/v1/chat/completions` a client-chosen session id could load another profile's conversation, because session ownership was looked up across every profile. A turn now adopts only its own profile's sessions. |
| 0059 | Isolation: `skill_manage`'s not-found error named another profile that had a skill of that name, with its path. Not under multiplexing. |
| 0060 | Isolation: the gateway's delivery ledger, shared by all profiles, kept each channel reply's text for 7 days after delivery. A settled reply now leaves only a digest. |
| 0061 | WhatsApp Business: the Graph API base comes from config, so the access token can stay with a relay outside the engine (as Wingtip does for Telegram with Hermes' own `base_url`). |

Sent upstream so far, all open: [#164528](https://github.com/NousResearch/hermes-agent/pull/164528) (SQLite read
pool), [#164529](https://github.com/NousResearch/hermes-agent/pull/164529) (config),
[#164531](https://github.com/NousResearch/hermes-agent/pull/164531) (status publishes),
[#164754](https://github.com/NousResearch/hermes-agent/pull/164754) (profile paths) and
[#164755](https://github.com/NousResearch/hermes-agent/pull/164755) (status phrases, delivery queue). The isolation fixes 0058 and
0059 are ready on the fork ([session ids](https://github.com/jackgraziano/hermes-agent/tree/fix/multiplex-session-id-owner),
[skill_manage](https://github.com/jackgraziano/hermes-agent/tree/fix/multiplex-skill-manage-lookup)) and will be opened
as soon as one of the open PRs closes (the project caps open PRs per outside contributor). Several
others were already fixed on upstream main or are covered by other contributors' PRs; the rest are queued.
The goal is to carry as few patches as possible.

## Isolation suite and gate

```sh
docker build -f image/Dockerfile -t hermes-wingtip:dev .
isolation/bin/isolation-gate.sh hermes-wingtip:dev
```

About 10 minutes; needs Docker. It starts the engine with production's settings (managed config, environment,
dropped capabilities) and five agents with unique canary strings in their memory, skills, conversations,
`.env` and browser, then:

- runs 84 turns from all agents at once (24 concurrent) and checks every reply and every model request for
  another agent's canaries or keys;
- plays a scripted attacker that calls every tool its agent is offered with the other agent's names, session
  ids, paths and URLs (about 560 calls);
- checks memory, conversation search, skills, MCP tokens, provider keys, API routing, path tricks, browser
  separation and logs one by one;
- drives every channel Wingtip offers (Telegram, WhatsApp Business, Discord, Slack, Matrix, Mattermost, Email,
  IRC, ntfy) against fake platforms and checks each reply leaves with its own agent's credential;
- greps every file the engine wrote (`state.db`, logs, memories, `/tmp`) for canaries out of place.

It exits 0 only when nothing leaks and every control test found its own data (latest: 132 tests, 0 leaks, Dec 10, 2026, on the Hermes 1.0 image in production, socket channels included). Details and the history of
findings: [`isolation/README.md`](isolation/README.md).

## Layout

| Path | Contents |
| --- | --- |
| `patches/` | Patches to Hermes Agent, applied in order by the image build |
| `image/` | Dockerfile over the pinned upstream image, and the control bridge |
| `wingtip_lazy/` | Parking and loading of profiles |
| `isolation/` | Isolation suite and gate |
| `bench/` | Memory, CPU and first-reply measurements |
| `docs/` | Studies (in Portuguese), e.g. [`docs/loop-ideal.md`](docs/loop-ideal.md): what an ideal main loop for many profiles would look like |
| `UPSTREAM` | The exact Hermes Agent version and image this is built on |
| `third_party/hermes-agent/LICENSE` | License of Hermes Agent |
| `third_party/hermes-plugin-sprites/`, `third_party/hermes-plugin-google/` | Nous Research plugins bundled in the image (see [`PATCHES.md`](PATCHES.md)) |

## License and credits

The code in this repository is under the [MIT License](LICENSE).

Hermes Agent is Copyright (c) 2025 Nous Research and is under the MIT License, reproduced in
[`third_party/hermes-agent/LICENSE`](third_party/hermes-agent/LICENSE). See [`NOTICE`](NOTICE). All the credit
for Hermes Agent goes to Nous Research and its contributors; bugs in Hermes itself belong
[upstream](https://github.com/NousResearch/hermes-agent/issues).
