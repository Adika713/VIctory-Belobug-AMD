# NEON COAST // RUNTIME

A custom WPF launcher front-end for the existing VIctory runtime. It uses an original neon-coast / night-drive visual language and does **not** include or reproduce any official GTA or Rockstar logos, artwork, fonts, or branding.

## Run it

Double-click `Start-NeonCoast.cmd`, or run:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vice-launcher.ps1
```

The window appears with:

- a fork/build picker that finds local `victory.exe` builds, plus a custom browser
- four save slots
- console mode and display mode selectors
- session length with automatic stop
- target FPS, FPS/Graphics focus, ray tracing, and frame-generation preference
- reversible drive profiles and an optional shader/pipeline preload
- a live status console and a log-folder shortcut

Nothing is launched until **LAUNCH SESSION** is pressed.

## How long should a run be?

| Run length | Use it for |
|---|---|
| **5 min** | Quick A/B comparisons of one setting at a time. |
| **10 min** | Normal validation; this is the launcher default. |
| **15–30 min** | Stability, memory-growth, and longer scene checks. |
| **Unlimited** | Only when you are watching it and can stop it yourself. |

For comparing profiles, keep the save slot, console, resolution, and session length the same, and change only one setting per run.

## Save slots

| Slot | Behavior |
|---|---|
| First launch (No save file) | Leaves the current save directory untouched. |
| CHAPTER 1 - Boat Scene | Copies that save container into the active save slot after a confirmation prompt. |
| CHAPTER 1 - Jason's House | Copies that save container into the active save slot after a confirmation prompt. |
| 7952987A - 70 percent | Copies that save tree into the runtime data directory after a confirmation prompt. |

The launcher warns before any save copy because matching files in the destination may be overwritten.

## Tuning

| Option | What it changes |
|---|---|
| Target FPS | Sets `VICTORY_TITLE_FPS` and `VICTORY_FRAME_INTERVAL_MS` when not `Off`. |
| FPS focus | Lower texture/window budgets and 16 pipeline workers. |
| Graphics focus | Higher texture/window budgets. |
| Raytracing | Sets `VICTORY_RAY_TRACING` to `1` or `0`. |
| Frame generation | Saved as a preference only; the current runtime refuses frame generation, so this is not a claim that it is active. |
| Preload | Runs `warm --used` with the selected runtime before launching. This can take a while. |

Drive profiles are reversible environment presets:

| Profile | What it changes |
|---|---|
| Balanced | Controlled baseline environment, no extra experimental flags. |
| Shader Boost | Adds `VICTORY_PIPELINE_WORKERS=16`. |
| AMD Tuned | Adds `VICTORY_PIPELINE_WORKERS=16`, `VICTORY_TEXTURE_MAX=192`, and `VICTORY_WINDOW_BUDGET_MB=96`. Best visually in the 2026-11-29 UMBRA A/B set; still opt-in and not an FPS guarantee. |
| Texture Boost | Adds `VICTORY_TEXTURE_LOOK_MS=1000`. |
| Diagnostics | Fuller D3D12 debug logging and 1-second memory logging. |

The launcher does not edit runtime binaries, game files, the pagefile, or your save sources. It only copies selected saves into the configured runtime data directory after confirmation.

## Known repos

The launcher can fetch one extra runtime directly:

- **UMBRA / blackshift** — `https://github.com/Alazuriel/UMBRA/tree/blackshift`

Click **GET UMBRA / BLACKSHIFT** to clone that branch into a sibling folder named `UMBRA-blackshift`, build the diagnostics runtime with `cargo build --locked --profile diag -p victory --features diagnostics`, and add the resulting `target\diag\victory.exe` to the fork dropdown. Requires `git`, `cargo`, and the MSVC build tools. The clone/build runs in the background and writes `launcher/logs/umbra-install-YYYYMMDD-HHMMSS.log`.

Click **OPEN REPO** to open the UMBRA blackshift page in a browser without changing anything.

## What to send after a test

After a run, click **OPEN LOG FOLDER** and send the newest:

- `run-YYYYMMDD-HHMMSS.log` — the main test log. It contains the launch settings plus the runtime's stdout/stderr.
- `warm-YYYYMMDD-HHMMSS.log` — only if you used the Preload option.

Please do not send game executables, save files, dumps, or the entire cache. The `.log` file is enough to diagnose most startup and rendering failures.

## Persisted settings

Selections and paths are saved to `launcher-config.json` next to the script. Delete that file to return to the built-in defaults.

Default game/data/cache paths are derived from the drive containing this repository, and save-source paths are derived from your Windows Documents folder. No personal username is hardcoded in the launcher files.

## Note on visuals

The sunset, skyline, neon palette, custom combo boxes, check boxes, and copy are original UI artwork generated in XAML. No proprietary game assets are bundled.
