use mag_input::ffi::*;

#[test]
fn c_boundary_validates_tags_handles_and_output_pointers() {
    unsafe {
        let mut handle = 0;
        assert_eq!(mag_input_create(1, std::ptr::null(), 0, &mut handle), 0);
        assert_ne!(handle, 0);
        assert_ne!(mag_input_capture(handle, 0x100, &mut 0), 0);
        assert_ne!(mag_input_capture(handle, 3, std::ptr::null_mut()), 0);
        assert_eq!(mag_input_destroy(handle), 0);
        assert_ne!(mag_input_capture(handle, 3, &mut 0), 0);
        assert_ne!(mag_input_destroy(handle), 0);
    }
}

#[test]
fn c_boundary_preserves_a_short_click_until_observed() {
    unsafe {
        let binding = BindingRecord {
            source: 0,
            code: 26,
            action: 1,
            contexts: 1,
            behavior: 0,
        };
        let mut handle = 0;
        assert_eq!(mag_input_create(1, &binding, 1, &mut handle), 0);
        let mut generation = 0;
        assert_eq!(mag_input_capture(handle, 7, &mut generation), 0);
        assert_eq!(mag_input_event(handle, 7, 0, 26, 1, 10, generation), 0);
        assert_eq!(mag_input_event(handle, 7, 0, 26, 0, 15, generation), 0);
        let key = FrameKeyRecord {
            session: 1,
            sequence: 1,
            slot: 0,
            reserved: 0,
        };
        let mut frame = FrameRecord::default();
        assert_eq!(mag_input_sample(handle, key), 0);
        assert_eq!(mag_input_seal(handle, key, 20, 99, 1, &mut frame), 0);
        let mut offer = OfferRecord::default();
        assert_eq!(mag_input_offer(handle, key, 1, &mut offer), 0);
        assert_eq!(offer.down, 1);
        assert_eq!(offer.duration_ns, 5);
        assert_eq!(mag_input_observe(handle, key, 1, offer), 0);
        assert_eq!(mag_input_retire(handle, key), 0);
        let key2 = FrameKeyRecord { sequence: 2, ..key };
        assert_eq!(mag_input_seal(handle, key2, 30, 99, 1, &mut frame), 0);
        assert_eq!(mag_input_offer(handle, key2, 1, &mut offer), 0);
        assert_eq!(offer.down, 0);
        assert_eq!(mag_input_destroy(handle), 0);
    }
}

#[test]
fn concurrent_ingress_is_serialized_and_old_handles_never_alias_new_engines() {
    unsafe {
        let binding = BindingRecord {
            source: 0,
            code: 26,
            action: 1,
            contexts: 1,
            behavior: 0,
        };
        let mut handle = 0;
        assert_eq!(mag_input_create(1, &binding, 1, &mut handle), 0);
        let mut generation = 0;
        assert_eq!(mag_input_capture(handle, 7, &mut generation), 0);
        let threads: Vec<_> = (1..=8)
            .map(|device| {
                std::thread::spawn(move || {
                    assert_eq!(mag_input_event(handle, device, 0, 26, 1, 10, generation), 0);
                    assert_eq!(mag_input_event(handle, device, 0, 26, 0, 10, generation), 0);
                })
            })
            .collect();
        for thread in threads {
            thread.join().unwrap();
        }
        let key = FrameKeyRecord {
            session: 1,
            sequence: 1,
            slot: 0,
            reserved: 0,
        };
        assert_eq!(
            mag_input_seal(handle, key, 20, 99, 1, &mut FrameRecord::default()),
            0
        );
        assert_eq!(
            mag_input_offer(handle, key, 1, &mut OfferRecord::default()),
            0
        );
        assert_eq!(mag_input_destroy(handle), 0);
        let mut next = 0;
        assert_eq!(mag_input_create(1, &binding, 1, &mut next), 0);
        assert_ne!(handle, next);
        assert_ne!(mag_input_mouse(handle, generation, 1.0, 0.0), 0);
        assert_eq!(mag_input_destroy(next), 0);
    }
}

#[test]
fn provisional_routing_does_not_accept_kbm_until_an_exact_receipt() {
    unsafe {
        let binding = BindingRecord {
            source: 0,
            code: 26,
            action: 1,
            contexts: 1,
            behavior: 0,
        };
        let mut handle = 0;
        let mut generation = 0;
        assert_eq!(mag_input_create(1, &binding, 1, &mut handle), 0);
        assert_eq!(mag_input_capture(handle, 7, &mut generation), 0);
        assert_eq!(mag_input_event(handle, 1, 0, 26, 1, 10, generation), 0);
        let key = FrameKeyRecord {
            session: 1,
            sequence: 1,
            slot: 0,
            reserved: 0,
        };
        assert_eq!(
            mag_input_seal(handle, key, 20, 99, 1, &mut FrameRecord::default()),
            0
        );
        let mut policy = PolicyRecord::default();
        let mut offer = OfferRecord::default();
        assert_eq!(mag_input_policy_read(handle, &mut policy), 0);
        assert_eq!(policy.flags & 1, 0);
        assert_eq!(mag_input_offer(handle, key, 1, &mut offer), 0);
        assert_eq!(mag_input_accept_action(handle, key, 1, offer), 0);
        assert_eq!(mag_input_policy_read(handle, &mut policy), 0);
        assert_ne!(policy.flags & 1, 0);
        let stale = OfferRecord {
            pulse_id: offer.pulse_id + 1,
            ..offer
        };
        assert_ne!(mag_input_accept_action(handle, key, 1, stale), 0);
        assert_eq!(mag_input_destroy(handle), 0);
    }
}

#[test]
fn resealing_an_existing_frame_cannot_change_its_recognition_time() {
    unsafe {
        let mut handle = 0;
        let mut generation = 0;
        assert_eq!(mag_input_create(1, std::ptr::null(), 0, &mut handle), 0);
        assert_eq!(mag_input_capture(handle, 7, &mut generation), 0);
        let key = FrameKeyRecord {
            session: 1,
            sequence: 1,
            slot: 0,
            reserved: 0,
        };
        assert_eq!(
            mag_input_seal(handle, key, 10, 99, 1, &mut FrameRecord::default()),
            0
        );
        let config = mag_input::gesture::Config {
            press_delay_ns: 100,
            ..Default::default()
        };
        let mut first = RecognitionRecord::default();
        assert_eq!(
            mag_input_recognize(handle, key, 1, 1, 1, 1.0, 0, config, &mut first),
            0
        );
        assert_eq!(
            mag_input_seal(handle, key, 50, 99, 1, &mut FrameRecord::default()),
            0
        );
        let mut again = RecognitionRecord::default();
        assert_eq!(
            mag_input_recognize(handle, key, 1, 1, 1, 1.0, 0, config, &mut again),
            0
        );
        assert_eq!(first.elapsed_ns, again.elapsed_ns);
        assert_eq!(first.events, again.events);
        assert_eq!(mag_input_destroy(handle), 0);
    }
}

#[test]
fn binding_editor_boundary_keeps_output_unchanged_on_conflict_and_capacity_failure() {
    unsafe {
        let original = BindingRecord {
            source: 0,
            code: 26,
            action: 1,
            contexts: 1,
            behavior: 0,
        };
        let request = BindingRecord {
            action: 2,
            ..original
        };
        let mut output = original;
        let mut count = 0;
        let mut conflict = 0;
        assert_eq!(
            mag_input_edit_binding(
                &original,
                1,
                request,
                0,
                0,
                &mut output,
                1,
                &mut count,
                &mut conflict
            ),
            7
        );
        assert_eq!(conflict, 1);
        assert_eq!(output.action, 1);
        assert_eq!(
            mag_input_edit_binding(
                &original,
                1,
                request,
                0,
                2,
                &mut output,
                0,
                &mut count,
                &mut conflict
            ),
            CAPACITY
        );
        assert_eq!(count, 1);
        assert_eq!(output.action, 1);
        assert_eq!(
            mag_input_edit_binding(
                &original,
                1,
                request,
                0,
                2,
                &mut output,
                1,
                &mut count,
                &mut conflict
            ),
            OK
        );
        assert_eq!(output.action, 2);
        assert_eq!(
            mag_input_edit_binding(
                std::ptr::null(),
                1,
                request,
                0,
                0,
                &mut output,
                1,
                &mut count,
                &mut conflict
            ),
            INVALID
        );
    }
}

#[test]
fn shared_context_recognizer_does_not_repeat_down_when_start_opens_menu() {
    unsafe {
        let binding = BindingRecord {
            source: 0,
            code: 41,
            action: 1,
            contexts: 17,
            behavior: 0,
        };
        let mut handle = 0;
        assert_eq!(mag_input_create(1, &binding, 1, &mut handle), OK);
        let mut generation = 0;
        assert_eq!(mag_input_capture(handle, 3, &mut generation), OK);
        assert_eq!(mag_input_event(handle, 1, 0, 41, 1, 10, generation), OK);
        let key = |sequence| FrameKeyRecord {
            session: 1,
            sequence,
            slot: 0,
            reserved: 0,
        };
        let config = mag_input::gesture::Config::default();
        let mut frame = FrameRecord::default();
        let mut recognized = RecognitionRecord::default();
        let mut offer = OfferRecord::default();
        assert_eq!(mag_input_seal(handle, key(1), 20, 99, 1, &mut frame), OK);
        assert_eq!(
            mag_input_recognize(handle, key(1), 1, 1, 1, 1.0, 0, config, &mut recognized),
            OK
        );
        assert_ne!(recognized.events & mag_input::gesture::Events::DOWN, 0);
        assert_eq!(mag_input_offer(handle, key(1), 1, &mut offer), OK);
        assert_eq!(mag_input_observe(handle, key(1), 1, offer), OK);
        assert_eq!(mag_input_seal(handle, key(2), 30, 99, 16, &mut frame), OK);
        assert_eq!(
            mag_input_recognize(handle, key(2), 1, 1, 1, 1.0, 0, config, &mut recognized),
            OK
        );
        assert_eq!(recognized.events & mag_input::gesture::Events::DOWN, 0);
        assert_eq!(
            mag_input_event(handle, 1, 0, 41, 0, 35, frame.generation),
            OK
        );
        assert_eq!(mag_input_seal(handle, key(3), 40, 99, 16, &mut frame), OK);
        assert_eq!(
            mag_input_recognize(handle, key(3), 1, 1, 1, 0.0, 0, config, &mut recognized),
            OK
        );
        assert_ne!(recognized.events & mag_input::gesture::Events::UP, 0);
        assert_eq!(mag_input_destroy(handle), OK);
    }
}

#[test]
fn explicit_native_button_keeps_its_recognizer_without_a_host_offer() {
    unsafe {
        let mut handle = 0;
        assert_eq!(mag_input_create(1, std::ptr::null(), 0, &mut handle), OK);
        assert_eq!(mag_input_shared_native_actions(handle, &77, 1), OK);
        let mut generation = 0;
        assert_eq!(mag_input_capture(handle, 3, &mut generation), OK);
        let key = |sequence| FrameKeyRecord {
            session: 1,
            sequence,
            slot: 0,
            reserved: 0,
        };
        let mut frame = FrameRecord::default();
        let mut recognized = RecognitionRecord::default();
        assert_eq!(mag_input_seal(handle, key(1), 20, 99, 1, &mut frame), OK);
        assert_eq!(
            mag_input_recognize(
                handle,
                key(1),
                1,
                1,
                77,
                1.0,
                0,
                mag_input::gesture::Config::default(),
                &mut recognized
            ),
            OK
        );
        assert_ne!(recognized.events & 1, 0);
        assert_eq!(mag_input_seal(handle, key(2), 30, 99, 16, &mut frame), OK);
        assert_eq!(
            mag_input_recognize(
                handle,
                key(2),
                1,
                1,
                77,
                1.0,
                0,
                mag_input::gesture::Config::default(),
                &mut recognized
            ),
            OK
        );
        assert_eq!(recognized.events & 1, 0);
        assert_eq!(mag_input_destroy(handle), OK);
    }
}

#[test]
fn remapped_controller_offer_is_not_a_native_shared_contribution() {
    unsafe {
        let binding = BindingRecord {
            source: 2,
            code: 6,
            action: 77,
            contexts: 1,
            behavior: 0,
        };
        let mut handle = 0;
        assert_eq!(mag_input_create(1, &binding, 1, &mut handle), OK);
        assert_eq!(mag_input_shared_native_actions(handle, &77, 1), OK);
        let mut generation = 0;
        assert_eq!(mag_input_capture(handle, 11, &mut generation), OK);
        assert_eq!(mag_input_event(handle, 1, 2, 6, 1, 10, generation), OK);
        let key = |sequence| FrameKeyRecord {
            session: 1,
            sequence,
            slot: 0,
            reserved: 0,
        };
        let mut frame = FrameRecord::default();
        let mut value = RecognitionRecord::default();
        assert_eq!(mag_input_seal(handle, key(1), 20, 99, 1, &mut frame), OK);
        assert_eq!(
            mag_input_recognize(
                handle,
                key(1),
                1,
                1,
                77,
                1.0,
                0,
                mag_input::gesture::Config::default(),
                &mut value
            ),
            OK
        );
        assert_ne!(value.events & 1, 0);
        assert_eq!(mag_input_seal(handle, key(2), 30, 99, 16, &mut frame), OK);
        assert_eq!(
            mag_input_recognize(
                handle,
                key(2),
                1,
                1,
                77,
                0.0,
                0,
                mag_input::gesture::Config::default(),
                &mut value
            ),
            OK
        );
        assert_eq!(value.events & mag_input::gesture::Events::UP, 0);
        assert_eq!(mag_input_destroy(handle), OK);
    }
}

#[test]
fn configure_cancels_recognizers_even_when_capture_flags_are_unchanged() {
    unsafe {
        let binding = BindingRecord {
            source: 0,
            code: 41,
            action: 1,
            contexts: 1,
            behavior: 0,
        };
        let mut handle = 0;
        assert_eq!(mag_input_create(1, &binding, 1, &mut handle), OK);
        let mut generation = 0;
        assert_eq!(mag_input_capture(handle, 3, &mut generation), OK);
        assert_eq!(mag_input_event(handle, 1, 0, 41, 1, 10, generation), OK);
        let key = |sequence| FrameKeyRecord {
            session: 1,
            sequence,
            slot: 0,
            reserved: 0,
        };
        let mut frame = FrameRecord::default();
        let mut value = RecognitionRecord::default();
        assert_eq!(mag_input_seal(handle, key(1), 20, 99, 1, &mut frame), OK);
        assert_eq!(
            mag_input_recognize(
                handle,
                key(1),
                1,
                1,
                1,
                1.0,
                0,
                mag_input::gesture::Config::default(),
                &mut value
            ),
            OK
        );
        assert_eq!(mag_input_configure(handle, &binding, 1), OK);
        assert_eq!(mag_input_capture(handle, 3, &mut generation), OK);
        assert_eq!(mag_input_seal(handle, key(2), 30, 99, 1, &mut frame), OK);
        assert_eq!(
            mag_input_recognize(
                handle,
                key(2),
                1,
                1,
                1,
                0.0,
                0,
                mag_input::gesture::Config::default(),
                &mut value
            ),
            OK
        );
        assert_eq!(value.events & mag_input::gesture::Events::UP, 0);
        assert_eq!(mag_input_destroy(handle), OK);
    }
}

#[test]
fn explicit_native_hold_survives_a_host_release_and_context_change() {
    unsafe {
        let binding = BindingRecord {
            source: 0,
            code: 41,
            action: 77,
            contexts: 1,
            behavior: 0,
        };
        let mut handle = 0;
        assert_eq!(mag_input_create(1, &binding, 1, &mut handle), OK);
        assert_eq!(mag_input_shared_native_actions(handle, &77, 1), OK);
        let mut generation = 0;
        assert_eq!(mag_input_capture(handle, 3, &mut generation), OK);
        assert_eq!(mag_input_event(handle, 1, 0, 41, 1, 10, generation), OK);
        let key = |sequence| FrameKeyRecord {
            session: 1,
            sequence,
            slot: 0,
            reserved: 0,
        };
        let mut frame = FrameRecord::default();
        let mut value = RecognitionRecord::default();
        let mut offer = OfferRecord::default();
        let config = mag_input::gesture::Config::default();
        assert_eq!(mag_input_seal(handle, key(1), 20, 99, 1, &mut frame), OK);
        assert_eq!(
            mag_input_recognize_native(handle, key(1), 1, 1, 77, 1.0, 0, config, 1, &mut value),
            OK
        );
        assert_eq!(mag_input_offer(handle, key(1), 77, &mut offer), OK);
        assert_eq!(mag_input_observe(handle, key(1), 77, offer), OK);
        assert_eq!(
            mag_input_event(handle, 1, 0, 41, 0, 25, frame.generation),
            OK
        );
        assert_eq!(mag_input_seal(handle, key(2), 30, 99, 1, &mut frame), OK);
        assert_eq!(
            mag_input_recognize_native(handle, key(2), 1, 1, 77, 1.0, 0, config, 1, &mut value),
            OK
        );
        assert_eq!(mag_input_offer(handle, key(2), 77, &mut offer), OK);
        assert_eq!(mag_input_observe(handle, key(2), 77, offer), OK);
        assert_eq!(mag_input_seal(handle, key(3), 40, 99, 16, &mut frame), OK);
        assert_eq!(
            mag_input_recognize_native(handle, key(3), 1, 1, 77, 1.0, 0, config, 1, &mut value),
            OK
        );
        assert_eq!(value.events & mag_input::gesture::Events::DOWN, 0);
        assert_eq!(mag_input_destroy(handle), OK);
    }
}

/// A synthetic engine at 60 polls a second: W (key 26) is Forward, the left mouse button a toggled
/// action and K (key 14) a host action gameplay never accepts.
struct Player {
    handle: u64,
    generation: u64,
    sequence: u64,
    now: u64,
    neutral: bool,
    capture: u32,
}
const FORWARD: u32 = 1;
const TOGGLED: u32 = 2;
const TALK: u32 = 3;
impl Player {
    fn new() -> Self {
        let binding = |source, code, action, behavior| BindingRecord {
            source,
            code,
            action,
            contexts: 1,
            behavior,
        };
        let bindings = [
            binding(0, 26, FORWARD, 0),
            binding(1, 0, TOGGLED, 1),
            binding(0, 14, TALK, 0),
        ];
        let mut player = Self {
            handle: 0,
            generation: 0,
            sequence: 0,
            now: 1_000_000_000,
            neutral: true,
            capture: 15,
        };
        unsafe {
            assert_eq!(
                mag_input_create(1, bindings.as_ptr(), 3, &mut player.handle),
                0
            );
        }
        player.focus(15);
        player
    }
    fn focus(&mut self, capture: u32) {
        self.capture = capture;
        unsafe {
            assert_eq!(
                mag_input_capture(self.handle, capture, &mut self.generation),
                0
            );
        }
    }
    fn press(&mut self, source: u32, code: u32, down: bool) {
        assert_eq!(
            mag_input_event(
                self.handle,
                1,
                source,
                code,
                down as u32,
                self.now,
                self.generation
            ),
            0
        );
    }
    fn mouse(&mut self, dx: f64) {
        assert_eq!(mag_input_mouse(self.handle, self.generation, dx, 0.0), 0);
    }
    /// One gameplay poll that accepts what the game would. Returns whether assist is allowed when the
    /// poll is attached and after its input was accepted.
    fn poll(&mut self, stick_neutral: bool) -> (bool, bool) {
        self.now += 16_666_667;
        self.sequence += 1;
        let key = FrameKeyRecord {
            session: 1,
            sequence: self.sequence,
            slot: 0,
            reserved: 0,
        };
        let fresh = self.neutral && !stick_neutral;
        self.neutral = stick_neutral;
        let flags = u32::from(self.capture & 3 == 3)
            | (u32::from(self.capture & 8 != 0) << 1)
            | (u32::from(stick_neutral) << 2)
            | (u32::from(fresh) << 3);
        let mut frame = FrameRecord::default();
        let mut policy = PolicyRecord::default();
        let mut attached = PolicyRecord::default();
        unsafe {
            assert_eq!(
                mag_input_seal(self.handle, key, self.now, 99, 1, &mut frame),
                0
            );
            self.generation = frame.generation;
            assert_eq!(mag_input_policy(self.handle, 0, flags, &mut attached), 0);
            for action in [FORWARD, TOGGLED, TALK] {
                let mut offer = OfferRecord::default();
                if mag_input_offer(self.handle, key, action, &mut offer) != 0 {
                    continue;
                }
                if offer.down != 0 && action != TALK {
                    assert_eq!(mag_input_accept_action(self.handle, key, action, offer), 0);
                }
                assert_eq!(mag_input_observe(self.handle, key, action, offer), 0);
            }
            if frame.dx != 0.0 {
                assert_eq!(
                    mag_input_accept_mouse(self.handle, key, stick_neutral as u32),
                    0
                );
            }
            assert_eq!(mag_input_policy_read(self.handle, &mut policy), 0);
        }
        (attached.flags & 8 == 0, policy.flags & 8 == 0)
    }
    /// Centres the stick, then holds it pushed until assist is back; the time that took.
    fn hand_back_ms(&mut self) -> Option<u64> {
        assert!(!self.poll(true).1);
        let start = self.now;
        (0..60).find_map(|_| self.poll(false).1.then(|| (self.now - start) / 1_000_000))
    }
}
impl Drop for Player {
    fn drop(&mut self) {
        assert_eq!(mag_input_destroy(self.handle), 0);
    }
}

#[test]
fn assist_returns_with_the_stick_and_leaves_with_the_next_key_or_mouse_input() {
    let mut player = Player::new();
    assert_eq!(player.poll(true), (true, true));
    player.press(0, 26, true);
    assert!(!player.poll(true).1);
    // Held through a second of pushed, centred and pushed-again stick: still off.
    for step in 0..60 {
        assert!(!player.poll(step % 10 == 0).1);
    }
    player.press(0, 26, false);
    // A stick held since before the release never restores it.
    for _ in 0..60 {
        assert!(!player.poll(false).1);
    }
    // Quiet for a second: the first pushed poll restores it.
    assert_eq!(player.hand_back_ms(), Some(16));
    player.mouse(1.0);
    assert_eq!(player.poll(false), (true, false));
    // Straight after the mouse stops, the push waits for the settle time.
    let waited = player.hand_back_ms().unwrap();
    assert!((230..=270).contains(&waited), "waited {waited} ms");
}
#[test]
fn a_slowly_moving_mouse_and_strafing_taps_never_let_assist_back() {
    let mut player = Player::new();
    for step in 0..240 {
        // One count about every 170 ms while the stick is flicked every other poll.
        if step % 10 == 0 {
            player.mouse(1.0);
        }
        let (attached, accepted) = player.poll(step % 2 == 0);
        assert!(!accepted && (step == 0 || !attached), "mouse poll {step}");
    }
    let mut player = Player::new();
    for step in 0..240 {
        // Taps of 5 polls with gaps of 10 (about 170 ms).
        match step % 15 {
            0 => player.press(0, 26, true),
            5 => player.press(0, 26, false),
            _ => {}
        }
        let (attached, accepted) = player.poll(step % 2 == 0);
        assert!(!accepted && (step == 0 || !attached), "tap poll {step}");
    }
}
#[test]
fn a_toggle_left_on_and_push_to_talk_do_not_hold_assist_off() {
    let mut player = Player::new();
    player.press(1, 0, true);
    assert!(!player.poll(true).1);
    player.press(1, 0, false);
    for _ in 0..30 {
        assert!(!player.poll(true).1);
    }
    assert_eq!(player.hand_back_ms(), Some(16));
    for _ in 0..30 {
        assert!(
            player.poll(false).1,
            "the toggled action revoked assist by itself"
        );
    }
    player.press(0, 14, true);
    for _ in 0..30 {
        assert!(player.poll(false).1, "push to talk revoked assist");
    }
    // Switched off, then on again: the press that turns the action on is input.
    player.press(1, 0, true);
    player.poll(false);
    player.press(1, 0, false);
    player.poll(false);
    player.press(1, 0, true);
    assert!(!player.poll(false).1, "a toggle's press left assist on");
}
#[test]
fn focus_loss_and_a_disconnect_neither_grant_nor_forget() {
    let mut player = Player::new();
    player.press(0, 26, true);
    assert!(!player.poll(true).1);
    // Focus is lost with W down: the key does nothing afterwards but is still held.
    player.focus(0);
    assert!(!player.poll(false).1);
    player.focus(15);
    for step in 0..60 {
        assert!(
            !player.poll(step % 10 == 0).1,
            "a key held through a focus change"
        );
    }
    player.press(0, 26, false);
    player.focus(7);
    for step in 0..60 {
        assert!(!player.poll(step % 10 == 0).1, "without a controller");
    }
    player.focus(15);
    assert_eq!(player.hand_back_ms(), Some(16));
}
