# UMBRA

UMBRA is a Windows x64 compatibility layer for Xbox Series titles, based on VIctory. Development focuses on **AMD Radeon performance and rendering correctness**. This branch also contains experimental NVIDIA integration. Build the runtime locally and supply your own game files.

## Measured on AMD Radeon

AMD Ryzen 5 5600X (6 cores, 12 threads), Radeon RX 9060 XT (driver 32.0.31044.16), 32 GiB RAM, Windows 11 Pro. These development-run samples come from local logs on 27 November 2026.

| Run and scene | Observed FPS | Frame time |
| --- | ---: | ---: |
| RT on, light intro/loading frames | 30.0 | 33.3–33.4 ms |
| RT on, first heavy transition samples | 0.7–4.8 | 207–1,340 ms |
| RT on, seven successive 3D intervals after the initial stalls | 10.4–14.7 | 68–96 ms |
| Earlier RT-off 3D intervals at roughly 1,300–2,100 draws per frame | 13.6–16.6 | 60–73 ms |

These are runtime reporting intervals across different workloads and builds. A controlled RT comparison, whole-run average, 1% lows, and NVIDIA benchmarks are unavailable. The tester reported that visible flicker disappeared with RT enabled. The latest run reported all 53 acceleration-structure builder pipelines available. Heavy streaming transitions can still stall.

### 28 November 2026

Same Radeon test PC. Each row summarises selected runtime reporting intervals from a local development run. Times are CET.

| Run | Rendering load | Observed FPS | Frame time |
| --- | --- | ---: | ---: |
| 14:24, RT off | First transition sample, 379 draws/frame | 2.4 | 412.3 ms |
| 14:24, RT off | 12 consecutive intervals at roughly 1,100–1,500 draws/frame | 22.4–25.4 | 39.3–44.6 ms |
| 14:24, RT off | Heavy section, roughly 5,700–6,900 draws/frame | 7.8–9.0 | 111.0–127.4 ms |
| 14:17, RT on | First heavy interval, 1,761 draws/frame | 0.4 | 2,766.0 ms |
| 14:17, RT on | Seven consecutive intervals at roughly 1,300–1,700 draws/frame | 13.0–15.5 | 64.4–77.2 ms |
| 14:28, RT on | First transition sample, 342 draws/frame | 1.8 | 549.4 ms |
| 14:28, RT on | Three consecutive later intervals at roughly 2,100–4,200 draws/frame | 10.1–11.8 | 84.9–99.1 ms |

The RT builder reported all 53 host pipelines ready in both RT-on runs. The runs span different scenes and settings, so the samples show observed performance rather than the isolated cost of RT. The 22.4–25.4 FPS stretch lasted about a minute. Performance dropped below 10 FPS later in that run.


## Build and launch

Use Windows x64, a CPU with AVX2, a Direct3D 12 GPU with Shader Model 6.6 and mesh shaders, MSVC build tools, Rust via rustup, and Python 3 with Tk. Configure paths outside the checkout with [victory.example.toml](victory.example.toml) if needed.

```powershell
git clone --branch nvidia-fork https://github.com/Alazuriel/UMBRA.git
Set-Location UMBRA
cargo build --locked --profile diag -p victory --features diagnostics
if ($LASTEXITCODE -eq 0) { .\START_UMBRA.cmd }
```

Select your executable and console profile in the launcher. The launcher prepares or reuses the local shader cache. Controls saves keyboard and mouse profiles locally. The UMBRA HUD displays the selected bindings. Gameplay context selection is manual.

## Development focus

- Parallel command recording and command-list reuse.
- Budgeted texture streaming and synchronization between uploads and descriptor visibility.
- Reduced CPU work around GPU readback, buffer copies, and descriptor refresh.
- Ray-tracing compatibility and AMD frame-time tuning.

See [technical findings](docs/findings.md), [runtime and diagnostics](docs/README-fxceless.md), and the [asset policy](docs/asset-policy.md).

## Credits

- **[VIctory-7900XTX](https://github.com/avatarmanz/VIctory-7900XTX)** by avatarmanz: the Radeon-focused base used for this development line.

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

GPL-3.0-or-later. See [LICENSE](LICENSE) and the [asset policy](docs/asset-policy.md) for the existing format-table exception.
