# Deferred patches (target 0.23.5, not yet re-ported to 1.0)

These are patches that applied on Hermes Agent **0.23.5** but do **not** apply
on **1.0.0 (Olympus)**, the version now pinned in [`UPSTREAM`](../UPSTREAM). They
are parked here, not deleted: a patch that stops applying across ~7500 upstream
commits usually means upstream refactored — or already fixed — that area, so
each needs a fresh look rather than a blind re-port.

Nothing here is required for correctness or tenant isolation: the isolation
patches all live in `../patches/` and the 1.0 image passes the full isolation
gate without anything from this directory. These are **performance**
optimizations (CPU and memory per profile, fewer DB reads per turn) plus the
WhatsApp **Web/Baileys** bridge, which is not offered under multiplexing.

## How to bring one back

1. Check whether 1.0 already does it (the reason it stopped applying). If so,
   drop it for good and note that in `../PATCHES.md`.
2. Otherwise re-port it onto a clone of upstream at the commit in `UPSTREAM`,
   re-measure the gain against `hermes-wingtip:dev`, and move it into
   `../patches/` with its number kept.
3. Re-run `isolation/bin/isolation-gate.sh` before shipping.

## What's parked

| Patch(es) | Area |
| --- | --- |
| 0001, 0005, 0035 | read-pool ceiling, config-tree copy, tool-definition memo cap |
| 0007–0012, 0019, 0020 | launch-home check, profile `.env`/config reads, managed-terminal/ruamel/room-scan/scope caches |
| 0024, 0025 | session/message row conversion, compression-lineage walk |
| 0029, 0034, 0036, 0037 | hook-spill settings, config-signature revalidation window, `.env` fingerprint |
| 0038, 0045, 0047 | session runtime-counters / approval-owner / routing-column reads (one cluster; 0038 defines `runtime_counters`) |
| 0040, 0049 | bundled platform-manifest and in-tree plugin-catalog scans |
| 0046 | delegation-ledger idle passes |
| 0056, 0057 | MCP content-type preflight, lazy MCP register-from-cache |
| 0041, 0054, 0055 | WhatsApp **Web (Baileys)** bridge — not offered under multiplexing (WhatsApp **Business/Cloud API** stays, via patch 0061 in `../patches/`) |
