//! Output and own-upscaler render scale, adapted from Belobug resolution.rs (GPL upstream).
//! No shader, GPU scheduling, or FidelityFX changes. All requested sites checked before writing.

/// A place to change: its offset in the image and the bytes there
/// (compared first; the replacement is at most as long).
pub struct Site {
    pub at: usize,
    pub what: &'static str,
    pub bytes: &'static [u8],
}

/// The screen size setter, its screen height, and what +0x22434a0 calls when
/// the height changed.
pub const SET_SCREEN_SIZE: usize = 0x2478130;
pub const SCREEN_HEIGHT: usize = 0xa9438d0;
pub const HEIGHT_CHANGED: usize = 0xd8c3a0;

/// +0x22434a0 from +0x224352b to +0x2243568: the settings' size handed to
/// the screen size.
pub const OUTPUT: Site = Site {
    at: 0x224352b,
    what: "settings' output size applied",
    bytes: &[
        0x8b, 0x0d, 0x9b, 0x03, 0x70, 0x08, // mov ecx, [+0xa9438cc]
        0x8b, 0x86, 0x04, 0x02, 0x00, 0x00, // mov eax, [rsi+204h]
        0x39, 0xc1, 0x75, 0x0d, // cmp ecx, eax ; jne
        0x8b, 0x96, 0x08, 0x02, 0x00, 0x00, // mov edx, [rsi+208h]
        0xe8, 0xea, 0x4b, 0x23, 0x00, 0xeb, 0x20, // call +0x2478130 ; jmp +0x2243568
        0x8b, 0xbe, 0x08, 0x02, 0x00, 0x00, // mov edi, [rsi+208h]
        0x8b, 0x2d, 0x7c, 0x03, 0x70, 0x08, // mov ebp, [+0xa9438d0]
        0x89, 0xc1, 0x89, 0xfa, // mov ecx, eax ; mov edx, edi
        0xe8, 0xd3, 0x4b, 0x23, 0x00, // call +0x2478130
        0x39, 0xfd, 0x74, 0x07, 0xb1, 0x01, // cmp ebp, edi ; je ; mov cl, 1
        0xe8, 0x38, 0x8e, 0xb4, 0xfe, // call +0xd8c3a0
    ],
};

/// +0x247ad10, after the back buffers are made in their pool (64 MB on
/// Series X, 82 MB on Series S, from +0x247ad45): `int3` unless less than
/// 2 MB of the pool is left over. Sized for 3840x2160; at 1920x1080 49 MB
/// are left (run res-1 stopped here). With another output size the check
/// becomes a jump over the `int3`; the pool stays as large.
pub const POOL_CHECK: Site = Site {
    at: 0x247af25,
    what: "back buffer pool's left-over check",
    bytes: &[0x48, 0x3d, 0xff, 0xff, 0x1f, 0x00, 0x76, 0x01, 0xcc], // cmp rax, 1FFFFFh ; jbe +1 ; int3
};

/// The title's own upscaler, its method +0x28f1e70: `mov dword [rcx+90h],
/// 2/3` (the scale +0x7e9440 renders at).
pub const OWN_SCALE: Site = Site {
    at: 0x28f1e78,
    what: "the title's own upscaler's render scale",
    bytes: &[0xc7, 0x81, 0x90, 0x00, 0x00, 0x00, 0xab, 0xaa, 0x2a, 0x3f],
};


/// What goes at [`OWN_SCALE`] for `scale`.
pub fn own_scale_code(scale: f32) -> Vec<u8> {
    let mut c = OWN_SCALE.bytes[..6].to_vec();
    c.extend(scale.to_le_bytes());
    c
}


/// What goes at [`POOL_CHECK`]: `jmp +1` in place of `jbe +1`.
pub fn pool_check_code() -> Vec<u8> {
    let mut c = POOL_CHECK.bytes[..8].to_vec();
    c[6] = 0xeb;
    c
}

/// `rel32` from the end of an instruction at image offset `next` to `to`.
fn rel(to: usize, next: usize) -> [u8; 4] {
    ((to as i64 - next as i64) as i32).to_le_bytes()
}

/// What goes at [`OUTPUT`] for `width` x `height` (the same length).
pub fn output_code(width: u32, height: u32) -> Vec<u8> {
    let at = OUTPUT.at;
    let mut c = Vec::with_capacity(OUTPUT.bytes.len());
    c.push(0xb8); // mov eax, width
    c.extend(width.to_le_bytes());
    c.extend([0x89, 0x86, 0x04, 0x02, 0x00, 0x00]); // mov [rsi+204h], eax
    c.push(0xbf); // mov edi, height
    c.extend(height.to_le_bytes());
    c.extend([0x89, 0xbe, 0x08, 0x02, 0x00, 0x00]); // mov [rsi+208h], edi
    c.extend([0x8b, 0x2d]); // mov ebp, [screen height]
    c.extend(rel(SCREEN_HEIGHT, at + c.len() + 4));
    c.extend([0x89, 0xc1, 0x89, 0xfa]); // mov ecx, eax ; mov edx, edi
    c.push(0xe8); // call the setter
    c.extend(rel(SET_SCREEN_SIZE, at + c.len() + 4));
    let end = OUTPUT.bytes.len();
    c.extend([0x39, 0xfd, 0x74, (end - (c.len() + 4)) as u8]); // cmp ebp, edi ; je end
    c.extend([0xb1, 0x01, 0xe8]); // mov cl, 1 ; call
    c.extend(rel(HEIGHT_CHANGED, at + c.len() + 4));
    c.extend([0xeb, (end - (c.len() + 2)) as u8]); // jmp end
    c.resize(end, 0xcc);
    c
}


/// Select explicit non-native output overrides. Native Series X output is
/// left to the original output negotiation unless explicitly requested.
fn output_request(spec: Option<&str>, force_4k: bool) -> anyhow::Result<Option<(u32, u32)>> {
    match spec {
        None | Some("off") => Ok(None),
        Some("1920x1080") => Ok(Some((1920, 1080))),
        Some("3840x2160") if !force_4k => Ok(None),
        Some("3840x2160") => Ok(Some((3840, 2160))),
        Some(_) => anyhow::bail!("UMBRA output: expected 1920x1080, 3840x2160 or off"),
    }
}

/// Validate every requested site before modifying any. If Windows cannot complete a
/// write, return an error so the title never executes a partially patched image.
/// No on-disk title file is changed.
///
/// # Safety
/// The known title image is mapped and no thread is executing its code yet.
pub unsafe fn apply_asked(base: usize, size: usize) -> anyhow::Result<()> {
    use windows_sys::Win32::System::Diagnostics::Debug::FlushInstructionCache;
    use windows_sys::Win32::System::Memory::{PAGE_EXECUTE_READWRITE, VirtualProtect};
    use windows_sys::Win32::System::Threading::GetCurrentProcess;
    // On Series X the native output is selected by the title. Do not force
    // its screen-size setter just to request the native 4K output. Keep the
    // scale selection independent; this is not a scale clamp or a retry.
    // The caller already rejects custom 4K output on Series S.
    let output_spec = std::env::var("VICTORY_OUTPUT").ok();
    let force_4k = std::env::var("UMBRA_FORCE_4K_OUTPUT").as_deref() == Ok("1");
    let native_4k = output_spec.as_deref() == Some("3840x2160") && !force_4k;
    let output = output_request(output_spec.as_deref(), force_4k)?;
    let scale = match std::env::var("VICTORY_RENDER_SCALE").ok().as_deref() {
        None | Some("off") => None,
        Some(spec) => Some(spec.parse::<f32>().ok().filter(|v| (0.5..=1.0).contains(v))
            .ok_or_else(|| anyhow::anyhow!("UMBRA render scale: expected 0.5 to 1.0 or off"))?),
    };
    let mut changes = Vec::new();
    if let Some((width, height)) = output {
        changes.push((&OUTPUT, output_code(width, height)));
        if (width, height) != (3840, 2160) {
            changes.push((&POOL_CHECK, pool_check_code()));
        }
    }
    if let Some(scale) = scale {
        changes.push((&OWN_SCALE, own_scale_code(scale)));
    }
    for (site, bytes) in &changes {
        anyhow::ensure!(bytes.len() <= site.bytes.len(), "UMBRA output: replacement too long");
        anyhow::ensure!(site.at.checked_add(site.bytes.len()).is_some_and(|end| end <= size),
            "UMBRA output: {} outside mapped image", site.what);
        let at = base.checked_add(site.at).ok_or_else(|| anyhow::anyhow!("UMBRA output: address overflow"))?;
        // SAFETY: known build, in the mapped image, and before any title execution.
        let current = unsafe { std::slice::from_raw_parts(at as *const u8, site.bytes.len()) };
        anyhow::ensure!(current == site.bytes, "UMBRA output: {} does not match; no resolution changes made", site.what);
    }
    for (site, bytes) in &changes {
        let at = base + site.at;
        let mut old = 0;
        // SAFETY: preflight succeeded, and the caller guarantees no title code is running.
        unsafe {
            anyhow::ensure!(VirtualProtect(at as *const _, bytes.len(), PAGE_EXECUTE_READWRITE, &mut old) != 0,
                "UMBRA output: could not protect {}", site.what);
            std::ptr::copy_nonoverlapping(bytes.as_ptr(), at as *mut u8, bytes.len());
            let restored = VirtualProtect(at as *const _, bytes.len(), old, &mut old);
            let flushed = FlushInstructionCache(GetCurrentProcess(), at as *const _, bytes.len());
            anyhow::ensure!(restored != 0 && flushed != 0, "UMBRA output: protection/cache flush failed at {}", site.what);
        }
    }
    if native_4k {
        tracing::info!(?scale, "UMBRA_NATIVE_4K_V9: original output selection; no forced size setter");
    }
    if let Some((width, height)) = output {
        tracing::info!(width, height, "UMBRA_OUTPUT applied");
    }
    if let Some(scale) = scale {
        tracing::info!(scale, "UMBRA_RENDER_SCALE applied (own upscaler only)");
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    /// The calls and loads in the bytes compared are the ones the
    /// replacement keeps.
    #[test]
    fn the_output_block_is_the_titles() {
        let b = OUTPUT.bytes;
        assert_eq!(b.len(), 61);
        let target = |op_end: usize| (OUTPUT.at + op_end) as i64 + i64::from(i32::from_le_bytes(b[op_end - 4..op_end].try_into().unwrap()));
        assert_eq!(target(27), SET_SCREEN_SIZE as i64);
        assert_eq!(target(50), SET_SCREEN_SIZE as i64);
        assert_eq!(target(61), HEIGHT_CHANGED as i64);
        assert_eq!(target(41), SCREEN_HEIGHT as i64);
        assert_eq!(target(6), (SCREEN_HEIGHT - 4) as i64, "the width before it");
        // jne to the else path at 29; jmp +0x20 and je +7 both land at the end.
        assert_eq!((b[14], 16 + b[15] as usize), (0x75, 29));
        assert_eq!((b[27], 29 + b[28] as usize), (0xeb, 61));
        assert_eq!((b[52], 54 + b[53] as usize), (0x74, 61));
    }

    #[test]
    fn the_output_code_keeps_the_titles_else_path() {
        let c = output_code(1920, 1080);
        assert_eq!(c.len(), OUTPUT.bytes.len());
        assert_eq!(c[0], 0xb8);
        assert_eq!(c[1..5], 1920u32.to_le_bytes());
        assert_eq!(c[5..11], [0x89, 0x86, 0x04, 0x02, 0x00, 0x00]);
        assert_eq!(c[12..16], 1080u32.to_le_bytes());
        assert_eq!(c[16..22], [0x89, 0xbe, 0x08, 0x02, 0x00, 0x00]);
        let target = |op_end: usize| (OUTPUT.at + op_end) as i64 + i64::from(i32::from_le_bytes(c[op_end - 4..op_end].try_into().unwrap()));
        assert_eq!(c[22..24], [0x8b, 0x2d]);
        assert_eq!(target(28), SCREEN_HEIGHT as i64);
        assert_eq!(c[32], 0xe8);
        assert_eq!(target(37), SET_SCREEN_SIZE as i64);
        assert_eq!(c[37..40], [0x39, 0xfd, 0x74]);
        assert_eq!(41 + c[40] as usize, 61, "je lands at the end");
        assert_eq!(c[43], 0xe8);
        assert_eq!(target(48), HEIGHT_CHANGED as i64);
        assert_eq!(c[48], 0xeb);
        assert_eq!(50 + c[49] as usize, 61, "jmp lands at the end");
        assert!(c[50..].iter().all(|&x| x == 0xcc));
    }

    #[test]
    fn native_output_does_not_force_screen_size() {
        assert_eq!(output_request(Some("3840x2160"), false).unwrap(), None);
        assert_eq!(output_request(Some("3840x2160"), true).unwrap(), Some((3840, 2160)));
        for force in [false, true] {
            assert_eq!(output_request(Some("1920x1080"), force).unwrap(), Some((1920, 1080)));
            assert_eq!(output_request(Some("off"), force).unwrap(), None);
            assert_eq!(output_request(None, force).unwrap(), None);
            assert!(output_request(Some("invalid"), force).is_err());
        }
    }

    #[test]
    fn scale_code_keeps_instruction_and_sets_float() {
        for scale in [0.5f32, 2.0 / 3.0, 5.0 / 6.0, 1.0] {
            let code = own_scale_code(scale);
            assert_eq!(code.len(), OWN_SCALE.bytes.len());
            assert_eq!(&code[..6], &OWN_SCALE.bytes[..6]);
            assert_eq!(f32::from_le_bytes(code[6..].try_into().unwrap()), scale);
        }
    }

    #[test]
    fn pool_change_is_only_the_branch_opcode() {
        let code = pool_check_code();
        assert_eq!(code.len(), 8);
        assert_eq!(code[..6], POOL_CHECK.bytes[..6]);
        assert_eq!(code[6], 0xeb);
        assert_eq!(code[7], POOL_CHECK.bytes[7]);
    }
}
