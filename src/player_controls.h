#pragma once
#include <cstdint>
#include <compare>
#include <optional>
#include <set>
#include <vector>
namespace mag {
enum class InputMode { Auto, Controller, KBM };
enum class InputSource { Keyboard, Mouse, Controller };
enum class LookOwner { Controller, Mouse };
enum class AimMode { Hip, ADS, Scoped };
enum class ControllerResponse { Native, Linear };
struct InputPolicy {
    InputMode mode=InputMode::Auto;
    LookOwner look_owner=LookOwner::Controller;
    // kbm_used_this_process is history and is never cleared. kbm_in_use is Automatic mode's device in
    // use, which decides aim assist: set by accepted keyboard or mouse gameplay input, cleared when the
    // controller's look stick takes over. stick_takeover: the stick left neutral after the last such
    // input and is waiting for the settle time.
    bool kbm_used_this_process=false, stick_rearmed=true, controller_connected=false;
    bool kbm_in_use=false, stick_takeover=false;
};
// How long the keyboard and mouse must be quiet before the stick can take over (crates/mag-input
// policy.rs, KBM_SETTLE_NS): a slowly moving mouse and strafing taps leave gaps, and are still in use.
constexpr uint64_t MagControlsKbmSettleNs=250'000'000;
struct PolicyEvents {
    std::optional<InputMode> requested_mode;
    bool focused=true, gameplay=true, controller_connected=false;
    bool gameplay_kbm=false, mouse_motion=false, mouse_captured=false;
    bool stick_neutral=true, fresh_stick_deflection=false;
    bool kbm_held=false;    // a gameplay key or mouse button is down
    bool kbm_settled=true;  // the last keyboard or mouse gameplay input is MagControlsKbmSettleNs old
};
struct MouseLookSettings {
    double radians_per_count=.001, x_gain=1, y_gain=1;
    double hip_gain=1, ads_gain=1, scoped_gain=1;
    bool invert_y=false;
    bool gun_aim_marker=false;
};
struct MouseLookDelta { double yaw=0, pitch=0; };
struct ControllerLookSettings {
    ControllerResponse response=ControllerResponse::Native;
    double inner_x=0, inner_y=0, outer_x=0, outer_y=0;
    double x_gain=1, y_gain=1, hip_gain=1, ads_gain=1, scoped_gain=1;
    bool invert_x=false, invert_y=false;
};
// Samples before cellPad quantization; sticks signed [-1,1], triggers [0,1].
struct ControllerAxes {
    double move_x=0, move_y=0, look_x=0, look_y=0, left_trigger=0, right_trigger=0;
};
struct ControllerLookRequest {
    double x=0, y=0, rate_scale_x=1, rate_scale_y=1;
    bool use_native_curve=true;
};
enum class InputContext : uint32_t { OnFoot=1, Vehicle=2, Turret=4, Tactical=8, Menu=16, Settings=32, Rebinding=64 };
using ActionId=uint32_t;
// Mouse codes: buttons 0 left, 1 right, 2 middle, 3 and 4 the side buttons; the wheel's steps are
// the codes below, each step a press and an immediate release.
constexpr uint32_t MouseWheelUp=8, MouseWheelDown=9;
struct PhysicalControl {
    InputSource source=InputSource::Keyboard;
    uint32_t code=0;
    friend auto operator<=>(const PhysicalControl&, const PhysicalControl&)=default;
};
enum class BindingBehavior { Hold, Toggle };
struct ControlBinding {
    PhysicalControl control;
    ActionId action=0;
    uint32_t contexts=uint32_t(InputContext::OnFoot);
    BindingBehavior behavior=BindingBehavior::Hold;
};
struct ControlsProfile {
    InputMode mode=InputMode::Auto;
    bool controller_remap=false; // Complete digital override, including unbound actions.
    MouseLookSettings mouse;
    ControllerLookSettings controller;
    std::vector<ControlBinding> bindings;
    uint32_t catalog_revision=0; // Integration-defined default/catalog migration revision.
};
struct InputFrameKey {
    // Advances for an actual input sample, not an outer scheduler callback.
    uint64_t process_session=0, sample_sequence=0;
    uint32_t player_slot=0;
    friend auto operator<=>(const InputFrameKey&, const InputFrameKey&)=default;
};
enum class InputResetReason { Focus, Capture, Context, Mode, Device, Actor };
enum class ActionEventKind { Press, Release, Tap, Hold, Repeat, DoubleTap };
struct ActionEvent {
    ActionId action=0;
    ActionEventKind kind=ActionEventKind::Press;
    uint64_t token=0;
    InputSource source=InputSource::Keyboard;
    bool cleanup=false;
    uint64_t time_ns=0;
};
struct ActionValue { ActionId action=0; double value=0; };
struct InputCaptureState {
    bool focused=true, supported_context=true, mouse_captured=false, controller_connected=false;
    bool stick_neutral=true, fresh_stick_deflection=false;
    uint64_t time_ns=0;
};
struct PhysicalInputEvent { PhysicalControl control; bool down=false; uint64_t time_ns=0; uint64_t device=0; };
// Accepted motion since the last capture-generation change. Only subtract totals
// of the same generation. The total survives sealing and frame retirement.
struct MouseMotionTotal {
    double total_dx=0, total_dy=0;
    uint64_t capture_generation=0;
};
// A completed input poll, before any gameplay or menu interpretation. Sealing
// does not accept gameplay input or change Auto's KBM provenance.
struct PhysicalInputSample {
    InputFrameKey key;
    uint64_t capture_generation=0;
    InputCaptureState capture;
    double mouse_dx=0, mouse_dy=0;
    bool mouse_motion_seen=false;
    std::optional<ControllerAxes> controller_axes;
    std::vector<PhysicalInputEvent> events;
    MouseMotionTotal mouse_total; // through this physical poll
};
struct InputInterpretation {
    InputContext context=InputContext::OnFoot;
    // For Native response, the native adapter observes its conditioned physical
    // half-axis channels after polling and before handler consumption. This is
    // an interpretation of the sealed sample, not another hardware sample.
    std::optional<bool> controller_neutral;
};
struct HostInputFrame {
    InputFrameKey key;
    InputContext context=InputContext::OnFoot;
    uint64_t capture_generation=0;
    InputPolicy policy;
    double mouse_dx=0, mouse_dy=0;
    std::optional<ControllerAxes> controller_axes;
    std::vector<ActionValue> values;
    std::vector<ActionEvent> events;
    MouseMotionTotal mouse_total; // sealed baseline, or zero if attachment reset capture
    bool mouse_captured=false; // active at the poll and still captured at attachment
};
struct ConsumptionLedger {
    std::set<uint64_t> consumed;
    bool consume(uint64_t token) { return consumed.insert(token).second; }
};
struct ActionFrameView { std::vector<ActionValue> values; std::vector<ActionEvent> events; };
void mag_controls_validate_profile(const ControlsProfile& profile);
void mag_controls_configure(const ControlsProfile& profile);
// Read-only queries for on-screen prompts; any thread.
enum class InputDevice { None, KeyboardMouse, Controller };
// The device of the last press: a key, mouse button, controller button or trigger, or a stick newly
// pushed past half way (player_stick_push.h). Mouse motion alone does not count, so prompts do not flicker while aiming.
InputDevice mag_controls_last_device();
// The controller's state as sampled, and whether a button or trigger went down since the last sample. It
// counts as the device in use wherever it is used, also in menus that take no gameplay input; nothing else
// is done with it.
void mag_controls_note_controller(const ControllerAxes& axes,bool pressed);
// A new key press or mouse click in the game window, seen by the window's own hook: the same for keyboard
// and mouse, while no desktop capture runs (the front end) and no event is pushed.
void mag_controls_note_keyboard_mouse();
// The configured profile's bindings for an action that are active in a context, in profile order
// (a source's primary before its secondary). Controller bindings are included only while the
// profile remaps the controller; otherwise the game's own button stands.
std::vector<ControlBinding> mag_controls_action_bindings(ActionId action, InputContext context);
bool mag_controls_controller_remapped();
// Advances on every configure, so cached prompts can tell a rebinding happened.
uint64_t mag_controls_profile_revision();
void mag_controls_set_capture_state(const InputCaptureState& state);
// Independent producers update only the fields they own.
void mag_controls_set_window_capture(bool focused,bool mouse_captured);
void mag_controls_set_supported_context(bool supported);
void mag_controls_set_controller_connection(bool connected);
void mag_controls_push_event(const PhysicalInputEvent& event);
void mag_controls_push_mouse(int64_t dx, int64_t dy);
void mag_controls_push_relative_mouse(double dx,double dy);
// Present thread. No waiting and no consumption. Empty when busy or capture is inactive.
std::optional<MouseMotionTotal> mag_controls_try_mouse_total() noexcept;
// Backend reports neutral without changing the supplied sample. A reset requires
// one neutral sample before accepting a new deflection. No host curve is added.
void mag_controls_push_controller_axes(const ControllerAxes&, bool neutral);
void mag_controls_capture_controller_axes(const ControllerAxes&);
// A native poll may use the SDK cache without a fresh raw backend refresh.
// Clear only the raw sample, preserving connection and neutral/rearm history.
void mag_controls_clear_controller_sample();
// Only local player slot zero is supported. Acquisition/retirement and consumers
// share the simulation thread. Capture callbacks may run on other threads.
// References remain valid until retirement or sealing a different key. Sealing
// without semantic attachment and then retiring rejects that sample, cancels
// held actions/pending input, and requires fresh activation. An old key never
// drains new input. Native callers seal only after an actual completed poll.
const PhysicalInputSample& mag_controls_seal_sample(InputFrameKey key);
// Attach one proven semantic context to the sealed sample. Events captured after
// sealing remain queued for the next poll. No physical acquisition happens here.
const HostInputFrame& mag_controls_attach_sample(InputFrameKey key, InputContext classified_context);
// The native adapter needs an owned snapshot. Capture can revoke the cached
// frame on another thread as soon as attachment releases the input mutex.
HostInputFrame mag_controls_attach_sample(InputFrameKey key, const InputInterpretation&);
// Convenience for callers whose physical poll and context are already proven
// together; native phased integration uses seal/attach separately.
const HostInputFrame& mag_controls_acquire_frame(InputFrameKey key, InputContext classified_context);
ActionFrameView mag_controls_actions(const HostInputFrame&, InputContext, ConsumptionLedger&);
void mag_controls_retire_frame(InputFrameKey key);
void mag_controls_release_input(InputResetReason reason);
void mag_controls_release_source(InputSource source);
bool mag_controls_frame_valid(InputFrameKey key, uint64_t capture_generation);
uint64_t mag_controls_current_generation();
InputPolicy mag_controls_current_policy();
InputPolicy mag_controls_update_policy(const InputPolicy&, const PolicyEvents&);
// Permission only. Native eligibility and completed cache cleanup are additional gates.
bool mag_controls_assist_allowed(const InputPolicy&);
bool mag_controls_gameplay_source_allowed(const InputPolicy&, InputSource);
// Canonical counts: right-positive X, down-positive Y. Angles: right/up-positive.
MouseLookDelta mag_controls_mouse_look(double dx, double dy, const MouseLookSettings&, AimMode);
ControllerLookRequest mag_controls_controller_look(double x, double y, const ControllerLookSettings&, AimMode);
// Host actions (Push to talk): bound like any action but read by the host, never by the game. Held
// while one of its bindings is down and the game window has input focus (player_host_actions.h).
// Any thread.
struct HostActionState { bool held=false, focused=false; };
HostActionState mag_controls_host_action(ActionId action);
} // namespace mag
