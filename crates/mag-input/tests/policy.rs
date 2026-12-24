use mag_input::policy::{Mode, Policy, Poll};

/// A connected controller with a centred stick and a quiet keyboard and mouse.
const IDLE: Poll = Poll {
    active: true,
    connected: true,
    neutral: true,
    fresh: false,
    kbm_held: false,
    kbm_settled: true,
};
const HELD: Poll = Poll {
    neutral: false,
    ..IDLE
};
const PUSH: Poll = Poll {
    fresh: true,
    ..HELD
};

fn with_kbm_in_use() -> Policy {
    let mut policy = Policy::default();
    assert!(policy.assist_allowed());
    assert!(policy.accept_sources(1));
    assert!(!policy.assist_allowed());
    policy
}

#[test]
fn accepted_kbm_denies_assist_until_the_stick_takes_over() {
    let mut policy = with_kbm_in_use();
    policy.update_capture(IDLE);
    policy.update_capture(HELD);
    assert!(!policy.assist_allowed());
    policy.update_capture(PUSH);
    assert!(policy.assist_allowed());
    assert!(policy.kbm_used);
    assert!(policy.accept_mouse(false));
    assert!(!policy.assist_allowed());
}
#[test]
fn a_held_key_blocks_the_takeover_and_its_release_does_not_grant_it() {
    let mut policy = with_kbm_in_use();
    policy.update_capture(Poll {
        kbm_held: true,
        ..PUSH
    });
    assert!(!policy.assist_allowed());
    policy.update_capture(HELD);
    assert!(!policy.assist_allowed());
    policy.update_capture(IDLE);
    policy.update_capture(PUSH);
    assert!(policy.assist_allowed());
}
#[test]
fn a_push_waits_for_the_settle_time_and_is_forgotten_when_the_stick_centres() {
    let early = Poll {
        kbm_settled: false,
        ..PUSH
    };
    let mut policy = with_kbm_in_use();
    policy.update_capture(early);
    assert!(!policy.assist_allowed() && policy.stick_takeover);
    policy.update_capture(HELD);
    assert!(policy.assist_allowed());
    let mut policy = with_kbm_in_use();
    policy.update_capture(early);
    policy.update_capture(IDLE);
    policy.update_capture(HELD);
    assert!(!policy.assist_allowed());
}
#[test]
fn menus_and_a_missing_controller_grant_nothing() {
    for refused in [
        Poll {
            active: false,
            ..PUSH
        },
        Poll {
            connected: false,
            ..PUSH
        },
    ] {
        let mut policy = with_kbm_in_use();
        policy.update_capture(refused);
        policy.update_capture(HELD);
        assert!(!policy.assist_allowed());
    }
}
#[test]
fn modes_fix_the_answer_and_automatic_keeps_the_device_in_use() {
    let mut policy = Policy::default();
    policy.set_mode(Mode::Kbm);
    policy.update_capture(PUSH);
    assert!(!policy.assist_allowed());
    policy.set_mode(Mode::Controller);
    assert!(policy.assist_allowed());
    assert!(!policy.accept_sources(1) && !policy.accept_mouse(true));
    policy.set_mode(Mode::Auto);
    assert!(!policy.assist_allowed());
    policy.update_capture(IDLE);
    policy.update_capture(PUSH);
    assert!(policy.assist_allowed());
}
#[test]
fn mouse_ownership_requires_a_fresh_rearmed_stick_to_switch_back() {
    let mut policy = Policy::default();
    policy.update_capture(HELD);
    policy.accept_mouse(false);
    assert!(policy.mouse_owner);
    policy.update_capture(PUSH);
    assert!(policy.mouse_owner);
    policy.update_capture(IDLE);
    policy.update_capture(PUSH);
    assert!(!policy.mouse_owner);
}
