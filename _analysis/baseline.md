# Baseline — ultimate/native-pc

- Base: `origin/main` at `01aadd19` (2026-11-25), branch `ultimate/native-pc`.
- Toolchain: rustc/cargo 1.98.1, Windows x64, pinned in `rust-toolchain.toml`.
- `Initialize-FormatTables.ps1` is **not present** in this checkout; no format-table generation was needed/possible.
- `cargo test --workspace --locked`: **FAILED**. 5 tests in `victory-hle::modules::xmem` fail (`physical_pages_map_alias_and_unmap`, `mapping_no_pages_changes_nothing`, `a_run_maps_again_after_a_partial_unmap`, `a_run_maps_across_two_placeholders`, `a_run_keeps_the_placeholders_it_spans`). All other suites pass (1 + 11 + 24 + 2 + 111 + 97 = 246 passed, 10 ignored).
- `cargo build --locked --release -p victory --features diagnostics --bins`: **PASSED** (warnings only: unused `int_value`, unused `RSP`).
- No game process was launched; no game files or personal logs are included.
