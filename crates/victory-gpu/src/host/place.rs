//! The title's buffer copies, done on the card at their place in the list
//! (`VICTORY_COPIES_IN_PLACE`, on by default; `0`: all at submission, on the
//! CPU, as before).
//!
//! A buffer copy was done in title memory when its list was submitted, before
//! any draw of the submission ran, and the host copies refreshed after it.
//! That is another order than the list's: draws ahead of the copy read what
//! it put; of two copies to the same bytes with a draw behind each, both
//! draws read the second; a source that a dispatch of the same submission
//! writes first was read as it was before it; and a destination the
//! submissions in the air still read changed under them (where its host copy
//! has one side only, `crate::shadow::card_all`).
//!
//! Now the list copies, in the destination's host copy: out of the source's
//! host copy where shaders write that one, else out of upload memory of the
//! list that takes the source's bytes when the list is submitted (a source
//! shaders never wrote is the title's CPU's, or a copy's put there earlier in
//! the submission). What is written there is a shader's write from then on:
//! the bytes are declared, and what the card made of them is put into title
//! memory before the title is told of the submission.
//!
//! Title memory takes the copy at submission as well, as it did: fills of
//! upload memory, textures and host copies that lie over the same bytes read
//! it there. The reference of the destination's host copy takes the same
//! bytes ([`Shadow::placed_copy`]), so what the landing finds is what the card
//! made of them afterwards (a counter copied to zero and counted up; a source
//! that a shader wrote in between), and nothing is sent up over it. Where
//! flights in the air may write the source or the destination this is left to
//! the landing: what they wrote is not in title memory yet, and what they
//! will put there must not stand over this copy's bytes. If a step of the
//! submission reads the destination on the CPU, it waits for them instead
//! ([`Placed::waits`]).
//!
//! Copies to memory that has no host copy yet are done as before: nothing on
//! the card has read or written it. So are those of more than 8 MiB out of
//! memory shaders do not write (streaming).

use super::*;
use crate::shadow::Shadow;

pub(super) fn on() -> bool {
    static ON: OnceLock<bool> = OnceLock::new();
    *ON.get_or_init(|| std::env::var_os("VICTORY_COPIES_IN_PLACE").is_none_or(|v| v != "0"))
}

/// The most bytes copied out of memory shaders do not write.
const MOST: usize = 8 << 20;

/// Since the last frame-rate line: copies at their place, their bytes, those
/// out of a host copy, and texture copies out of one.
pub(super) static STATS: [std::sync::atomic::AtomicU64; 4] = [const { std::sync::atomic::AtomicU64::new(0) }; 4];

/// What the CPU does at submission for a copy at its place in a list.
pub(super) struct Placed {
    pub(super) dst: usize,
    pub(super) src: usize,
    pub(super) len: usize,
    /// The destination's host copy.
    pub(super) shadow: std::sync::Arc<Shadow>,
    /// Upload memory the list copies from, to be given the source's bytes.
    from: Option<usize>,
}

impl Placed {
    /// Whether flights that write `written` are waited for.
    pub(super) fn waits(&self, written: &[(usize, usize)]) -> Waits {
        let source = touches(written, self.src, self.src + self.len);
        if source && self.from.is_some() {
            return Waits::Yes;
        }
        match source || touches(written, self.dst, self.dst + self.len) {
            true => Waits::ForReaders,
            false => Waits::No,
        }
    }

    /// At submission, in the order of the steps: the list's upload memory
    /// takes the source's bytes and, if `free` (no flight in the air may write
    /// source or destination), title memory at the destination does. Gives
    /// the bytes if it took them.
    pub(super) fn prepare(&self, free: bool) -> Option<Vec<u8>> {
        if !free && self.from.is_none() {
            return None;
        }
        let mut bytes = vec![0u8; self.len];
        // (What is not there reads as zeros, as any copy's source.)
        copy_mapped(bytes.as_mut_ptr(), self.src as *const u8, self.len, false);
        if let Some(to) = self.from {
            // SAFETY: the list's own upload memory of that many bytes.
            unsafe { std::ptr::copy_nonoverlapping(bytes.as_ptr(), to as *mut u8, self.len) };
        }
        if !free {
            return None;
        }
        copy_mapped(self.dst as *mut u8, bytes.as_ptr(), self.len, true);
        crate::watch::wrote(self.dst, self.len);
        // Title memory that is not all there was left alone.
        let mut there = vec![0u8; self.len];
        (read_into(self.dst as *const u8, &mut there) && there == bytes).then_some(bytes)
    }
}

/// Whether a copy waits for flights before its submission is prepared: not;
/// yes, as it takes a source on the CPU that they may write; or only if
/// another step of the submission reads its destination on the CPU.
pub(super) enum Waits {
    No,
    ForReaders,
    Yes,
}

/// Whether a step of `runs` reads one of `ranges` on the CPU.
pub(super) fn read_by(runs: &[&HostList], mut ranges: Vec<(usize, usize)>) -> bool {
    join_ranges(&mut ranges, []);
    runs.iter().any(|list| {
        list.deferred().copies.iter().any(|step| match step {
            &Step::Copy(_, src, len) | &Step::Fill(_, src, len, _) => touches(&ranges, src, src + len),
            Step::Texture(staging) => {
                let (at, len) = staging.memory();
                touches(&ranges, at, at + len)
            }
            &Step::Plane((at, len), _) => touches(&ranges, at, at.saturating_add(len)),
            Step::Host(_, (from, to)) => touches(&ranges, *from, *to),
            Step::Placed(p) => p.from.is_some() && touches(&ranges, p.src, p.src + p.len),
            _ => false,
        })
    })
}

/// Everything recorded so far is done, and seen, before what follows.
///
/// # Safety
/// An open list.
unsafe fn wait_for_all(host: &Host, list: &ID3D12GraphicsCommandList) {
    static ENHANCED: OnceLock<bool> = OnceLock::new();
    let enhanced = *ENHANCED.get_or_init(|| {
        let mut o = D3D12_FEATURE_DATA_D3D12_OPTIONS12::default();
        // SAFETY: a feature structure of its size.
        let known = unsafe {
            host.device.CheckFeatureSupport(
                D3D12_FEATURE_D3D12_OPTIONS12,
                (&raw mut o).cast(),
                size_of::<D3D12_FEATURE_DATA_D3D12_OPTIONS12>() as u32,
            )
        };
        known.is_ok() && o.EnhancedBarriersSupported.as_bool()
    });
    // SAFETY: the caller's.
    unsafe {
        if enhanced && let Ok(list) = list.cast::<ID3D12GraphicsCommandList7>() {
            let all = [D3D12_GLOBAL_BARRIER {
                SyncBefore: D3D12_BARRIER_SYNC_ALL,
                SyncAfter: D3D12_BARRIER_SYNC_ALL,
                AccessBefore: D3D12_BARRIER_ACCESS_COMMON,
                AccessAfter: D3D12_BARRIER_ACCESS_COMMON,
            }];
            list.Barrier(&[D3D12_BARRIER_GROUP {
                Type: D3D12_BARRIER_TYPE_GLOBAL,
                NumBarriers: 1,
                Anonymous: D3D12_BARRIER_GROUP_0 {
                    pGlobalBarriers: all.as_ptr(),
                },
            }]);
            return;
        }
        let alias = D3D12_RESOURCE_BARRIER {
            Type: D3D12_RESOURCE_BARRIER_TYPE_ALIASING,
            Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
            Anonymous: D3D12_RESOURCE_BARRIER_0 {
                Aliasing: std::mem::ManuallyDrop::new(D3D12_RESOURCE_ALIASING_BARRIER {
                    pResourceBefore: std::mem::ManuallyDrop::new(None),
                    pResourceAfter: std::mem::ManuallyDrop::new(None),
                }),
            },
        };
        let uav = D3D12_RESOURCE_BARRIER {
            Type: D3D12_RESOURCE_BARRIER_TYPE_UAV,
            Flags: D3D12_RESOURCE_BARRIER_FLAG_NONE,
            Anonymous: D3D12_RESOURCE_BARRIER_0 {
                UAV: std::mem::ManuallyDrop::new(D3D12_RESOURCE_UAV_BARRIER {
                    pResource: std::mem::ManuallyDrop::new(None),
                }),
            },
        };
        list.ResourceBarrier(&[alias, uav]);
    }
}

/// The host copy of `[src, src + len)` if shaders write it: what it holds at
/// a place in a list is not what title memory holds at submission.
fn shaders_own(src: usize, len: usize) -> Option<std::sync::Arc<Shadow>> {
    crate::shadow::peek(src as u64, len as u64).filter(|s| s.written() && !s.in_place())
}

// A separate, bounded recording-time experiment, not a relaxation of plan().
// Learned addresses are only a filter; the current recording must itself
// contain the exact copy. A later possibly overlapping write blocks it.
const SNAPSHOT_MAX: usize = 4;
const CONSTANT_READ: D3D12_RESOURCE_STATES = D3D12_RESOURCE_STATES(
    D3D12_RESOURCE_STATE_VERTEX_AND_CONSTANT_BUFFER.0
    | D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE.0
    | D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE.0
    | D3D12_RESOURCE_STATE_COPY_SOURCE.0,
);
static CONSTANT_STATS: [std::sync::atomic::AtomicU64; 5] = [const { std::sync::atomic::AtomicU64::new(0) }; 5];

pub(super) fn log_constants(frames: f64) {
    if !card_steps::placed_constants_enabled() { return; }
    let [candidates, snapshots, rejected, capped, bytes] =
        CONSTANT_STATS.each_ref().map(|s| s.swap(0, Ordering::Relaxed));
    tracing::info!(candidates, snapshots, rejected, capped, bytes, frames,
        "UMBRA placed constant snapshots");
}

fn constant_overlap(src: usize, len: usize, dst: usize, bytes: usize) -> bool {
    len != 0 && bytes != 0 && src < dst.saturating_add(bytes) && dst < src.saturating_add(len)
}

/// Search backwards from the fill, never past a potentially intervening
/// writer. Require an exact copy rather than reading unproved extra bytes.
fn constant_source(steps: &[Step], src: usize, len: usize) -> Option<std::sync::Arc<Shadow>> {
    for step in steps.iter().rev() {
        match step {
            Step::Placed(p) if constant_overlap(src, len, p.dst, p.len) => {
                return (p.dst == src && p.len == len && !p.shadow.in_place()
                    && p.shadow.left(src as u64) >= len as u64)
                    .then(|| p.shadow.clone());
            }
            &Step::Copy(dst, _, bytes) | &Step::GpuWrite(_, dst, bytes)
                if constant_overlap(src, len, dst, bytes) => return None,
            Step::Run(_) => return None,
            _ => {}
        }
    }
    None
}

/// Read the already recorded placed copy at its actual position on the GPU.
/// Same source-buffer convention and wait_for_all as place_source(); unlike
/// a texture's intermediate, this buffer is readable both as CBV and raw SRV.
fn record_constant(host: &Host, list: &ID3D12GraphicsCommandList,
    from: &ID3D12Resource, offset: u64, to: &ID3D12Resource, len: u64) {
    // SAFETY: open list, live buffers, source range checked by caller, new
    // destination in COMMON with room for the 256-byte-aligned constant view.
    unsafe {
        wait_for_all(host, list);
        list.CopyBufferRegion(to, 0, from, offset, len);
        list.ResourceBarrier(&[transition(to, D3D12_RESOURCE_STATE_COPY_DEST, CONSTANT_READ)]);
        wait_for_all(host, list);
    }
}

impl HostList {
    /// An exact learned fill can be recorded here instead of being put in
    /// Step::Fill and subsequently hoisted into the submission prelude. No
    /// CPU read is omitted unless the snapshot was successfully recorded.
    pub(crate) fn placed_constant(&self, src: usize, len: usize) -> Option<(ID3D12Resource, u64)> {
        if !card_steps::placed_constants_enabled() || len == 0 || len > 1024 || len % 4 != 0 {
            return None;
        }
        let from = {
            let d = self.deferred();
            if !d.placed_constant_keys.contains(&(src, len)) { return None; }
            CONSTANT_STATS[0].fetch_add(1, Ordering::Relaxed);
            if d.placed_constant_buffers.len() >= SNAPSHOT_MAX {
                CONSTANT_STATS[3].fetch_add(1, Ordering::Relaxed);
                return None;
            }
            constant_source(&d.copies, src, len)
        };
        let Some(from) = from else {
            CONSTANT_STATS[2].fetch_add(1, Ordering::Relaxed);
            return None;
        };
        let host = host()?;
        let offset = from.offset(src as u64);
        if offset.checked_add(len as u64).is_none_or(|end| end > from.width()) {
            CONSTANT_STATS[2].fetch_add(1, Ordering::Relaxed);
            return None;
        }
        let Some(buffer) = self.between(host, len as u64) else {
            CONSTANT_STATS[2].fetch_add(1, Ordering::Relaxed);
            return None;
        };
        // A placed step itself owns from. Keep the destination through this
        // recording's fence, as well as through the descriptor's lifetime.
        self.flush_indirect();
        record_constant(host, &self.list, &from.buffer, offset, &buffer, len as u64);
        self.deferred().placed_constant_buffers.push(buffer.clone());
        #[cfg(feature = "diagnostics")]
        self.note_op(|| format!("placed constant snapshot {src:#x}+{len:#x}"));
        CONSTANT_STATS[1].fetch_add(1, Ordering::Relaxed);
        CONSTANT_STATS[4].fetch_add(len as u64, Ordering::Relaxed);
        // SAFETY: a live buffer; its beginning is 256-byte aligned.
        let gpu = unsafe { buffer.GetGPUVirtualAddress() };
        Some((buffer, gpu))
    }

    /// A recording may be named twice in one ExecuteCommandLists. Return
    /// its private constant buffers to their initial state before closing.
    pub(super) fn placed_constants_common(&self) {
        let d = self.deferred();
        if d.placed_constant_buffers.is_empty() { return; }
        let barriers: Vec<_> = d.placed_constant_buffers.iter()
            .map(|b| transition(b, CONSTANT_READ, D3D12_RESOURCE_STATE_COMMON)).collect();
        // SAFETY: buffers are still owned by the recording and in CONSTANT_READ.
        unsafe { self.list.ResourceBarrier(&barriers) };
    }

    /// Copies `len` bytes of title memory at `src` to `dst`, at this place of
    /// the list (see the file). `false` if it is to be done at submission.
    pub(crate) fn place_copy(&self, dst: usize, src: usize, len: usize) -> bool {
        if !on() {
            return false;
        }
        let Some(host) = host() else {
            return false;
        };
        let Some(to) = crate::shadow::peek(dst as u64, len as u64).filter(|s| !s.in_place()) else {
            return false;
        };
        let own = shaders_own(src, len);
        let scratch = match &own {
            Some(_) => None,
            None if len <= MOST => match self.scratch_at(len as u64) {
                Some(scratch) => Some(scratch),
                None => return false,
            },
            None => return false,
        };
        let at = to.offset(dst as u64);
        // What the title's CPU wrote around and under it so far goes first.
        to.refresh(self, dst as u64, len as u64);
        // SAFETY (both): an open list; live buffers (the list holds the
        // copies and its scratch memory), ranges inside them.
        unsafe { wait_for_all(host, &self.list) };
        match (&own, &scratch) {
            (Some(from), _) => {
                from.refresh(self, src as u64, len as u64);
                let offset = from.offset(src as u64);
                if from.buffer.as_raw() == to.buffer.as_raw() {
                    let Some(between) = self.between(host, len as u64) else {
                        return false;
                    };
                    unsafe {
                        self.list.CopyBufferRegion(&between, 0, &from.buffer, offset, len as u64);
                        self.list.ResourceBarrier(&[transition(&between, D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_COPY_SOURCE)]);
                        wait_for_all(host, &self.list);
                        self.list.CopyBufferRegion(&to.buffer, at, &between, 0, len as u64);
                    }
                } else {
                    unsafe { self.list.CopyBufferRegion(&to.buffer, at, &from.buffer, offset, len as u64) };
                }
                STATS[2].fetch_add(1, Ordering::Relaxed);
            }
            (None, Some((from, offset, _))) => unsafe {
                self.list.CopyBufferRegion(&to.buffer, at, from, *offset, len as u64);
            },
            (None, None) => return false,
        }
        unsafe { wait_for_all(host, &self.list) };
        STATS[0].fetch_add(1, Ordering::Relaxed);
        STATS[1].fetch_add(len as u64, Ordering::Relaxed);
        to.gpu_writes(self, dst as u64, len as u64);
        let learned = card_steps::wants_placed_constant(dst, len);
        let mut deferred = self.deferred();
        if learned && deferred.placed_constant_keys.len() < 16
            && !deferred.placed_constant_keys.contains(&(dst, len)) {
            deferred.placed_constant_keys.push((dst, len));
        }
        deferred.copies.push(Step::Placed(Placed {
            dst,
            src,
            len,
            shadow: to,
            from: scratch.map(|s| s.2 as usize),
        }));
        deferred.title_written();
        self.changed_something();
        true
    }

    /// For a copy of `[src, src + len)` into a texture: a buffer (readable by
    /// copies) that holds what shaders wrote there, at this place of the list.
    /// `None` where shaders do not write it.
    pub(crate) fn place_source(&self, src: usize, len: usize) -> Option<ID3D12Resource> {
        if !on() {
            return None;
        }
        let host = host()?;
        let from = shaders_own(src, len)?;
        let between = self.between(host, len as u64)?;
        from.refresh(self, src as u64, len as u64);
        STATS[3].fetch_add(1, Ordering::Relaxed);
        // SAFETY: an open list; live buffers, ranges inside them.
        unsafe {
            wait_for_all(host, &self.list);
            self.list.CopyBufferRegion(&between, 0, &from.buffer, from.offset(src as u64), len as u64);
            self.list.ResourceBarrier(&[transition(&between, D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_COPY_SOURCE)]);
            wait_for_all(host, &self.list);
        }
        Some(between)
    }

    /// A buffer on the card for this recording alone.
    fn between(&self, host: &Host, len: u64) -> Option<ID3D12Resource> {
        let buffer = host.uav_buffer(len.next_multiple_of(1 << 16))?;
        name(&buffer, || "bytes between copies".into());
        self.keep(&buffer);
        Some(buffer)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn placed_constant_overlap_checks_full_and_partial_writers() {
        assert!(constant_overlap(0x1000, 208, 0x1000, 208));
        assert!(constant_overlap(0x1000, 208, 0x10cf, 2));
        assert!(constant_overlap(0x1000, 208, 0xfff, 2));
        assert!(!constant_overlap(0x1000, 208, 0x10d0, 16));
        assert!(!constant_overlap(0x1000, 208, 0x1000, 0));
        assert!(constant_source(&[Step::Copy(0x1000, 0x3000, 208)], 0x1000, 208).is_none());
        assert!(constant_source(&[Step::Run(Box::new(|| {}))], 0x1000, 208).is_none());
    }

    /// Exercises the actual D3D12 snapshot and CBV/raw-compatible state,
    /// with deterministic data. Run in a separate process with WARP or GPU.
    #[test]
    #[ignore = "requires a D3D12 device"]
    fn placed_constant_gpu_snapshot_bytes() {
        let host = host().expect("D3D12 host required");
        let list = host.new_list().unwrap();
        let (upload, data) = host.upload_buffer(4096).unwrap();
        let bytes: Vec<u8> = (0..288).map(|i| (i * 17 + 3) as u8).collect();
        unsafe { std::ptr::copy_nonoverlapping(bytes.as_ptr(), data, bytes.len()) };
        let src = host.uav_buffer(65536).unwrap();
        let snapshot = host.uav_buffer(65536).unwrap();
        let (out, mapped) = host.shared_buffer(65536).unwrap();
        unsafe {
            list.list.CopyBufferRegion(&src, 16, &upload, 0, bytes.len() as u64);
            list.list.ResourceBarrier(&[transition(&src, D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_COMMON)]);
        }
        record_constant(host, &list.list, &src, 16, &snapshot, 208);
        unsafe {
            list.list.CopyBufferRegion(&out, 0, &snapshot, 0, 208);
            list.list.ResourceBarrier(&[transition(&snapshot, CONSTANT_READ, D3D12_RESOURCE_STATE_COMMON)]);
        }
        list.close();
        host.execute(&[&list]);
        assert_eq!(unsafe { std::slice::from_raw_parts(mapped, 208) }, &bytes[..208]);
        assert_eq!(host.log_messages(), None);
    }

    /// What copies with two sides cost to make (ignored: a measurement for
    /// `VICTORY_CARD_ALL`): buffers of 64 KiB on the card and in the PC's
    /// memory.
    #[test]
    #[ignore]
    fn small_buffers_cost() {
        let Some(host) = super::host() else {
            return;
        };
        const N: usize = 1000;
        let used = || host.video_memory().map_or(0, |m| m[1] >> 20);
        let before = used();
        let t = std::time::Instant::now();
        let card: Vec<_> = (0..N).map(|_| host.uav_buffer(1 << 16)).collect();
        let card_us = t.elapsed().as_micros() as f64 / N as f64;
        let after = used();
        let t = std::time::Instant::now();
        let pc: Vec<_> = (0..N).map(|_| host.shared_buffer(1 << 16)).collect();
        let pc_us = t.elapsed().as_micros() as f64 / N as f64;
        println!(
            "{N} buffers of 64 KiB: on the card {card_us:.0} us each, {} MB of its memory; in the PC's memory {pc_us:.0} us each",
            after.saturating_sub(before)
        );
        drop((card, pc));
    }
}
