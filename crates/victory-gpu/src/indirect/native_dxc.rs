//! Optional native compiler for our own validation and memory-compare kernels.
//! Does not replace title shaders, change bounds, or skip validation.
use std::{ffi::c_void, os::windows::ffi::OsStrExt, path::PathBuf, sync::OnceLock};
use windows::Win32::Graphics::Direct3D::Dxc::{
    CLSID_DxcCompiler, DxcBuffer, IDxcCompiler3, IDxcIncludeHandler, IDxcResult,
};
use windows::core::{GUID, HRESULT, Interface, w};
use windows_sys::Win32::System::LibraryLoader::{
    GetProcAddress, LoadLibraryExW, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR, LOAD_LIBRARY_SEARCH_SYSTEM32,
};

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Mode { Off, Optional, Required }

pub(super) fn mode() -> Mode {
    match std::env::var("VICTORY_UMBRA_NATIVE_DXC").as_deref() {
        Ok("1") => Mode::Optional,
        Ok("required") => Mode::Required,
        _ => Mode::Off,
    }
}

type Create = unsafe extern "system" fn(*const GUID, *const GUID, *mut *mut c_void) -> HRESULT;

fn load() -> Result<Create, String> {
    let path = PathBuf::from(std::env::var_os("VICTORY_UMBRA_DXC_DIR")
        .ok_or("VICTORY_UMBRA_DXC_DIR was not supplied by the launcher")?);
    if !path.is_absolute() || !path.join("dxil.dll").is_file() || !path.join("dxcompiler.dll").is_file() {
        return Err("DXC needs an absolute directory containing both verified DLLs".into());
    }
    let path = path.join("dxcompiler.dll");
    let wide: Vec<u16> = path.as_os_str().encode_wide().chain([0]).collect();
    // SAFETY: absolute NUL-terminated path. Restrict dependency lookup to this
    // DLL's directory and System32. Keep the module loaded until process exit,
    // so COM objects and the cached function pointer cannot outlive its code.
    unsafe {
        let module = LoadLibraryExW(wide.as_ptr(), std::ptr::null_mut(),
            LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
        if module.is_null() { return Err(format!("DXC load: {}", std::io::Error::last_os_error())); }
        let proc = GetProcAddress(module, c"DxcCreateInstance".as_ptr().cast())
            .ok_or("dxcompiler.dll lacks DxcCreateInstance")?;
        tracing::info!(path = %path.display(), "UMBRA native DXC library loaded");
        Ok(std::mem::transmute::<_, Create>(proc))
    }
}

pub(crate) fn compile(source: &str) -> Result<Vec<u8>, String> {
    static CREATE: OnceLock<Result<Create, String>> = OnceLock::new();
    let create = *CREATE.get_or_init(load).as_ref().map_err(Clone::clone)?;
    // SAFETY: the documented DxcCreateInstance ABI and typed COM bindings.
    // All pointers and compiler arguments remain valid for the synchronous call.
    unsafe {
        let mut raw = std::ptr::null_mut();
        create(&CLSID_DxcCompiler, &IDxcCompiler3::IID, &mut raw).ok().map_err(|e| e.to_string())?;
        if raw.is_null() { return Err("DXC returned a null compiler".into()); }
        let compiler = IDxcCompiler3::from_raw(raw);
        let input = DxcBuffer { Ptr: source.as_ptr().cast(), Size: source.len(), Encoding: 65001 };
        let args = [w!("-E"), w!("main"), w!("-T"), w!("cs_6_0"), w!("-O3"),
                    w!("-HV"), w!("2016"), w!("-force-rootsig-ver"), w!("rootsig_1_0")];
        let result: IDxcResult = compiler.Compile(&input, Some(&args), None::<&IDxcIncludeHandler>)
            .map_err(|e| e.to_string())?;
        if let Err(error) = result.GetStatus().map_err(|e| e.to_string())?.ok() {
            let detail = result.GetErrorBuffer().ok().and_then(|blob| {
                let size = blob.GetBufferSize();
                let ptr = blob.GetBufferPointer().cast::<u8>();
                if size == 0 || ptr.is_null() { None } else {
                    Some(String::from_utf8_lossy(std::slice::from_raw_parts(ptr, size)).into_owned())
                }
            }).unwrap_or_default();
            return Err(format!("{error}: {detail}"));
        }
        let blob = result.GetResult().map_err(|e| e.to_string())?;
        let size = blob.GetBufferSize();
        let ptr = blob.GetBufferPointer().cast::<u8>();
        if size == 0 || ptr.is_null() { return Err("DXC returned an empty shader".into()); }
        Ok(std::slice::from_raw_parts(ptr, size).to_vec())
    }
}
