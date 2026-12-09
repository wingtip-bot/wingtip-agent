# Deferred patches (target 0.23.5, not yet re-ported to 1.0)

These are patches that applied on Hermes Agent **0.23.5** but did not apply on **1.0.0
(Olympus)**, the version pinned in [`UPSTREAM`](../UPSTREAM). They are parked here, not
deleted: a patch that stops applying across ~7500 upstream commits usually means upstream
refactored — or already fixed — that area, so each needs a fresh look rather than a blind
re-port. Nothing here is required for correctness or tenant isolation (all isolation patches
are in `../patches/` and the 1.0 image passes the full gate without anything from here).

## Status (Dec 9, 2026)

A load test showed 1.0 with only the first-applying patches cost ~2.15–3× the CPU per turn of
0.23.5+full-patches (read-heavy with many profiles). The patches that re-applied mechanically
were re-ported into `../patches/` and recovered ~87% of that — CPU/turn from ~0.92 back to
~0.37 (base ~0.30), throttling gone. Promoted: **0001** (read-pool ceiling — the big one: the
old fixed ceiling made almost every read reopen a connection under many profiles), 0005, 0011,
0012, 0019, 0020, **0038** (session runtime-counters), 0045.

What remains here is the long tail: per-turn session/config reads that need a real re-port onto
1.0's refactored code (**0024** row→dict, **0034** config-signature window, **0037** revalidation
window, **0047** routing columns), per-load/rare optimizations, and the WhatsApp Web/Baileys
bridge (not offered under multiplexing). Re-port the per-turn ones next if load on the real host
still shows a gap worth closing.

## How to bring one back

1. Check whether 1.0 already does it (why it stopped applying). If so, drop it and note it in `../PATCHES.md`.
2. Otherwise re-port onto a clone of upstream at the commit in `UPSTREAM`, re-measure the gain against `hermes-wingtip:dev`, move it into `../patches/` with its number kept, and re-run the isolation gate.

## What's parked

| Patch(es) | Area |
| --- | --- |
| 0007–0010 | launch-home check, profile `.env`/config reads, managed-terminal/ruamel caches |
| 0024, 0025 | session/message row→dict, compression-lineage walk (per turn) |
| 0029 | hook-output-spill settings (file removed in 1.0 — check redundancy) |
| 0034, 0037 | config-signature revalidation window (per turn) |
| 0035 | tool-definitions memo cap |
| 0036 | left-core migration fingerprint (migration file gone in 1.0 — likely redundant) |
| 0040 | bundled platform-manifest scan |
| 0046 | delegation-ledger idle passes (files moved in 1.0) |
| 0047 | session routing-column reads (per turn) |
| 0049 | in-tree plugin-catalog scan |
| 0056, 0057 | MCP content-type preflight, lazy MCP register-from-cache (MCP refactored in 1.0) |
| 0041, 0054, 0055 | WhatsApp **Web (Baileys)** bridge — not offered under multiplexing (WhatsApp **Business/Cloud API** stays, via patch 0061 in `../patches/`) |
