# What is ours and what is upstream

The rule of this repository is to change Hermes Agent as little as possible.

## Current state: zero patches

Hermes Agent runs unmodified, from the upstream image pinned in
[`UPSTREAM`](UPSTREAM). Everything in this repository is our own code and
lives outside the Hermes source tree:

| Path | What it is |
| --- | --- |
| `wingtip_lazy/` | Control code that parks idle profiles and brings them back on demand, using Hermes' own parked-profile marker and control commands |
| `image/` | Dockerfile over the pinned upstream image. Sets two environment variables so the image supervisor accepts more than about 500 profiles |
| `bench/` | Scripts and results of the memory, CPU and first-reply measurements |
| `patches/` | Changes to Hermes Agent itself. Empty today |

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
5. Add a header comment to every upstream file the patch touches:
   `# Modified by Wingtip, see wingtip-agent/PATCHES.md`.

| Patch | Upstream files touched | Why | Sent upstream? |
| --- | --- | --- | --- |
| none | | | |
