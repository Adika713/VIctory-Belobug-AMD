//! Opt-in Agility exports for the Windows MSVC executable only.
fn main() {
    println!("cargo:rerun-if-changed=assets/umbra.res");
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows")
        && std::env::var("CARGO_CFG_TARGET_ENV").as_deref() == Ok("msvc") {
        let resource = std::path::PathBuf::from(std::env::var_os("CARGO_MANIFEST_DIR")
            .expect("Cargo manifest directory")).join("assets").join("umbra.res");
        assert!(resource.is_file(), "Missing UMBRA icon resource: {}", resource.display());
        println!("cargo:rustc-link-arg-bin=victory={}", resource.display());
    }
    println!("cargo:rerun-if-env-changed=UMBRA_AGILITY_620");
    println!("cargo:rustc-check-cfg=cfg(umbra_agility_620)");
    if std::env::var("UMBRA_AGILITY_620").as_deref() != Ok("1") {
        return;
    }
    assert!(std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows")
        && std::env::var("CARGO_CFG_TARGET_ENV").as_deref() == Ok("msvc"),
        "UMBRA_AGILITY_620 needs a Windows MSVC target");
    println!("cargo:rustc-cfg=umbra_agility_620");
    println!("cargo:rustc-link-arg-bin=victory=/EXPORT:D3D12SDKVersion,DATA");
    println!("cargo:rustc-link-arg-bin=victory=/EXPORT:D3D12SDKPath,DATA");
}
