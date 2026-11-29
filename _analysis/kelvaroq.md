# Kelvaroq technical analysis

## Scope and evidence

- Subject: `F:\victory-sources\kelvaroq`, PortWatch id `kelvaroq`.
- Checkout: `main...origin/main`, HEAD `6fdf85a`, remote `https://github.com/stellarr-studio/kelvaroq.git`; working tree clean at inspection time.
- Repository history: 58 commits total (2026-11-25 to 2026-11-29), so the requested "last ~100 commits" covers the entire history.
- This report is static analysis only. No game was launched, no source was modified, no build/test was run, and no personal/game files were accessed.
- Line references below are to the checked-out files. For `native/patches/*.patch`, "patch Lnn" means the line inside the patch file; `diff --git` hunk headers give the intended target file.

## Executive summary

Kelvaroq is a Windows x64 Xbox Series X|S compatibility runtime written in Rust on Direct3D 12. Its native engine is not maintained as a normal source tree: `scripts/build_native.py` fetches victory-fork at pinned revision `f85101b6095e8cf3cecf8f0647cc7f5428daa177`, applies 65 ordered patches from `native/patches/`, copies in the separate `native/kelvaroq-render` crate, builds `kelvaroq-engine.exe`, and records a receipt in `build.json` (`README.md:11`; `documentation.md:3-5`; `scripts/build_native.py:16-25,41-70,73-109,149-195,251-281`).

The public build is far from the 30 fps goal: about 10 rendered fps typical / 7-8 fps in heavy prologue scenes at 3840×2160 on an RTX 5080; heavy-frame median 108.5 ms, p95 261.5 ms (`README.md:74-100`). Kelvaroq's largest measured public gains came from GPU-side mesh launch amplification and 64-thread card hashing, in-process copies, per-reservation write-watch queries, and bounded async present. A newer direct/unified memory layer is described as functional but still in testing and is not in the public engine (`README.md:32-68`).

For an AMD-focused unified native PC build, the highest-value candidates are the instrumentation patches (`0000`, `0001`, `0006`, `0042`, `0064`) and the already-measured public performance set (`0002`, `0004`, `0012`-`0016`, `0037`-`0041`, `0044`-`0048`), each ported behind its existing flags and re-measured on the target Radeon. AMD-specific experiments (`0052` wave64 pairing, `0056` BVH/DXR work, `0039` ReBAR/CPU-visible VRAM) need dedicated validation; `0063` UMA has large claimed payoff but is explicitly not public-ready.

## Architecture

### Top-level layout

| Area | Evidence | Role |
| --- | --- | --- |
| `src/` | `CONTRIBUTING.md:5-22` | Rust CLI (`inspect`, `boot`, `play`, `gpu`), native-engine launch, D3D12 probes, desktop windows, launcher, save history, shader preload, monitor, x64 SIMD/reference helpers. |
| `src/launcher/`, `src/bin/kelvaroq-launcher.rs` | `README.md:164-186`; `RELEASE_NOTES.md:3-17` | .NET Framework 4.8 WPF workspace: game selection, hardware profiles, settings, snapshots, updates, preload UI, monitor. |
| `research/` | `CONTRIBUTING.md:15-22`; `README.md:220,240-248` | Unicorn-based CPU reference engine and shader-reference checks; not the production renderer. |
| `native/patches/` | `documentation.md:3-5`; `scripts/build_native.py:80-103` | 65 ordered patches (`0000` through `0064`) against pinned victory-fork. |
| `native/kelvaroq-render/` | `native/kelvaroq-render/src/lib.rs:1-12`; `documentation.md:281-290` | Hardware-independent rendering helpers and tests: frame pacing, texture residency, heap/dirty-range allocators, compare-slot lifetime, texel-row plans, shadow-byte diffing, upload pooling, shared-memory monitor protocol. |

### Native build and receipt

- `scripts/build_native.py:21-25` pins `UPSTREAM`, `REVISION`, `PLATFORM=x86_64-pc-windows-msvc`, and output `kelvaroq-engine.exe`.
- Patches are globbed and sorted by filename, hashed, and applied with `git apply --index --binary` (`scripts/build_native.py:80-102`).
- The render crate is installed into `crates/kelvaroq-render`, staged, and its version is synchronized into the fetched `Cargo.lock` (`scripts/build_native.py:41-70`).
- The Rust channel is read from the fetched fork's `rust-toolchain.toml` and must be a pinned numeric release (`scripts/build_native.py:149-154`); the Kelvaroq root itself has no `rust-toolchain.toml`.
- Build flags remap local paths out of the PE, set `SOURCE_DATE_EPOCH`, and build `-p victory --bin victory` with `--locked --release --target x86_64-pc-windows-msvc` (`scripts/build_native.py:157-188`).
- `build.json` records upstream, revision, patched tree, render-crate tree, every patch SHA-256, Rust channel, platform, profile, and binary hashes (`scripts/build_native.py:259-280`).
- Documented build prerequisites: stable Rust x64 MSVC, Visual Studio Build Tools/Windows SDK, 64-bit Python 3.11+, .NET Framework 4.8 for the WPF workspace (`README.md:206-220`; `RELEASE_NOTES.md:23-25`).

### Runtime shape

- CLI commands are documented at `README.md:222-238`: `inspect`, `boot`, `play`, `gpu`; `play` uses the native engine beside the CLI and defaults to the Series X profile, with `--console series-s` available.
- The launcher reads the executable declared in `MicrosoftGame.config`, supports drag-and-drop, and can choose a declared executable in a subfolder (`README.md:148-166`).
- Hardware detection reports adapter/driver/VRAM, CPU/RAM/Windows build, D3D12 feature level 12.0, Shader Model 6.6, mesh shaders, resource binding tier 3, root signature 1.1, wave widths, enhanced barriers, and GPU upload heap/CPU-visible VRAM (`README.md:188-204`).
- Automatic memory profiles set `VICTORY_TEXTURE_STAGE_MB` 64/128/192, `VICTORY_CARD_BUFFERS_MB` 256/512/1024, and `VICTORY_QUEUE2_LANDING_MB` 32/64/96 based on VRAM/RAM; `VICTORY_WIDE_THREADS` is half the physical core count, clamped to 1-12 (`README.md:192-204`).
- The game is not included: `README.md:13-14,294-298` states no game files, code, assets, keys, or download links are distributed.

## Rendering and present path

- The Series X profile presents to a 3840×2160 surface and fits the window to the desktop; intermediate passes may use other resolutions (`README.md:162`). The documented test desktop is 3440×1440 at 144 Hz, so Windows scales the 4K present surface (`documentation.md:264-268`).
- The instrumented present hook is `0006-frame-workload.patch`: around `swap_chain.Present(0, DXGI_PRESENT(0))` it calls `kelvaroq_render::pacing::start_present()` and records successful returns, status, and elapsed time (`0006-frame-workload.patch:5-13`).
- `pacing.rs` measures intervals between successful DXGI Present returns in 30-sample windows; `KELVAROQ_FRAME_TIMINGS=1` enables frame timings, `KELVAROQ_WORKLOAD=1` enables workload records (`native/kelvaroq-render/src/pacing.rs:1-25`). A 30-interval nearest-rank p95 is the second-longest interval (`pacing.rs:1-4,10`).
- Workload counters are gathered without draining upstream checkpoints: pending draw/dispatch counts, present number, drawn/dispatched host totals, and mesh/pixel shader hashes (`0006-frame-workload.patch:14-51,55-100`).
- Async present (`0046`, `0048`) lets the title record the next frame while the submit worker prepares the current one, at most two frames ahead. Patch `0048` makes it default-on and disables it with `VICTORY_ASYNC_PRESENT=0`; it reports title time in Present falling to 0.1 ms/frame, heavy-frame median 115.5→108.5 ms, p95 568→262 ms, and 1,022→1,648 heavy frames (`0048-async-present-default.patch:9-26`; `documentation.md:153-159`). Frame waits are relayed through private events after readbacks and bottom-of-pipe writes (`0046-async-present-frame-waits.patch:5-35`).
- Present/resource lifetime invariants are explicitly handled: `0046` notes that only the texture and closed lists are retained, and a title reusing their storage must wait for its fence (`0048:11-14`). `0045` removes write-watch queries over already-guarded view memory (`0045-watch-reservation.patch:1-80`).
- The monitor protocol is a named shared-memory ring: magic `KELVSTAT`, version 1, 512 slots, 64 u64 fields, header carries field names/order, `ABSENT=u64::MAX` marks missing values (`native/kelvaroq-render/src/stats_ring.rs:1-21`). `0064-monitor.patch` wires counters into `monitor.rs`, draw/host/queue/shadow/pipeline modules (`0064-monitor.patch:1-746`).

## Graphics and performance features

### Features visible in code/docs

- **Native D3D12/WINUI path**: Windows-only dependencies include Direct3D12, DXGI, Direct2D, DirectWrite, DWM, GDI, WinHttp, registry, threading, and UI input (`Cargo.toml:30-63`).
- **Texture residency**: one `QueryWriteWatch`-style probe per 64 KiB block, batched 256 addresses at a time; test evidence reports 256 resident blocks 104.3 µs→6.57 µs and 25% absent blocks 238.6 µs→120.6 µs (`native/kelvaroq-render/src/residency.rs:1-30`; `documentation.md:287-288`).
- **Texture upload/row planning**: row plans group contiguous tiled/linear element runs; documented refresh comparisons report an RGBA8 1021×5 eight-layer six-mip case at 181 µs→35 µs and a BC 513×257 case at 136 µs→107 µs (`native/kelvaroq-render/src/texel_rows.rs:1-48`; `documentation.md:289-290`).
- **Staging/heap reuse**: quarter-octave size classes from 64 KiB and bounded pools (`native/kelvaroq-render/src/upload_pool.rs:1-30`), plus first-fit aligned heap ranges with merge-on-release (`heap_ranges.rs:1-42`).
- **Invalidation/range tracking**: bounded dirty-range merge (`dirty_ranges.rs:1-35`) and compare-slot recycling after fence/readback completion (`compare_slots.rs:1-45`).
- **Mesh launch and wide hash**: `0041` adds an amplification stage before translated mesh shaders that reads the title's indirect record, clamps to 65,535 groups, charges a 2^27 work budget, and launches mesh groups without a compute pass/full wait between draws (`0041-mesh-launch-wide-hash.patch:315-393`). Card compare hashing reads a 64 KiB piece with 64 threads; default-on, disabled by `VICTORY_CARD_HASH_WIDE=0` (`0041:106-113,197-202`). Mesh launch is default-on, disabled by `VICTORY_MESH_LAUNCH=0` (`0041:402-403,463`).
- **Direct constants / ReBAR / async submission**: `0038` reads table constants from the GPU copy in queue order (`0038-direct-constants.patch:15,35`); `0039` places CPU-written read-only buffers/windows in `GPU_UPLOAD` with a default 2048 MiB budget (`0039-rebar-copies.patch:169,194`); `0040` makes async submission default-on while preserving synchronous fallback (`0040-async-submit-defaults.patch:10-25`). The documented diagnosis was ~214 ms/frame of submit-thread waiting and ~3.3 GB of read-only windows crossing PCIe (`documentation.md:62-78`).
- **In-process copy / write-watch grouping**: `0044` uses `rep movsb` for direct host reads ≥256 bytes with a VEH fallback for source faults (`0044-copy-plain.patch:11-16,94,130`); `0045` groups `GetWriteWatch` queries per reservation/submission (`0045-watch-reservation.patch:272-276`).
- **Wave64 handling**: `0033`/`0047` translate provably-zero wave64 masks into divergent-branch halves (`0033-empty-wave-mask.patch:15`; `0047-signature-order-lane-masks.patch:433`). `0052-wave64.patch` adds paired compute translation for guest wave64 programs on 32-lane hosts; it is off by default via `VICTORY_WAVE64_PAIRED=1` (`0052:656-658`).
- **Pipeline/shader work**: `0026` and `0059` add early pipeline warm lists/precompilation; `0050` adds pipeline stand-ins; `0047` fixes DXIL signature ordering and lane-mask cases. `README.md:240-248` reports a shader-reference check with all eight sign-extension integer results and all 64 texture samples matching on the named RTX 5080.
- **Ray tracing / BVH**: `0056-raytracing.patch` changes shader emit/intersect code and adds traversal/residency tests. The README says native DXR is implemented and working in the build under test (`README.md:38,141`), but the patch's own `docs/fork-ray-tracing.md` says the dynamic builder is off by default and its output has yet to be verified end-to-end (`0056:539-542,569-627`). Treat DXR as in-test, not AMD-qualified.
- **No-draw mode**: `0061` adds `VICTORY_NO_DRAWS=1` for diagnosis only; it deliberately builds no host pipelines and draws nothing (`0061-no-draw.patch:17-30`).
- **Unified/direct memory layer**: `0063-uma.patch` adds `VICTORY_UMA`, private page reads, and a pool mode (`0063:618-633,936-944`). README claims 22 ms GPU work per open-world frame with game data in video memory, loading screens/intro at 30 fps, ~18 s→~60 ms descriptor bookkeeping on recorded gameplay, and under 8 MB copied per frame in first scenes, but explicitly says the layer is in testing and the public build stays on the old engine (`README.md:29-40,52-68`).

### Measured public-build milestones

All figures below are Kelvaroq's own reported RTX 5080 / 3840×2160 prologue measurements; they are not reproduced here.

| Stage | Heavy-frame median | p95 | Notes |
| --- | ---: | ---: | --- |
| Before port | 254.9 ms | — | `README.md:94-103`; three port runs were 215/235/255 ms. |
| 0038-0040 before 0041 | 198.3 ms | 312.4 ms | 959 heavy frames, ~78% GPU busy (`README.md:98`; `documentation.md:108-116`). |
| 0041-0042 after | 119.8 ms | 207.8 ms | 1,564 heavy frames, ~35% GPU busy (`README.md:99`; `documentation.md:108-116`). |
| 0044-0048 | 108.5 ms | 261.5 ms | 1,648 heavy frames, ~30% GPU busy (`README.md:100`). |
| 30 fps target | 33.3 ms | — | `README.md:101`. |

- External test: 36 min 46 s without crash on Ryzen 9 7950X / RTX 4090 / 32 GB DDR5 at 2560×1440, mean 10 fps, median 11 fps, steady state 10.9 fps after 10 min (`README.md:105-126`). It covered only prologue and first mission; one session cannot rule out a leak.
- 0044 in-process copy: 7-12% lower time on heaviest draws; >1 s spikes disappeared; example p50 122.6→114.1 ms at 6,000-8,000 draws (`documentation.md:128-147`).
- 0045 write watch: p50 129.2→109.5 ms (`documentation.md:153-156`).
- 0046/0048 async present: p50 115.5→108.5 ms, p95 568→262 ms (`documentation.md:156`; `0048:16-19`).

## Unique versus overlapping components

Compared with the AMD-focused checkout at `F:\VIctory-Ultimate` (branch `ultimate/native-pc`), which reports 3-5 fps in the world on an RX 9070 XT (`README.md:12-16`):

| Component | Kelvaroq | Overlap / difference in `F:\VIctory-Ultimate` |
| --- | --- | --- |
| Native engine lineage | Pinned victory-fork `f85101b` plus ordered patches (`documentation.md:3-5`). | Also a VIctory fork, but follows a different upstream line (`F:\VIctory-Ultimate\README.md:3-6`). Loader/HLE/D3D12/shader-recompiler roles are common. |
| Present surface | Series X presents at 3840×2160 (`README.md:162`); instrumented at `swap_chain.Present` (`0006:5-13`). | Similar native host present path; `crates/victory-gpu/src/host.rs:3595,3669` contains `present()` and `swap_chain.Present(0, DXGI_PRESENT(0))`. |
| Async submit | Default-on after `0040` (`0040:10-25`). | Opt-in and off by default: `VICTORY_ASYNC_SUBMIT=1` at `crates/victory-gpu/src/host.rs:63-66`; README says stable but not faster there (`README.md:67-70`). |
| Indirect clamp cost | Mesh draws moved to GPU-side amplification stage (`0041:315-393`); ~1,400 non-mesh clamped calls remain (`README.md:143`). | Hoists runs of indirect clamps into a preceding list, default 7 (`VICTORY_HOIST_CLAMPS`, `crates/victory-gpu/src/indirect.rs:342-349`; `README.md:60-63`). Different mechanisms for the same class of bottleneck. |
| Memory/page guards | Scoped texture remap, per-reservation write watch, UMA experiments (`0037`, `0045`, `0063`). | All views of a guarded physical page are guarded together to catch title writes through aliases (`README.md:74-80`). |
| Descriptor pressure | Descriptor-record sync, incremental mirror, dynamic slot pressure observed in 0041 (`0029`, `0055`; `documentation.md:121`). | Twice the dynamic descriptor slots; draws still dropped when exhausted (`README.md:54,110-112`). |
| Indirect light / ray tracing | BVH/DXR work in `0056`; README says implemented in test build; docs still mark dynamic builder unverified. | Constant ambient stand-in with day/hour tuning (`VICTORY_AMBIENT*`, `crates/victory-gpu/src/ambient.rs:14-63`; `README.md:36-45`); `VICTORY_RAYS=1` reportedly causes device removal after ~25 s (`README.md:123-127`). |
| Texture/transfer diagnostics | Separate `kelvaroq-render` crate with microbenchmark-derived helpers (`documentation.md:281-290`). | AMD-focused fixes: integer-target blending, quad reads from helper pixels, depth/stencil twins, shader/cache workarounds (`README.md:36-57,82-86`). |
| Diagnostics | `KELVAROQ_FRAME_TIMINGS`, `KELVAROQ_WORKLOAD`, `KELVSTAT` shared-memory ring, `--monitor` (`pacing.rs:1-21`; `stats_ring.rs:1-21`; `README.md:139`). | Diagnostics env vars include `VICTORY_SHADER_PATCH`, `VICTORY_SHADER_SWAP`, `VICTORY_ALWAYS_COPY`, `VICTORY_GPU_TIMING` (`README.md:88-92`). |

No exact references were found in `F:\VIctory-Ultimate\crates` for the Kelvaroq switches `VICTORY_BATCHED_RESIDENCY`, `VICTORY_CARD_HASH_WIDE`, `VICTORY_DIRECT_CONSTANTS`, `VICTORY_REBAR_COPIES_MB`, `VICTORY_COPY_PLAIN`, `VICTORY_WATCH_RESERVATION`, `VICTORY_ASYNC_PRESENT`, `VICTORY_UMA`, or `VICTORY_NO_DRAWS`; they are candidates, not already-present settings.

## Dependencies and toolchain

- Rust workspace with resolver 3, package `kelvaroq` 0.2.0, edition 2024, `rust-version = 1.88`, `publish = false`, GPL-3.0-or-later (`Cargo.toml:1-14`).
- `lib` target `kelvaroq_simd` is a `cdylib` from `src/simd.rs` (`Cargo.toml:16-19`).
- Common crates: `anyhow`, `clap` (derive), `goblin`, `roxmltree`, `serde`, `serde_json`, `sha2` (`Cargo.toml:21-28`).
- Windows crates: `windows-numerics`, `dunce`, and `windows` 0.62 with D3D12/DXGI/Direct2D/DirectWrite/DWM/GDI/WinHttp/registry/threading/UI feature sets (`Cargo.toml:30-63`).
- Native build uses the Python 3.11+ script and the fetched fork's pinned Rust channel; no root `rust-toolchain.toml` exists.
- Reference shader checks pin victory-fork commits `6f2d0571`/`4cc0429f`, combined tree `d12d72e6...`, and select an adapter by name (`scripts/check_shaders.py:12-21`).
- Runtime package includes the desktop companion (WPF/.NET Framework 4.8), Rust launcher, native engine, reference interpreter, and notices (`README.md:158-186,206-220`; `RELEASE_NOTES.md:23-27`).

## Limitations, blockers, and unresolved claims

- Public performance is 3-4× worse than the 33.3 ms target in the heavy prologue on the development GPU (`README.md:74-101`).
- Dedicated AMD hardware, RTX 5070, game throughput/textures, and stability under load are explicitly unqualified; only an integrated AMD adapter `1002:13c0` passed the 2×2 D3D12 probe alongside RTX 5080 `10de:2c02` (`documentation.md:270-279`).
- `VICTORY_WAVE64_PAIRED` defaults to zero pending physical GPU validation (`README.md:200-202`; `0052:656-658`), and README lists 64-lane compute on 32-lane GPUs as unfinished (`README.md:142`).
- About 7% of draws are dropped in the public build, mostly because ray-tracing structures were not built; DXR is claimed only for the build under test (`README.md:78,141`).
- ~1,400 clamped indirect calls per frame remain outside mesh draws (`README.md:143`); VRAM budget and missing host pipelines remain (`README.md:144`).
- The direct/UMA memory layer is in testing; public build remains on the legacy engine until stable (`README.md:40,52-56,68`). README commit `92606ea` corrected the earlier 35 ms open-world claim: those frames were loading screens; the retained claims are the 22 ms GPU floor and 30 fps loading screens.
- In the 0041/0042 A/B, the dynamic descriptor heap was full for ~30 s at one scene location; cause not established (`documentation.md:121`).
- Some reference attempts saw one-off DirectStorage read refusals; cause not isolated (`documentation.md:298`).
- In-game frame timing examples in the earlier documentation show large slow windows (e.g. median 601.2 ms in one 30-present window) and explicitly say the isolated texture microbenchmarks did not prove global FPS gains (`documentation.md:294-296`).
- No game launch, hardware run, patch application, build, or test was performed for this report, so all performance numbers are claims from repository evidence rather than independently reproduced results.

## Last ~100 commits (entire 58-commit history)

- **2026-11-25, foundation**: `0cefe70` initial verified x64 startup and D3D12 probes; `4f26dcb` portable Windows launcher with 4K display/live diagnostics; `f59a6b3` sparse guest graphics reservations and console profiles; `8c7fbd0` GFX10 shader checks on hardware; `70945ad` archive-reader block validation.
- **Native backend and docs**: `2e6b2e2`, `7884c05`, `e5ea672`, `c15fe0d`, `79afe6b`, `015e5da` document and run the native backend, Kelvaroq texture transfers/frame timing, cross-row permutations, unaligned buffer changes, staging classes/texture placement, and the port to pinned `f85101b`.
- **Patches 0000-0048**: `af4820d`, `94cdceb`, `59a2c01`, `84621e5`, `425440f`, `3ccbef0`, `af560cd`, `6a40d00`, `32c4ab4`, `7407434`, `e3b01f9`, `f68b3de` cover reduced copies/repeated state, zero wave masks, Scatter mappings, experimental profile, queue2 landing buffers, async queue waits/scoped texture remap, direct constants/ReBAR/async submit, GPU mesh launch/wide hash/window name, in-process copies, write-watch/async present/DXIL compliance, and measurements.
- **Licensing and tooling**: `5810e42` GPL-3.0-or-later with `research/` GPL-2.0-or-later; `92eccf3` shader preload screen; `393ea58` live monitor and HTML report; `f3c070c` merges patches `0049-0064`, all off by default except preload and monitor.
- **Launcher/productization**: `2f7c98d` launcher v2 workspace/save history/i18n; `f35b0a4` v0.2.0 workspace, update checks, engine rename; `0a3c30d` automatic hardware detection/profiles.
- **Memory/DXR claims**: `1270c42` translate-once results; `0024c18` DXR implementation claim; `e062a82`, `40cdd0f`, `92606ea` README updates for memory layer, GPU floor, and corrected figures.
- **Validation/outreach**: `9f8d1b9`, `0a37326`, `f8501ed`, `132217b` document the 36-minute external session, Moon AI/ranking; `05ea636` issue template; `259b6e9` org move; `6bbbd81` no-game-files policy; `d5b8eac`/`8a4a9d7` Fluxer links; `6fdf85a` final merge.
- Authorship totals in these 58 commits: 56 by "Stellarr Studio", 2 merge commits by "Fabien MARIE".

## Candidate patches/files for a unified AMD-focused native PC build

These are port candidates selected from repository evidence, not claims that they will reproduce on Radeon hardware. Each should be applied behind its existing flag, one group at a time, with a baseline on the concrete AMD adapter.

### Tier 1 - instrumentation and reproducibility (port first)

| Patch | Target paths from patch headers | Key evidence | Use |
| --- | --- | --- | --- |
| `0000-render-crate.patch` | `Cargo.lock` L1; `crates/victory-gpu/Cargo.toml` L24 | `scripts/build_native.py:41-70` installs `native/kelvaroq-render` at `crates/kelvaroq-render`. | Prerequisite for all Kelvaroq render helpers. |
| `0001-frame-pacing.patch` | `crates/victory-gpu/src/frame.rs` L1; `host.rs` L25 | `pacing.rs:1-25` defines `KELVAROQ_FRAME_TIMINGS` / `KELVAROQ_WORKLOAD`. | Establish AMD baseline before perf changes. |
| `0006-frame-workload.patch` | `host.rs` L5; `list.rs` L14; `pipeline.rs` L32; `queue.rs` L55 | Present timing hook at `0006:5-13`; workload queue/bind at `0006:55-100`. | Attribute frame time to present vs host work. |
| `0042-clamp-merge-counters.patch` | `host.rs` L1; `indirect.rs` L29; `shadow.rs` L88 | `documentation.md:124-126`; `README.md:143`. | Count remaining clamped indirect calls by type for triage. |
| `0064-monitor.patch` | `copystat.rs` L1, `draw.rs` L27, `frame_wait.rs` L50, `host.rs` L114, `lib.rs` L209, `list.rs` L222, `monitor.rs` L273, `pipeline.rs` L705, `pipeline/make.rs` L717, `shadow.rs` L731, `watch.rs` L746 | `stats_ring.rs:1-21`; default `VICTORY_STATS_SHM` diagnostics-gated at `0064:294`. | Optional live/reproducible telemetry; adapt field set to unified build. |

### Tier 2 - highest-evidence public performance set

| Patch group | Target paths / patch lines | Evidence | Integration notes |
| --- | --- | --- | --- |
| `0041-mesh-launch-wide-hash.patch` (+ `0042`) | `draw.rs` L1, `host.rs` L93, `indirect.rs` L283, new `launch.hlsl` L315, `launch.rs` L394, `launch_code.rs` L562, `lib.rs` L855, `pipeline/host.rs` L867, shader emit files L1331-1359; defaults at `0041:402-403,463,197-202` | Median 198.3→119.8 ms, p95 312.4→207.8 ms, GPU busy 78%→35% (`documentation.md:108-120`). | Largest measured gain. Behavior change: amplification groups may run out of list order; list total budget remains (`documentation.md:101`). Requires mesh-shader/DXC support and pipeline validation on AMD. |
| `0044-copy-plain.patch`, `0045-watch-reservation.patch` | `host.rs` L1/L1, `plaincopy.rs` L83/L40, `watch.rs` L511/L214, `lib.rs` L70, `watch/submission_tests.rs` L737; defaults `0044:94,130`, `0045:272-276` | 7-12% on heaviest frames, spikes >1 s gone (`documentation.md:128-147`); p50 129.2→109.5 ms (`documentation.md:153-156`). | Keep `VICTORY_COPY_PLAIN=0` / `VICTORY_WATCH_RESERVATION=0` fallbacks for A/B. VEH fallback must be checked on AMD drivers. |
| `0046-async-present-frame-waits.patch`, `0048-async-present-default.patch` | `fence.rs` L1, `frame_wait.rs` L53, `host.rs` L267, `lib.rs` L776, `queue.rs` L789; `0048 queue.rs` L1; default `0048:9-26` | Title Present time 0.1 ms, median 115.5→108.5 ms, p95 568→262 ms (`0048:16-19`). | Highest lifetime risk: retained textures/lists, fence publication, readback/copyback ordering. Keep frames-ahead at 2 and `VICTORY_ASYNC_PRESENT=0` fallback. |
| `0038-direct-constants.patch`, `0039-rebar-copies.patch`, `0040-async-submit-defaults.patch` | `draw.rs` L1, `host.rs` L80/L1, `shadow.rs` L113, `queue.rs` L1, `queue2.rs` L29; defaults `0038:15,35`, `0039:169,194`, `0040:10-25` | Diagnosis/defaults at `documentation.md:62-78`; 0038-0040 are in the public applied set (`README.md:97`). | `0039` depends on CPU-visible VRAM/ReBAR and DXGI budget; validate AMD Smart Access Memory behavior separately. `0040` differs from unified build's current off-by-default async submit. |
| `0002-texture-residency.patch`, `0004-remap-lock.patch`, `0012-staging-pool.patch`, `0013-submission-refresh.patch`, `0014-texture-no-wait.patch`, `0015-texture-stage-budget.patch`, `0016-pipeline-wait.patch`, `0037-texture-remap-ranges.patch` | `draw.rs`, `texture.rs`, `host.rs`, `inplace.rs`, `shadow.rs`, `watch.rs`, `watch/scoped.rs`, `lib.rs`, `pipeline/make.rs`, `victory-hle/src/modules/xmem.rs`; headers at `0002:1,22`, `0004:1`, `0012:1,60`, `0013:1,306,335,355,378`, `0014:1`, `0015:1`, `0016:1,14`, `0037:1,14,263,424,554` | Defaults/knobs at `documentation.md:7-16,41`; microbenchmarks at `documentation.md:287-290`. | Mostly default-on in Kelvaroq candidate; port as texture/copy correctness plus CPU-cost group. Validate invalidation and alias behavior with AMD-visible captures. |

### Tier 3 - AMD-relevant experiments, default off until qualified

| Patch | Target paths / patch lines | Why consider it | Caveat |
| --- | --- | --- | --- |
| `0052-wave64.patch` | `pipeline/host.rs` L1; shader `emit/bitcode.rs` L21, `bitcode/opt.rs` L33, `bitcode/paired.rs` L55, `lower.rs` L525, `emit/mod.rs` L602, `paired_tests.rs` L685, `wave64_tests.rs` L923; default `0052:656-658` | Directly addresses 64-lane guest compute on 32-lane hosts (`README.md:142,200-202`). | Off by default pending physical GPU validation; results can be wrong if forced (`documentation.md:161`). |
| `0056-raytracing.patch` | shader `emit/host.rs` L1, `emit/intersect.rs` L79, tests L246/L310, `emit/lower.rs` L502, `docs/fork-ray-tracing.md` L529; `VICTORY_BVH_RESIDENT_BOXES` default `0056:92` | Relevant to missing ~515 drops/frame and absent indirect light (`README.md:78,141`; `0056:569-627`). | README/DXRT docs disagree on maturity; dynamic builder unverified end-to-end. Target's `VICTORY_RAYS=1` has device-removal evidence. |
| `0059-preload.patch` | `Cargo.lock` L1, `apps/victory/Cargo.toml` L19, `apps/victory/src/main.rs` L34, `apps/victory/src/precompile.rs` L73, `pipeline.rs` L139, `pipeline/library.rs` L153, `pipeline/library/precompile.rs` L457, `pipeline/make.rs` L918; default `0059:479` | Precompilation is on by default in Kelvaroq launcher (`README.md:186`); unified build notes first launch builds ~2,500 pipelines and can freeze for minutes (`F:\VIctory-Ultimate\README.md:105-106`). | Needs cache-key/build identity handling to avoid stale shaders. |
| `0050-standins.patch` | `pipeline.rs` L1, `pipeline/host.rs` L17 | Addresses missing host pipelines with real replacement shaders; target reports ~380 dropped draws for missing pipelines (`F:\VIctory-Ultimate\README.md:128-131`). | Must preserve outputs including UAV writes; `documentation.md:292` states the equivalent requirement. |
| `0061-no-draw.patch` | `pipeline.rs` L1; gate `0061:17-30` | Diagnostic isolation of CPU-only cost; Kelvaroq measured 30 fps with no draws (`README.md:44`). | Not a product feature. |

### Do not enable by default without dedicated validation

- `0063-uma.patch`: new files `host/uma.rs` L247, `memory/pool.rs` L1279, `memory/pool/tests.rs` L1469; gates `VICTORY_UMA=1` / `VICTORY_UMA_POOL=1` at `0063:624,936-944`. README says the layer is in testing and not public (`README.md:40,52-68`).
- `f3c070c` explicitly says patches `0049-0064` are all cut off by default except preload and monitor. Treat `0049-xcl-fixes`, `0051-indirect`, `0053-submit`, `0054-textures`, `0055-descriptors`, `0057-relay`, `0058-insn-clean`, `0060-victory-port`, and `0062-remap` as individual experiments with their own tests, not as one batch.
- `0043-window-name.patch` changes the window title; a unified build must keep its own naming and attribution.

## License and attribution

- Root project is GPL-3.0-or-later (`Cargo.toml:12`; `LICENSE`; `README.md:285-290`); the native engine patches derive from GPL-3 VIctory/victory-fork.
- `research/` is GPL-2.0-or-later because the reference engine imports GPLv2-only Unicorn (`README.md:290`; `research/LICENSE:1-7`). Keep it separate from GPL-3-only redistribution assumptions.
- Credits: VIctory by Marvisak and contributors (GPL-3.0-or-later); victory-fork by fxceless and contributors (GPL-3.0-or-later); Unicorn (GPLv2); Kelvaroq by Stellarr Studio SAS with all code/research/docs produced using Moon AI (`README.md:275-283`).
- The Kelvaroq name and logo are explicitly excluded from the GPL: a fork/redistributed build must not use them or present itself as official (`README.md:273`).
- Windows packages include the native source as `sources/native.zip`, third-party notices, license, and `build.json` (`README.md:220,292`; `RELEASE_NOTES.md:27`).
