# Native Runtime V2 — card compare DXC

Requires Native Runtime V1 and the verified DXC DLL pair. V2 changes only the compiler for the runtime's existing `CARD_COMPARE` compute shader. No changes to its HLSL, 128-bit hash, buffer ranges, barriers, or copyback decisions. Fallback is only at compiler/PSO creation; correctness after a successful compilation must be tested.

Windows PowerShell, repository root:

```powershell
$env:UMBRA_AGILITY_620="1"
$env:VICTORY_UMBRA_DXC_DIR=(Resolve-Path .\dependencies\verified\dxc-1.9.2609.5).Path
cargo test --locked --profile diag -p victory-gpu --lib warp_native_card_compare_matches_cpu_hash -- --ignored --nocapture
# Stop on error; test explicitly requires WARP and DXC, no fallback.
```

Optional hardware microbenchmark (no title files needed): run both variants with the same GPU. `card_compare_costs` reports end-to-end submit-and-wait timings, not isolated GPU timestamp timings.

```powershell
Remove-Item Env:VICTORY_BENCH_CS -ErrorAction SilentlyContinue
$env:VICTORY_UMBRA_CARD_DXC="0"
cargo test --locked --profile diag -p victory-gpu --lib card_compare_costs -- --ignored --nocapture
$env:VICTORY_UMBRA_CARD_DXC="1"
cargo test --locked --profile diag -p victory-gpu --lib card_compare_costs -- --ignored --nocapture
```

Build and launch:

```powershell
cargo build --locked --profile diag -p victory --features diagnostics
$env:VICTORY_UMBRA_NATIVE_DXC="1"
$env:VICTORY_UMBRA_CARD_DXC="1"
.\START_UMBRA.cmd
```

Look for `UMBRA native card compare: DXC cs_6_0`. A fallback warning means the old FXC pipeline is used. The launcher verifies the same DXC pair for either switch. A/B: keep all other settings unchanged and set only `VICTORY_UMBRA_CARD_DXC=0` or `1` before relaunching. No FPS gain is claimed until measured. For visual corruption or slower execution, turn this switch off. Do not change resolution, memory-layout flags or frame generation during the comparison.
