# wingtip-agent

Load and unload [Hermes Agent](https://github.com/NousResearch/hermes-agent)
profiles on demand, so that one Hermes process can serve many agents and only
the active ones use memory.

This is the agent runtime of Wingtip. It is an unofficial, independent
project. It is not affiliated with, sponsored by or endorsed by Nous Research.

> Status: work in progress. Not ready for use.

## How it relates to Hermes Agent

Hermes Agent is used as it is. This repository does not carry a copy of its
source code and does not change it. It drives an unmodified Hermes from the
outside, through Hermes' own parked-profile marker and control commands, and
has a Dockerfile that builds on a pinned upstream image.

- The exact upstream version is in [`UPSTREAM`](UPSTREAM).
- What is ours and what is upstream, file by file, is in
  [`PATCHES.md`](PATCHES.md). If Hermes ever has to be changed, the change
  lives in [`patches/`](patches) as a numbered patch and is listed there.

Bugs in Hermes Agent itself belong upstream. Bugs in profile parking,
reactivation or the image belong here.

## Layout

| Path | Contents |
| --- | --- |
| `wingtip_lazy/` | Control code that parks and reactivates profiles |
| `image/` | Dockerfile over the pinned upstream image |
| `bench/` | Measurements |
| `docs/` | Studies (in Portuguese), e.g. [`docs/loop-ideal.md`](docs/loop-ideal.md): what an ideal main loop for many profiles would look like |
| `patches/` | Patches to Hermes Agent (none) |
| `third_party/hermes-agent/LICENSE` | License of Hermes Agent |

## License and credits

The code in this repository is under the [MIT License](LICENSE).

Hermes Agent is Copyright (c) 2025 Nous Research and is under the MIT License,
reproduced in [`third_party/hermes-agent/LICENSE`](third_party/hermes-agent/LICENSE).
See [`NOTICE`](NOTICE). All the credit for Hermes Agent goes to Nous Research
and its contributors.
