# DexNom (`dexnom`) technical integration report

Analysis date: 2026-11-29
Source inspected: `F:\victory-sources\dexnom` (PortWatch id `dexnom`)
Comparison baseline: `F:\VIctory-Ultimate` at `01aadd193d57e71fb4d57810eb2fdd1bc95c950b`, branch `ultimate/native-pc`

## 1. Scope, provenance, and evidence quality

- The dexnom checkout is on `main`, HEAD `4ad869278a348826516e9c3255ff3fd5a947c7c7` / `4ad8692`, remote `https://github.com/DexNom/VIctory.git`. `git log` reported 430 commits; the clone is shallow, so older pre-shallow history was not inspected.
- This was a read-only source review. No game files, saves, caches, or proprietary assets were opened. No source was modified. No build, test, shader validation, game launch, commit, push, or PR was performed as part of this report.
- Statements below are separated into:
  - **Observed in source**: code/docs/config inspected directly, with path and line numbers.
  - **Reported in the fork**: measurements or validation claims recorded in the checked-in README/docs/BENCHMARK, not independently reproduced here.
- The tracked-file comparison used `git ls-files` in both checkouts: 154 tracked paths are common, 56 are dexnom-only, and 30 are Ultimate-only. This comparison is by path only; common files may still contain divergent content.

## 2. Project identity and tested baseline

- The fork calls itself **DexNom RayTime (AMD)** and describes itself as a community fork of Marvisak's VIctory for Windows x64, translating Xbox Series GPU work to Direct3D 12 (`README.md:1-3`).
- AMD Radeon is the primary and best-tested path; NVIDIA modes are explicitly experimental and untested (`README.md:5`, `README.md:54-68`).
- Reported test machine: AMD Radeon RX 7900 XTX 24 GB, Intel Core Ultra 9 285K, 64 GB DDR5, Windows 11 Pro x64 build 26200, Series X profile, ray tracing on, 2560×1440 render, FSR 4.1.2 Quality, 3840×2160 output (`README.md:9-17`).
- The documented manual build is `.\Initialize-FormatTables.ps1` followed by `cargo build --locked --release -p victory --features diagnostics --bins` (`README.md:36`).
- The documented FSR Quality 4K launch is:
  `victory-play.exe --rt --console series-x --local-gpu-memory --fsr-quality --sparse-textures --no-upload-ahead --capture-readbacks --rt-write-stats` (`README.md:44-48`).
- The same README says the normal launcher leaves the dynamic structure builder off (`docs/fork-ray-tracing.md:3-8`) while the FSR baseline uses `--rt`, and launcher/runtime code maps `--rt` to `VICTORY_RAY_TRACING=1` (`apps/victory/src/play_launcher.rs:54-57`, `:182-189`) with `1` selecting `master=true` and therefore `builder=true` (`crates/victory-gpu/src/pipeline/ray_tracing.rs:78-93`). This is a documentation/behavior inconsistency that should be resolved before treating the RT defaults as authoritative.

## 3. Architecture

Observed flow in `docs/architecture.md:3-22`:

- User files outside the repository feed `victory-pipeline` + `victory-game`, with `victory-formats` and `victory-shader`, producing content-addressed data under `cache_dir`.
- The game executable goes through `victory-loader` (prepare/map/bind), then native title code imports are resolved by `victory-hle`, whose D3D12.X traffic is translated by `victory-gpu` into host D3D12.
- Shaders are translated at pipeline creation from the bytes the title supplies; ahead-of-time conversion is only a cache warm-up (`docs/architecture.md:24-26`).
- Crate roles are `victory-core` (config/policy/logging), `victory-pe`, `victory-loader`, `victory-hle`, `victory-gpu`, `victory-shader`, `victory-formats`, `victory-pipeline`, `victory-game`, `apps/victory`, and `xtask` (`docs/architecture.md:28-46`).
- Import resolution order is: implemented HLE module, allowed host DLL pass-through, title-shipped DLL, then a generated stub (`docs/architecture.md:48-57`).

Config additions specific to this fork are `fidelityfx_dir` and `ray_tracing` in `Config` (`crates/victory-core/src/config.rs:14-31`); `VICTORY_RAY_TRACING` accepts `0`/`1` in config loading (`config.rs:87-91`), and `VICTORY_FIDELITYFX_DIR` / `[paths].fidelityfx_dir` resolve the provider folder (`config.rs:113-120`).

## 4. Rendering and present path

### 4.1 Present hook and swapchain

- The title's `PresentX` is implemented in `crates/victory-gpu/src/queue.rs:753-857`. It settles/orders outstanding submissions, increments the frame counter, optionally traces plane parameters, resolves the first plane's first resource into a host texture, translates its state to `COPY_SOURCE`, calls `host.present(texture, state, frame)` at `queue.rs:847`, and restores the state at `queue.rs:848`.
- Diagnostics only: `queue.rs:858+` logs a presented frame that is black after one that was not; `queue.rs:826-832` triggers target dumps on requested frames.
- `Host::present()` is in `crates/victory-gpu/src/host.rs:8067-8191`:
  - maps the source texture format through `swap_format()` (`host.rs:7611-7619`) and refuses unsupported formats (`host.rs:8073-8077`);
  - creates or resizes a swapchain (`host.rs:8079-8115`);
  - gets the current back buffer (`host.rs:8119-8122`);
  - transitions source to `COPY_SOURCE` and backbuffer to `COPY_DEST` (`host.rs:8147-8154`);
  - performs `CopyResource(&back, texture)` (`host.rs:8155`);
  - optionally captures/probes the source texture under diagnostics (`host.rs:8156-8161`);
  - restores source and backbuffer states (`host.rs:8164-8171`), executes the copy list (`host.rs:8173-8179`), calls `IDXGISwapChain3::Present(0, DXGI_PRESENT(0))` (`host.rs:8184`), and returns a diagnostics black-frame result (`host.rs:8186-8189`).
- Swapchain creation uses the title window or a new window, `DXGI_SWAP_EFFECT_FLIP_DISCARD`, no multisampling, and `BUFFERS = 2` (`host.rs:8193-8237`, `host.rs:7621`).
- Supported present-format families are R8G8B8A8_UNORM, B8G8R8A8_UNORM, R10G10B10A2_UNORM, and R16G16B16A16_FLOAT (`host.rs:7609-7619`).

### 4.2 FSR Quality 4K baseline

- FSR presets map to AMD SDK modes Quality/Balanced/Performance as `1/2/3` and render scales `2/3`, `1/1.7`, `0.5` (`apps/victory/src/fsr_preset.rs:26-45`).
- `apps/victory/src/native_1440p.rs:85-138` verifies exact retail build hash and byte fields, patches renderer selection to renderer 7, records the SDK mode, and rewrites scale instructions. It refuses FSR 4K for non-matching builds (`native_1440p.rs:86-105`).
- `apps/victory/src/run.rs:27-63` applies ray options, reads `VICTORY_FSR_4K`, patches the prepared image, sets display mode to 3840×2160, initializes host FidelityFX, and hard-fails if the provider is not serving.
- The launcher sets `VICTORY_FSR_4K`, discovers a local `fidelityfx` folder, and optionally sets `VICTORY_FIDELITYFX_DIR` (`apps/victory/src/play_launcher.rs:204-224`).
- `crates/victory-hle/src/modules/fidelityfx.rs:1-16` states that the module serves `amd_fidelityfx_loader_xbox.dll` using the host PC FidelityFX build when a provider folder is named; otherwise the title's own DLLs run. Only upscaling is allowed; frame generation is refused.
- Provider loading binds five exports and requires a host GPU (`fidelityfx.rs:225-293`) and a reported version starting with `4.` (`fidelityfx.rs:296-340`). Backend translation replaces the console backend with the host backend (`fidelityfx.rs:342-355`).
- `fidelityfx.rs:375-456` creates/refuses contexts; `fidelityfx.rs:534-678` validates dispatch textures and sizes, translates guest resources and states, records host upscaling via `victory_gpu::external::record`, and marks the output written. The bridge itself is `crates/victory-gpu/src/external.rs:1-72`.

### 4.3 Other graphics fixes reported in the snapshot

The README reports repairs to pixel-quad edge sampling and cube mip selection, depth-only pipeline warming, descriptor slot search, static samplers across uniform branches, wave64 lane-mask recovery, integer-target blending/write masks, vertex output interpolation/signature ordering, sparse texture upload, and five recovered shadow compute pipelines (`README.md:80-93`). The benchmark records 25,742 of 25,758 shaders translated after the sampler change, all 2,191 vertex shaders validating after output fixes, and five shadow pipelines created on RX 7900 XTX (`BENCHMARK.md:49-58`, `:71`).

## 5. Graphics features: ray tracing and AMD path

### 5.1 Design: console compute + emulated node test, not DXR

- The fork states that the title does not use a ray-tracing API. Traversal is ordinary compute-shader code with a per-thread stack and loads through raw 40-bit title addresses; static world BVHs ship prebuilt; dynamic structures are rebuilt/refit by 52 compute programs from `XboxBvhBuilder.dll`; only `image_bvh_intersect_ray` and `image_bvh64_intersect_ray` are hardware node-test instructions (`docs/fork-ray-tracing.md:17-31`).
- The report explicitly says DXR mapping is not practical because the layer does not know the geometry behind structures the title never describes, and traversal lives in the title's own programs (`docs/fork-ray-tracing.md:33-37`).
- The host runs translated builder/traversal shaders and emulates the node test (`docs/fork-ray-tracing.md:33-37`). The Rust reference for node formats and instruction semantics is `crates/victory-shader/src/bvh.rs:1-65`; the emitter lowers both instruction forms in `crates/victory-shader/src/emit/intersect.rs:67-179`.
- The builder's spilled user-data table is handled in `crates/victory-shader/src/spill.rs:1-17`; the module reports that 118 of 118 measured loads in `XboxBvhBuilder.dll` landed on declared parameters.
- BVH resource tracking records every `image_bvh_intersect_ray` / `image_bvh64_intersect_ray` and its node source in `crates/victory-shader/src/resource.rs:155-157`.
- The docs report all 52 builder programs validated and created host compute pipelines on RX 7900 XTX, and 311 ray/node GPU test cases compared dword-for-dword with the Rust reference (`docs/fork-ray-tracing.md:39-55`; test harness `crates/victory-shader/src/emit/intersect_tests.rs:4`, `:499-585`).

### 5.2 Raw guest-memory directory

- `crates/victory-shader/src/emit/shader.rs:30-60` defines the ABI:
  - root SRV `t<SLOT_MEMORY>` is a directory of `MEMORY_PAGES = 1 << 21` two-dword entries, one per 64 KiB page, giving host-copy number and byte offset;
  - copy `n` is the raw UAV at view-heap slot `base + n`; slot `base` is the null view;
  - root UAV `u<SLOT_FAULTS>` records page numbers with no copy;
  - `MEMORY_FAULTS = 4096` dwords and `USER_MEMORY_BASE = 0x100`.
- Lowering computes the 40-bit address page, reads the directory, clamps the copy number to the prepared bind's count, records missing pages to the fault UAV, and forms the raw heap handle/byte offset (`crates/victory-shader/src/emit/lower.rs:2821-2895`).
- Host-side semantics are documented in `crates/victory-gpu/src/memory.rs:1-25`: per-64 KiB directory, stable slots so old command lists keep their views, a null slot for unmapped pages, and fault readback for later preparation.
- Stable one-based `u32` slot allocation is implemented at `memory.rs:254-266`; page remapping copies the directory and updates entries at `memory.rs:268-329`.
- `intersect.rs:143-179` chooses between buffer-backed and guest-memory-backed BVH nodes; the memory case calls `bvh_memory` and tracks whether the page is mapped.

### 5.3 Pass policy and safety gates

- `crates/victory-gpu/src/pipeline/ray_tracing.rs:17-72` defines `Policy`: master `0/1`, `static-bvh`, builder/activate/resolve flags, quarantine, and per-pass omission strings. `policy()` reads `VICTORY_RAY_TRACING`, legacy `VICTORY_BVH_BUILDER`, `VICTORY_ACTIVATE_RAYS`, `VICTORY_RT_RESOLVE`, and `VICTORY_BVH_QUARANTINE`, then logs the configured passes (`ray_tracing.rs:74-107`).
- `ray_tracing.rs:109-177` classifies Builder, Traversal, Activate, RayBins, and Resolve work from shader names, container contents, spilled user-data tables, and decoded BVH instructions.
- Builder safety is all-or-none: `crates/victory-gpu/src/pipeline.rs:240-259` documents that partially built stages wrote garbage bounds into title memory and crashed the title in run 98 with 14 of 35 stages translated. The builder runs only when every created builder pipeline has a host pipeline (`pipeline.rs:314-344`); one failure disables it for the run (`pipeline.rs:301-312`).
- `VICTORY_BVH_QUARANTINE=1` keeps builder stores in host copies rather than copying them back to title memory, explicitly as a first-test measure, not a usable mode (`pipeline.rs:282-293`).
- `--rt`, `--no-rt`, and `--rt-static-bvh` are parsed at `apps/victory/src/play_launcher.rs:54-59` and validated mutually exclusive at `:103-108`; launcher environment setup is at `:182-189`.
- `--no-rt` skips builder, traversal, and resolve; supported material shaders use a diffuse ambient fill (`README.md:64`; `crates/victory-shader/src/emit/mod.rs:390-407`). `--rt-static-bvh` skips dynamic rebuilds but keeps traversal and resolve; moving objects may have incomplete shadows/reflections (`README.md:66`).

### 5.4 Reported RT validation and remaining uncertainty

- Reported RX 7900 XTX evidence: by frame 1,204 one traversal shader had 6,074,512 cumulative active node visits and 848 finite in-range triangle candidates; this establishes geometry intersection but not lighting correctness (`BENCHMARK.md:3-11`).
- The same benchmark reports a write-tracking before/after comparison with all three RT stages enabled: mean frame time `3,469 ms` → `969 ms`, average FPS `0.29` → `1.03`, median `3,355 ms` → `936 ms`, p95 `4,457 ms` → `1,214 ms`, guest memory compared per frame `12,793 MB` → `2,655 MB`, and guest-memory-read wait `2,036 ms` → `95 ms` (`BENCHMARK.md:13-31`).
- Open gaps recorded in `docs/fork-ray-tracing.md:66-78`: seconds-per-frame City runs with the builder, unverified visual output of five recovered shadow compute shaders, missing guest pages returning zero/dropping stores, undocumented rounding/tie/edge behavior, and no per-pass GPU timing.
- `BENCHMARK.md:63-73` records unresolved dark objects and says ray-traced lighting remains incomplete; it also records a 64-bit node test returning hits at 2, 3, and 3 units across mirrored triangles, with an unmapped guest page producing the expected fault.

## 6. Performance and synchronization optimizations

- **Narrow write tracking / copy-back**:
  - Shadow buffers are host copies of title buffers; ranges read by submissions are refreshed, and ranges shaders write are copied back only after execution (`crates/victory-gpu/src/shadow.rs:1-16`).
  - `Shadow::copy_back_with()` compares the host copy with its pre-submission snapshot by 64 KiB piece, reads title memory only where bytes differ, merges GPU changes with concurrent title writes, and publishes through `writeback::Owners` (`shadow.rs:1979-2067`).
  - `crates/victory-gpu/src/writeback.rs:1-24` tracks fence start/publication and remaps; `writeback.rs:26-110` records disjoint changed guest intervals and decides when a newer submission needs a new snapshot.
  - Submission preparation coalesces refresh ranges and calls `watch::ask_once`, with a second settle/ask pass when flights overlap (`crates/victory-gpu/src/host.rs:5475-5493`).
  - The fork history includes `cd94d35` ("shaders mark the pages they write through views; copy-backs compare only those") and `940d32f` ("a marked page's copy-back does not save the page for its own copy") (`dexnom-last100` lines 22-23).
- **Dirty-page capture/readback coalescing**: README says GPU readback identifies changed pages and combines adjacent copy ranges (`README.md:86`); dirty-run joining is represented in `shadow.rs:296`, `:344`, and `:373-384` (`CardSpan::changed_ranges`).
- **Texture streaming**:
  - `crates/victory-gpu/src/texture/ahead.rs:1-4` uploads first uses of previously unused bindless textures on a D3D12 copy queue; ordinary submission still snapshots title memory in command order.
  - The queue is gated by `VICTORY_UPLOAD_AHEAD` (`ahead.rs:48-51`), bounded at 96 MiB total, 16 MiB per batch, and 64 batches (`ahead.rs:29-31`), and admits jobs with atomic phase transitions (`ahead.rs:66-123`).
  - A dedicated worker creates a `D3D12_COMMAND_LIST_TYPE_COPY` queue and list (`ahead.rs:375-437`), batches up to `BATCH_COUNT` jobs (`ahead.rs:508-519`), and waits/fences completion (`ahead.rs:455-493`, `:589-616`).
  - Reserved-texture mip-tail backing is gated by `VICTORY_LEVELS_ON_DEMAND` and Tiled Resources Tier 2 (`crates/victory-gpu/src/tiles.rs:1-25`).
  - README says streamed textures can upload when only middle pages are resident and overlapping notifications are merged (`README.md:84`). The tested baseline explicitly disables upload-ahead (`README.md:47`), so it is not part of the measured FSR Quality path.
- **CPU submission workers**:
  - `VICTORY_PARALLEL_PRELUDES=1` allows parallel prelude recording only for four or more unique lists (`crates/victory-gpu/src/host.rs:1063-1072`).
  - `VICTORY_FILL_WORKERS` is clamped to 1–6 and defaults to 1 (`host.rs:6962-6972`); fill execution is invoked at `host.rs:6587`, `:6597`, and `:6878`.
  - README's opt-in experiment sets `VICTORY_FILL_WORKERS=4` and `VICTORY_PARALLEL_PRELUDES=1` while retaining GPU queue/fence ordering (`README.md:97-105`).
  - Reported CPU-only benchmark: 28,279 upload reads batched 512 at a time took 11.67 ms with four workers vs 17.64 ms with one (`BENCHMARK.md:56-61`).
- **Local GPU upload heaps**: `VICTORY_LOCAL_GPU_INPUTS=1` checks `D3D12_FEATURE_D3D12_OPTIONS16::GPUUploadHeapSupported` and L1 memory preference on the adapter (`host.rs:688-696`); the launcher sets it for `--local-gpu-memory` (`play_launcher.rs:193-195`).
- **Cache versioning**: `crates/victory-gpu/src/shader_cache.rs:45-99` hashes translation source files, package version, diagnostics feature, loop/view-wave/group-sync switches, and wave-related environment variables into a BLAKE3 build key. The benchmark says the cache fingerprints 30 translation source files and that harness/test-only changes do not invalidate it while lowering/intersection changes do (`BENCHMARK.md:75`).

## 7. Unique and overlapping components

### 7.1 Overlap with `F:\VIctory-Ultimate`

- Both checkouts share the same crate-level architecture and 154 tracked paths, including the main GPU host/pipeline/queue/shader modules (`docs/architecture.md:28-46`; `git ls-files` comparison). Integration therefore needs file-level diffs, not whole-file replacement of common modules.
- Relevant common files with dexnom-specific behavior include `crates/victory-gpu/src/host.rs`, `queue.rs`, `pipeline.rs`, `shadow.rs`, `memory.rs`, `capture.rs`, `crates/victory-shader/src/emit/lower.rs`, `emit/mod.rs`, `resource.rs`, and `crates/victory-core/src/config.rs`.
- Ultimate-only paths include `crates/victory-gpu/src/{ambient.rs,compose.rs,memwait.rs,twin.rs,texpool.rs,card.rs}`, `docs/view-heap-limit.md`, `docs/wave64-on-wave32.md`, and several shader test modules. These represent an existing ambient/compose/memwait/twin stack that must be reconciled with dexnom's RT resolve and FSR path.

### 7.2 Dexnom-only paths of integration interest

The `git ls-files` comparison found 56 dexnom-only tracked paths. The most relevant groups are:

- **FSR / launcher / docs**: `apps/victory/src/fsr_preset.rs`, `apps/victory/src/native_1440p.rs`, `apps/victory/src/play_launcher.rs`, `apps/victory/src/bin/victory-play.rs`, `apps/victory/src/bin/victory-warm.rs`, `BENCHMARK.md`, `docs/fork-ray-tracing.md`, `Setup-DexNomRuntime.ps1`, `Initialize-FormatTables.ps1`, `README.upstream.md`.
- **RT policy and host bridge**: `crates/victory-gpu/src/pipeline/ray_tracing.rs`, `crates/victory-gpu/src/external.rs`, `crates/victory-hle/src/modules/fidelityfx.rs`, `crates/victory-hle/tests/fidelityfx.rs`.
- **Guest memory / writeback / streaming**: `crates/victory-gpu/src/writeback.rs`, `crates/victory-gpu/src/texture/ahead.rs`, `crates/victory-gpu/src/texture/upload.rs`, `crates/victory-gpu/src/tiles.rs`, `crates/victory-gpu/src/inplace.rs`, `crates/victory-gpu/src/texback.rs`, `crates/victory-gpu/src/material_demand.rs`, `crates/victory-gpu/src/resource/small.rs`, and `crates/victory-gpu/src/memory/{deferred_readback_tests.rs,producer_tests.rs,raw_store_probe.rs,ray_probe.rs,tiled_write_probe.rs}`.
- **Shader translator RT support**: `crates/victory-shader/src/bvh.rs`, `crates/victory-shader/src/spill.rs`, `crates/victory-shader/src/emit/intersect.rs`, `crates/victory-shader/src/emit/intersect_tests.rs`, `crates/victory-shader/src/emit/guest_address.rs`, plus new bitcode/helper-lane/wave64/rect/typed-view/own-bits/packed-mask test modules.
- **Other**: `crates/victory-gpu/src/debug_hud.rs`, `crates/victory-game/src/{cityhash.rs,pipelines.rs,shaderpack.rs,sgd5/database.rs}`, `crates/victory-loader/src/console_insn*.rs`, and `.github/workflows/screen.yml`.

## 8. Dependencies, toolchain, and build policy

- Workspace resolver 3, edition 2024, minimum Rust 1.88, license GPL-3.0-or-later (`Cargo.toml:1-12`).
- Internal crates are the workspace members listed at `Cargo.toml:14-24`.
- External dependencies include `anyhow 1.0.104`, `thiserror 2.0.21`, `clap 4.6.9`, `tracing 0.1.44`, `tracing-subscriber 0.3.23`, `serde 1.0.229`, `toml 1.2.2`, `object 0.41.0`, `windows-sys 0.61.2`, `windows 0.62.2`, `windows-core 0.62.2`, `blake3 1.8.7`, `memchr 2.8.3`, `zlib-rs 0.6.8`, `walkdir 2.5.1`, `tempfile 3.27.0`, and `opus-pure 0.2.4` (`Cargo.toml:26-45`).
- Workspace lints deny `unsafe_op_in_unsafe_fn` and `unused_must_use`; several Clippy lints are allowed for translator/GPU code (`Cargo.toml:47-60`).
- Toolchain is pinned to Rust `1.98.1`, target `x86_64-pc-windows-msvc`, components `rustfmt` and `clippy`, profile `minimal` (`rust-toolchain.toml:1-5`).
- The source-only asset policy forbids game assets, executable content, derived dumps, and screenshots in the repository (`docs/asset-policy.md:1-24`). It permits own code, hashes, build identities, chosen hook offsets, signatures, interoperability constants, and synthetic tests (`docs/asset-policy.md:17-24`).
- BCPack format tables are a separately supplied local build dependency generated by `Initialize-FormatTables.ps1`; dexnom omits the binary from the archive (`docs/asset-policy.md:26-33`, `README.md:116-118`). The tracked-file comparison showed the binary is present in Ultimate but absent in dexnom.

## 9. Commit history highlights (last 100 commits observed)

The newest commit is `4ad8692` (2026-11-27, "Revise README header and project description") and `8114ff7` (2026-11-26, "Update README title with community link") (`dexnom-last100` lines 1-2).

Fork-specific commits on 2026-11-25 include:

- Publication/identity/policy: `ab34a8b` "Publish the FSR Quality baseline as DexNom RayTime", `e0ce365` "Update project name to include 'AMD'", `f08fee5` "Document RayTime contribution priorities in the README", `64bd58f` "Document experimental NVIDIA test modes", `570a941` "Publish DexNom Runtime Radeon sources with upstream credits and build instructions", `42b6565` "Enforce the source-only policy for every path on the public branch", `ef8f4f1` "Build and install DexNom Runtime from the source ZIP with Windows Setup", `8c7937a` "Verify setup dependencies with the built-in .NET SHA-256 implementation", `fa007d1` "Correct Windows setup and attribution link separators" (lines 3-6, 16-21).
- RT and memory work: `bc3cd4b` "Restore ray structure building and track guest shader writes precisely", `8cca4d2` "Document experimental RT launch and measured City frame times", `921d8d3` "Repair pixel quad sampling, grow ray buffer views, and recover sparse textures", `b8ff22e` "Export the tested Radeon renderer for the optional RT preview", `4775e8a` "Isolate the material readback test from concurrent frame advancement", `2e01ab4` "Keep cached test textures within their reserved guest memory", `5f4c3df` "Improve City texture streaming and recover Radeon shadow pipelines", `cd94d35` and `940d32f` on page write marking/copy-back (`dexnom-last100` lines 7-14, 22-23).
- Shader/pipeline work: `ddb7332` "Restore 40 shader variants and repair integer-target blending", `76749ce` "Recover voxel visibility shader when a wave64 mask is restored from scalar copies", `ccfb029` and `42363ab` skipping hardware-only shader checks without a GPU (`lines 15, 17, 24-25`).
- `ab34a8b`'s stat record shows the breadth of the baseline publication: README/setup changes plus `apps/victory/src/{fsr_preset.rs,native_1440p.rs,play_launcher.rs,run.rs,main.rs,translate.rs}`, `crates/victory-core/src/config.rs`, and many GPU modules including `descriptor/host.rs` (`dexnom-ab34a8b.txt:1-18`).

The rest of the observed top 100 are mostly merge commits dated 2026-11-25 from upstream contributors. Relevant themes include device-removed reason, shader f16/interpolation/readfirstlane fixes, shadow busy-title writes, waterfall device requirement, flat offset, swapchain retry throttling, DXBC MD5 table, bitcode dead-phi folding, initial pipeline creation, RDNA2 quad mask, static sampler compare, lane bit wave ops, descriptor cursor range, linear MSAA rejection, detile copy runs, XMA write wrap, XMA rotations, private data release, dstorage late page lists, indirect budget/skip-clamp, texture staging OOB/committed guard, capture output directory, policy path resolution, DRED breadcrumbs, sign literals, connected pad keys, save blob sync, and pipeline-library atomic write race (`dexnom-last100` lines 26-100).

## 10. Limitations and blockers

- **No independent runtime evidence**: all gameplay, GPU, WARP, DXIL, and pipeline results cited here are from the checked-in docs. This analysis did not run them.
- **Lighting correctness remains open**: the docs explicitly say traversal intersects geometry but lighting/bounces and affected shadow-shader output still need validation (`docs/fork-ray-tracing.md:3-8`, `:66-78`; `BENCHMARK.md:3-11`, `:63-73`).
- **Missing mappings lose data**: a title page without a host copy reads zero and drops stores (`docs/fork-ray-tracing.md:73-74`; `lower.rs:2821-2826`). The fault UAV records page numbers, but current source-level evidence does not show a synchronous recovery path for the same dispatch.
- **Directory capacity risk**: the benchmark says City can exhaust the page directory's 1,023 backing-copy slots and that missing mappings can return zero or lose writes (`BENCHMARK.md:32-33`). Source uses stable one-based `u32` slots (`memory.rs:254-266`) and the README claims the directory can grow beyond 1,023 buffers (`README.md:83`); this needs validation against the host view-heap limit and the tested scene.
- **Node-test behavior partly assumed**: rounding, same-distance box ordering, and exact edge rays are not publicly documented (`docs/fork-ray-tracing.md:75-77`).
- **No per-pass GPU timing**: docs state individual GPU passes have not been timed separately (`docs/fork-ray-tracing.md:78`).
- **Provider/license dependency**: FSR 4K requires a separately supplied PC FidelityFX provider; the repository refuses to run that path without one (`README.md:40-42`; `run.rs:59-63`). BCPack tables are also separately supplied and omitted (`docs/asset-policy.md:26-33`).
- **Build-specific patching**: FSR 4K image patching validates exact retail bytes and refuses other builds (`native_1440p.rs:85-129`).
- **NVIDIA/Intel status**: NVIDIA options are documented as untested; no evidence in this checkout supports Intel testing (`README.md:5`, `:54-68`).
- **RT default documentation conflict**: docs say the normal launcher leaves the builder off (`docs/fork-ray-tracing.md:8`), while `--rt` code and policy turn it on (`play_launcher.rs:54-57`, `:182-189`; `ray_tracing.rs:78-93`; `README.md:47`). Resolve before deriving defaults from docs.
- **Shallow history**: only the shallow clone's 430 commits were available; older commit context was not inspected.

## 11. Concrete candidate patches for integration into Ultimate

These are candidate work items derived from the evidence, not claims that integration is complete or that any patch fixes a specific runtime symptom. Each should be ported incrementally with tests and a hardware validation plan.

1. **Port RT pass policy behind explicit defaults**
   - Targets: `crates/victory-gpu/src/pipeline/ray_tracing.rs:17-107` (Policy/env), `:109-177` (classification); `crates/victory-gpu/src/pipeline.rs:240-349` (all-or-none builder/quarantine); `crates/victory-shader/src/emit/mod.rs:390-407` (ambient fallback); `apps/victory/src/play_launcher.rs:54-59`, `:103-108`, `:182-189`.
   - Action: add `0`/`1`/`static-bvh` pass selection and legacy flags, keep the default conservative, preserve the builder all-or-none invariant, and reconcile the docs/code default conflict using `docs/fork-ray-tracing.md:3-8`, `README.md:54-68`, and `ray_tracing.rs:78-93`.
   - Validation: unit tests for policy parsing/omission/classification; pipeline creation with all builder programs before enabling builder dispatch; no-RT ambient regression against Ultimate's `crates/victory-gpu/src/ambient.rs`.

2. **Port raw guest-memory directory and fault reporting**
   - Targets: `crates/victory-shader/src/emit/shader.rs:30-60`; `crates/victory-shader/src/emit/lower.rs:2821-2895`; `crates/victory-gpu/src/memory.rs:1-25`, `:254-329`, `:486-?`; `crates/victory-shader/src/resource.rs:155-157`.
   - Action: integrate the two-dword directory ABI, null slot, stable copy slots, and fault UAV. Add explicit host logic to drain faults and prepare pages before later frames; address the `1,023` slot/capacity limitation reported at `BENCHMARK.md:32-33`.
   - Validation: tests for remapped pages, stale command-list slot stability, unmapped reads/writes, and view-heap capacity; reproduce the ray-probe tests in `crates/victory-gpu/src/memory/{ray_probe.rs,raw_store_probe.rs,tiled_write_probe.rs}`.

3. **Port BVH node-test emulation and regressions**
   - Targets: `crates/victory-shader/src/bvh.rs:1-65`; `crates/victory-shader/src/emit/intersect.rs:67-179`; `crates/victory-shader/src/emit/intersect_tests.rs:4`, `:279-451`, `:499-585`; `docs/fork-ray-tracing.md:51-55`, `:75-77`; `BENCHMARK.md:73`.
   - Action: bring over the Rust reference, emitter lowering, and GPU/WARP differential test suite; extend cases for same-distance boxes and exact edge rays because those are documented as assumptions.
   - Validation: dword-for-dword reference comparison, WARP/hardware runs, and the reflected-ray traversal case recorded at `BENCHMARK.md:73`.

4. **Port precise buffer write tracking/copy-back**
   - Targets: `crates/victory-gpu/src/shadow.rs:1-16`, `:296`, `:344`, `:373-384`, `:1804-1809`, `:1979-2067`; `crates/victory-gpu/src/writeback.rs:1-110`; `crates/victory-gpu/src/host.rs:5475-5493`; `README.md:74`; `BENCHMARK.md:13-33`.
   - Action: replace broad write declarations with page/byte-range tracking, preserve concurrent-title-write merging, and add remap ownership checks before publishing stale snapshots.
   - Validation: replay the City before/after measurement conditions in `BENCHMARK.md:13-31`, plus unit tests for remaps, overlapping flights, and marked-page copy-back behavior corresponding to commits `cd94d35` and `940d32f`.

5. **Port host FidelityFX/FSR 4K path feature-gated**
   - Targets: `crates/victory-hle/src/modules/fidelityfx.rs:1-16`, `:225-340`, `:342-373`, `:375-456`, `:534-678`; `crates/victory-gpu/src/external.rs:1-72`; `apps/victory/src/run.rs:27-63`; `apps/victory/src/native_1440p.rs:85-138`; `apps/victory/src/fsr_preset.rs:26-45`; `apps/victory/src/play_launcher.rs:204-224`.
   - Action: gate the bridge and image patch behind an explicit FSR option; keep provider discovery/version checks and the frame-generation refusal; ensure Ultimate's present/compose path is reconciled with host-side upscaling before enabling.
   - Validation: unit tests for export binding/state mapping, refusal paths with no provider or non-4.x version, exact-build patch guards, and a visible-output FXR/capture comparison on the available Radeon card. Do not commit the provider DLL or patched game bytes.

6. **Port asynchronous texture copy-ahead conservatively**
   - Targets: `crates/victory-gpu/src/texture/ahead.rs:1-31`, `:48-123`, `:375-437`, `:455-519`, `:589-616`; `crates/victory-gpu/src/tiles.rs:1-25`; `apps/victory/src/play_launcher.rs:75-81`, `:221-229`, `:226-235`.
   - Action: keep `VICTORY_UPLOAD_AHEAD=0` by default, port the phase state machine and bounded copy queue, and add cancellation handling for descriptors discovered after publication. Reconcile with Ultimate's `compose.rs`/`texpool.rs` behavior.
   - Validation: fence-ordering tests, staged fingerprint changes, committed-guard failure tests, and a streaming comparison using the same camera/scene. Note the dexnom tested baseline disables this path (`README.md:47`).

7. **Port optional CPU submission workers**
   - Targets: `crates/victory-gpu/src/host.rs:1063-1072`, `:6587`, `:6597`, `:6878`, `:6962-6972`; `README.md:97-105`; `BENCHMARK.md:56-61`.
   - Action: add opt-in `VICTORY_FILL_WORKERS` and `VICTORY_PARALLEL_PRELUDES`, retaining the existing final GPU queue/fence/transition order.
   - Validation: the WARP interdependent-list/readback regression described at `BENCHMARK.md:61`, plus same-scene median/p95 frame-time comparisons.

8. **Port black-frame/present diagnostics into the Ultimate present path**
   - Targets: `crates/victory-gpu/src/queue.rs:753-857`, `:858+`; `crates/victory-gpu/src/host.rs:8067-8191`, `:8193-8237`, `:7609-7621`; `crates/victory-gpu/src/capture.rs` black-frame probe/capture support (`capture.rs:698`, `:782-783`, `:1111`).
   - Action: carry over the diagnostics-only black-frame blink log, plane tracing, source-texture probe, format refusal messages, and swapchain resize log. This is diagnostic support, not by itself a render-path fix.
   - Validation: a controlled present of a known non-black texture, a known black texture, a format change, and a resize; correlate logs with capture output.

## 12. License and attribution

- Source license is GPL-3.0-or-later (`Cargo.toml:7-12`; `README.md:116-118`; `LICENSE:1-6`).
- README credits Marvisak and VIctory contributors, ZSlayerHQ and victory-world contributors (including triippywhale and asdaasdsaddf), XCL contributors, and AMD's FSR SDK (`README.md:107-114`).
- The FidelityFX module states the SDK API is MIT-licensed and that only the host PC upscaler is used when supplied by the user (`crates/victory-hle/src/modules/fidelityfx.rs:1-16`).
- BCPack format tables are treated as separately supplied data outside the GPL source; dexnom's public archive omits them (`README.md:116-118`; `docs/asset-policy.md:26-33`).
- Any integration should preserve these attributions and must not import game assets, executable bytes, shader dumps, saves, caches, provider DLLs, or generated private data.
