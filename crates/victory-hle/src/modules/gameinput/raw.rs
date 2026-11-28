//! Raw keyboard and relative mouse events on a dedicated Windows message thread.
use std::ptr::{null, null_mut};
use std::sync::atomic::Ordering::{AcqRel, Acquire, Relaxed, Release};
use std::sync::atomic::{AtomicU8, AtomicUsize};

use super::AtomicU64;
use windows_sys::Win32::Foundation::{HWND, LPARAM, LRESULT, POINT, RECT, WPARAM};
use windows_sys::Win32::Graphics::Gdi::ClientToScreen;
use windows_sys::Win32::System::LibraryLoader::GetModuleHandleW;
use windows_sys::Win32::System::Threading::GetCurrentProcessId;
use windows_sys::Win32::UI::Accessibility::{HWINEVENTHOOK, SetWinEventHook, UnhookWinEvent};
use windows_sys::Win32::UI::Input::KeyboardAndMouse::{MAPVK_VSC_TO_VK_EX, MapVirtualKeyW};
use windows_sys::Win32::UI::Input::*;
use windows_sys::Win32::UI::WindowsAndMessaging as wm;
use windows_sys::core::w;

static FOCUS: AtomicUsize = AtomicUsize::new(0);
static CAPTURED: AtomicUsize = AtomicUsize::new(0);
static TOGGLE: AtomicU8 = AtomicU8::new(0);
static GENERATION: AtomicU64 = AtomicU64::new(0);
static KEYS: [AtomicU64; 4] = [const { AtomicU64::new(0) }; 4];
static MOTION: AtomicU64 = AtomicU64::new(0);

// Preserve both edges of a short tap between two GameInput readings.
struct Edges {
    queue: std::collections::VecDeque<(u8, bool)>,
    delivered: [u64; 4],
}
static EDGES: std::sync::LazyLock<std::sync::Mutex<Edges>> = std::sync::LazyLock::new(|| {
    std::sync::Mutex::new(Edges { queue: std::collections::VecDeque::with_capacity(256), delivered: [0; 4] })
});
static PENDING: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

fn reset_edges(mask: [u64; 4]) {
    let mut edges = EDGES.lock().unwrap_or_else(|e| e.into_inner());
    edges.queue.retain(|(k, _)| mask[*k as usize / 64] & (1 << (*k % 64)) != 0);
    for (bits, keep) in edges.delivered.iter_mut().zip(mask) { *bits &= keep; }
    PENDING.store(!edges.queue.is_empty(), Release);
}

fn read_edges() -> [u64; 4] {
    if !PENDING.load(Acquire) {
        return KEYS.each_ref().map(|key| key.load(Acquire));
    }
    let mut edges = EDGES.lock().unwrap_or_else(|e| e.into_inner());
    let mut changed = [0u64; 4];
    while let Some(&(k, down)) = edges.queue.front() {
        let i = k as usize / 64;
        let bit = 1 << (k % 64);
        if changed[i] & bit != 0 { break; }
        changed[i] |= bit;
        edges.queue.pop_front();
        if down { edges.delivered[i] |= bit; } else { edges.delivered[i] &= !bit; }
    }
    PENDING.store(!edges.queue.is_empty(), Release);
    edges.delivered
}

pub(super) fn sample() -> ([u64; 4], [i32; 2], u64, bool) {
    let generation = GENERATION.load(Acquire);
    let motion = decode(MOTION.swap(0, AcqRel));
    let keys = read_edges();
    let captured = CAPTURED.load(Acquire) != 0;
    let current = GENERATION.load(Acquire);
    let focus = FOCUS.load(Acquire);
    // A foreground event may still be queued on the input thread. Publish
    // neutral input as soon as Windows reports that the game lost focus.
    let focused = focus != 0 && unsafe { wm::GetForegroundWindow() as usize } == focus;
    if generation == current && focused {
        (keys, motion, generation, captured)
    } else {
        ([0; 4], [0; 2], current, false)
    }
}

pub(super) fn glyph_window() -> usize {
    FOCUS.load(Acquire)
}

pub(super) fn publish_glyph(window: usize, value: usize) -> bool {
    window != 0 && unsafe {
        wm::SetPropW(window as HWND, w!("UMBRA.ContextGlyph.v1"), value as _) != 0
    }
}

pub(crate) fn hide_cursor(hwnd: HWND) -> bool {
    CAPTURED.load(Acquire) == hwnd as usize
}

fn decode(value: u64) -> [i32; 2] {
    [value as i32, (value >> 32) as i32]
}

pub(super) fn start(toggle: u8) -> bool {
    TOGGLE.store(toggle, Relaxed);
    let (ready, result) = std::sync::mpsc::sync_channel(0);
    let spawned = std::thread::Builder::new()
        .name("umbra raw input".into())
        .spawn(move || {
            let Some((window, hook)) = setup() else {
                let _ = ready.send(false);
                return;
            };
            let _ = ready.send(true);
            // SAFETY: the window and hook belong to this thread.
            unsafe {
                let mut msg = wm::MSG::default();
                while wm::GetMessageW(&mut msg, null_mut(), 0, 0) > 0 {
                    wm::DispatchMessageW(&msg);
                }
                change_focus(null_mut());
                UnhookWinEvent(hook);
                register(null_mut(), RIDEV_REMOVE);
                wm::DestroyWindow(window);
            }
        });
    spawned.is_ok() && result.recv().unwrap_or(false)
}

fn setup() -> Option<(HWND, HWINEVENTHOOK)> {
    let class = w!("Umbra.RawInput");
    // SAFETY: the module and callback outlive the message-only window.
    unsafe {
        let module = GetModuleHandleW(null());
        let window_class = wm::WNDCLASSW {
            lpfnWndProc: Some(message),
            hInstance: module,
            lpszClassName: class,
            ..Default::default()
        };
        if wm::RegisterClassW(&window_class) == 0 {
            return None;
        }
        let window = wm::CreateWindowExW(
            0,
            class,
            class,
            0,
            0,
            0,
            0,
            0,
            wm::HWND_MESSAGE,
            null_mut(),
            module,
            null(),
        );
        if window.is_null() {
            return None;
        }
        let hook = SetWinEventHook(
            wm::EVENT_SYSTEM_FOREGROUND,
            wm::EVENT_SYSTEM_FOREGROUND,
            null_mut(),
            Some(foreground),
            0,
            0,
            wm::WINEVENT_OUTOFCONTEXT,
        );
        if hook.is_null() || !register(window, RIDEV_INPUTSINK) {
            if !hook.is_null() {
                UnhookWinEvent(hook);
            }
            wm::DestroyWindow(window);
            return None;
        }
        change_focus(wm::GetForegroundWindow());
        Some((window, hook))
    }
}

fn register(window: HWND, flags: u32) -> bool {
    let devices = [2, 6].map(|usage| RAWINPUTDEVICE {
        usUsagePage: 1,
        usUsage: usage,
        dwFlags: flags,
        hwndTarget: window,
    });
    // SAFETY: the array holds both descriptors.
    unsafe {
        RegisterRawInputDevices(
            devices.as_ptr(),
            devices.len() as u32,
            size_of::<RAWINPUTDEVICE>() as u32,
        ) != 0
    }
}

unsafe extern "system" fn foreground(
    _: HWINEVENTHOOK,
    _: u32,
    hwnd: HWND,
    _: i32,
    _: i32,
    _: u32,
    _: u32,
) {
    // Observe queued transitions too, so a fast switch away and back still
    // releases capture and clears held buttons.
    change_focus(hwnd);
}

fn change_focus(hwnd: HWND) {
    let mut owner = 0;
    // SAFETY: the OS validates the window and writes a process ID.
    let ours = unsafe {
        wm::GetWindowThreadProcessId(hwnd, &mut owner) != 0 && owner == GetCurrentProcessId()
    };
    let next = if ours { hwnd as usize } else { 0 };
    if FOCUS.swap(next, AcqRel) != next {
        for keys in &KEYS {
            keys.store(0, Release);
        }
        reset_edges([0; 4]);
        release_capture();
    }
}

thread_local! {
    static WHEEL: std::cell::Cell<[i32; 2]> = const { std::cell::Cell::new([0; 2]) };
}

fn clear_mouse() {
    WHEEL.set([0; 2]);
    MOTION.store(0, Release);
    KEYS[0].fetch_and(!0x4cfe, AcqRel);
    reset_edges([!0x4cfe, u64::MAX, u64::MAX, u64::MAX]);
    GENERATION.fetch_add(1, Release);
}

fn release_capture() {
    if CAPTURED.swap(0, AcqRel) != 0 {
        // SAFETY: release the rectangle we installed.
        unsafe {
            wm::ClipCursor(null());
        }
    }
    clear_mouse();
}

fn toggle_capture() {
    if CAPTURED.load(Relaxed) != 0 {
        release_capture();
        return;
    }
    let hwnd = FOCUS.load(Acquire) as HWND;
    // SAFETY: local outputs receive the client rectangle in screen coordinates.
    unsafe {
        let mut client = RECT::default();
        if hwnd.is_null()
            || hwnd != wm::GetForegroundWindow()
            || wm::GetClientRect(hwnd, &mut client) == 0
        {
            return;
        }
        let mut top = POINT {
            x: client.left,
            y: client.top,
        };
        let mut bottom = POINT {
            x: client.right,
            y: client.bottom,
        };
        if ClientToScreen(hwnd, &mut top) == 0
            || ClientToScreen(hwnd, &mut bottom) == 0
            || top.x >= bottom.x
            || top.y >= bottom.y
        {
            return;
        }
        let rect = RECT {
            left: top.x,
            top: top.y,
            right: bottom.x,
            bottom: bottom.y,
        };
        if wm::ClipCursor(&rect) != 0 {
            clear_mouse();
            CAPTURED.store(hwnd as usize, Release);
            wm::SetCursor(null_mut());
        }
    }
}

fn held(key: u8, down: bool) -> bool {
    let bucket = &KEYS[usize::from(key) / 64];
    let bit = 1u64 << (u32::from(key) % 64);
    if (bucket.load(Relaxed) & bit != 0) == down { return false; }
    let mut edges = EDGES.lock().unwrap_or_else(|e| e.into_inner());
    if edges.queue.len() == 256 {
        edges.queue.clear();
        edges.delivered = KEYS.each_ref().map(|key| key.load(Acquire));
    }
    edges.queue.push_back((key, down));
    PENDING.store(true, Release);
    if down { bucket.fetch_or(bit, AcqRel); } else { bucket.fetch_and(!bit, AcqRel); }
    down
}

unsafe extern "system" fn message(
    hwnd: HWND,
    code: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    if code == wm::WM_INPUT {
        // The foreground notification can arrive after the first key packet.
        let active = unsafe { wm::GetForegroundWindow() };
        if active as usize != FOCUS.load(Acquire) {
            change_focus(active);
        }
        if FOCUS.load(Acquire) == 0 {
            return unsafe { wm::DefWindowProcW(hwnd, code, wparam, lparam) };
        }
        let mut raw = RAWINPUT::default();
        let mut size = size_of::<RAWINPUT>() as u32;
        // SAFETY: the message owns this packet; the fixed buffer fits mice and keyboards.
        let header = size_of::<RAWINPUTHEADER>() as u32;
        let bytes = unsafe {
            GetRawInputData(
                lparam as _,
                RID_INPUT,
                (&raw mut raw).cast(),
                &mut size,
                header,
            )
        };
        if bytes >= header && bytes != u32::MAX {
            let payload = (bytes - header) as usize;
            match raw.header.dwType {
                RIM_TYPEKEYBOARD if payload >= size_of::<RAWKEYBOARD>() => {
                    // SAFETY: the header identifies this union member.
                    let key = unsafe { raw.data.keyboard };
                    let flags = u32::from(key.Flags);
                    let vk = match key.VKey {
                        // SAFETY: Win32 scan code translation has no pointer outputs.
                        0x10 => unsafe {
                            MapVirtualKeyW(u32::from(key.MakeCode), MAPVK_VSC_TO_VK_EX) as u16
                        },
                        0x11 => 0xa2 + u16::from(flags & wm::RI_KEY_E0 != 0),
                        0x12 => 0xa4 + u16::from(flags & wm::RI_KEY_E0 != 0),
                        other => other,
                    };
                    if (8..255).contains(&vk)
                        && held(vk as u8, flags & wm::RI_KEY_BREAK == 0)
                        && vk == u16::from(TOGGLE.load(Relaxed))
                    {
                        toggle_capture();
                    }
                }
                RIM_TYPEMOUSE
                    if CAPTURED.load(Acquire) != 0 && payload >= size_of::<RAWMOUSE>() =>
                {
                    // SAFETY: the header identifies a mouse and flags are the low word.
                    let (mouse, flags) = unsafe {
                        (
                            raw.data.mouse,
                            raw.data.mouse.Anonymous.Anonymous.usButtonFlags,
                        )
                    };
                    if flags != 0 {
                        for (i, key) in [1, 2, 4, 5, 6].into_iter().enumerate() {
                            if flags & (1 << (2 * i)) != 0 {
                                held(key, true);
                            }
                            if flags & (2 << (2 * i)) != 0 {
                                held(key, false);
                            }
                        }
                    }
                    // Reserved virtual-key values are internal wheel pulses only.
                    for (axis, (flag, positive, negative)) in [(0x0400, 7, 10), (0x0800, 11, 14)].into_iter().enumerate() {
                        if flags & flag != 0 {
                            let delta = unsafe { mouse.Anonymous.Anonymous.usButtonData } as i16;
                            let mut remainder = WHEEL.get();
                            let sum = remainder[axis] + i32::from(delta);
                            remainder[axis] = sum % 120;
                            WHEEL.set(remainder);
                            if sum.abs() >= 120 {
                                let key = if sum > 0 { positive } else { negative };
                                for _ in 0..(sum.unsigned_abs() / 120).min(32) {
                                    held(key, true);
                                    held(key, false);
                                }
                            }
                        }
                    }
                    if mouse.usFlags & MOUSE_MOVE_ABSOLUTE == 0
                        && (mouse.lLastX != 0 || mouse.lLastY != 0)
                    {
                        let _ = MOTION.fetch_update(AcqRel, Relaxed, |old| {
                            let [x, y] = decode(old);
                            let x = x.saturating_add(mouse.lLastX);
                            let y = y.saturating_add(mouse.lLastY);
                            Some(u64::from(x as u32) | (u64::from(y as u32) << 32))
                        });
                    }
                }
                _ => {}
            }
        }
    }
    // SAFETY: default handling also frees the system's input packet.
    unsafe { wm::DefWindowProcW(hwnd, code, wparam, lparam) }
}
