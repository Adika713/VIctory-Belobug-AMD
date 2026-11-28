//! Experimental title-side keyboard registration and opt-in isolated single bindings. GPL-3.0-or-later.
//! Only installed for the exact title hash checked by the caller. No title file is changed.
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::OnceLock;
use std::collections::BTreeMap;

use anyhow::{Result, ensure};
use windows_sys::Win32::System::Diagnostics::Debug::FlushInstructionCache;
use windows_sys::Win32::System::Memory::{PAGE_EXECUTE_READ, PAGE_EXECUTE_READWRITE, VirtualProtect};
use windows_sys::Win32::System::Threading::GetCurrentProcess;

const POLL_CALL: usize = 0x00a1c264;
const POLL: usize = 0x043a1c30;
const NEXT_CALL: usize = 0x00a1c269;
const KEYBOARD_INIT: usize = 0x01e04520;
const REGISTER_CALL: usize = 0x02232c25;
const REGISTER: usize = 0x041c9310;
const QUEUE_CALLBACK: usize = 0x041c94d0;
const REGISTRY: usize = 0x09ab14c8;
const KEYBOARD: usize = 0x09ab1bc0;
const KEYBOARD_VTABLE: usize = 0x065f2100;
const GAMEPAD_VTABLE: usize = 0x065f1cc0;
const CONTEXT: usize = 0x0ab77b90;
const DEVICE_COUNT: usize = 0x09ab1b8c;
const KEYBOARD_UPDATE: usize = 0x05457890;
const KEYBOARD_BUFFERS: usize = 0x09ab17e8;
const KEYBOARD_INDEX: usize = 0x09ab1ae8;
const QUEUE_COUNT: usize = 0x26b8;
const ENTER: usize = 0x0d;
const ALT_ENTER: usize = 0xfd;
static CALLBACK_THUNK: AtomicUsize = AtomicUsize::new(0);
static TRACE_ATTACHED: AtomicBool = AtomicBool::new(false);
static CALLBACKS: AtomicUsize = AtomicUsize::new(0);
static ENTER_CALLBACKS: AtomicUsize = AtomicUsize::new(0);
static CALLBACK_LOGS: AtomicUsize = AtomicUsize::new(0);
static UPDATE_LOGS: AtomicUsize = AtomicUsize::new(0);
static UPDATE_SEEN: AtomicBool = AtomicBool::new(false);
static LAST_PAIR: AtomicUsize = AtomicUsize::new(usize::MAX);
static BASE: AtomicUsize = AtomicUsize::new(0);
static ATTEMPTED: AtomicBool = AtomicBool::new(false);


// PLAYER-only experiment. The original group rebuild removes old registrations
// before this call. Never modify a shared descriptor or the state hash table.
const GROUP_REBUILD: usize = 0x014052f0;
const GROUP_RECREATE: usize = 0x01405320;
// Bound by the next known destructor entry; never search outside this range.
const GROUP_RECREATE_END: usize = 0x014053d0;
const GROUP_BUILD_CHILDREN: usize = 0x01405470;
// Exact wrapper bytes from the supplied Ghidra listing. The final E9 is a
// tail jump to the recreation function, NOT the registration function.
const GROUP_WRAPPER: [u8; 33] = [
    0x56, 0x48, 0x83, 0xec, 0x20, 0x48, 0x89, 0xce,
    0x8b, 0x49, 0x04, 0x48, 0x8b, 0x56, 0x08,
    0xe8, 0x4c, 0x49, 0x10, 0x00, 0x48, 0x89, 0xf1,
    0x48, 0x83, 0xc4, 0x20, 0x5e, 0xe9, 0x0f, 0x00, 0x00, 0x00,
];
const GROUP_REGISTER: usize = 0x001d67c0;
const GROUP_COUNT: usize = 0x0ab77bd4;
const GROUP_ARRAY: usize = 0x0ab77bd8;
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct BindingSpec { group: usize, id: u32, old: u32, new: u32 }
#[cfg(test)]
const DEFAULT_BINDING: BindingSpec = BindingSpec { group: 577, id: 0xc7b5340a, old: 0x3006, new: 0x0d };
static BINDINGS: OnceLock<BTreeMap<usize, BindingSpec>> = OnceLock::new();

fn parse_hex(s: &str) -> Result<u32> {
    Ok(u32::from_str_radix(s.trim().trim_start_matches("0x").trim_start_matches("0X"), 16)?)
}
fn parse_bindings(text: &str) -> Result<BTreeMap<usize, BindingSpec>> {
    let mut map = BTreeMap::new();
    for (line_no, line) in text.lines().enumerate() {
        let line = line.split('#').next().unwrap_or("").trim();
        if line.is_empty() { continue; }
        let fields: Vec<_> = line.split(',').map(str::trim).collect();
        ensure!(fields.len() == 4, "binding line {}: expected group,id,old,new", line_no + 1);
        let group: usize = fields[0].parse()?;
        let spec = BindingSpec { group, id: parse_hex(fields[1])?, old: parse_hex(fields[2])?, new: parse_hex(fields[3])? };
        ensure!((1..4096).contains(&group) && spec.id != 0 && (0x3000..=0x3014).contains(&spec.old)
            && (1..=0xfe).contains(&spec.new), "binding line {}: unsupported fields", line_no + 1);
        ensure!(!map.contains_key(&group), "duplicate binding group {}", group);
        map.insert(group, spec);
    }
    Ok(map)
}

fn load_bindings() -> Result<BTreeMap<usize, BindingSpec>> {
    match std::env::var_os("UMBRA_NATIVE_BINDINGS_FILE") {
        Some(path) => parse_bindings(&std::fs::read_to_string(path)?),
        None => parse_bindings(r#"
# v0.4.2 experimental measured candidates; group,id,old,new
# boat W/S shared with left stick axis test; vehicle F
35,0x9c5e030c,0x300c,0x0057
43,0x41ac83d1,0x3004,0x0046
48,0x27ad4433,0x300c,0x0057
54,0xee2804d0,0x3009,0x0053
58,0xb9f544b0,0x300c,0x0057
70,0x0a51c67e,0x300c,0x0057
83,0x2eab0795,0x3004,0x0046
91,0x23a58864,0x3004,0x0046
104,0xd6d48982,0x3004,0x0046
112,0xabe6ca70,0x300c,0x0057
129,0xd82e0bd2,0x300f,0x001b
173,0xd596cfb0,0x3004,0x0046
205,0xcefd9220,0x3004,0x0046
207,0x9bee9213,0x3004,0x0046
212,0xdff812f9,0x3004,0x0046
214,0x54a852aa,0x300c,0x0057
232,0x585e942d,0x3009,0x0053
238,0x5b9fd4e2,0x300c,0x0057
257,0x9efb5650,0x3004,0x0046
305,0x462cdb2c,0x300c,0x0057
325,0x658c5d4e,0x3009,0x0053
344,0x428d5f39,0x3009,0x0053
350,0x639b9fc9,0x3009,0x0053
365,0x37d1e1cc,0x3009,0x0053
385,0x7c0162c0,0x3004,0x0046
389,0x47496305,0x3004,0x0046
396,0x6e1f639b,0x3009,0x0053
403,0xcdc4e4e9,0x3006,0x000d
407,0xc13a6564,0x3009,0x0053
415,0x399c6619,0x3004,0x0046
426,0x377fa74f,0x3009,0x0053
429,0xc75c27b0,0x3004,0x0046
430,0x3f6367b0,0x3004,0x0046
433,0xb341e812,0x300c,0x0057
458,0xcba22a8f,0x300c,0x0057
464,0xd7de6b1e,0x3004,0x0046
469,0x09a92b8b,0x3004,0x0046
474,0x620a6c5e,0x300f,0x001b
483,0x9fa5ad07,0x3004,0x0046
503,0xf8982f00,0x3009,0x0053
539,0xf4d1b1f8,0x3004,0x0046
577,0xc7b5340a,0x3006,0x000d
620,0x1fea780a,0x3004,0x0046
623,0xd51b784f,0x3004,0x0046
627,0xf2bb78bb,0x3004,0x0046
639,0xfefab9b4,0x3004,0x0046
651,0x7232bab3,0x300c,0x0057
658,0xc231bb0f,0x3004,0x0046
660,0xd1887b3f,0x3009,0x0053
681,0x16c4fd80,0x300c,0x0057
688,0xa09d7e9b,0x3009,0x0053
689,0x07b8beaf,0x300c,0x0057
695,0x084dff95,0x3009,0x0053
"#),
    }
}

const CHILD_VTABLE: usize = 0x065b4c80;
const FACTORY_VTABLE: usize = 0x065b4f50;
static BIND_CLONES: AtomicUsize = AtomicUsize::new(0);

// A private copy of the observed single-entry inline vector. The observed
// child destructor frees its result vectors, not its config pointer at +0x10.
// Keep this allocation alive until process exit. Unknown other ownership paths
// are an experimental risk; bound the number of allocations to 64.
#[repr(C, align(8))]
struct IsolatedConfig {
    capacity: u32,
    count: u32,
    data: usize,
    record: [u32; 4],
}

// Query the engine's existing input-state map using its own lookup routine.
// The enabled bit is not proof of subscription: newly built children can
// already be enabled before GROUP_REGISTER runs. Never remove a live entry.
const INPUT_MAP: usize = 0x0ab77e80;
const INPUT_LOOKUP: usize = 0x001d6bf0;
unsafe fn subscription_count(base: usize, child: usize, key: u32) -> Result<usize> {
    let read32 = |at: usize| unsafe { std::ptr::read_volatile(at as *const u32) };
    let read = |at: usize| unsafe { std::ptr::read_volatile(at as *const usize) };
    let map = base + INPUT_MAP;
    let buckets = read32(map);
    let used = read32(map + 4);
    let data = read(map + 8);
    if used == 0 { return Ok(0); }
    ensure!(buckets > 0 && buckets <= 8192 && used <= buckets * 16
        && data != 0 && data % 8 == 0, "PLAYER state map header mismatch");
    let lookup: unsafe extern "win64" fn(u32, usize, u32) -> usize =
        unsafe { std::mem::transmute(base + INPUT_LOOKUP) };
    let state = unsafe { lookup(buckets, data, key) };
    ensure!(read32(map) == buckets && read32(map + 4) == used && read(map + 8) == data,
        "PLAYER state map changed during lookup");
    if state == 0 { return Ok(0); }
    // Verify the returned state belongs to the observed 16-slot bucket layout.
    let offset = state.checked_sub(data).ok_or_else(|| anyhow::anyhow!("PLAYER state pointer outside map"))?;
    ensure!(offset < buckets as usize * 0x790 && offset % 0x790 >= 0x18
        && (offset % 0x790 - 0x18) % 0x78 == 0
        && (offset % 0x790 - 0x18) / 0x78 < 16,
        "PLAYER state pointer layout mismatch");
    ensure!(read32(state - 8) == key, "PLAYER state key mismatch");
    let mut hits = 0;
    for off in [0usize, 0x10] {
        let cap = read32(state + off);
        let n = read32(state + off + 4);
        let ptr = read(state + off + 8);
        ensure!(n <= cap && n <= 8192 && (n == 0 || (ptr != 0 && ptr % 8 == 0)),
            "PLAYER subscription vector mismatch");
        for i in 0..n as usize {
            if read(ptr + i * 8) == child { hits += 1; }
        }
        ensure!(read32(state + off) == cap && read32(state + off + 4) == n
            && read(state + off + 8) == ptr, "PLAYER subscription vector changed");
    }
    ensure!(read32(map) == buckets && read32(map + 4) == used && read(map + 8) == data,
        "PLAYER state map changed while inspecting subscriptions");
    Ok(hits)
}

// State 8 is a deliberately scoped experimental allowance, not a decoded
// state-machine meaning. All identity, layout and membership guards remain.
fn eligible_pre_registration_state(active: u8, state: u32) -> bool {
    (active == 0 && state <= 3) || (active == 1 && matches!(state, 4 | 8))
}

unsafe fn isolate_binding_config(base: usize, group: usize) -> Result<Option<BindingSpec>> {
    let read = |at: usize| unsafe { std::ptr::read_volatile(at as *const usize) };
    let read32 = |at: usize| unsafe { std::ptr::read_volatile(at as *const u32) };
    let read8 = |at: usize| unsafe { std::ptr::read_volatile(at as *const u8) };
    let count = read32(base + GROUP_COUNT) as usize;
    let table = read(base + GROUP_ARRAY);
    if table == 0 || count > 4096 || group < table { return Ok(None); }
    let delta = group - table;
    if delta % 0x160 != 0 { return Ok(None); }
    let index = delta / 0x160;
    if index >= count { return Ok(None); }
    let Some(spec) = BINDINGS.get().and_then(|map| map.get(&index)).copied() else { return Ok(None); };
    ensure!(group % 8 == 0 && read32(group + 0x128) == spec.id,
        "binding group identity mismatch");
    ensure!(read32(group) == 1 && read32(group + 4) == 1,
        "binding child count/capacity mismatch");
    let list = read(group + 8);
    ensure!(list == group + 0x10, "binding child list is not the observed inline vector");
    let child = read(list);
    ensure!(child != 0 && child % 8 == 0 && read(child) == base + CHILD_VTABLE,
        "binding child vtable mismatch");
    ensure!(unsafe { std::ptr::read_volatile((child + 0x18) as *const u16) } == spec.group as u16
        && read8(child + 0x1a) == 2, "binding child identity mismatch");
    let factory = read(child + 8);
    ensure!(factory != 0 && factory % 8 == 0 && read(factory) == base + FACTORY_VTABLE
        && read8(factory + 8) == 0, "binding factory mismatch");
    let config = read(child + 0x10);
    ensure!(config != 0 && config % 8 == 0 && read32(config) == 1
        && read32(config + 4) == 1, "binding config header mismatch");
    let data = read(config + 8);
    ensure!(data == config + 0x10, "binding config not inline");
    let primary = read32(data);
    let secondary = read32(data + 4);
    let flags = read32(data + 8);
    ensure!(secondary == 0xf000 && flags & 0xff == 0, "binding bind flags/sentinel mismatch");
    if primary == spec.new { return Ok(None); }
    ensure!(primary == spec.old, "binding original bind mismatch");
    // At the verified rebuild registration site, enabled/state alone does
    // not establish membership. State 8 was observed here in v0.3.2.
    // Keep that state intact; require actual absence from both lists before
    // permitting this experimental pre-registration config substitution.
    let active = read8(child + 0x41);
    let state = read32(child + 0x1c);
    let old_hits = unsafe { subscription_count(base, child, primary) }?;
    let new_hits = unsafe { subscription_count(base, child, spec.new) }?;
    tracing::info!("UMBRA_REAL_INPUT: v0.4.2 before registration group={} active={} state={} old_hits={} native_hits={}", spec.group, active, state, old_hits, new_hits);
    ensure!(old_hits == 0 && new_hits == 0,
        "binding already subscribed; refusing late rebind (old={} native={})", old_hits, new_hits);
    ensure!(eligible_pre_registration_state(active, state),
        "binding unexpected child state: active={} state={}", active, state);
    // Bounded process-lifetime allocation budget. A measured startup rebuilds
    // 53 groups twice. Reserve atomically; never free a config while the
    // title may retain it. Further rebuilds remain experimental.
    const MAX_BIND_CLONES: usize = 256;
    let clone_index = BIND_CLONES.fetch_update(Ordering::AcqRel, Ordering::Acquire,
        |n| if n < MAX_BIND_CLONES { Some(n + 1) } else { None })
        .map_err(|n| anyhow::anyhow!("binding clone limit reached ({}/{})", n, MAX_BIND_CLONES))? + 1;
    let mut copy = Box::new(IsolatedConfig {
        capacity: 1, count: 1, data: 0,
        record: [spec.new, secondary, flags, 0],
    });
    copy.data = copy.record.as_ptr() as usize;
    let private = Box::into_raw(copy) as usize;
    // All original registration work is performed by the game's own function.
    unsafe { std::ptr::write_volatile((child + 0x10) as *mut usize, private) };
    tracing::info!("UMBRA_REAL_INPUT: v0.4.2 private bind group={} id={:#x} old={:#x} new={:#x} clone={}/{}", spec.group, spec.id, spec.old, spec.new, clone_index, MAX_BIND_CLONES);
    Ok(Some(spec))
}

extern "win64" fn register_configured_group(group: usize) {
    let base = BASE.load(Ordering::Acquire);
    let original: unsafe extern "win64" fn(usize) = unsafe { std::mem::transmute(base + GROUP_REGISTER) };
    let changed = match unsafe { isolate_binding_config(base, group) } {
        Ok(changed) => changed,
        Err(e) => { tracing::warn!("UMBRA_REAL_INPUT: v0.4.2 binding skipped group_ptr={:#x}: {}", group, e); None }
    };
    unsafe { original(group) };
    if let Some(spec) = changed {
        // Re-read the child after registration; avoid trusting a cached address.
        let result = unsafe {
            let list = std::ptr::read_volatile((group + 8) as *const usize);
            let n = std::ptr::read_volatile((group + 4) as *const u32);
            if n == 1 && list == group + 0x10 {
                let child = std::ptr::read_volatile(list as *const usize);
                if child != 0 && child % 8 == 0 && std::ptr::read_volatile(child as *const usize) == base + CHILD_VTABLE {
                    (subscription_count(base, child, spec.old), subscription_count(base, child, spec.new))
                } else { (Err(anyhow::anyhow!("child changed")), Err(anyhow::anyhow!("child changed"))) }
            } else { (Err(anyhow::anyhow!("child vector changed")), Err(anyhow::anyhow!("child vector changed"))) }
        };
        match result {
            (Ok(0), Ok(1)) => tracing::info!("UMBRA_REAL_INPUT: v0.4.2 group={} native subscription verified (old=0 native=1); action not yet verified", spec.group),
            (old, native) => tracing::warn!("UMBRA_REAL_INPUT: v0.4.2 group={} post-registration verification not confirmed: old={:?} native={:?}", spec.group, old, native),
        }
    }
}

// Recognize exactly one relative CALL/JMP to the original registration within
// the actual recreation routine, preceded by its child-building CALL.
// This is a narrow byte-pattern guard, not an instruction decoder. The caller
// has already verified the title hash. If missing/ambiguous, retain v0.2.
fn relative_sites(code: &[u8], start: usize, target: usize, allow_jump: bool) -> Vec<(usize, u8)> {
    code.windows(5).enumerate().filter_map(|(i, b)| {
        if b[0] != 0xe8 && !(allow_jump && b[0] == 0xe9) { return None; }
        let rel = i32::from_le_bytes([b[1], b[2], b[3], b[4]]);
        if start as i64 + i as i64 + 5 + i64::from(rel) == target as i64 {
            Some((start + i, b[0]))
        } else { None }
    }).collect()
}
fn group_registration_site(wrapper: &[u8], code: &[u8]) -> Option<(usize, u8)> {
    if wrapper != GROUP_WRAPPER.as_slice() || code.len() != GROUP_RECREATE_END - GROUP_RECREATE {
        return None;
    }
    let recreate = relative_sites(code, GROUP_RECREATE, GROUP_BUILD_CHILDREN, false);
    let register = relative_sites(code, GROUP_RECREATE, GROUP_REGISTER, true);
    if recreate.len() == 1 && register.len() == 1 && recreate[0].0 + 5 <= register[0].0 {
        Some(register[0])
    } else { None }
}

fn call_bytes(from: usize, to: usize) -> Result<[u8; 5]> {
    let rel = i32::try_from(to as i64 - (from as i64 + 5))?;
    let mut out = [0xe8, 0, 0, 0, 0];
    out[1..].copy_from_slice(&rel.to_le_bytes());
    Ok(out)
}

// Preserve the exact event and receiver: diagnostics never synthesize an event.
// Only the keyboard's verified callback slot points here, not the gamepad's.
extern "win64" fn trace_keyboard_callback(ctx: usize, event: *const u32) {
    let base = BASE.load(Ordering::Acquire);
    let original: unsafe extern "win64" fn(usize, *const u32) =
        unsafe { std::mem::transmute(base + QUEUE_CALLBACK) };
    CALLBACKS.fetch_add(1, Ordering::Relaxed);
    // The original callback expects a valid event with at least four u32 words.
    // Log only configured keys and Enter; do not collect unrelated key values.
    let mut detail = None;
    if ctx == base + CONTEXT && !event.is_null() {
        let code = unsafe { std::ptr::read_unaligned(event) };
        let key = (code >> 8) & 0xffff;
        let enter = key == ENTER as u32 || key == ALT_ENTER as u32;
        let configured = BINDINGS.get().is_some_and(|m| m.values().any(|spec| spec.new == key));
        if enter || configured {
            if enter { ENTER_CALLBACKS.fetch_add(1, Ordering::Relaxed); }
            if CALLBACK_LOGS.fetch_add(1, Ordering::Relaxed) < 192 {
                let kind = unsafe { std::ptr::read_unaligned(event.add(1)) };
                let value = unsafe { std::ptr::read_unaligned(event.add(2)) };
                let before = unsafe { std::ptr::read_volatile((ctx + QUEUE_COUNT) as *const u16) };
                detail = Some((code, kind, value, before, key));
            }
        }
    }
    unsafe { original(ctx, event) };
    if let Some((code, kind, value, before, key)) = detail {
        let after = unsafe { std::ptr::read_volatile((ctx + QUEUE_COUNT) as *const u16) };
        tracing::info!("UMBRA_REAL_INPUT: BIND_CALLBACK key={:#x} code={:#010x} word1={:#010x} word2={:#010x} queue_before={} queue_after={} (sampled)", key, code, kind, value, before, after);
    }
}

// Observe the existing keyboard update in place, preserving its ABI and call.
// The original function compares these two 256-byte state buffers.
extern "win64" fn trace_keyboard_update(obj: usize) {
    let base = BASE.load(Ordering::Acquire);
    let original: unsafe extern "win64" fn(usize) =
        unsafe { std::mem::transmute(base + KEYBOARD_UPDATE) };
    if obj != base + KEYBOARD {
        unsafe { original(obj) };
        return;
    }
    let first = !UPDATE_SEEN.swap(true, Ordering::Relaxed);
    let b = base + KEYBOARD_BUFFERS;
    let (a0, a1, b0, b1, index) = unsafe {
        (std::ptr::read_volatile((b + ENTER) as *const u8),
         std::ptr::read_volatile((b + 0x100 + ENTER) as *const u8),
         std::ptr::read_volatile((b + ALT_ENTER) as *const u8),
         std::ptr::read_volatile((b + 0x100 + ALT_ENTER) as *const u8),
         std::ptr::read_volatile((base + KEYBOARD_INDEX) as *const u8))
    };
    let pair = (a0 as usize) | ((a1 as usize) << 8) | ((b0 as usize) << 16) | ((b1 as usize) << 24);
    let changed = LAST_PAIR.swap(pair, Ordering::Relaxed) != pair;
    let before = CALLBACKS.load(Ordering::Relaxed);
    let enter_before = ENTER_CALLBACKS.load(Ordering::Relaxed);
    unsafe { original(obj) };
    let after = CALLBACKS.load(Ordering::Relaxed);
    let enter_after = ENTER_CALLBACKS.load(Ordering::Relaxed);
    if first || (changed && UPDATE_LOGS.fetch_add(1, Ordering::Relaxed) < 48) {
        // Confirm the wrapper still belongs to the live keyboard receiver.
        let head = unsafe { std::ptr::read_volatile((obj + 8) as *const usize) };
        let first_slot = base + 0x0ab7a0c0;
        let live = TRACE_ATTACHED.load(Ordering::Acquire)
            && head >= first_slot && head < first_slot + 8 * 0x30
            && (head - first_slot) % 0x30 == 0
            && unsafe { std::ptr::read_volatile((head + 8) as *const usize) }
                == CALLBACK_THUNK.load(Ordering::Acquire);
        tracing::info!("UMBRA_REAL_INPUT: KEYBOARD_UPDATE enter=[{},{}] alt=[{},{}] index={} attached={} callbacks_delta={} enter_delta={} callbacks_total={} enter_total={}",
            a0, a1, b0, b1, index, live, after.wrapping_sub(before), enter_after.wrapping_sub(enter_before), after, enter_after);
    }
}

fn jump_thunk(target: usize) -> [u8; 12] {
    let mut code = [0u8; 12];
    code[..2].copy_from_slice(&[0x48, 0xb8]);
    code[2..10].copy_from_slice(&(target as u64).to_le_bytes());
    code[10..].copy_from_slice(&[0xff, 0xe0]);
    code
}

// The original caller already invokes this no-argument polling function on
// the title's input thread. Keep that call, then attach the keyboard once
// the title has initialized the registry and installed its own receiver.
extern "win64" fn poll_and_register() {
    let base = BASE.load(Ordering::Acquire);
    if base == 0 { return; }
    // SAFETY: original call and image identity were verified before patching.
    let poll: unsafe extern "win64" fn() = unsafe { std::mem::transmute(base + POLL) };
    unsafe { poll() };
    if ATTEMPTED.load(Ordering::Acquire) { return; }
    // SAFETY: offsets are inside the known title image; the title owns this
    // input registry. This is an observational check, not a lock of the registry.
    unsafe {
        let read = |at: usize| std::ptr::read_volatile(at as *const usize);
        let keyboard = base + KEYBOARD;
        if read(base + REGISTRY) != keyboard || read(keyboard) != base + KEYBOARD_VTABLE
            || std::ptr::read_volatile((base + DEVICE_COUNT) as *const u32) == 0 {
            return;
        }
        let pad = read(base + REGISTRY + 8);
        // The observed build has its first pad object directly after keyboard.
        if pad != base + 0x09ab1ce0 || read(pad) != base + GAMEPAD_VTABLE { return; }
        let node = read(pad + 8);
        // Only inspect the eight static callback slots of this exact manager.
        let first = base + 0x0ab7a0c0;
        if node < first || node >= first + 8 * 0x30 || (node - first) % 0x30 != 0 { return; }
        if read(node) != base + CONTEXT || read(node + 8) != base + QUEUE_CALLBACK { return; }
        if ATTEMPTED.swap(true, Ordering::AcqRel) { return; }
        if read(keyboard + 8) != 0 {
            tracing::warn!("UMBRA_REAL_INPUT: keyboard already has a receiver; no additional registration attempted");
            return;
        }
        let register: unsafe extern "win64" fn(u64) = std::mem::transmute(base + REGISTER);
        register(0);
        let head = read(keyboard + 8);
        if head >= first && head < first + 8 * 0x30 && (head - first) % 0x30 == 0
            && read(head) == base + CONTEXT && read(head + 8) == base + QUEUE_CALLBACK {
            tracing::info!("UMBRA_REAL_INPUT: keyboard callback registered; bindings NOT verified");
            let thunk = CALLBACK_THUNK.load(Ordering::Acquire);
            // The slot is 8-byte aligned and verified to belong to the keyboard.
            // Atomic replacement avoids a torn function pointer; preserve context/next.
            let slot = &*((head + 8) as *const AtomicUsize);
            if thunk != 0 && slot.compare_exchange(base + QUEUE_CALLBACK, thunk, Ordering::AcqRel, Ordering::Acquire).is_ok() {
                TRACE_ATTACHED.store(true, Ordering::Release);
                tracing::info!("UMBRA_REAL_INPUT: keyboard callback trace attached (original preserved)");
            } else {
                tracing::warn!("UMBRA_REAL_INPUT: keyboard callback trace NOT attached; slot changed");
            }
        } else {
            tracing::warn!("UMBRA_REAL_INPUT: keyboard callback registration did not verify; no retry");
        }
    }
}

/// # Safety
/// The exact matching original title is mapped, relocated and has not run yet.
pub unsafe fn install(base: usize, size: usize) -> Result<()> {
    ensure!(base != 0 && size >= 0x0ab7a240, "UMBRA_REAL_INPUT: title layout too small");
    // Validate both adjacent calls and the independent registration call.
    for (from, to) in [(POLL_CALL, POLL), (NEXT_CALL, KEYBOARD_INIT), (REGISTER_CALL, REGISTER)] {
        let expected = call_bytes(from, to)?;
        let actual = unsafe { std::slice::from_raw_parts((base + from) as *const u8, 5) };
        ensure!(actual == expected.as_slice(), "UMBRA_REAL_INPUT: call site {from:#x} mismatch; no input patch applied");
    }
    let vtable = unsafe { std::ptr::read((base + KEYBOARD_VTABLE + 0x10) as *const usize) };
    let query = unsafe { std::ptr::read((base + KEYBOARD_VTABLE + 0x48) as *const usize) };
    ensure!(vtable == base + KEYBOARD_UPDATE && query == base + 0x052399b0,
        "UMBRA_REAL_INPUT: keyboard vtable mismatch; no input patch applied");
    let bindings = load_bindings()?;
    tracing::info!("UMBRA_REAL_INPUT: v0.4.2 configured groups={}", bindings.len());
    ensure!(BINDINGS.set(bindings).is_ok(), "UMBRA_REAL_INPUT: bindings already initialized");
    // Leaf jump thunk: preserves the original CALL's stack/return address.
    let stub = crate::tls::near(base, size)?;
    let code = jump_thunk(poll_and_register as *const () as usize);
    let update_code = jump_thunk(trace_keyboard_update as *const () as usize);
    let callback_code = jump_thunk(trace_keyboard_callback as *const () as usize);
    let replacement = call_bytes(base + POLL_CALL, stub as usize)?;
    let wrapper = unsafe { std::slice::from_raw_parts(
        (base + GROUP_REBUILD) as *const u8, GROUP_WRAPPER.len()) };
    let group_code = unsafe { std::slice::from_raw_parts(
        (base + GROUP_RECREATE) as *const u8, GROUP_RECREATE_END - GROUP_RECREATE) };
    let group_site = group_registration_site(wrapper, group_code);
    let group_patch = match group_site {
        Some((at, op)) => {
            let mut bytes = call_bytes(base + at, unsafe { stub.add(48) } as usize)?;
            bytes[0] = op;
            Some((at, bytes))
        },
        None => {
            tracing::warn!("UMBRA_REAL_INPUT: v0.3.3 wrapper/recreation registration pattern mismatch; keeping v0.2 only");
            None
        }
    };
    let group_thunk = jump_thunk(register_configured_group as *const () as usize);
    let mut old = 0;
    unsafe {
        std::ptr::copy_nonoverlapping(code.as_ptr(), stub, code.len());
        std::ptr::copy_nonoverlapping(update_code.as_ptr(), stub.add(16), update_code.len());
        std::ptr::copy_nonoverlapping(callback_code.as_ptr(), stub.add(32), callback_code.len());
        std::ptr::copy_nonoverlapping(group_thunk.as_ptr(), stub.add(48), group_thunk.len());
        ensure!(VirtualProtect(stub.cast(), 4096, PAGE_EXECUTE_READ, &mut old) != 0,
            "UMBRA_REAL_INPUT: thunk protection failed");
        ensure!(FlushInstructionCache(GetCurrentProcess(), stub.cast(), 64) != 0,
            "UMBRA_REAL_INPUT: thunk cache flush failed");
        BASE.store(base, Ordering::Release);
        CALLBACK_THUNK.store(stub.add(32) as usize, Ordering::Release);
        // The title has not started. Replace only the verified keyboard update
        // vtable slot; no gamepad vtable entries or title code bytes are touched here.
        let update_slot = (base + KEYBOARD_VTABLE + 0x10) as *mut usize;
        ensure!(VirtualProtect(update_slot.cast(), 8, PAGE_EXECUTE_READWRITE, &mut old) != 0,
            "UMBRA_REAL_INPUT: update vtable protection failed");
        std::ptr::write(update_slot, stub.add(16) as usize);
        ensure!(VirtualProtect(update_slot.cast(), 8, old, &mut old) != 0,
            "UMBRA_REAL_INPUT: update vtable protection restore failed; title not started");
        let at = (base + POLL_CALL) as *mut u8;
        ensure!(VirtualProtect(at.cast(), 5, PAGE_EXECUTE_READWRITE, &mut old) != 0,
            "UMBRA_REAL_INPUT: call protection failed");
        std::ptr::copy_nonoverlapping(replacement.as_ptr(), at, 5);
        let restored = VirtualProtect(at.cast(), 5, old, &mut old);
        let flushed = FlushInstructionCache(GetCurrentProcess(), at.cast(), 5);
        ensure!(restored != 0 && flushed != 0, "UMBRA_REAL_INPUT: call protection/cache flush failed; title not started");
    }
    if let Some((site, bytes)) = group_patch {
        let at = (base + site) as *mut u8;
        unsafe {
            if VirtualProtect(at.cast(), 5, PAGE_EXECUTE_READWRITE, &mut old) == 0 {
                tracing::warn!("UMBRA_REAL_INPUT: v0.3.3 registration site protection failed; keeping v0.2 only");
            } else {
                std::ptr::copy_nonoverlapping(bytes.as_ptr(), at, 5);
                let restored = VirtualProtect(at.cast(), 5, old, &mut old);
                let flushed = FlushInstructionCache(GetCurrentProcess(), at.cast(), 5);
                ensure!(restored != 0 && flushed != 0, "UMBRA_REAL_INPUT: v0.3.3 registration patch restore failed; title not started");
                tracing::info!("UMBRA_REAL_INPUT: v0.4.2 configured registration hook installed at RVA {:#x}", site);
            }
        }
    }
    tracing::info!("UMBRA_REAL_INPUT: v0.2 polling + keyboard update trace installed; waiting for input manager");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn parse_binding_rules() {
        let rules = parse_bindings("# comment\n577,0xc7b5340a,0x3006,0x000d\n1,0x750c8010,0x3006,0x0045\n").unwrap();
        assert_eq!(rules.len(), 2);
        assert_eq!(rules[&577], DEFAULT_BINDING);
        assert!(parse_bindings("1,1,3006,45\n1,2,3006,45").is_err());
        assert!(parse_bindings("1,1,3006,0").is_err());
        assert!(parse_bindings("1,1,3015,45").is_err());
        assert!(parse_bindings("0,1,3006,45").is_err());
        assert!(parse_bindings("# empty").unwrap().is_empty());
    }
    #[test]
    fn group_pattern_and_layout() {
        assert_eq!(std::mem::size_of::<IsolatedConfig>(), 32);
        assert_eq!(std::mem::offset_of!(IsolatedConfig, record), 16);
        let mut code = [0x90u8; GROUP_RECREATE_END - GROUP_RECREATE];
        code[8..13].copy_from_slice(&call_bytes(GROUP_RECREATE + 8, GROUP_BUILD_CHILDREN).unwrap());
        let mut tail = call_bytes(GROUP_RECREATE + 24, GROUP_REGISTER).unwrap();
        tail[0] = 0xe9;
        code[24..29].copy_from_slice(&tail);
        assert_eq!(group_registration_site(&GROUP_WRAPPER, &code), Some((GROUP_RECREATE + 24, 0xe9)));
        let mut wrong = GROUP_WRAPPER;
        wrong[28] = 0xe8;
        assert_eq!(group_registration_site(&wrong, &code), None);
        let direct = call_bytes(GROUP_RECREATE + 24, GROUP_REGISTER).unwrap();
        code[24..29].copy_from_slice(&direct);
        assert_eq!(group_registration_site(&GROUP_WRAPPER, &code), Some((GROUP_RECREATE + 24, 0xe8)));
        code[32..37].copy_from_slice(&call_bytes(GROUP_RECREATE + 32, GROUP_REGISTER).unwrap());
        assert_eq!(group_registration_site(&GROUP_WRAPPER, &code), None);
    }
    #[test]
    fn pre_registration_state_guard() {
        assert!(eligible_pre_registration_state(1, 8));
        assert!(eligible_pre_registration_state(1, 4));
        assert!(eligible_pre_registration_state(0, 3));
        assert!(!eligible_pre_registration_state(1, 7));
        assert!(!eligible_pre_registration_state(0, 8));
        assert!(!eligible_pre_registration_state(2, 8));
    }
    #[test]
    fn call_encoding() {
        for (from, to) in [(POLL_CALL, POLL), (NEXT_CALL, KEYBOARD_INIT), (REGISTER_CALL, REGISTER)] {
            let code = call_bytes(from, to).unwrap();
            assert_eq!(code[0], 0xe8);
            assert_eq!(from as i64 + 5 + i64::from(i32::from_le_bytes(code[1..].try_into().unwrap())), to as i64);
        }
    }
}
