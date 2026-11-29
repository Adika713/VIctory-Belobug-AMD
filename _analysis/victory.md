# VIctory (Marvisak / PortWatch `marvis`) technical analysis

Scope: static analysis only of `F:\victory-sources\victory`. No game was launched, no source was modified, and no personal/game files were read. Evidence is from `README.md`, `docs/`, `Cargo.toml`, the last 100 commits, and source files under `crates/` and `apps/`. Absolute paths below are rooted at `F:\victory-sources\victory` unless noted.

## Snapshot and evidence basis

- Remote: `https://github.com/Marvisak/VIctory.git`; branch `main`, clean worktree (`git status --short --branch` -> `## main...origin/main`).
- HEAD: `63bcca43c6a00a758510398fa43096ce7e4f7df0` (`63bcca4 update readme`).
- Repository is shallow: `git rev-parse --is-shallow-repository` -> `true`; `c6e9500` is a grafted boundary, not a meaningful single patch. Commit-history conclusions are limited to the visible 100 commits.
- Runtime status is self-reported in `README.md:11-55`: boots, menus, intro video, world load, cutscene, and prologue work, but the world runs at about 1 fps on the only tested machine (`README.md:31`: Windows 11, AMD RX 6700 XT 12 GB).

## Architecture

- Flow (`docs/architecture.md:3-22`): user files -> `victory-pipeline`/`victory-game` -> cache; title executable -> `victory-loader` -> native x86-64 title code -> `victory-hle` -> D3D12.X -> `victory-gpu` -> host D3D12; shaders pass through `victory-shader` and the same cache.
- Ahead-of-time translation is only a warm-up: the same cache key is used at runtime (`docs/architecture.md:24-31`). `--pipelines` rebuilds host pipelines from the title's shader-pack creation streams.
- Crates (`docs/architecture.md:35-48`): `victory-core` (config/policy/logging), `victory-pe`, `victory-loader`, `victory-hle`, `victory-gpu`, `victory-shader`, `victory-formats`, `victory-pipeline`, `victory-game`, `apps/victory`, `xtask`, and a fixture title. `docs/architecture.md:50-51` explicitly says everything except `victory-game` is platform-level.
- Import resolution (`docs/architecture.md:53-72`): HLE implementation first, then allowed host DLL, then title-provided DLL export, then a named stub; storage, TLS, crash reporting, and offline service objects are described in `docs/architecture.md:74-87`.
- Shader pipeline (`docs/architecture.md:89-107`): native program -> SSA IR -> structurization -> range analysis -> resource/descriptor tracing -> DXIL; `victory translate` reports failures without running the title.
- D3D12.X interception premise (`crates/victory-gpu/src/lib.rs:1-17`): title-inlined command packets are forced through method calls by zeroing list limits; title GPU addresses are CPU addresses because console memory is unified.

## Rendering / present path

- Device surface: one static console device (`crates/victory-gpu/src/device.rs:96-169`), interface version `0x0002_0004`, feature level `12_2`, with an `ID3D12Device11` `NEWER` layout switch at `device.rs:153-165`.
- Draw preparation (`crates/victory-gpu/src/draw.rs:1-9`, `draw.rs:526-569`): each draw brings the host list to the title's pipeline, root signature/user data, host buffers, descriptors, and resource states. Depth bounds are forwarded at `draw.rs:511-524` with a one-time warning when the host list does not support them.
- Queue work and waits (`crates/victory-gpu/src/queue.rs:375-417`): signals/wait values are held behind fences and memory mappings until prior work can run; present pumps held work at `queue.rs:489-492`.
- PresentX plane struct (`crates/victory-gpu/src/queue.rs:347-356`) is a 0x48-byte record with token, count, and resource pointer. `queue::present` (`queue.rs:482-585`) maps each plane's first resource to a host texture, transitions it to `COPY_SOURCE`, calls `host.present(&sources, frame)`, and restores resource states.
- Diagnostics in present: frame/draw/count logging (`queue.rs:498-524`), optional frame capture/target dumps (`queue.rs:526-532`), and black-frame-after-non-black reporting with resource, state, draw count, and recent levels (`queue.rs:586-618`).
- Host format mapping (`crates/victory-gpu/src/host.rs:2766-2779`): swap-chain formats are chosen from the presented texture's DXGI family; `BUFFERS = 2` and `MAX_PLANES = 8`.
- Single-plane present (`host.rs:3288-3339`): barriers to `COPY_SOURCE`, backbuffer `PRESENT -> COPY_DEST`, `CopyResource`, optional readback/probe, state restore.
- Multi-plane present (`host.rs:3340-3469`, `host.rs:3480`): creates SRVs for up to 8 planes, renders fullscreen triangles with an opaque PSO for plane 0 and alpha-blend PSO for later planes, then presents. The built-in compositor (`host.rs:2781-2969`) uses HLSL `vs_5_1`/`ps_5_1`, a static linear sampler, and separate opaque/overlay PSOs; the comment at `host.rs:2781-2783` cites the Series S 1080p scene + 4K UI case.
- Swap chain (`host.rs:3492-3536`): `CreateDXGIFactory2` + `CreateSwapChainForHwnd`, `DXGI_SWAP_EFFECT_FLIP_DISCARD`, two buffers, title window if present or a created window otherwise.
- Frame-rate/copy diagnostics (`host.rs:3015-3160`) report fps, CPU/GPU ms, copy/texture MB, copy-back, draws, dropped pipelines, indirect count, root-view slots, texture/heap stats, and optional VRAM/commit metrics. Caption updates use a helper thread so presentation does not wait on the title window thread (`host.rs:3155-3160`).

## Graphics features

- D3D12.X emulation covers devices, resources, heaps, lists, queues, fences, descriptors, root signatures, pipelines, frame pacing, and command signatures (`crates/victory-gpu/src/lib.rs:9-17`, `lib.rs:19-68`). Windows-only host work is `cfg(windows)`.
- Shader translation emits SM 6.6 DXIL containers (`crates/victory-shader/src/emit/mod.rs:1-5`). Bindless access uses SM 6.6 `ResourceDescriptorHeap[]` / `SamplerDescriptorHeap[]` with directly indexed root flags (`emit/mod.rs:7-21`). Root CBVs/SRVs/UAVs, vertex fetch, heap views, view-address tables, write marks, and title-memory page tables are documented at `emit/mod.rs:30-169`.
- Mesh shaders are emitted as `ms_6_6` with the console's lane group size, triangle-only primitive output, and `DispatchMesh(x,1,1)` (`emit/mod.rs:187-196`).
- Some compute shaders require 64-lane waves because cross-lane operations declare the console wave size (`emit/mod.rs:3-5`; `README.md:52`).
- RDNA2/GFX10-facing device queries: RDNA2-like `OPTIONS` (`device.rs:244-263`), shader model capped at 6.6 for the AMD upscaler (`device.rs:329-334`), lane counts derived from compute units (`device.rs:336-343`), native 16-bit operations (`device.rs:345-348`).
- Ray tracing: `image_bvh*_intersect_ray` is emulated per ray/node from AMD GPURT/Mesa RADV descriptions (`crates/victory-shader/src/emit/lower/bvh.rs:1-47`) and only for a restricted descriptor flag set (`crates/victory-shader/src/resource.rs:1340-1363`). This does not build the title's ray-tracing structures; `README.md:51` says those are never built, so ray-traced shadows/indirect light are absent.
- Depth/UAV conflict is handled with writable "twin" color textures and copy-based synchronization (`crates/victory-gpu/src/twin.rs:1-20`).
- Indirect arguments are clamped by a runtime compute shader before execution, with per-list budgets, to avoid driver resets from garbage records (`crates/victory-gpu/src/indirect.rs:1-17`).
- Texture formats/layouts: console RDNA2 tiling, mips, and detiling are in `crates/victory-formats/src/texture.rs:1-17`; the GPU-side upload path is `crates/victory-gpu/src/texture.rs:1-19` and `texture.rs:779-824`. Known shortcuts: no XOR-mode addressing, no compression metadata planes, no metadata-plane upload (`victory-formats/src/texture.rs:532,757,808`; `victory-gpu/src/texture.rs:13-19`).
- HDR is deliberately disabled: `crates/victory-hle/src/modules/display.rs:60-67` returns mode 2 and logs SDR presentation. `README.md:51` also lists real queries, HDR, and scaling as missing; `README.md:127-132` says `VICTORY_WINDOW_MAX` only scales the displayed image, not console render resolution or swap-chain buffers.
- FidelityFX: `crates/victory-hle/src/modules/fidelityfx.rs:1-16` serves `amd_fidelityfx_loader_xbox.dll` with a user-supplied PC upscaler DLL; `fidelityfx.rs:177-218` loads it with restricted search flags and five exports; `fidelityfx.rs:256-287` translates backend/resource state; `fidelityfx.rs:385-452` maps title lists/resources to host ones and refuses non-upscale effects. `README.md:115-121` documents the `VICTORY_FIDELITYFX_DIR` workflow and the title-DLL fallback.

## Performance optimizations

- Resource/state costs: host header notes every submission is waited for, so CPU and GPU do not overlap (`crates/victory-gpu/src/host.rs:1-5`).
- Up-front work: shader cache is content-keyed, atomic, and remembers failures (`crates/victory-gpu/src/shader_cache.rs:1-16`); `victory translate --cache --pipelines` is documented at `README.md:97-109` (about 1.3 GB shader cache and about 27,000 host pipelines in the documented run).
- Pipeline creation is moved off title threads: `crates/victory-gpu/src/pipeline/make.rs:1-19` cites >1,200 new pipelines in the first world frame and a >30 s watchdog failure when made on title threads. Workers are half the logical processors clamped to 2-8, with a 500 ms per-frame wait budget and drops past it (`pipeline/make.rs:236-330`).
- Pipeline library is adapter/driver-tagged, keyed by host description, and saved atomically (`crates/victory-gpu/src/pipeline/library.rs:1-33`, `library.rs:304-370`). The AMD-specific note at `library.rs:22-33` reports about 140 bytes/pipeline and that serialized loads once pinned eight workers to one core for minutes; loads now avoid the save lock.
- Title memory: per-64 KiB page table below 2^40 maps computed addresses to raw SRV/UAV pairs in host copies (`crates/victory-gpu/src/memory.rs:1-34`). Shaders mark written pages; copies go back after submission. Commit `cfc2344` pooled dirty bitmaps and wrote page tables directly.
- Shadow copies: persistent host buffers, dirty-page refresh, declared GPU write ranges, and marked-page writeback (`crates/victory-gpu/src/shadow.rs:1-17`, `shadow.rs:297-364`). `shadow.rs:315-321` explains merged writeback segments avoid copying most of the world's 174 MB heap repeatedly; commit `4106550` improved that merge.
- Bindless residency: heap-indexed views are mirrored as title writes occur, and heap-referenced buffer ranges/textures are updated before submission (`crates/victory-gpu/src/bindless.rs:1-10`, `bindless.rs:190-220`).
- Texture batching: staging is one per texture memory (`texture.rs:779-824`); commits `8a3d975`, `ab2e2b2`, `56f75f8`, and `ea81289` added large upload buffers, multi-at-a-time creation, work outside heap locks, and one barrier batch for uploads.
- Descriptor heaps are sized for the title plus dynamic slots, with a portable cap/fallback for hosts whose view heap limit is lower (`crates/victory-gpu/src/descriptor/host.rs:145-170`). This is defensive for non-AMD hosts; AMD is the documented test path.
- Shader IR optimization: commit `b9c8a8b` builds per-instruction read/write lists once.
- Diagnostic switches (`README.md:184-219`) include D3D12 debug layer/GBV/DRED, WARP fallback, capture/target dumps, shader loop limits, GPU timing, and pipeline/shader logs. `README.md:221-239` describes crash logs and WARP verification.

## Unique vs overlapping components

No second fork or merge base was available in this checkout, so "unique" below means components that are specifically AMD/console-aware and worth carrying into an AMD-focused build; it is not a proven diff against another repository.

| Class | Components | Evidence / carry-over judgment |
|---|---|---|
| Platform-level overlap | `victory-core`, `victory-pe`, `victory-loader`, `victory-hle`, `victory-gpu`, `victory-pipeline`, `apps/victory`, `xtask` | `docs/architecture.md:35-51` marks all but `victory-game` platform-level. These are the natural base of a unified native PC build. |
| AMD/RDNA2-specific value | GFX10 opcode tables, GFX10 shader lowering, addrlib-derived texture layouts, RDNA2-like device queries, wave64 handling, BVH intersection emulation, FidelityFX bridge | `crates/victory-shader/src/gfx10/opcodes.rs:1-2`; `emit/lower/bvh.rs:1-47`; `crates/victory-formats/src/texture.rs:1-17`; `device.rs:244-263,329-348`; `emit/mod.rs:3-5`; `fidelityfx.rs:1-16,177-218,256-287,385-452`. Highest-value AMD-specific material. |
| Presentation/graphics infrastructure | PresentX plane handling, multi-plane compositor, swap chain, depth twins, bindless views, title-memory page tables, shadow copies, texture upload, indirect clamping, depth bounds | `queue.rs:347-356,482-585`; `host.rs:2766-2780,2781-2969,3288-3536`; `twin.rs:1-20`; `bindless.rs:1-10`; `memory.rs:1-34`; `shadow.rs:1-17`; `indirect.rs:1-17`; `draw.rs:511-524`. Mostly reusable, but tightly tied to the D3D12.X model. |
| Title-specific | `crates/victory-game`: known build hash/startup archive, SGD5, shader pack, pipeline-state reconstruction | `crates/victory-game/src/lib.rs:1-27`, `sgd5.rs:1-17`, `shaderpack.rs:1-20`, `pipelines.rs:1-16`. Keep isolated behind the crate boundary unless the unified build targets the same Series 1.0.2.1 build. |
| Data/license exception | `bcpack-tables.bin` | `docs/asset-policy.md:26-35`: about 78 KB of BCPack constants; repo license does not cover them. Do not copy without resolving licensing. |

## Dependencies and toolchain

- Workspace: resolver 3, edition 2024, `rust-version = 1.88`, GPL-3.0-or-later (`Cargo.toml:1-12`). Pinned CI/local toolchain is Rust `1.98.1`, target `x86_64-pc-windows-msvc`, components `rustfmt`/`clippy` (`rust-toolchain.toml:1-5`).
- Nine internal crates (`Cargo.toml:14-24`); external deps include `anyhow`, `thiserror`, `clap`, `tracing`, `serde`, `toml`, `object`, `windows-sys 0.61.2`, `windows 0.62.2`, `windows-core`, `blake3`, `miniz_oxide`, `walkdir`, `tempfile`, and `opus-pure 0.2.4` (`Cargo.toml:26-44`).
- Lints deny `unsafe_op_in_unsafe_fn` and `unused_must_use`; Clippy `all` warns and `undocumented_unsafe_blocks` warns (`Cargo.toml:46-52`).
- Release profile keeps line tables; `diag` inherits release and adds diagnostics (`Cargo.toml:59-66`, `README.md:184-190`). Dev builds optimize dependencies to 2 (`Cargo.toml:54-57`).
- Build/requirements: Windows 10/11 x64, AVX2 CPU, D3D12 GPU with SM 6.6 and mesh shaders for the world (`README.md:56-66`). Short `CARGO_TARGET_DIR` is required because long paths break `blake3`'s `ml64` (`README.md:68-74`).
- Shader tests need a current x64 `dxil.dll` for SM 6.6 validation; the validator is test/offline-only (`README.md:166-182`). `victory-shader/Cargo.toml:14-18` exposes `host` and `diagnostics` features.

## Limitations and blockers

- Evidence-only: no `cargo build`, `cargo test`, shader validation, game launch, GPU capture, or visual check was performed here. No test result is claimed as passed.
- Performance is the stated blocker: about 0.9-1.0 s/frame in the world/cutscene on RX 6700 XT (`README.md:13-25`, `51`).
- Rendering gaps: no title-built ray-tracing structures, no ray-traced shadows/indirect light, no local-light shadow mask, no render-target metadata planes, no real queries/HDR/scaling (`README.md:25,51,53`).
- Shader gaps: under 300 of 24,387 world programs untranslated, 195 merged geometry stages plus under 100 others outstanding; some compute programs need 64-lane waves; draws of untranslated shaders are dropped (`README.md:51-52`, `pipeline/make.rs:10-13`).
- Stability: earlier real-GPU world entry hung and reset the driver; latest runs did not reproduce it but it is not ruled out (`README.md:33-38`). WARP works but is too slow to reach the world (`README.md:37-38,214`).
- Resource footprint: about 33 GB Windows commit and about 10 GB VRAM for a world run on a 32 GB machine (`README.md:76-80`).
- Other subsystem gaps: reverb silent and Opus unverified (`README.md:49`), speech silent and dialog/untested live (`README.md:45`), trigger rumble missing (`README.md:48`).
- History is shallow; earlier provenance and pre-boundary fixes cannot be assessed from this checkout.

## Commit-history highlights (visible last 100)

- Presentation: `0736f8b` "GPU: composite multiple PresentX planes (Series S UI)" (`host.rs`, `queue.rs`; 699 insertions); `842b0cb` "GPU: the depth bounds test reaches the host" (`draw.rs`, `host.rs`, `list.rs`, `pipeline*`, new depth-bounds test).
- GPU correctness/synchronization: `9cc37c5` list waits on memory values and queues hold work; `315cea1` barriers start from actual resource states; `5312628` released view heap takes its page table; `781e846` armed write ranges by page runs; `136e39d` unguardable alias pages stay changed.
- Performance: `cfc2344` pooled dirty bitmaps/direct page-table writes; `4106550` faster shadow writeback merging; `b9c8a8b` one-time IR read/write lists; `8a3d975` large upload-buffer staging; `ab2e2b2`, `56f75f8`, `ea81289` texture creation/upload/barrier batching; `555c112` pipeline-library loads no longer wait on saves.
- AMD/shader correctness: `cc7ec2a` 64-bit integer compares on dwords (AMD ordering note); `b51011a` inactive-lane EXEC for DPP16/DPP8/ds_swizzle; `0665a0e` wave64 `ds_bpermute_b32` in 32-lane halves; `f3578e3`, `c4ee3d2`, `704d25e` f16/double/denormal behavior; `94c1ead` mip filtering parity; `eabb6b8` LDS bounds; `77fd819` cube-map denormals; `ea488a9` typed UAV format rejection.
- Diagnostics/tooling: `b04964c` retained pipeline drop reasons; `57f13cf` skip host pipeline creation by shader hash; `deb05ab` APU allocation failures; `a7560bf` single-record crash reports; `5ae8ed8` short build paths; `834d643` config exits nonzero on asset-policy violations; `321a4bc` pipeline-library save allocation failure waits instead of aborting.
- Boundary caveat: `c6e9500` appears as the shallow grafted root and its `git show` contains the entire initial tree; treat it as the visible repository boundary, not as a single optimization patch.

## Concrete preserve list for an AMD-focused native PC build

Priority P0 = carry as a unit with tests; P1 = carry after the P0 path is stable.

| Priority | Patch/files (current path:line) | Why |
|---|---|---|
| P0 | `crates/victory-shader/src/gfx10/opcodes.rs:1-2`; `crates/victory-shader/src/emit/mod.rs:1-5,7-47,122-169,187-196`; `crates/victory-shader/src/emit/lower/bvh.rs:1-47`; `crates/victory-shader/src/resource.rs:1340-1363` | GFX10/RDNA2 instruction semantics, SM 6.6 DXIL binding contract, wave64, mesh/triangle behavior, and restricted BVH emulation. This is the AMD-specific core. |
| P0 | `crates/victory-formats/src/texture.rs:1-17` plus `crates/victory-gpu/src/texture.rs:1-19,779-824` | addrlib-derived console texture layout and detiling/upload path. Preserve with the documented XOR/metadata-plane limitations explicit. |
| P0 | `crates/victory-gpu/src/device.rs:96-169,244-263,302-348` | Console device identity, feature level, RDNA2-like options, shader-model cap, lane counts, native 16-bit reporting. |
| P0 | `crates/victory-gpu/src/queue.rs:347-356,482-585`; `crates/victory-gpu/src/host.rs:2766-2780,2781-2969,3288-3536` | PresentX plane handling, single/multi-plane present, Series S UI compositor, swap chain. This is the actual visible-output path. |
| P0 | `crates/victory-gpu/src/draw.rs:1-9,511-569`; `crates/victory-gpu/src/bindless.rs:1-10,190-220`; `crates/victory-gpu/src/descriptor/host.rs:145-170` | Draw state application, heap-indexed views, root views, portable heap cap. Preserve the draw/heap contract with the shader emitter. |
| P0 | `crates/victory-gpu/src/memory.rs:1-34`; `crates/victory-gpu/src/shadow.rs:1-17,297-364`; `crates/victory-gpu/src/twin.rs:1-20` | Unified-memory emulation: computed-address page table, dirty-page shadow copies, writeback, and depth/UAV twins. |
| P0 | `crates/victory-gpu/src/pipeline.rs:1-16`; `pipeline/make.rs:1-19,236-330`; `pipeline/library.rs:1-33,304-370`; `shader_cache.rs:1-16`; `README.md:97-109` | Lazy host pipelines, worker creation with budget/drops, disk cache, adapter-tagged library. Required for first-frame stability and repeat runs. |
| P1 | `crates/victory-gpu/src/indirect.rs:1-17`; `crates/victory-gpu/src/queue.rs:375-417`; `crates/victory-gpu/src/host.rs:1-5` | Indirect clamping/budgets and held-work/fence semantics; preserve the known "no CPU/GPU overlap" limitation rather than hiding it. |
| P1 | `crates/victory-hle/src/modules/fidelityfx.rs:1-16,177-218,256-287,385-452`; `victory.example.toml:17-20` | PC AMD FidelityFX upscaler bridge for Series S mode; only upscaling is supported. |
| P1 | `crates/victory-gpu/src/host.rs:3015-3160`; `crates/victory-gpu/src/queue.rs:586-618`; `README.md:184-219` | Bounded frame/copy/memory metrics, black-frame detection, capture/DRED/WARP/timing switches. Keep diagnostics out of release by feature flags. |
| P1 | `docs/architecture.md:35-51`; `crates/victory-game/src/lib.rs:1-27`; `crates/victory-game/src/sgd5.rs:1-17`; `shaderpack.rs:1-20`; `pipelines.rs:1-16` | Preserve the platform/title crate boundary; isolate GTA VI build identities and formats so a unified build can support more titles. |

Relevant commits to cherry-pick or use as review context, in dependency order: `c6e9500` boundary only, `b9c8a8b`, `cfc2344`, `8a3d975`, `ab2e2b2`, `56f75f8`, `ea81289`, `4106550`, `315cea1`, `9cc37c5`, `0736f8b`, `842b0cb`. The commit-touched file lists were checked with `git show --stat`; no patches were applied.

## License and attribution

- Repository license is GPL-3.0-or-later (`Cargo.toml:7-12`, `README.md:241-243`, `LICENSE`).
- `crates/victory-formats/src/bcpack-tables.bin` is an explicit exception: about 78 KB of BCPack constants, repository license does not cover them, and only this exception is accepted (`docs/asset-policy.md:26-35`). Treat as a blocker for relicensing/redistribution.
- GFX10 opcode names are generated from Mesa `src/amd/compiler/aco_opcodes.py`, tag `mesa-22.3.0`, with Valve's MIT notice in `crates/victory-shader/src/gfx10/opcodes.rs:1-20`.
- Texture layouts follow AMD addrlib in Mesa (`crates/victory-formats/src/texture.rs:10-19`); preserve its AMD copyright notice.
- BVH emulation cites AMD's RDNA2 ISA guide, AMD GPURT, and Mesa RADV (`crates/victory-shader/src/emit/lower/bvh.rs:1-8`).
- FidelityFX API is identified as MIT SDK code (`crates/victory-hle/src/modules/fidelityfx.rs:7`). The PC DLL is user-supplied, not shipped.
- XMA decoding follows FFmpeg `wmaprodec.c` (LGPL-2.1-or-later, used under GPL-3.0-or-later) at `crates/victory-formats/src/xma.rs:10-12`. `opus-pure` is noted as BSD-3-Clause at `Cargo.toml:43-44`.
- Derived data and user files are kept outside the repository (`victory.example.toml:1-4`, `docs/asset-policy.md:37-41`); no game assets were inspected here.
