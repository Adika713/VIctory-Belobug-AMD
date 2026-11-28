//! UMBRA: observe guest affinity requests and optionally adapt them to the
//! actual process mask. ABI and HLE registration pattern from scarlett-fox's
//! affinity module; unlike its virtual free mode, return real Win32 results.
#![allow(non_snake_case, clippy::not_unsafe_ptr_arg_deref)]
use crate::{HleModule, hle_export};
use std::{ffi::c_void, sync::{OnceLock, atomic::{AtomicU64, Ordering::Relaxed}}};

#[repr(C)]
#[derive(Clone, Copy)]
pub struct GroupAffinity {
    mask: usize,
    group: u16,
    reserved: [u16; 3],
}
#[repr(C)]
pub struct ProcessorNumber {
    group: u16,
    number: u8,
    reserved: u8,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Mode { Console, Adaptive, Free }

#[link(name = "kernel32")]
unsafe extern "system" {
    #[link_name = "SetThreadGroupAffinity"]
    fn host_set_group(thread: *mut c_void, affinity: *const GroupAffinity, previous: *mut GroupAffinity) -> i32;
    #[link_name = "SetThreadAffinityMask"]
    fn host_set_mask(thread: *mut c_void, mask: usize) -> usize;
    #[link_name = "SetThreadIdealProcessorEx"]
    fn host_set_ideal(thread: *mut c_void, ideal: *const ProcessorNumber, previous: *mut ProcessorNumber) -> i32;
    fn GetLastError() -> u32;
    fn SetLastError(error: u32);
    fn GetCurrentProcess() -> *mut c_void;
    fn GetCurrentProcessId() -> u32;
    fn GetProcessIdOfThread(thread: *mut c_void) -> u32;
    fn GetActiveProcessorGroupCount() -> u16;
    fn GetProcessAffinityMask(process: *mut c_void, process_mask: *mut usize, system_mask: *mut usize) -> i32;
}

fn mode() -> Mode {
    static MODE: OnceLock<Mode> = OnceLock::new();
    *MODE.get_or_init(|| {
        let m = match std::env::var("VICTORY_AFFINITY").ok().as_deref() {
            Some("adaptive") => Mode::Adaptive,
            Some("free") => Mode::Free,
            _ => Mode::Console,
        };
        tracing::info!(?m, "UMBRA affinity mode (VICTORY_AFFINITY)");
        m
    })
}

// Never widen beyond the process's current permissions, never change a mask
// for another process, and never guess a mask on a multi-group machine.
fn allowed_mask(thread: *mut c_void) -> Option<usize> {
    let (mut process, mut system) = (0usize, 0usize);
    unsafe {
        if GetActiveProcessorGroupCount() != 1 || GetProcessIdOfThread(thread) != GetCurrentProcessId() {
            return None;
        }
        if GetProcessAffinityMask(GetCurrentProcess(), &mut process, &mut system) == 0 {
            return None;
        }
    }
    let allowed = process & system;
    (allowed != 0).then_some(allowed)
}

fn choose_mask(mode: Mode, asked: usize, allowed: usize) -> usize {
    if asked == 0 || allowed == 0 { return asked; }
    match mode {
        Mode::Console => asked,
        // Only repair impossible masks; leave valid guest pinning intact.
        Mode::Adaptive if asked & !allowed != 0 => allowed,
        // Actual OS affinity, not simulated success or a shadow guest mask.
        Mode::Free => allowed,
        _ => asked,
    }
}

fn report(api: &str, group: u16, asked: usize, applied: usize, ok: bool, error: u32) {
    static CALLS: AtomicU64 = AtomicU64::new(0);
    static FAILURES: AtomicU64 = AtomicU64::new(0);
    static CHANGES: AtomicU64 = AtomicU64::new(0);
    let calls = CALLS.fetch_add(1, Relaxed) + 1;
    let failures = if ok { FAILURES.load(Relaxed) } else { FAILURES.fetch_add(1, Relaxed) + 1 };
    let changes = if asked == applied { CHANGES.load(Relaxed) } else { CHANGES.fetch_add(1, Relaxed) + 1 };
    if calls <= 32 || (!ok && failures <= 32) || (asked != applied && changes <= 32) || calls % 128 == 0 {
        tracing::info!(api, group, asked = format_args!("{asked:#x}"), applied = format_args!("{applied:#x}"), ok, error, calls, failures, changes, "UMBRA affinity request");
    }
}

pub extern "system" fn SetThreadGroupAffinity(thread: *mut c_void, affinity: *const GroupAffinity, previous: *mut GroupAffinity) -> i32 {
    let entry_error = unsafe { GetLastError() };
    let m = mode();
    if affinity.is_null() {
        unsafe { SetLastError(entry_error); return host_set_group(thread, affinity, previous); }
    }
    let asked = unsafe { *affinity };
    let mut adjusted = asked;
    if m != Mode::Console && asked.group == 0 && asked.reserved == [0; 3] {
        if let Some(allowed) = allowed_mask(thread) {
            adjusted.mask = choose_mask(m, asked.mask, allowed);
        }
    }
    let arg = if adjusted.mask == asked.mask { affinity } else { &adjusted };
    unsafe { SetLastError(entry_error); }
    let result = unsafe { host_set_group(thread, arg, previous) };
    let error = unsafe { GetLastError() };
    report("SetThreadGroupAffinity", asked.group, asked.mask, adjusted.mask, result != 0, if result == 0 { error } else { 0 });
    unsafe { SetLastError(error); }
    result
}

pub extern "system" fn SetThreadAffinityMask(thread: *mut c_void, mask: usize) -> usize {
    let entry_error = unsafe { GetLastError() };
    let m = mode();
    let adjusted = if m == Mode::Console { mask } else { allowed_mask(thread).map_or(mask, |a| choose_mask(m, mask, a)) };
    unsafe { SetLastError(entry_error); }
    let result = unsafe { host_set_mask(thread, adjusted) };
    let error = unsafe { GetLastError() };
    report("SetThreadAffinityMask", 0, mask, adjusted, result != 0, if result == 0 { error } else { 0 });
    unsafe { SetLastError(error); }
    result
}

pub extern "system" fn SetThreadIdealProcessorEx(thread: *mut c_void, ideal: *const ProcessorNumber, previous: *mut ProcessorNumber) -> i32 {
    // Ideal processors are scheduling hints, not hard affinity. Do not alter them.
    unsafe { host_set_ideal(thread, ideal, previous) }
}

pub(crate) fn module() -> HleModule {
    HleModule {
        name: "affinity",
        dlls: &["kernel32.dll", "kernelbase.dll", "api-ms-win-core-processtopology-*", "api-ms-win-core-processthreads-*"],
        exports: vec![hle_export!(SetThreadGroupAffinity), hle_export!(SetThreadAffinityMask), hle_export!(SetThreadIdealProcessorEx)],
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn affinity_5600x_masks() {
        assert_eq!(choose_mask(Mode::Console, 0x1f00, 0xfff), 0x1f00);
        assert_eq!(choose_mask(Mode::Adaptive, 0x1f00, 0xfff), 0xfff);
        assert_eq!(choose_mask(Mode::Adaptive, 0x3fff, 0xfff), 0xfff);
        assert_eq!(choose_mask(Mode::Adaptive, 0xff, 0xfff), 0xff);
        assert_eq!(choose_mask(Mode::Free, 0xff, 0xfff), 0xfff);
        assert_eq!(choose_mask(Mode::Free, 0, 0xfff), 0);
        assert_eq!(choose_mask(Mode::Adaptive, 0x3fff, 0), 0x3fff);
        assert_eq!(choose_mask(Mode::Adaptive, 0x1f00, 0x33), 0x33);
    }
}
