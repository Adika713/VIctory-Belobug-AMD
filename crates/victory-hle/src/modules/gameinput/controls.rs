//! Configurable keyboard mapping and time-based mouse-to-stick conversion.
use super::*;

const BUTTONS: [u32; 14] = [
    MENU,
    VIEW,
    A,
    B,
    X,
    Y,
    UP,
    DOWN,
    LEFT,
    RIGHT,
    LEFT_SHOULDER,
    RIGHT_SHOULDER,
    LEFT_STICK,
    RIGHT_STICK,
];
pub(super) const DEFAULT_KEYS: [u8; 24] = [
    27, 9, 13, 8, b'X', b'Y', 38, 40, 37, 39, b'Q', b'E', b'F', b'H', b'Z', b'C', b'A', b'D', b'S',
    b'W', b'J', b'L', b'K', b'I',
];

#[derive(Clone, Copy)]
pub(super) struct Profile {
    pub keys: [u8; 24],
    pub secondary: [u8; 24],
    pub mouse_axis: u8,
    pub capture: u8,
    pub mouse_triggers: bool,
    pub sensitivity: f32,
    pub smoothing_ms: f32,
    pub deadzone: f32,
    pub curve: f32,
    pub invert_y: bool,
}

impl Default for Profile {
    fn default() -> Self {
        Self {
            keys: DEFAULT_KEYS,
            secondary: [0; 24],
            mouse_axis: 1,
            capture: 0x77,
            mouse_triggers: true,
            sensitivity: 1.0,
            smoothing_ms: 24.0,
            deadzone: 0.025,
            curve: 1.0,
            invert_y: false,
        }
    }
}

impl Profile {
    pub fn load() -> Self {
        let mut profile = Self::default();
        if let Ok(text) = std::env::var("UMBRA_INPUT_KEYS") {
            let keys = text
                .split(',')
                .map(|key| key.parse::<u8>().ok().filter(|key| *key < 255));
            if let Some(values) = keys.collect::<Option<Vec<_>>>()
                && let Ok(keys) = values.try_into()
            {
                profile.keys = keys;
            }
        }
        if let Ok(text) = std::env::var("UMBRA_INPUT_CAPTURE")
            && let Ok(key) = text.parse::<u8>()
            && (8..255).contains(&key)
        {
            profile.capture = key;
        }
        profile.mouse_triggers =
            std::env::var_os("UMBRA_INPUT_MOUSE_TRIGGERS").is_none_or(|v| v != "0");
        let number = |name: &str, default: f32, min: f32, max: f32| {
            std::env::var(name)
                .ok()
                .and_then(|s| s.parse::<f32>().ok())
                .filter(|n| n.is_finite())
                .map_or(default, |n| n.clamp(min, max))
        };
        profile.sensitivity = number("UMBRA_INPUT_SENSITIVITY", profile.sensitivity, 0.05, 10.0);
        profile.smoothing_ms = number("UMBRA_INPUT_SMOOTHING", profile.smoothing_ms, 0.0, 120.0);
        profile.deadzone = number("UMBRA_INPUT_DEADZONE", profile.deadzone, 0.0, 0.5);
        profile.curve = number("UMBRA_INPUT_CURVE", profile.curve, 0.25, 3.0);
        profile.invert_y = std::env::var_os("UMBRA_INPUT_INVERT_Y").is_some_and(|v| v == "1");
        profile
    }

    pub fn context(mut self, index: usize) -> Self {
        if let Ok(text) = std::env::var(format!("UMBRA_CONTEXT_{index}")) {
            let values: Vec<u8> = text.split(',').filter_map(|v| v.parse().ok()).collect();
            if let [axis, slots @ ..] = values.as_slice()
                && slots.len() == 48 && *axis <= 2
            {
                self.mouse_axis = *axis;
                self.keys.copy_from_slice(&slots[..24]);
                self.secondary.copy_from_slice(&slots[24..]);
                self.mouse_triggers = false;
            }
        }
        self
    }

    /// Fixed PC-style layout, independent of saved context bindings. The
    /// controller-facing meaning of buttons remains the application's choice.
    pub fn unified(mut self) -> Self {
        self.keys = DEFAULT_KEYS;
        self.secondary = [0; 24];
        self.capture = 0x77; // F8
        self.mouse_axis = 1;
        self.mouse_triggers = true;
        self.keys[4] = 0x20; // Space -> X (candidate jump)
        self.secondary[4] = b'X';
        self.keys[5] = b'F'; // interact -> Y
        self.secondary[5] = b'Y';
        self.keys[12] = b'G'; // left stick click; free F for interact
        self.secondary[2] = 0xa0; // left Shift -> A (candidate sprint)
        self
    }

    pub fn pad(&self, held: [u64; 4], mouse: [f32; 2]) -> PadState {
        let on = |key: u8| {
            f32::from(u8::from(
                key != 0
                    && key != self.capture
                    && held[usize::from(key) / 64] & (1 << (u32::from(key) % 64)) != 0,
            ))
        };
        let key = |index: usize| on(self.keys[index]).max(on(self.secondary[index]));
        let direction = |x: f32, y: f32| {
            let length = x.hypot(y).max(1.0);
            (x / length, y / length)
        };
        let (left_x, left_y) = direction(key(17) - key(16), key(19) - key(18));
        let (right_x, right_y) = direction(key(21) - key(20), key(23) - key(22));
        merged(
            PadState {
                buttons: BUTTONS
                    .iter()
                    .enumerate()
                    .filter(|(i, _)| key(*i) != 0.0)
                    .fold(0, |out, (_, button)| out | button),
                left_trigger: key(14).max(if self.mouse_triggers { on(2) } else { 0.0 }),
                right_trigger: key(15).max(if self.mouse_triggers { on(1) } else { 0.0 }),
                left_x,
                left_y,
                right_x,
                right_y,
            },
            PadState {
                left_x: if self.mouse_axis == 2 { mouse[0] } else { 0.0 },
                left_y: if self.mouse_axis == 2 { mouse[1] } else { 0.0 },
                right_x: if self.mouse_axis == 1 { mouse[0] } else { 0.0 },
                right_y: if self.mouse_axis == 1 { mouse[1] } else { 0.0 },
                ..PadState::default()
            },
        )
    }
}

#[derive(Default)]
pub(super) struct Mouse([f32; 2]);

impl Mouse {
    pub fn reset(&mut self) {
        self.0 = [0.0; 2];
    }

    pub fn sample(&mut self, profile: &Profile, delta: [i32; 2], seconds: f32) -> [f32; 2] {
        if delta == [0; 2] && self.0 == [0.0; 2] {
            return self.0;
        }
        let seconds = seconds.max(0.001);
        let scale = profile.sensitivity / (1600.0 * seconds);
        let [x, mut y] = delta.map(|v| v as f32 * scale);
        if !profile.invert_y {
            y = -y;
        }
        let length = x.hypot(y);
        let target = if length > profile.deadzone {
            let amount = ((length.min(1.0) - profile.deadzone) / (1.0 - profile.deadzone))
                .powf(profile.curve);
            [x / length * amount, y / length * amount]
        } else {
            [0.0; 2]
        };
        let blend = if profile.smoothing_ms == 0.0 {
            1.0
        } else {
            1.0 - (-1000.0 * seconds / profile.smoothing_ms).exp()
        };
        for (filtered, target) in self.0.iter_mut().zip(target) {
            *filtered += (target - *filtered) * blend;
            if filtered.abs() < 0.001 {
                *filtered = 0.0;
            }
        }
        self.0
    }
}

#[cfg(test)]
mod unified_tests {
    use super::*;
    fn held(keys: &[u8]) -> [u64; 4] {
        let mut bits = [0; 4];
        for &key in keys { bits[key as usize / 64] |= 1u64 << (key % 64); }
        bits
    }
    #[test]
    fn walking_axes_and_release() {
        let p = Profile::default().unified();
        let pad = |keys: &[u8]| p.pad(held(keys), [0.0; 2]);
        assert_eq!(pad(b"W").left_y, 1.0);
        assert_eq!(pad(b"S").left_y, -1.0);
        assert_eq!(pad(b"A").left_x, -1.0);
        assert_eq!(pad(b"D").left_x, 1.0);
        assert_eq!(pad(b"ADWS"), PadState::default());
        let d = pad(b"WA");
        assert!((d.left_x.hypot(d.left_y) - 1.0).abs() < 1e-6);
        assert_eq!(d.right_trigger, 0.0);
        assert_eq!(pad(b""), PadState::default());
    }
    #[test]
    fn ws_never_generate_gamepad_triggers() {
        let p = Profile::default().unified();
        for keys in [b"W".as_slice(), b"S".as_slice(), b"WA".as_slice(), b"SD".as_slice()] {
            let v = p.pad(held(keys), [0.0; 2]);
            assert_eq!(v.left_trigger, 0.0);
            assert_eq!(v.right_trigger, 0.0);
            assert!(v.left_y.abs() > 0.0);
        }
        assert_eq!(p.pad(held(&[0x78]), [0.0; 2]), PadState::default());
    }
    #[test]
    fn common_buttons_and_camera() {
        {
            let p = Profile::default().unified();
            let pad = |keys: &[u8]| p.pad(held(keys), [0.0; 2]);
            assert_eq!(pad(b"F").buttons, Y);
            assert_eq!(pad(&[13]).buttons, A);
            assert_eq!(pad(&[27]).buttons, MENU);
            assert_eq!(pad(&[38]).buttons, UP);
            assert_eq!(pad(&[8]).buttons, B);
            assert_eq!(pad(&[1]).right_trigger, 1.0);
            assert_eq!(pad(&[2]).left_trigger, 1.0);
            assert_eq!(pad(b"J").right_x, -1.0);
            assert_eq!(pad(b"L").right_x, 1.0);
            assert_eq!(pad(b"I").right_y, 1.0);
            assert_eq!(pad(b"K").right_y, -1.0);
            assert_eq!(p.pad([0; 4], [0.25, -0.5]).right_x, 0.25);
            assert_eq!(p.pad([0; 4], [0.25, -0.5]).right_y, -0.5);
        }
    }
}
