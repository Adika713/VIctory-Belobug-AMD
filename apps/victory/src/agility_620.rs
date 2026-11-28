//! App-local Microsoft.Direct3D.D3D12 1.620.2. The loader reads these exports.
#![allow(non_upper_case_globals)]

#[unsafe(no_mangle)]
pub static D3D12SDKVersion: u32 = 620;

#[repr(transparent)]
pub struct SdkPath(*const std::ffi::c_char);
// SAFETY: this pointer refers to an immutable static NUL-terminated string.
unsafe impl Sync for SdkPath {}

#[unsafe(no_mangle)]
pub static D3D12SDKPath: SdkPath = SdkPath(c".\\D3D12\\".as_ptr());
