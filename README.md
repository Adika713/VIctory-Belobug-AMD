# UMBRA

UMBRA is a Windows compatibility layer based on [VIctory](https://github.com/Marvisak/VIctory). To run it, supply your own Xbox Series game files.

## Performance on the UMBRA test PC

Measured on 26 November 2026 with the local `codex/umbra-context-glyphs` development build. The public `main` branch contains an earlier source snapshot.

| Component | Test system |
|---|---|
| CPU | AMD Ryzen 5 5600X, 6 cores / 12 threads |
| GPU | AMD Radeon RX 9060 XT, Windows driver 32.0.31044.16 |
| Memory | 32 GiB installed, 2 × 16 GiB at 3600 MT/s |
| OS | Windows 11 Pro, build 26300 |

| Scene | Observed performance |
|---|---|
| Boat, camera stationary | About 15–17 FPS. One HUD reading showed 16.0 FPS, 64.4 ms/frame and 4,282 draws/frame. |
| Prison gameplay | About 12.5–13.8 FPS in the sampled section. |
| Cinematic | About 6–7 FPS observed by the player. |
| Brief gameplay peaks | The player saw 18–19 FPS. |
| Intro and transition into a heavier scene | The log showed 30 FPS at 12 draws/frame, followed by a 1.5 FPS reporting interval at 867 draws/frame. |

These are scene-specific HUD readings and log intervals. A full-run average, 1% low and controlled before/after comparison are still unavailable. The boat HUD showed 99% usage on the busiest GPU engine and 30.28 of 31.89 GiB of system RAM in use. Distant foliage can disappear and reappear, textures can arrive late, and streaming transitions can still cause long stalls.

The development build draws on the [VIctory Belobug AMD fork](https://github.com/Belobug/VIctory-Belobug-AMD). Its published RX 7900 XTX figures were measured on a different PC. The UMBRA measurements above are from the RX 9060 XT.

## UMBRA controls

Start UMBRA with `START_UMBRA.cmd`. The **Vezérlés** page changes a profile's
keys, mouse sensitivity, smoothing, deadzone, and response curve. Enter a
new profile name and save to create a separate layout. The profiles are kept
under `%LOCALAPPDATA%/Umbra/7900XTX/input-profiles.json`.

WASD drives the left stick. F8 captures or releases the mouse, which drives
the right stick while captured. Alt-Tab releases it. Right-click and left-click
act as LT and RT by default. Keyboard, mouse, and a connected Xbox controller
contribute to the same GameInput reading. Set `UMBRA_NATIVE_INPUT=0` before
starting the launcher to use the previous keyboard input path.

## How to run it

You need Windows 10/11 x64, a CPU with AVX2, a Direct3D 12 GPU with shader
model 6.6 and mesh shaders, Rust (the toolchain is pinned), the MSVC build
tools, and your own dump of the title.

```powershell
git clone https://github.com/avatarmanz/VIctory-7900XTX
cd VIctory-7900XTX
copy victory.example.toml victory.toml      # then set your paths, outside this folder
cargo build --locked --profile diag -p victory --features diagnostics
scripts\play.ps1 -Exe <path of your copy's executable>
```

`scripts\play.ps1 -Safe` leaves out the newest, faster ways; try it first when
something is wrong. `-RayTracing` turns the title's ray-traced indirect light on.

Before the first run, ahead of time (both can be stopped and go on later):

```powershell
target\diag\victory.exe shaders <the shader archives>   # every shader translated, minutes
target\diag\victory.exe warm --used                     # pipelines earlier runs drew with, for a new driver or build
```

Commands, debugging switches and upstream's own description:
[docs/README-fxceless.md](docs/README-fxceless.md). Every `VICTORY_...` switch is
described in a comment where it is read.

## What is different here

In short; the reasons and the measurements are in [docs/findings.md](docs/findings.md).

- **List calls are written down, not carried out, on the title's threads**
  (`VICTORY_THIN`): eight threads of ours translate them.
- **Submissions are prepared by a thread of ours and joined**
  (`VICTORY_ASYNC_SUBMIT`, `VICTORY_JOIN_PARTS`), with what can be spread over
  threads spread: refreshes, compares (AVX2), descriptor records, landings.
- **What shaders wrote comes back beside the write guards**, by the dwords that
  changed, on a thread of its own (`VICTORY_RELAY`, `VICTORY_LAND`).
- **Buffer fills that need bytes still on the card are done on the card**
  (`VICTORY_CARD_STEPS`) instead of waiting for it.
- **The title's writes are caught more cheaply**: one view opened at a fault,
  blocks that rest, places in the title's code that look before they write.
- **Textures go up on a copy queue of their own** and a slot shows one only after
  its upload ran, which also ended a device loss that came every 15 minutes or so.
- **Boats float**: textures that shaders write and the title's CPU reads go back
  to title memory (from fxceless and Geckomacabre, on by default here).
- **Frame record and replay** with per-pass times and shader variants compared
  turn by turn ([docs/replay.md](docs/replay.md)).

## Credits

This is a tree of other people's work with more on top. The history is kept, and
commits taken from elsewhere name the commit and its author.

- **[VIctory](https://github.com/Marvisak/VIctory)** by Marvisak and its
  contributors: the loader, the runtime services, the Direct3D 12 back end and
  the shader recompiler.
- **[fxceless/victory-fork](https://github.com/fxceless/victory-fork)**: the fork
  this one started from, and the people whose pull requests it carries.
- **[DexNom/VIctory](https://github.com/DexNom/VIctory)**: ray tracing fixes,
  cube gradients, sparse textures.
- **[Belobug/VIctory-Belobug-AMD](https://github.com/Belobug/VIctory-Belobug-AMD)**:
  the ambient light idea, pipeline workers, and work by romainhedouin.
- **[FQY55kai/ZJOU-VICTORY](https://github.com/FQY55kai/ZJOU-VICTORY)**.
- **[myokex/victory-amd](https://github.com/myokex/victory-amd)**: the guard over
  every view of a page (with Spexivus, joroyt and tightfall), and Joshua Odom's
  reads into title memory.
- **Geckomacabre** and **cxy0072019-sketch**: the texture read-back.
- **[XCL](https://github.com/ivall/xcl)** (GPL-2.0-only) was read for how the same
  title behaves under another layer; no code of it is here.
- This fork's changes were made with [Claude Code](https://claude.com/claude-code).

## License

GPL-3.0-or-later, as VIctory. See [LICENSE](LICENSE); the one file that is not
covered is named in [docs/asset-policy.md](docs/asset-policy.md).

### Context profiles and keyboard glyphs

Open **Vezérlés → Kontextusok és egérgombok**. Each named keyboard preset has six editable layouts. Choose a starting layout and save. F9 cycles layouts during play by default. The selector and capture key are reserved. Each virtual control accepts two keyboard or mouse buttons. The mouse can drive either stick or neither. Capture, sensitivity, smoothing and response settings come from the parent preset. At first use each layout inherits the existing bindings. Saving context layouts makes those bindings explicit.

The external HUD shows the selected layout and binding legend, including aliases. Keyboard or captured mouse activity and deliberate physical controller movement select the displayed device. Both sources continue feeding GameInput simultaneously. The HUD uses a process window property and its existing refresh timer. GameInput exposes device readings and vibration, without a semantic action identifier, vehicle state or reference to a drawn prompt. Switching gameplay contexts is manual. Replacing title-rendered prompts would need an identified UI integration in the title. This branch only draws UMBRA's own glyphs.
