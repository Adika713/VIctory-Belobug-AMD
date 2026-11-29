# XCL technical analysis for VIctory-Ultimate

Source snapshot (read only): `F:\victory-sources\xcl`, branch `main`, HEAD `d8bd9a38204667f3ca7dd9eeffcc2f1c937b07b0`, remote `https://github.com/xcl-dev/xcl.git`. `git status --short --branch` showed `## main...origin/main` with no local changes. No XCL file was modified. No build, unit test, shader validation, game launch, or hardware check was run for this report; every runtime claim below is quoted from repository evidence, not reproduced here.

## 1. Architecture

XCL is a Windows 10/11 x64 compatibility layer for Xbox Series X|S GDK titles: native x64 game code plus independently written console-library HLE (`kernelx.dll`, XGameRuntime, `d3d12_xs.dll`, etc.) and a D3D12 renderer. README lines 28 and 31 state no CPU emulation, no console SDK binaries/headers, no DRM circumvention, and no bundled game data.

The design is documented in `docs/specs/2026-11-20-xcl-design.md`: loader/PE mapping, HLE API tables, shader capture/classification, RDNA2 decode/recompile, and D3D12.X translation. The live code confirms the same layout:

- Loader/launcher: `crates/xcl/src/launcher.rs` (`xcl run` preparation at line 1; canonicalisation at 148/230/239).
- HLE and D3D12.X: `crates/xcl/src/hle/`; large modules include `d3d12x/real.rs` (14,083 lines), `sparse.rs` (12,692), `pso_async.rs` (11,842), `list_x.rs` (11,003), `bind.rs` (9,415), `title_textures.rs` (6,796), `vram.rs` (5,226), `dstorage.rs` (2,946), `pso.rs` (2,725), `present.rs` (2,315), `console_list.rs` (1,299).
- Shader stack: `crates/xcl/src/gpu/recomp/` (`emit.rs` 7,030 lines; `lower.rs` 4,524) and `crates/xcl/src/gpu/dxil/` (direct DXIL bitcode/container emission).
- Assets/memory: `gpu/tiling.rs`, `gpu/uma.rs`, `gpu/bvh.rs`, `hle/bcpack/`, `hle/dstorage.rs`, `hle/xma2/`.
- Crate dependencies are modest: `crates/xcl/Cargo.toml:24-47` lists `miniz_oxide`, `retour`, `serde`, `serde_json`, `toml`, `windows-core`, and the `windows` 0.62 D3D/DXC/DXGI/media feature sets. DXC is loaded from the user's SDK (`README.md:220-227`, `THIRD_PARTY.md:21`).

README status is title-dependent, not a universal claim: Minecraft Preview and Unicorn Overlord are marked playable, Fortnite and XDefiant work, while an unnamed newer retail game is about 60% playable with ~5 fps in-world on an RTX 5090 and incomplete mesh pipelines (`README.md:43-47`). `HANDOFF.md:7-16` records the primary development environment as Windows 11, RX 9070 (RDNA4), Rust 1.96 MSVC, VS 2022, Python 3.12.

## 2. Rendering and present path

Console titles do not own a PC DXGI swapchain. XCL treats `PresentX` as command-queue slot 30: `present.rs:4-5` documents `PresentX(planeCount, planes, parameters)` and plane 0 as `{ u64 frame token; u32 resource count @8; ID3D12Resource** @0x10 }`. Implementation:

- `hle/d3d12x/present.rs:52-67`: `present_x` reads the frame token, calls `present_x_frame`, and only then calls `frame::mark_flipped`; the comment at 63-64 says the copy must be queued before reporting the flip so the title does not reuse the source too early.
- `present.rs:69-116`: plane stride `0x48`, up to 8 planes, resource list extraction, source-rect to UV conversion.
- `present.rs:118-187`: frame boundaries, 300-frame fps logging, device-removal check, plane-count change logging, capture hook, and dispatch to `present_now`.
- `present.rs:1056-1260`: compositor shader and multi-plane compositor recording; `present.rs:2330-2465` is a GPU readback test proving a transparent UI plane exposes the scene and an opaque UI plane overwrites it.
- `present.rs:1261-1386`: XCL-owned presenter state and `CreateSwapChainForHwnd`; resize drains in-flight presents first.
- `present.rs:1404-1633`: `present_now` resolves planes, keeps copy sources alive behind a fence, creates/uses the compositor, falls back to plane 0, and finally calls `IDXGISwapChain::Present`.

Frame pacing is separate from present: `hle/d3d12x/frame.rs:1-15` describes the console frame clock (slots 78-81), `SetFrameIntervalX`, `ScheduleFrameEventX`, and `WaitFrameEventX`; `frame.rs:549-561` records the flip token/origin for `GetFrameStatisticsX`. `README.md:153` summarises this as PresentX and frame pacing into an XCL window.

For black-screen/visual work, the most relevant diagnostic path is `present.rs:1705-1719` (`FrameDumpSample`, `non_dark_samples`) and `present.rs:1890-1959` (sampled BMP write/readback; default every 4th texel of every 4th row, `XCL_FRAME_DUMP_FULL=1` for every texel). `README.md:409-428` explicitly warns that `d3d12.presents` counts presentations, not visible content, and that a non-dark sample does not establish correct rendering.

Console-format command lists are replayed, not passed through blindly: `console_list.rs:853-884` (`close`) turns recorded console commands into PC commands; `list_x.rs:6295-6309` documents barrier translation including dropped unknown state bits and preserved console hint flags (commit `b3e67617`, PR #3090).

## 3. Graphics features

`README.md:148-156` gives the current feature table. The code backs the important items:

| Area | Evidence |
|---|---|
| Shader recompiler | 26,698/26,698 retail programs translated (`README.md:59,150`); RDNA2 -> HLSL -> DXIL, VS/PS/CS/mesh/GS, atomics, LDS, scratch, images, static samplers, wave ops, ray instructions. |
| Pipelines | `gpu/recomp/pso.rs:207-279` cache/identity; `hle/d3d12x/real.rs:5981/7907` compute/graphics PSO hooks; non-blocking stand-ins documented at `README.md:151`. |
| D3D12.X compute/graphics | `hle/d3d12x/real.rs:923` device init; `list_x.rs` command translation; `console_list.rs:854` replay; barriers at `list_x.rs:6297-6309`. |
| Textures | `gpu/tiling.rs:16-102` layout/cache; `240-252` swizzle offsets; `468-493` format/image layout; `535-858` mip chains. README claims 912/912 entries detiled in one retail archive (`README.md:154`). |
| Ray tracing | `gpu/bvh.rs:32-125` node layouts/builders; `297-363` traversal; `651` scene walk. Game's own XboxBvhBuilder is used (`README.md:155`). |
| Upscaling | Game's AMD FSR4 console DLL translated and run (`README.md:156`). |
| DirectStorage/assets | `hle/dstorage.rs:99-107` option bits; `137-192` BCPack refusal tracking; `260-366` unpack/fill; `944-1069` request execution; `1410-1463` queue creation. `hle/bcpack/mod.rs:1-6` says this is a port of VIctory's own `victory-formats/src/bcpack.rs`. |

UMA is the console-address-space backbone: `gpu/uma.rs:27-50` defines 64 KiB grain, ~4 GiB windows, up to 4/16 windows; `125-146` defines the arena and pool; `242-252` commits windows and reserves sparse windows plus a 64 MiB pool; `951-988` implements the arena allocator. Automatic coherent-memory sizing is at `uma.rs:1038-1155`; global access at `1172-1200`. Memory residency work is extensive: sparse planning/batches/readbacks at `hle/d3d12x/sparse.rs:1884-2390`, `2944-3008`, `5069-5286`, and `6187-6358`; reserved-texture recycling and page lifetimes at `vram.rs:733-887`, `1000-1148`, `2525-2684`, `2955-3186`; write-watch and upload selection at `title_textures.rs:1170-1191`, `1916-2213`, `2529-2630`, `3802-4040`.

## 4. Shader translation and DXIL

The older design doc is stale in two specific ways. `docs/specs/2026-11-24-direct-dxil.md:18,26,96,113-114` says GPL-2.0-only, "not used: VIctory", and `XCL_DIRECT_DXIL=1/all` opt-in. Current code and README supersede that:

- `gpu/dxil/kernel.rs:37-41`: direct translator output version is 12 and part of cache identity.
- `gpu/dxil/kernel.rs:43-65`: compute is direct by default and graphics is direct by default. `routing` maps unset or `all` to `(true, true)`, `1` to compute-only, `0` to neither. `kernel.rs:67-74` is a unit test asserting this.
- `README.md:229-232` reflects the new default; the direct translator falls back to HLSL/DXC for unsupported shaders.
- `gpu/recomp/mod.rs:1755` starts `translate`; `gpu/recomp/pso.rs:225/237/734` routes console shaders; `1234-1301` contains direct compute/graphics entry points with fallback; `gpu/recomp/dxc.rs:877` is the DXC compile entry, `1213` the disk-cache entry, and `1565` the normal cached compile wrapper.
- `gpu/recomp/pso.rs:260-279` documents/on-disk identity: bytes hash + length, stage, translation parameters, translator sources, and DXC toolchain. `gpu/dxil/kernel.rs:37-40` notes that `gpu/dxil` source changes are hashed separately (`XCL_DIRECT_DXIL_SOURCE_ID`).

Every large shader stage is therefore relevant to VIctory-Ultimate, but VIctory-Ultimate already has its own native DXIL emitter (`crates/victory-shader/src/emit/bitcode.rs`, `emit/container.rs`, `emit/mod.rs`); port the policy/cache/fallback machinery first, not a second translator.

## 5. Performance and stability work

Most recent work is about loading time, driver compile stalls, and memory residency rather than new API surface:

- `hle/d3d12x/real.rs:5319-5327`: default 256 KiB "huge" PSO threshold; huge compute goes to background, large builds take slots.
- `real.rs:5416-5461`: huge, medium (128-256 KiB), and giant (>=4 MiB) compile slot classes. `5453-5461` is AMD-specific: vendor `0x1002` compute compiles in that band are gated separately because the AMD compiler can take tens of seconds and >1 GiB each.
- `real.rs:5482-5495`: timed driver compile with console-record hash, cached-blob flag, slot gating, and stall span.
- `gpu/recomp/dxc.rs:637-839`: compile queue, `WANTED_AT_ONCE=6`, page-file/commit memory gate; `943-1064` linked-library compile with whole-program fallback; `1213-1565` cross-process single-flight disk cache including cached DXC errors.
- `shaders/pso_manifest.rs:1-14` defines a run-order manifest of first uses, driver compiles, and present milestones. `shaders/pipeline_library.rs:1-140` owns serialized native pipeline libraries; `warm_replay.rs:1-140` writes receipts only after successful replay; `pso_corpus.rs:122-131` prepares corpora with explicit thread counts.
- `present.rs:1890-1959` and `README.md:409-428` are bounded visual diagnostics intended to distinguish "presented" from "visible".
- `HANDOFF.md:1039-1063` documents non-blocking pipeline creation and stand-ins; `HANDOFF.md:932` reports an FSR4 shader compiling from 1.55 MB to 1.23 MB DXIL and 604 s to 74 s after translator changes (historical measurement, not re-run here).

## 6. Last ~100 commits (2026-11-27 to 2026-11-29)

The sampled `git log -100` is merge-heavy. Dominant themes:

1. Direct DXIL default and routing: PR #3243 / commit `ab375836` ("route every shader stage through direct DXIL by default"), plus `daae0330`, `632c699f`, `afec444f` and DXIL feature-flag fix `cad0164a` (#2476).
2. NVIDIA integration and cross-vendor correctness: PR #3203 merge `765b2c5b`, `f0e8fdd5`, `5b711248`; root-signature Xbox flag stripping `6d0c83bc` (#3244); MSAA load boundary `bba710e2` (#3159); DispatchX wave-uniformity `ad19a1c1` (#3157); wave64 split expectations `7ea525a6` (#3150); barrier hint preservation `b3e67617` (#3090).
3. Pipeline startup/preparation: #3195-#3198 (`59cd71e6`, `61fdf424`, `971f857b`, `e7aae15b`, `5b711248`), #3181/#3182 (`10d27297`), #3100 (`bb9a6b4b`); exact recipe manifests, bounded history, canonical graphics, pipeline-library migration and receipts.
4. Sparse/VRAM/texture lifetime: reserved-texture recycling `cd1c1d8d` (#2436), sparse pool/quarantine #2898/#2782, coherent auto-cap #3068, MSAA/sparse-copyback fixes #3149, and `5f284cc2` (GPU writes into CPU-changed sparse chunks).
5. DirectStorage and I/O: small-file staging reuse #2530, auto-submit disabled #1599, memory queue priority #1683.
6. Test and automation churn: many `Scripts:` commits for PR triage/testing-feed reliability (#3228, #3218, #3213 and follow-ups), plus test fixes after the NVIDIA merge.

## 7. Overlap and uniqueness versus `F:\VIctory-Ultimate`

High overlap (do not re-import wholesale): native x64 no-emulation design; D3D12 command translation; two-plane composition (`victory-gpu/src/compose.rs:1-170` versus XCL `present.rs:1056-1260`); host pipeline library (`victory-gpu/src/pipeline/library.rs:1-120` versus XCL `shaders/pipeline_library.rs:1-140`); DXIL container/bitcode emission (`victory-shader/src/emit/`); BCPack (`victory-formats/src/bcpack.rs` is the source of XCL's port); GFX10 detiling (`victory-formats/src/texture.rs:602+`); page/write watching; indirect clamp hoisting and async-submit work recorded in `F:\VIctory-Ultimate\README.md:59-92`.

XCL-unique or materially more developed: multi-title GDK HLE breadth; console command-list recording/replay (`console_list.rs:854`); explicit frame clock/statistics (`frame.rs:1-15`, `549-561`); huge/medium/giant AMD driver-compile gates (`real.rs:5416-5495`); run-order PSO manifest and corpus preparation (`shaders/pso_manifest.rs`, `pso_corpus.rs`, `warm_replay.rs`); extensive sparse residency planning and readback machinery (`sparse.rs`, `vram.rs`, `title_textures.rs`); DirectStorage/BCPack refusal statistics; console BVH node construction/walking with tests (`bvh.rs`); Artifact/final-frame diagnostics tied to non-dark sampling.

`F:\VIctory-Ultimate\README.md:14-31` records one tested machine (RX 9070 XT), 3-5 fps in-world, working menus/world textures/saves, broken in-game phone, no ray-traced indirect light, and >16 GB VRAM pressure. XCL's ~5 fps figure is a different title and GPU (`xcl/README.md:47`); it is not evidence that XCL fixes VIctory-Ultimate's frame rate or phone/RT problems.

## 8. Candidate integration patches (ranked)

These are inspection/port candidates, not applied patches. Paths and line numbers are in the XCL snapshot above.

1. **AMD driver-compile admission control and PSO telemetry** — `hle/d3d12x/real.rs:5319-5327`, `5416-5461`, `5482-5495`; `shaders/pso_manifest.rs:1-14`. Port the *policy* (separate medium/huge/giant gates, title-wanted vs ahead-of-use priority, logged driver time and console record hash) into `victory-gpu/src/pipeline/library.rs`, which already owns serialized libraries. Highest value for VIctory-Ultimate's AMD driver-compiler crash avoidance; keep adapter/vendor checks explicit.
2. **Visible-output diagnostics for the black-screen/phone failure** — `hle/d3d12x/present.rs:52-67`, `118-187`, `1056-1260`, `1336-1633`, `1705-1719`, `1890-1959`; `frame.rs:549-561`; tests at `present.rs:2218`, `2330-2465`. Port frame-dump `non_dark_samples`, plane/resource trace, copy-before-flip ordering, and compositor test to `victory-gpu/src/queue.rs:168-180,330-449` and `compose.rs`. Do not replace the working Present path.
3. **Shader/PDXIL cache identity and bounded preparation** — `gpu/recomp/pso.rs:260-279`, `726-835`, `1189-1301`; `gpu/recomp/dxc.rs:877-896`, `943-1064`, `1213-1565`; `shaders/pso_corpus.rs:122-131`, `warm_replay.rs:1-140`. VIctory already emits DXIL directly, so take identity/fallback/replay structure, not a second emitter. Useful for cold-load stalls and driver-crash isolation.
4. **Sparse/VRAM/title-texture recycling and write-watch selection** — `gpu/uma.rs:242-252`, `951-988`, `1038-1155`; `d3d12x/sparse.rs:1884-2390`, `2944-3008`, `5069-5286`, `6187-6358`; `vram.rs:733-887`, `2525-2684`, `2955-3186`; `title_textures.rs:1170-1191`, `1916-2213`, `2529-2630`, `3802-4040`. Target the 33 GB commit / 16 GB VRAM pressure; port one mechanism at a time with VRAM/CPU counters.
5. **DirectStorage request execution and BCPack refusal reporting** — `hle/dstorage.rs:99-107`, `137-192`, `260-366`, `944-1069`, `1410-1463`. VIctory already has BCPack; the transferable parts are sparse-destination validation, page mappings, queue priority/auto-submit handling, and bounded refusal statistics for texture-streaming misses.
6. **BVH node format and traversal as an oracle for broken RT passes** — `gpu/bvh.rs:32-125`, `297-363`, `651+`; `README.md:155` and `HANDOFF.md:209-278,318-328`. Compare against VIctory's ray builders; the console builder path is not proven to replace VIctory's indirect-light passes.
7. **Tiling/mip-tail edge cases** — `gpu/tiling.rs:16-102`, `240-252`, `468-493`, `535-858`; use as a cross-check against `victory-formats/src/texture.rs:602+`, especially mip tails and 3D thick modes. Low priority because detiling already exists.

## 9. Licensing and attribution

Current XCL license is **GPL-3.0-or-later** (`LICENSE:1-3`, `README.md:585-590`, `THIRD_PARTY.md:3-5`). VIctory-Ultimate is also GPL-3.0-or-later (`F:\VIctory-Ultimate\README.md:143-147`), so licenses are compatible; preserve copyright and §5(a) change notices when porting.

`THIRD_PARTY.md:9-22` records: AnyPS5 (reference only, GPL-2.0-only), FFmpeg XMA (LGPL-2.1+, ported), AMD ISA XML (MIT), Mesa addrlib swizzle tables/layout (MIT), VIctory BCPack (GPL-3.0, ported back into XCL), LLVM test data and hardware constants (Apache-2.0 WITH LLVM-exception), WinDurango (facts only, LGPL-3.0), libHttpClient (MIT specification), Rust crates, runtime Opus (not bundled), and DXC from the user's SDK (not bundled). Note the circular attribution: XCL's `hle/bcpack/` is derived from VIctory's `victory-formats/src/bcpack.rs`; do not treat a re-import as new XCL-origin work.

The direct-DXIL spec's GPL-2.0-only/"not used: VIctory" wording (`docs/specs/2026-11-24-direct-dxil.md:18,26`) is stale and contradicts the current LICENSE, THIRD_PARTY.md, and direct-DXIL code now on `main`.

## 10. Blockers and validation status

- NOT RUN: no XCL build, tests, shader validation, game launch, screenshots, or GPU timing were performed for this report by request.
- XCL's own README still calls the newer retail target not playable (~60% estimate, incomplete world/minimap, refused mesh pipelines) (`README.md:47`). Its NVIDIA numbers are not applicable to the AMD-only target.
- Stale documentation remains in `docs/specs/2026-11-24-direct-dxil.md`; cross-check code before using doc flag semantics.
- No evidence here proves XCL can fix VIctory-Ultimate's phone/black-world or ray-traced indirect-light failures; those need a scoped port and an on-machine before/after frame dump.
