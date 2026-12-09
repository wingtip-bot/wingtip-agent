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

A second load test (Dec 9) then showed the residual ~24% CPU/turn gap is **not** recoverable from
what is left here: 1.0 adopted the per-turn optimizations upstream itself. Confirmed **superseded
by 1.0** (dead — do not re-port): **0024** (1.0 has `row_dict`), **0025** (1.0 has `_lineage_row`),
**0034/0037** (1.0 caches config by a path→(mtime,size,ino) stat signature), **0035** (1.0 has
`_TOOL_DEFS_CACHE_MAX`). With `row_dict` already fast, **0047** (routing-column read) buys little.
So ~1.24× base is 1.0's intrinsic per-turn floor for our patch set. What remains worth a look is only
the per-load/rare tail, and the WhatsApp Web/Baileys bridge (not offered under multiplexing).

## How to bring one back

1. Check whether 1.0 already does it (why it stopped applying). If so, drop it and note it in `../PATCHES.md`.
2. Otherwise re-port onto a clone of upstream at the commit in `UPSTREAM`, re-measure the gain against `hermes-wingtip:dev`, move it into `../patches/` with its number kept, and re-run the isolation gate.

## What's parked

| Patch(es) | Area |
| --- | --- |
| 0007–0010 | launch-home check, profile `.env`/config reads, managed-terminal/ruamel caches |
| 0024, 0025 | row→dict / compression-lineage — **superseded by 1.0** (`row_dict`, `_lineage_row`) |
| 0029 | hook-output-spill settings (file removed in 1.0 — check redundancy) |
| 0034, 0037 | config-signature revalidation window — **superseded by 1.0**'s stat-signature config cache |
| 0035 | tool-definitions memo cap — **superseded by 1.0** (`_TOOL_DEFS_CACHE_MAX`) |
| 0036 | left-core migration fingerprint (migration file gone in 1.0 — likely redundant) |
| 0040 | bundled platform-manifest scan |
| 0046 | delegation-ledger idle passes (files moved in 1.0) |
| 0047 | session routing-column reads — low yield now (`row_dict` already fast) |
| 0049 | in-tree plugin-catalog scan |
| 0056, 0057 | MCP content-type preflight, lazy MCP register-from-cache (MCP refactored in 1.0) |
| 0041, 0054, 0055 | WhatsApp **Web (Baileys)** bridge — not offered under multiplexing (WhatsApp **Business/Cloud API** stays, via patch 0061 in `../patches/`) |
