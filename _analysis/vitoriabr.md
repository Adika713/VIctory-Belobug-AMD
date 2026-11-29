# vitoriabr (PortWatch id `vitoriabr/Uilian`) — source analysis

**Scope.** Static inspection only: README/docs, `Cargo.toml`, source modules, `git log`. No game was run, no source was modified, no build/test was executed. All performance/visual numbers below are **self-/repository-reported** unless described as source-confirmed. Comparison baseline for "unique vs overlapping" is the local unified checkout `F:\VIctory-Ultimate` (Adika713/VIctory-Belobug-AMD lineage) plus local sibling trees under `F:\victory-sources\`.

## 1. Identity and baseline

| Item | Evidence |
|---|---|
| Repo | `F:\victory-sources\vitoriabr`, `main`, clean worktree, `origin = https://github.com/uiliannn/VItoriaBr.git` |
| HEAD | `15779f8` (2026-11-27), 383 commits total; last 100 commits span 2026-11-25..27 |
| Marker | `.victory-root`: tools refuse to write game-derived output below the tree; `docs/asset-policy.md` |
| Purpose | Native Windows x64 host for one Xbox Series title; untouched guest x86-64 code, D3D12.X → host D3D12, GFX10 → DXIL (`README.md:5-9`, `docs/architecture.md:3-28`) |
| Reported status | Boot/menus/video/saves 30 fps; 3D world ~4–6 fps on RTX 5060 Ti, 1,700–4,400 draws/frame; ~95% rendering by author's assessment; occasional crashes; 25,344 PSOs accepted of 25,741 emitted (`README.md:13-57`, `227-271`) |

## 2. Architecture

Platform-level crates plus one title-specific crate (`docs/architecture.md:30-48`):

- `victory-core` config/policy/logging; `victory-pe` PE32+ analysis; `victory-loader` map/bind/start, TLS, crash reporter; `victory-hle` console API implementations and host pass-through policy; `victory-gpu` D3D12.X object tables → host D3D12; `victory-shader` container → DXIL; `victory-formats` texture layouts/detiling, BCPack, XMA; `victory-pipeline` content-addressed cache; `victory-game` title formats/hooks; `apps/victory` CLI; `xtask` asset-policy + CI mirror.
- Guest command interception: console D3D12.X inlines commands while the put pointer is below a limit; the fork sets limits to zero so every command becomes a call (`crates/victory-gpu/src/lib.rs:1-16`). Guest GPU addresses are CPU addresses; guest allocations use the title allocator via `crates/victory-hle/src/modules/d3d12x.rs:14-25`.
- Import resolution order and virtual drive/save policy: `docs/architecture.md:50-84`. Device creation wires `XMemAlloc`/`XMemFree`, page mapper, shader/pipeline caches and a fatal host-GPU-failure handler (`d3d12x.rs:14-63`).
- Shaders are translated at pipeline creation, not from files; `victory warm` and `victory translate --warm` are cache pre-fill paths (`docs/architecture.md:24-28`, `docs/precompilacao-shaders.md:29-53`). Translation chain: SSA (`victory-shader/src/ir.rs`) → EXEC structurisation (`structure.rs`) → descriptor/scalar provenance (`resource.rs`) → DXIL emit/optimise (`emit/`).

## 3. Rendering / present path (source-confirmed)

1. Guest queue `PresentX` → `crates/victory-gpu/src/queue.rs:1288-1305` (`present`) → `present_now` `queue.rs:1330-1439`. Optional `VICTORY_ASYNC_PRESENT` sends presents behind the queue's line (`queue.rs:72-126`, `1340-1377`). Late/relay modes settle submissions around present (`queue.rs:1347-1360`; `host.rs:2231-2340`).
2. First plane's resource → host texture via `resource::host_resource`, transition to `COPY_SOURCE`; second plane via `second_plane` (`queue.rs:1311-1328`) → `host.present_over(texture, state, over, frame)` (`queue.rs:1415-1438`).
3. `host.rs:8524-8678`: `present()` → `present_over()` → `present_now()`; `swap_format` maps guest formats to one of 4 swap-chain families (`host.rs:8186-8196`). `Presenter` holds `IDXGISwapChain3`, 2 buffers, copy lists and `ahead` lists for in-flight presents (`host.rs:8200-8212`); created with `DXGI_SWAP_EFFECT_FLIP_DISCARD` on either the title's visible window or an own window (`host.rs:8680-8725`, `8728-8749`).
4. Per present: get back buffer, optional two-plane compose (`compose.rs`, see below), `CopyResource` into the back buffer, `fpsbox::draw` overlay, barriers back to `PRESENT`, execute copy list, `IDXGISwapChain::Present` (`host.rs:8594-8672`). Resize on format/size change after settling all submissions (`host.rs:8568-8593`).
5. Frame pacing: software clock with origin/vblank/flip ticks, 60 Hz default; `VICTORY_LATE_WAITS=1` restores sleeping to the next tick (`frame.rs:1-10`, `45-69`, `120-186`).
6. Display mode reported to the title defaults to 3840×2160, overridden by `VICTORY_DISPLAY_MODE=WxH` (`dxgi.rs:222-240`); the DXGI adapter reports vendor AMD and console memory split (`dxgi.rs:134-161`).
7. Diagnostics can probe whether the presented frame is black (`host.rs:8644-8676`, `capture.rs`), dump render targets, and save PNG shots (`shot.rs:12-52`, `690+`).

## 4. Graphics features present in source

- **Depth bounds** test support with adapter/WARP guards (`host.rs:3990-3995`); integer render-target blending disabled from Belobug (commit `3e06462`).
- **Ambient-light fallback** replacing unresolved probe output with depth-shaded indirect light (`ambient.rs:1-38`); sky-dome-following ambient (`ambient.rs:94-155`, commit `545ebe9`); reflection ceiling/floor (`692bce4`).
- **Two-plane present composition** (`compose.rs`, commit `85615ad`): compute `cs_5_1` pass writes a combined texture from game + UI, straight or premultiplied alpha (`VICTORY_PLANE_PREMULTIPLIED`), gated by `VICTORY_COMPOSE=1`; 16 descriptor slot rings.
- **Texture readback** for shader-written textures (`texback.rs`, XOR swizzle from `myokex/victory-amd`, commits `081a89d`, `5668b8b`); `VICTORY_TEXTURE_BACK`.
- **Mesh shaders** with bounds checks on `setMeshOutputCounts`, `emitIndices`, vertex/primitive stores (`emit/lower.rs:4517`; README `85-88`); bounds also in `emit/container.rs:121-124`.
- **Experimental BVH/RTGI**: guest compute BVH builder (49/52 programs translate), software DXIL node intersection with bit-for-bit reference tests in `victory-shader/src/bvh.rs`; all off by default, `VICTORY_BVH_BUILDER=1` still refused pipelines on the reported host (`docs/fork-ray-tracing.md:1-75`).
- **RDNA2→wave32 translation repairs**: descriptor tables for runtime-indexed views (`SLOT_VIEWS = 252`, `emit/shader.rs:37-39`, `351-376`), per-row signature interpolation reconciliation (`emit/shader.rs:1009`), static sampler ranges for branch-selected samplers, wave-first-lane uniformity proofs (commits `809ba50`, `fe3aa3f`), RDNA2-accurate LDS OOB semantics (`emit/lower.rs:4874`), packed dot products → `dot4AddPacked` (`emit/dot.rs:1`, `287`), `v_permlane16` lane semantics (`448416c`), FP16 wave64 reduction tests (`ddd5e6c`), POPS rasterizer-ordered UAVs (`213beb9`).
- **GPU upload heaps / ReBAR** capability detection and `VICTORY_WINDOW_UPLOAD` for buffers (`host.rs:682-695`, `8858-8873`, `shadow.rs:637-657`).
- **HUD/diagnostics**: two-line on-screen counter FPS/ms/draws + resolution/VRAM/GPU (`fpsbox.rs:1-11`, `41-51`, `106-120`, `246+`), card meter, frame log, `VICTORY_SHOT`, WARP/DRED/debug layer/GBV, `VICTORY_SKIP_PIPELINES`, `VICTORY_CAPTURE`.

## 5. Performance optimizations (repository-reported)

| Area | Switch / code | Reported effect (README or commit subject) |
|---|---|---|
| Descriptor heap | `VICTORY_TABLE_BUFFERS=1`, `VICTORY_SYNC_NULL_SKIP` default, quick table hash, `VICTORY_DYNAMIC_SLOTS` (`descriptor/host.rs:901-925`, `2424-2434`; `213fa54`) | Doubled open-world FPS with `INDIRECT_GATHER` (`2.7→5.8 fps @ 3840×2160`, `preparing` 230→105–113 ms); capped-heap slot fix |
| Memory/copy | `VICTORY_QUEUE2`, `VICTORY_COPY_PLAIN`, `VICTORY_JOIN_COPIES`, `VICTORY_WIDE_REFRESH/MERGE`, `VICTORY_PAGE_WRITES=slots`, `VICTORY_TEXTURE_NO_WAIT` | Copy-back ~205→65–78 ms; texture refresh 900–3,700→6–25 ms; 7,000+ late-written textures recovered (`README.md:170-181`) |
| GPU-local shadows | card buffers 2,048 MB / texture budget 10,240 MB (16 GB) or 1,024/5,120 (8 GB), `VICTORY_CARD_REHASH_RUNS`, 64-thread card hashing | Avoids "card has no room", black skin/ground and driver timeouts; hash pass 30→5 ms (`713a095`) |
| Indirect/draw | `VICTORY_INDIRECT_GATHER=1`, per-list windows, `BUDGET = 1<<27` (`indirect.rs:60`, `1944`, `2149`), anti-TDR submission chunking | 10.3 fps in first rooms commit `465b94f`; `1ca533d`, `8a75883`, `6f99f75` |
| Texture residency | `VICTORY_TEXTURE_HEAPS` (`resource.rs:2042-2054`), `VICTORY_STAGING_BLOCKS` (`texture.rs:127-134`), `VICTORY_TEXTURE_BACK`, `Layout::bytes_from` (`formats/texture.rs:651`) | Partial mip-tail detiling; shader-written water waves restored |
| Pipelines | Thin LTO + single codegen unit (`Cargo.toml:72-77`); warm routes; separate priority bands; 500 ms/frame budget (`docs/performance-architecture.md:59-71`) | Coverage 25,741/25,758 DXIL emitted; 25,344 host PSOs |
| Build | `zlib-rs` SIMD deflate instead of `miniz_oxide` (`Cargo.toml:40-41`) | Hot path over gigabytes of game data |

## 6. Unique vs overlapping components (evidence-based, vs `F:\VIctory-Ultimate`)

**Already overlapping (do not re-port wholesale):** crate layout, D3D12.X device/queue/list/heap model, `ambient.rs` (target has `VICTORY_AMBIENT`, `TINT`, `SHADE`, `FILE`; lacks sky-dome following), `compose.rs` (target uses a pixel-shader fullscreen triangle with fixed premultiplied blend, `queue.rs:303/341`; vitoriabr uses a compute pass with configurable alpha and separate output texture), depth bounds, Cargo dependency set (target substitutes `miniz_oxide` for `zlib-rs` and lacks thin LTO/`codegen-units=1`).

**GPU modules present in vitoriabr, absent from the unified target's `crates/victory-gpu/src`:** `cardmeter.rs`, `drvwatch.rs`, `flog` → `framelog.rs`, `fpsbox.rs`, `inplace.rs`, `plaincopy.rs`, `ranges.rs`, `shot.rs`, `spread.rs`, `texback.rs`, `tiles.rs`. Conversely the target has `card.rs`, `memstat.rs`, `memwait.rs`, `rects.rs`, `texpool.rs`, `timeline.rs`, `twin.rs`.

**Distinct switches present in vitoriabr but not found in the target tree (grep-verified):** `VICTORY_DYNAMIC_SLOTS`, `VICTORY_COMPOSE`, `VICTORY_PLANE_PREMULTIPLIED`, `VICTORY_TABLE_BUFFERS`, `VICTORY_SYNC_NULL_SKIP`, `VICTORY_TEXTURE_HEAPS`, `VICTORY_STAGING_BLOCKS`, `VICTORY_FPS_COUNTER`, `VICTORY_TEXTURE_BACK`, `VICTORY_AMBIENT_SKY`, `Layout::bytes_from`, `SLOT_VIEWS`, `v_dot8_i32_i4`. Both trees share relay/async/copy-queue options (`VICTORY_RELAY`, `VICTORY_ASYNC_SUBMIT`, `VICTORY_QUEUE2` is newer in vitoriabr), `VICTORY_SHOT`/`VICTORY_WINDOW_UPLOAD`, and `VICTORY_CARD_BUFFERS_MB`.

**Inference (not verified by running):** the target appears to sit on an earlier/Belobug lineage, so the newer NVIDIA-focused sync commits (`4e038bf`, `dfd22d1`, `b401954`, `85615ad`, `e40fba4`) are the main source of divergence. Confirm with `git merge-base` before cherry-picking.

## 7. Dependencies / toolchain

- Workspace: edition 2024, rust-version 1.88, pinned `rust-toolchain.toml` channel **1.98.1**, target `x86_64-pc-windows-msvc`, minimal profile + rustfmt/clippy (`Cargo.toml:1-12`, `rust-toolchain.toml`).
- External: `windows 0.62.2` / `windows-sys 0.61.2` / `windows-core 0.62.2`, `clap 4.6.9`, `tracing`, `serde`, `toml`, `object 0.41`, `blake3 1.8.7`, `memchr`, `walkdir`, `tempfile`, `zlib-rs 0.6.8`, `opus-pure 0.2.4` (`Cargo.toml:26-45`). No DXC crate: DXIL emitted by in-tree bitcode writer; validation via external `dxil.dll` (Windows SDK 10.0.26100.0) in `translate --validate`.
- Lints: `unsafe_op_in_unsafe_fn`/`unused_must_use` deny; several clippy allows for this fork (`Cargo.toml:47-65`). `dev` dependencies opt-level 2; `diag` profile inherits release.
- CI: `.github/workflows/ci.yml` — Windows clippy (all targets, all features, `-D warnings`) + `cargo test --workspace --locked`; Ubuntu portable clippy/tests for non-GPU crates; `cargo xtask ci` mirrors the same steps (`defaac8`).
- Documented commands: `cargo run -p victory -- config`, `cargo test --workspace`, `cargo build --release -p victory`, `cargo build --profile diag -p victory --features diagnostics` (`README.md:103-117`, `191-194`). **NOT RUN in this analysis.**

## 8. Limitations / blockers

- All hardware evidence is on **NVIDIA RTX 5060 Ti** (Blackwell, driver 621.24); README's 8 GB AMD RX 6500 XT preset is documented tuning, not measured by this analysis (`README.md:148-168`, `326-346`).
- 397 compute PSOs refused on wave32 hosts (wave64-only); RTGI/BVH builder remains off because some pipelines are refused or untranslated (`README.md:57`, `docs/fork-ray-tracing.md:64-75`).
- README reports occasional crashes entering the world and ~0.55 stability; `docs/comparative-performance-hypotheses.md:9-14` records an unresolved RX 6500 XT regression (multi-second frames/black faces) between `18924c7` and `e7f9af5`.
- `victory warm` code is documented as **not yet compiled/tested on Windows** (`docs/precompilacao-shaders.md:6-8`).
- Architecture shortcuts: one adapter/output, no placement/scaling of present planes (`compose.rs:4-12`, `queue.rs:1284-1287`), event offsets ignored (`frame.rs:9-10`), adapter memory sizes are the console's split rather than measured (`dxgi.rs:144-145`), depth-bounds asserted only when supported, title saves offline-emulated.
- No build, unit test, shader validation, launch, or visual check was performed here; no claim of runtime success is made.

## 9. Commit-history highlights (last ~100, all 2026-11-25..27)

- **Newest:** `15779f8` treat `None` adapter as software in `is_software_adapter`; `1361e19`/`a3600b5` PortWatch evidence docs; `e40fba4` `VICTORY_DYNAMIC_SLOTS` (from trustno1-coder/VIctory-NVIDIA `a9632bc`); `85615ad` second present plane compose (NVIDIA `7997a20`, fxceless PR 1189); `6d97bea` skip table UAV writeback; `809ba50` stable LDS for first-lane values.
- **AMD-relevant ports:** `081a89d` `Layout::bytes_from`; `5668b8b` `VICTORY_TEXTURE_HEAPS`/`VICTORY_STAGING_BLOCKS` (myokex `c3723f3`); `8c0758d` `VICTORY_TABLE_BUFFERS`/`SYNC_NULL_SKIP`; `5144818` 8 GB AMD VRAM + HDD preset; `3e06462` disable integer RT blending (Belobug `8629211`); `d0af132` depth-shaded ambient fallback; `545ebe9` sky-dome-following ambient.
- **Shader correctness:** `b6e61ab` mirror placed 3D texture UAVs (#72); `ddd5e6c` FP16 wave64 reductions on wave32 (#93); `448416c` `v_permlane16/x16` lanes (#79); `75aa531` `v_dot8_i32_i4` (#44); `213beb9` POPS (#36); `f2a2097` automatic divergent barrier guard (#34); `40beb26` RDNA2 LDS bounds; `67bb579`/`c248547` immediate sampler ranges; `fe3aa3f` first-lane uniformity proof.
- **CPU/GPU performance:** `4e038bf` sync fxceless `085ee7c` (10.3 fps, `INDIRECT_GATHER`, `VICTORY_SHOT`, `WINDOW_UPLOAD`) + thin LTO; `9ceb7e7` merge title bytes under in-flight shader writes (#37); `713a095` 64-thread card hashing (#33); `465b94f` `INDIRECT_GATHER`; `5a84eb4` heap_buffers overhead; `f85101b`/`dfd22d1` submit thread, copy queue, in-place copies, fast cores; `3973179`/`79cfdd9` frame measurement and shots.
- **Community/PR merges:** `ef30575` warm (#6), `8a85222` Linux CI + Portuguese overview (#3), `d8b281a` warm host overrides (#24), `043a06d` hidden window (#31), `30d9ba1` config guard (#38/#42), `bfa5f49` XMA frame end (#40), `92e9b2c` null heap clamp tests (#35), and PRs #7/#10/#11/#12/#15 merged earlier in the window.

## 10. Concrete candidate patches for a unified AMD-focused build

Ordered by direct relevance to a native AMD PC build. All paths relative to `F:\victory-sources\vitoriabr\`. Apply as cherry-picks/patches, then validate; do not assume clean application against `F:\VIctory-Ultimate`.

| # | Candidate | Exact files / lines | Note |
|---|---|---|---|
| 1 | AMD 8 GB VRAM preset and tuning rules | `README.md:148-189`, `326-348`; commits `5144818`, `faca57e` | Env-only change (`CARD_BUFFERS_MB=1024`, `TEXTURE_BUDGET_MB=5120`, `PAGE_WRITES=slots`, `FILL_WAIT=1`, `RELAY=0`). Directly relevant to RDNA2/PCIe-x4. Verify on the unified tree's different VRAM module (`card.rs`). |
| 2 | Shader-written texture readback + XOR layouts | `crates/victory-gpu/src/texback.rs:1-265`; `crates/victory-formats/src/texture.rs:651`; `texture/patterns.rs:7-19`; `texture/generate.rs:1-2`; `resource.rs:2042-2054`; `texture.rs:127-134` | Commits `1544bd5` (myokex), `081a89d`, `5668b8b`. Target lacks `texback.rs`, `TEXTURE_HEAPS`, `STAGING_BLOCKS`, `bytes_from`. Relevant to black skin/water symptoms; requires regression images. |
| 3 | Descriptor slot/cap fixes | `crates/victory-gpu/src/descriptor/host.rs:901-925` (`VICTORY_DYNAMIC_SLOTS`), `2424-2434` (`TABLE_BUFFERS`, `SYNC_NULL_SKIP`), `213fa54` quick hash; `descriptor.rs:180-283` | Commits `e40fba4`, `8c0758d`, `213fa54`. Target's allocator is different (`memwait.rs`/`rects.rs`), so adapt rather than copy blindly. |
| 4 | Sky-following ambient light | `crates/victory-gpu/src/ambient.rs:94-182`, `184-230`; commit `545ebe9` | Extends the target's existing `ambient.rs` (which has `TINT`/`SHADE`/`FILE` but no `AMBIENT_SKY`). Low-conflict, high visual value for dark interiors. |
| 5 | Second present plane composition variant | `crates/victory-gpu/src/compose.rs:1-43`, `62-113`, `131-240`; `queue.rs:1311-1328`, `1415-1438`; `host.rs:8528-8541`, `8625-8630` | Commit `85615ad`. Target has its own pixel-shader compose; port only if the straight-alpha/compute variant or `VICTORY_COMPOSE=1` control is needed. Validate with capture/probe (`host.rs:8644-8676`). |
| 6 | 2-line performance HUD + VRAM/GPU telemetry | `crates/victory-gpu/src/fpsbox.rs:1-11`, `31-51`, `106-120`, `246+`; `host.rs:8241-8300`; host `vram_used_mb`/`gpu_label` `host.rs:4014-4046` | Commit `e140f41`; absent from target. Useful for AMD frame/VRAM diagnosis; no title RT touched. |
| 7 | Shader emitter correctness fixes + tests | `crates/victory-shader/src/emit/shader.rs:37-39`, `351-376`, `1009`, `1179+`; `emit/dot.rs:1-139`, `287`; `emit/lower.rs:4517`, `4874`, `11228+`; `emit/image.rs:250-329`; `gfx10/opcodes.rs:803`, `872`, `1103-1104`; `emit/{valu,wave64,diff}_tests.rs` | Commits `c0b60a0`-series, `5943771`, `b62bbc0`, `2471a62`, `77b4b4c`, `4b9872a`, `448416c`, `ddd5e6c`. Target grep shows no `SLOT_VIEWS` or `v_dot8_i32_i4`. Port with unit/differential tests; affects ~250+ DXIL validation failures per README. |
| 8 | Anti-TDR submission and indirect bounds | `crates/victory-gpu/src/host.rs` `execute` path (`2181-2340`, `3433-3500`, `5785`); `indirect.rs:60`, `1944`, `2149`; `victory-shader/src/emit/mod.rs:125-137`, `244-255` (`VICTORY_SHADER_LOOP_LIMIT` in release) | Commits `1ca533d`, `8a75883`, `6f99f75`, `1ece3a6`, `808a209`. Relevant to stability; verify no dropped critical compute initialization. |
| 9 | Diagnostics set | `crates/victory-gpu/src/{cardmeter,framelog,shot,capture,drvwatch}.rs`; `lib.rs:18-97` module gates | Enables black-frame probes, frame log and driver-reset watch (`amdkmdag`/`amdwddmg` in `drvwatch.rs:77`). Target lacks these modules; high value for the black-screen investigation, no rendering behaviour change. |
| 10 | Build/CI/docs | root `Cargo.toml:40-41`, `72-77`; `.github/workflows/ci.yml`; `xtask/src/ci.rs`; `docs/performance-architecture.md`, `docs/comparative-performance-hypotheses.md`, `docs/fork-ray-tracing.md`, `docs/precompilacao-shaders.md` | `zlib-rs`, thin LTO, `cargo xtask ci`, and the evidence-labelled performance reviews are reusable text/config. Preserve evidence vs hypothesis labels. |

## 11. License / attribution

- Project license **GPL-3.0-or-later** (`Cargo.toml:11`, `LICENSE`, `README.md:9`, `225`, `363-365`). Derived from `Marvisak/VIctory`; integrates `fxceless/victory-fork` GPL changes (`README.md:9`).
- Per-file provenance that must be preserved when porting: `compose.rs:1` fxceless/victory-gta6 PR #1189; `ambient.rs:1-2` Belobug/VIctory-Belobug-AMD; `texback.rs:17` myokex/victory-amd `1544bd5`; `formats/texture.rs:21-22` and `texture/patterns.rs:7-8` AMD addrlib MIT header; `texture/generate.rs:2` Mesa addrlib MIT; `loader/console_insn.rs:5` XCL GPL-2.0-only; `formats/xma.rs:10-11` and `xma/tables.rs:2-3` FFmpeg LGPL-2.1-or-later used under GPL-3.0-or-later.
- `Cargo.toml:40` zlib-rs = Zlib; `Cargo.toml:44` opus-pure = BSD-3-Clause.
- `docs/asset-policy.md:26-35`: `bcpack-tables.bin` (~78 KB) is an explicit exception, "part of the format, not our work", and **not covered** by the repository licence; do not treat it as GPL relicensable. `asset-policy.md:3-24` forbids game-derived assets and allows only small interoperability constants/signatures; enforcement via `cargo xtask policy` and `ensure_outside_repo`.
- Fork commits repeatedly name donors (trustno1-coder/VIctory-NVIDIA, myokex/victory-amd, DexNom/VIctory, Belobug) with commit hashes in messages; retain those hash attributions on cherry-pick.

## 12. Verification status

Evidence used: full README, 7 docs, workspace/fixture `Cargo.toml`s, `rust-toolchain.toml`, `.victory-root`, `.github/workflows/ci.yml`, source module inventory for all 9 crates, targeted reads of GPU/shader/HLE modules, `git log -100`, and grep comparisons against `F:\VIctory-Ultimate`. Build, clippy, tests, shader validation, game launch, hardware captures: **NOT RUN**.
