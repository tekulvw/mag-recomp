//! Accepted gameplay input, rather than provisional routing, controls aim assist: it follows the
//! device in use. Keyboard and mouse turn it off at once; the controller's look stick earns it back.
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
#[repr(u32)]
pub enum Mode {
    #[default]
    Auto,
    Controller,
    Kbm,
}
/// How long the keyboard and mouse must have been quiet before the stick can take over. A slowly
/// moving mouse reports nothing in some polls and strafing keys are released between taps; both
/// are still in use. Shorter than moving a hand from the mouse to a controller.
pub const KBM_SETTLE_NS: u64 = 250_000_000;

#[derive(Clone, Copy, Debug)]
pub struct Policy {
    pub mode: Mode,
    pub mouse_owner: bool,
    /// History: keyboard or mouse gameplay input was accepted in this process. Never cleared.
    pub kbm_used: bool,
    pub stick_rearmed: bool,
    pub controller_connected: bool,
    /// Automatic mode's device in use is the keyboard and mouse, until the stick takes over.
    pub kbm_in_use: bool,
    /// The stick left neutral after the last keyboard or mouse input and has not returned.
    pub stick_takeover: bool,
}
impl Default for Policy {
    fn default() -> Self {
        Self {
            mode: Mode::Auto,
            mouse_owner: false,
            kbm_used: false,
            stick_rearmed: true,
            controller_connected: false,
            kbm_in_use: false,
            stick_takeover: false,
        }
    }
}
/// One input poll as the policy sees it.
#[derive(Clone, Copy, Debug, Default)]
pub struct Poll {
    /// Focused gameplay, not a menu.
    pub active: bool,
    pub connected: bool,
    pub neutral: bool,
    /// The stick was neutral in the previous poll and is not in this one.
    pub fresh: bool,
    /// A gameplay key or mouse button is held, or the mouse moved in this poll.
    pub kbm_held: bool,
    /// The last keyboard or mouse gameplay input is at least `KBM_SETTLE_NS` old.
    pub kbm_settled: bool,
}
impl Policy {
    pub fn set_mode(&mut self, mode: Mode) {
        self.mode = mode;
        match mode {
            Mode::Kbm => {
                self.use_kbm();
                self.mouse_owner = true
            }
            Mode::Controller => self.mouse_owner = false,
            Mode::Auto => {}
        }
    }
    pub fn assist_allowed(self) -> bool {
        self.mode == Mode::Controller || (self.mode == Mode::Auto && !self.kbm_in_use)
    }
    fn use_kbm(&mut self) {
        self.kbm_used = true;
        self.kbm_in_use = true;
        self.stick_takeover = false;
    }
    /// True when the input was keyboard or mouse input that counts.
    pub fn accept_sources(&mut self, sources: u8) -> bool {
        let counts = self.mode != Mode::Controller && sources & 3 != 0;
        if counts {
            self.use_kbm()
        }
        counts
    }
    /// True when the motion counts.
    pub fn accept_mouse(&mut self, neutral: bool) -> bool {
        let counts = self.mode != Mode::Controller;
        if counts {
            self.use_kbm();
            self.mouse_owner = true;
            self.stick_rearmed = neutral
        }
        counts
    }
    pub fn update_capture(&mut self, poll: Poll) {
        self.controller_connected = poll.connected;
        match self.mode {
            Mode::Controller => {
                self.mouse_owner = false;
                self.stick_rearmed = poll.neutral
            }
            Mode::Kbm => {
                self.mouse_owner = true;
                self.stick_rearmed = poll.neutral
            }
            Mode::Auto => {
                if poll.neutral {
                    self.stick_rearmed = true
                }
                if poll.active && poll.connected && poll.fresh && self.stick_rearmed {
                    self.mouse_owner = false;
                    self.stick_rearmed = false;
                    self.stick_takeover = true
                } else if !poll.connected {
                    self.mouse_owner = true
                }
            }
        }
        if self.mode != Mode::Auto
            || !poll.active
            || !poll.connected
            || poll.neutral
            || poll.kbm_held
        {
            self.stick_takeover = false
        }
        if self.stick_takeover && poll.kbm_settled {
            self.kbm_in_use = false;
            self.stick_takeover = false
        }
    }
}
