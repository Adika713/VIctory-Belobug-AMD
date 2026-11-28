# UMBRA Native Runtime V1

Use a Windows MSVC Rust toolchain. This patch is opt-in and does not touch title files or Windows system DLLs.

1. Close the launcher/game. Ensure the official SDK and DXC were staged through the dependency manager.
2. In the repository root, in PowerShell:

   ```powershell
   $env:UMBRA_AGILITY_620="1"
   cargo build --locked --profile diag -p victory --features diagnostics
   if ($LASTEXITCODE -ne 0) { throw "Build failed" }
   $env:VICTORY_UMBRA_NATIVE_DXC="1"
   .\START_UMBRA.cmd
   ```

3. System > Manage runtime DLLs > Microsoft Agility SDK > Download / install. If the staged manifest and hashes match, this promotes the staged copy with the normal backup transaction (no new download). Do not launch until this succeeds. Verify installed files. DXC remains in its verified directory.
4. First compare Agility-only (`VICTORY_UMBRA_NATIVE_DXC=0`) and then DXC (`=1`) with otherwise identical settings, relaunching the launcher each time. `required` disables the DXC-to-FXC fallback for testing, not normal gameplay.
5. Look for `UMBRA native D3D12Core loaded` (app-local D3D12 directory), `UMBRA native DXC library loaded`, and `UMBRA native indirect compiler: DXC cs_6_0`. A fallback warning is not a successful DXC test. Shader cache preparation can run again after rebuilding; preserve enough disk space.

Regression/benchmark on Windows, no title files necessary:

```powershell
$env:VICTORY_UMBRA_DXC_DIR = (Resolve-Path .\dependencies\verified\dxc-1.9.2609.5).Path
$env:VICTORY_UMBRA_NATIVE_DXC="required"
cargo test --locked --profile diag -p victory-gpu --lib warp_narrow_indirect_tail_preserves_records_and_budget -- --nocapture
cargo test --locked --profile diag -p victory-gpu --lib warp_sparse -- --nocapture
```

Compare the existing indirect benchmark under `0` and `required` (same device, same settings). No performance result is claimed by the patch. If compiler/PSO creation fails in optional mode, use FXC. Rendering regressions after successful compilation require manual A/B rollback; the runtime cannot infer visual correctness. Agility rollback: close launcher, remove the build opt-in (`Remove-Item Env:UMBRA_AGILITY_620 -ErrorAction SilentlyContinue`), rebuild, and restart launcher with DXC=0. The old SDK backups can be restored via the manager. The build opt-in changes only the executable exports, not system DLLs. Existing Agility files may remain unused.
