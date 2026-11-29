# victory-fork analysis (PortWatch `victory-gta6/hyphennn`)

Scope: read-only analysis of `F:\victory-sources\victory-fork`. No game launch, source edit, or access to personal/game files was performed. Evidence is from repository docs, `Cargo.toml`, committed source, and git history. Working tree was clean; branch `main` tracking `origin/main`; remote `https://github.com/fxceless/victory-fork.git`; HEAD `368967f` (2026-11-28).

## Snapshot and provenance

- `README.md:3-6`: current tree is based on `trustno1-coder/VIctory-NVIDIA` commit `959dcaf`; that tree replaced this fork's earlier line of work. `README.md:55-56` says earlier work remains only in history.
- Git: `5dbf5ce` is the rebase commit onto VIctory-NVIDIA. `git diff --stat 5dbf5ce..HEAD` shows only 9 surviving modified files (+694/-27); intermediate large additions were removed by `368967f` (e.g. ray guide, sampler-order, memory-budget changes).
- Therefore components below are separated into: (A) surviving delta from the rebased base, (B) inherited VIctory-NVIDIA/foxhound components, and (C) history-only experiments not in HEAD.

## Architecture

- `docs/architecture.md:3-22` describes the data/control flow: user files → `victory-pipeline`/`victory-game` (+ `victory-formats`, `victory-shader`) → cache; executable → `victory-loader` → native x86-64 title code → `victory-hle` → `victory-gpu` → host D3D12; shaders translated at pipeline creation, with AOT translation as warm-up.
- `docs/architecture.md:28-46` crate roles: `victory-core` (config/policy/logging), `victory-pe` (PE/import libs), `victory-loader` (map/bind/start/TLS/crash), `victory-hle` (console APIs + host pass-through), `victory-gpu` (D3D12.X → D3D12), `victory-shader` (console programs → DXIL), `victory-formats` (texture/tiling/BCPack/audio), `victory-pipeline` (converter + content-addressed cache), `victory-game` (title formats/hooks), `apps/victory` (CLI), `xtask` (asset policy/hooks).
- Shader path: `crates/victory-shader/src/ir.rs` (SSA + unspill/skip handling), `structure.rs` (EXEC removal), `resource.rs` (descriptor/raw-address tracing), `spill.rs` (spilled user-data table), `emit/lower.rs` and `emit/intersect.rs` (DXIL lowering, BVH instruction emulation), `emit/water_tile_slots.rs` (surviving water rewrite).
- Import policy: `docs/architecture.md:48-67` — HLE implementation wins, then allowed host DLLs, then mapped title DLLs, then named stubs; storage paths are virtualized under configured data dirs.

## Rendering / present path

- Title presents enter `crates/victory-gpu/src/queue.rs:920-953` (`extern "system" fn present`): settles/sends presents through the submission line when enabled, increments frame counter, logs draws/dispatches at power-of-two frames.
- Host presentation: `crates/victory-gpu/src/host.rs:9747-10043` (`present_planes`) chooses swap format, lazily creates/resizes the swap chain (`host.rs:9798-9827`), copies or composites the presented texture into the back buffer (`host.rs:9928-9940`), draws F1/F3 overlays (`host.rs:9974-9975`), executes the copy list (`host.rs:9997-10007`), then wraps `IDXGISwapChain3::Present` with Streamline frame-generation hooks (`host.rs:10020-10038`).
- Two-plane composition (Series S interface over scene): `crates/victory-gpu/src/compose.rs:1-32` uses a static-sampler fullscreen triangle with premultiplied alpha; `host.rs:9882-9921` records barriers and composition.
- Swap chain: `crates/victory-gpu/src/host.rs:10054-10125`; flip-discard, `BUFFERS` count, optionally Streamline factory/queue proxies for frame generation (`host.rs:10081-10107`).
- Frame pacing: `crates/victory-gpu/src/frame.rs:1-16` and `frame.rs:89-118` implement a software clock for origin/vblank/flip waits; `VICTORY_FRAME_INTERVAL_MS`/`_US` can override the title's 30 Hz interval.
- Upscaling interception: `crates/victory-hle/src/modules/fidelityfx.rs:1-18` interposes `amd_fidelityfx_loader_xbox.dll` and routes one upscale dispatch to Streamline/DLSS; `docs/dlss.md:70-135` documents inputs, constants and frame-generation tagging.
- Resolution patch: `apps/victory/src/native_1440p.rs:1-12` patches the supported Series X retail build to 2560x1440 output; `native_1440p.rs:19-75` checks `RETAIL_BUILD` hash and stock bytes before patching SDR mode, scanout reservation, temporal scale, UI viewport.

## Graphics features

- **DLSS / Frame Generation (inherited, NVIDIA-only)**: `docs/dlss.md:1-15`, `crates/victory-gpu/src/streamline.rs:89-113`, `streamline.rs:1344-1536`. Runtime-loaded external Streamline/DLSS binaries; no NVIDIA binaries in repo. Frame generation tags depth, motion vectors and HUD-less colour (`streamline.rs:1397-1423`) and supports 2-6 frames shown per rendered frame (`streamline.rs:1474-1491`). Limitations in `docs/dlss.md:275-300`.
- **Native 1440p / FidelityFX path patch**: `apps/victory/src/native_1440p.rs:1-90` and `docs/dlss.md:81-97`. Version-checked byte patches; unsupported builds are refused, not patched.
- **Title ray tracing (inherited implementation; enabled by this fork)**: docs `fork-ray-tracing.md:16-36` — title uses compute traversal, prebuilt packed console BVH nodes, a GPU builder in `XboxBvhBuilder.dll`, and two hardware node-test instructions emulated in DXIL. Implementation: `crates/victory-shader/src/bvh.rs` (CPU reference), `emit/intersect.rs:64-204` (box/triangle DXIL emission), `emit/lower.rs:3509+` (raw memory), `crates/victory-gpu/src/memory.rs:1-67` (64 KiB page directory/arenas/faults), `pipeline.rs:250-349` (builder pipeline completeness gate).
- **Water light on 32-lane hosts (surviving fork delta)**: `apps/victory/src/play.rs:70-75` enables `VICTORY_WATER_LIGHT=1` and `VICTORY_BVH_BUILDER=1`; `pipeline/make.rs:77-100` lists hashes `5dc3b25986622949`, `6f225b641c5b0708` and documents dark tiles/+15 ms on RTX 5070 when left out; translator fixes below remove the dark-tile cause.
- **Ambient/specular stand-in (inherited)**: `crates/victory-gpu/src/ambient.rs:26-44`, `docs/fork-ray-tracing.md:138-163`; default launcher request is `VICTORY_AMBIENT=0.8`, `_AIR=1.5`, `_SPECULAR=1` (`apps/victory/src/play.rs:76-79`).
- **Two-plane compose, early depth, leave-out list**: `compose.rs:1-31`; `play.rs:80-83` sets `VICTORY_EARLY_DEPTH=1` and leaves out shader hashes `02384a60fda6f2d0,731a39171b568298` (decal heap defrag/heat haze per README).
- **Diagnostics/replay/capture/timeline**: `crates/victory-gpu/src/{capture,replay,timeline,copystat}.rs`; `docs/replay.md`; diagnostics profile in `Cargo.toml:75-79`.

## Performance optimizations

- `docs/findings.md:8-46` (RX 7900 XTX, earlier base) attributes gains to narrower/wider/later CPU↔GPU coherence work: descriptor records left to draws, card-side hashing, threaded preparation, `VICTORY_THIN` list translation, joined submissions/card steps, AVX2 write compares, guarded-store filtering. These are inherited base components, not new in this fork's final delta.
- Submission line / relay: `host.rs:2551-2620` (`VICTORY_RELAY`), `host.rs:3197-3220` (`VICTORY_JOIN_PARTS`), `list/thin.rs:1-58,303-353` (`VICTORY_THIN`), `queue/behind.rs:929-937` (queued presents).
- Card-side steps: `host/card_steps.rs:1-79,261,813,908` (`VICTORY_CARD_STEPS=2` in launcher).
- Descriptor heaps: `descriptor.rs:219-250`, `descriptor/host.rs:245-261`, `heap_marks.rs:1-35` (`VICTORY_HEAP_SYNC`, `VICTORY_SPANS_QUICK`, `VICTORY_HEAP_SYNC_AT_SUBMIT`).
- Textures/copyback: `pool.rs:1-84` (`VICTORY_TEXTURE_POOL`), `host.rs:7924-7938` (`VICTORY_HEAP_SYNC_FIRST`), `shadow.rs:965-986` (`VICTORY_RELAY`), `play.rs:31-69` for the launcher's full set.
- Shader-side final delta: thread ticket/LDS initialization, loop-skip retention, unspill scalar-code range, and cache-key propagation (see candidate patch table).

## Unique vs overlapping components

### A. Surviving delta vs the rebased base (`git diff 5dbf5ce..HEAD`)

| Area | Exact path / lines | Evidence |
|---|---|---|
| Launch defaults | `apps/victory/src/play.rs:70-85` | Adds `VICTORY_WATER_LIGHT=1`, `VICTORY_BVH_BUILDER=1`, ambient/specular, early depth, leave-out list |
| Offline translation parity | `apps/victory/src/translate.rs:523-535` | Calls `emit::host_form` before failure dump/translation so CLI and runtime see same program form |
| Shader cache key | `crates/victory-gpu/src/shader_cache.rs:65-87` | Adds `VICTORY_THREAD_TICKET` to cache identity |
| Wave32 thread allocation | `crates/victory-shader/src/emit/lower.rs:369-381,1109-1202,1516-1518,1917-1919,4490-4548,5511-5650` | Ticket counter and program-owned LDS start |
| Wave-wide loop skips / added hash | `crates/victory-shader/src/emit/mod.rs:487-518,696-715` and `crates/victory-shader/src/ir.rs:781-789,873-906` | `VICTORY_WAVE_LOOP_SKIPS`, new `a10179ab...` program hash |
| Water tile append rewrite | `crates/victory-shader/src/emit/water_tile_slots.rs:1-164` (new file) | Byte rewrite of one known container; tests at lines 112-163 |
| Unspill scalar codes | `crates/victory-shader/src/ir.rs:537-550` | Allocates park codes past physical SGPR range |
| Tests | `crates/victory-shader/src/emit/wave64_tests.rs:1072-1097` | Ticket-on/off behavior |

### B. Inherited / overlapping with VIctory-NVIDIA + foxhound

Loader/HLE/GPU/shader/formats/pipeline architecture (`docs/architecture.md`), DLSS/FG (`docs/dlss.md`), ambient stand-in, title BVH path (`docs/fork-ray-tracing.md`), native 1440p patch (`apps/victory/src/native_1440p.rs`), descriptor/submission/texture optimizations above, replay/timeline diagnostics. Evidence: these files are unchanged by `5dbf5ce..HEAD`; README credits VIctory-NVIDIA and foxhound (`README.md:3-21,226-246,342-362`).

### C. History-only (not in HEAD)

- `de57b01` added `VICTORY_RAY_GUIDE` + `guide.rs`, `guide/core.rs`, `rays.rs`, `raycounts.rs`, `shading.rs`, `livery.rs`; `368967f` deleted them. `README.md:31-53` says the ray guide's first session omitted objects and was not a frame-rate gain.
- `9e90746` added `crates/victory-gpu/src/pipeline/sampler_order.rs` and pipeline/compose changes for stable static sampler order; `368967f` deleted those changes.
- `2eade68` added VRAM-budget texture-block gating in `pool.rs`/`resource.rs`/`draw.rs`/`host.rs`; `368967f` deleted it.
- Pre-rebase `5dbf5ce` history (RX 7900 XTX line) includes `bcc5421` in-place constants, `3461f52` GPU detile, `a918163`/`e3307c7`/`8a32d0b` wave64/paired water programs, `0e006f0` masked patch/mesh launch, `f9e0371` pipeline denial list. These were replaced by the VIctory-NVIDIA tree; do not assume they exist at HEAD.

## Dependencies / toolchain

- `Cargo.toml:1-12`: workspace resolver 3, edition 2024, `rust-version = 1.88`, `license = GPL-3.0-or-later`, `publish = false`.
- `Cargo.toml:14-45` internal crates plus external deps: `anyhow`, `thiserror`, `clap`, `tracing`/`tracing-subscriber`, `serde`, `toml`, `object`, `windows-sys 0.61.2`, `windows/windows-core 0.62.2`, `blake3`, `memchr`, `zlib-rs` (Zlib license, SIMD deflate), `walkdir`, `tempfile`, `opus-pure` (BSD-3-Clause).
- `rust-toolchain.toml:1-5`: pinned Rust `1.98.1`, target `x86_64-pc-windows-msvc`, components `rustfmt`, `clippy`, minimal profile.
- `.github/workflows/ci.yml:27-33`: `cargo clippy --workspace --all-targets --locked -- -D warnings` (also `--all-features`) and `cargo test --workspace --locked` on Windows; tests include xtask asset-policy check.
- `Cargo.toml:47-65`: `unsafe_op_in_unsafe_fn` and `unused_must_use` denied; several clippy lints allowed (including `undocumented_unsafe_blocks`).
- `Cargo.toml:75-79`: separate `diag` profile inheriting release plus diagnostics feature.

## Limitations / blockers (evidence-based)

- **No AMD validation of the current delta**: this repository's current measurements are NVIDIA (RTX 4070/5070, `README.md:23-29,248-262`); earlier AMD RX 7900 XTX measurements are in `docs/findings.md:1-6` and predate the rebase. No build/test/game run was performed for this analysis.
- **Ray tracing**: `README.md:264-268` says the title's own RT is slow/broken on the current base; `docs/fork-ray-tracing.md:107-136` lists overlapping dynamic structures, late size reads, lost page accesses, five untranslated shadow-mask programs, and undocumented node-test rounding/edge behavior.
- **Water**: `pipeline/make.rs:77-100` says unfixed 32-lane wave-wide water light cost ~15 ms and produced dark blocks; `water_tile_slots.rs:1-24` documents the exact observed overwrite and the xss3009 provenance. The rewrite is keyed to one container digest and FNV hash (`water_tile_slots.rs:28-34,65-68`).
- **DLSS/FG**: NVIDIA-only, external binaries under NVIDIA license; HAGS/focus requirements, VRAM overhead, HDR FG unsupported, no `slShutdown` (`docs/dlss.md:50-68,275-300`). `README.md:51-53` notes first-start shader retranslation and per-start driver pipeline compilation.
- **Version-specific patches**: `native_1440p.rs:19-34` refuses builds other than the checked hash; water rewrite is similarly program-specific.
- **Asset/legal constraint**: `docs/asset-policy.md:1-35` forbids storing game-derived files; the BCPack table exception is explicitly outside the repository license.
- **Code hygiene**: relaxed clippy allowances in `Cargo.toml:53-65`; many `shortcut:` comments indicate deliberate approximations (e.g. `queue.rs:916-919`, `frame.rs:9-10`, `pipeline.rs:257-260`).

## Commit-history highlights (last ~100 commits)

- `5dbf5ce` (2026-11-27): rebase onto VIctory-NVIDIA `959dcaf`; replaces the fork's prior tree (`git diff` ~95k insertions / ~914k deletions).
- `bd6fbce`, `52dfd12`, `a076776`, `9195780`, `3e573d2`: title RT builder/default enablement, locks/pages, README status.
- `f299fba`, `cd93552`, `8ddcf35`: water light on 32-lane cards, cheaper ray walkers, tile-slot-per-lane rewrite, wave64 tests, unspill scalar-code fix.
- `2eade68`, `9e90746`, `de57b01`, `6b3ce6c`: VRAM budget gating, stable static sampler order, NVIDIA ray guide, then README note that the guide omitted objects and did not improve frame rate.
- `368967f` (HEAD): final build; resets intermediate large additions while keeping water fixes and RT/water defaults.
- Pre-rebase highlights: `9a9091d`/`1320dfd` (builder prefix sums), `bcc5421` (in-place constants), `3461f52` (GPU detile), `0e006f0`/`3221ac4` (masked patch/mesh launch), `e4245f3` (card hashing, gather segments), multiple third-party PRs (`#1495`, `#1485`, `#1392`, `#1353`, etc.).

## Concrete candidate patches for a unified AMD-focused native PC build

All items below are **candidates**, not claims of AMD validation. For each, the exact files/lines are in current HEAD unless marked history-only.

| Priority | Candidate | Exact files / lines | Why consider it / caveat |
|---|---|---|---|
| 1 | Wave32 water tile-list append rewrite | `crates/victory-shader/src/emit/water_tile_slots.rs:1-164` (const/hash 28-34, rewrite 72-94, tests 112-163); `crates/victory-shader/src/emit/mod.rs:487-518,696-715`; `apps/victory/src/translate.rs:523-535` | Directly targets a 32-lane host and a documented dark-water overwrite; relevant to AMD wave32, but hardcoded to one title build/container and only verified by synthetic byte tests here |
| 2 | Thread ticket + program-owned LDS start for wave64-on-wave32 | `crates/victory-shader/src/emit/lower.rs:369-381,1109-1202,1516-1518,1917-1919,4490-4548,5511-5650`; `crates/victory-shader/src/emit/wave64_tests.rs:1072-1097`; `crates/victory-gpu/src/shader_cache.rs:65-87` | Generic translator correctness for console lanes spanning host waves and LDS left by earlier groups; cache key prevents stale translations when `VICTORY_THREAD_TICKET` changes |
| 3 | Keep scalar-tested loop skips in wave-wide forms | `crates/victory-shader/src/ir.rs:781-789,873-906`; `crates/victory-shader/src/emit/mod.rs:659-715` | Prevents iteration-limit/barrier blowup in water tile programs; gated by `VICTORY_WAVE_LOOP_SKIPS` and a specific shader hash |
| 4 | Unspill scalar codes beyond physical SGPR range | `crates/victory-shader/src/ir.rs:537-550` (historical commit `8ddcf35`) | Generic translator range fix; source comment notes a material resolve program parks up to 63 scalars |
| 5 | Separate launcher defaults from NVIDIA-only features | `apps/victory/src/play.rs:70-85` | Reuse RT/water/ambient defaults only after AMD validation; exclude DLSS/FG settings from an AMD build (they are NVIDIA-specific per `docs/dlss.md`) |
| 6 | History-only: stable static sampler order | Commit `9e90746`: `crates/victory-gpu/src/pipeline/sampler_order.rs`, `pipeline/{rs,host.rs,library.rs,make.rs}`, `compose.rs` | Commit says it removes per-start recompilation; deleted by HEAD, so a cherry-pick plus revalidation is required |
| 7 | History-only: ray guide / VRAM budget gating | Commits `de57b01` (`guide.rs`, `guide/core.rs`, `rays.rs`, `raycounts.rs`, `shading.rs`, `livery.rs`) and `2eade68` (`pool.rs`, `resource.rs`, `draw.rs`, `host.rs`) | Both deleted at HEAD; `6b3ce6c` records a negative visual/performance result for the guide; treat as investigation leads, not ready patches |

## License / attribution notes

- Repository license: GPL-3.0-or-later (`Cargo.toml:11`, `README.md:364-367`, `LICENSE:1-3`).
- `docs/asset-policy.md:26-35`: `crates/victory-formats/src/bcpack-tables.bin` (~78 KB) is an explicit exception; it is format data and **not covered** by the repository license.
- Credits (`README.md:342-362`, `docs/README-foxhound.md:161-182`): base from `Marvisak/VIctory`, then `readmet3xt-lab/foxhound`, then `trustno1-coder/VIctory-NVIDIA`; contributions from `fxceless`, `avatarmanz`, `codec-d/cool_fox`, `DexNom/VIctory`, `Belobug/VIctory-Belobug-AMD`, FQY55kai/ZJOU, myokex, Joshua Odom, Geckomacabre, cxy0072019-sketch and PR authors. Much code was written with Claude Code.
- `docs/dlss.md` and `crates/victory-hle/src/modules/fidelityfx.rs:16-18`: FidelityFX description layouts ported from DexNom (GPL-3.0-or-later) and based on the FidelityFX SDK API (MIT); NVIDIA Streamline/DLSS/Reflex are third-party, runtime-loaded, and not redistributed here.
- `docs/README-foxhound.md:179-180`: XCL (GPL-2.0-only) was read as a behavioral reference; no XCL code is present.
