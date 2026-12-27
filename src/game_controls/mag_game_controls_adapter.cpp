/* The game controls adapter (docs/native-controls.md, sections 4, 6, 7 and 8). Seam events arrive
 * on the game's update thread; the adapter decides from guest state (mag_game_controls_guest.h)
 * whether a control is taken over, and the portable input engine decides what it reads. */
#include "mag_game_controls_adapter.h"
#include "mag_game_controls_catalog.h"
#include "mag_game_controls_guest.h"
#include "mag_game_controls_mouse_aim.h"
#if defined(MAG_RETAIL_V212) && defined(MAG_GUN_MARKER_PROVIDER)
#include "mag_game_controls_gun_marker.h"
#endif
#include "player_controls_rust.h"
#include "player_input_capture.h"
#include <algorithm>
#include <atomic>
#include <bitset>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <map>
#include <mutex>
#include <set>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>
using namespace mag;
using namespace mag_guest;
using Hook = MagControlsHook;

#ifdef MAG_GAME_CONTROLS_TEST_POLL_TIME
extern std::atomic<uint64_t> test_poll_ns;
#endif

namespace {
// Poll numbers are unique in the process so that a new session never reuses an engine sample key.
std::atomic<uint64_t> poll_counter{};

constexpr const char* InvalidState = "rejected unavailable or invalid state";
constexpr const char* MapChanged = "native control map changed; waiting for fresh input";

// Mouse as the right stick (7.5): a mouse turning this fast pushes the stick fully, and the poll
// interval the conversion assumes is kept within these bounds (seconds).
constexpr double FullStickRate = 3.0, MinStickInterval = 1.0 / 240, MaxStickInterval = 1.0 / 10, FirstStickInterval = 1.0 / 30;
// Retail 2.12 keeps the field hospital's lifted stick payments (7.5).
constexpr double WeaponSeatStickSeconds = 0.9, WeaponSeatMaxCarry = 0.25, WeaponSeatLiftMargin = 0.02;
constexpr ActionId FireAction = 0x58DE09CF;

// Cycle weapons: the action on R2, a turret's secondary weapon (2.3).
constexpr ActionId SeatSecondary = 0x2C4380C4;
// The actions whose buttons a vehicle driver's handler watches (2.3): both triggers (Cycle weapons and
// Cycle equipment) and the left stick's horizontal (Strafe left and right).
constexpr ActionId DriveActions[] = {0x2C4380C4, 0xCB535315, 0x44533986, 0xF3468EB5};
// The channels of L1, L2, R1 and R2, which work the HUD's tactical menu while it is up (2.3).
constexpr uint32_t ShoulderChannels = 0xF00;

// The engine's portable event flags and the game's published event bits (2.2).
constexpr std::pair<uint32_t, uint32_t> EventBits[] = {
    {ControlChange, 0x0001}, {ControlDown, 0x0002}, {ControlUp, 0x0004}, {ControlRepeat, 0x0008},
    {ControlTap, 0x0010}, {ControlDoubleTap, 0x0020}, {ControlSingleTap, 0x0040}, {ControlPress, 0x0080},
    {ControlRelease, 0x0100}, {ControlTapDown, 0x0200}, {ControlTapPress, 0x0400}, {ControlTapRelease, 0x0800},
    {ControlWhileDown, 0x1000}, {ControlWhilePressed, 0x2000}};

uint32_t game_event_bits(uint32_t events) {
    uint32_t bits = 0;
    for (auto [engine, game] : EventBits)
        if (events & engine) {
            bits |= game;
            events &= ~engine;
        }
    if (events) throw std::runtime_error("engine reported an event the game cannot represent");
    return bits;
}

// A register holding a 32-bit guest address; anything wider is no address (0).
uint32_t address(uint64_t value) { return value <= 0xFFFFFFFFull ? uint32_t(value) : 0; }

uint64_t now_ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

// The largest magnitude of a consumer's value the mouse adds to (radians or radians per frame); a
// real angle or rate is far smaller, so anything beyond it is not one.
constexpr double MaxLookBase = 1.0e6;

// A sum that must stay a finite single-precision angle; the result is rounded to single precision.
double single_sum(double base, double delta) {
    const double sum = base + delta;
    if (!std::isfinite(sum) || std::abs(sum) > std::numeric_limits<float>::max())
        throw std::runtime_error("mouse look left the single-precision range");
    return double(float(sum));
}

// Seconds from a tuning record as whole nanoseconds.
uint64_t duration_ns(float seconds) {
    const double ns = std::nearbyint(double(seconds) * 1e9);
    if (!std::isfinite(ns) || ns < 0 || ns >= 18446744073709551616.0) throw std::runtime_error("invalid tuning duration");
    return uint64_t(ns);
}

// The game's value curves (2.2), in single precision; v is already in [0, 1].
float value_curve(uint32_t kind, float v) {
    switch (kind) {
    case 0: return v;
    case 1: return v * v;
    case 2: return v >= 1.0f ? 1.0f : 0.0f;
    case 3: return v >= 0.5f ? 1.0f : 0.0f;
    case 4: return v != 0.0f ? 1.0f : 0.0f;
    default: throw std::runtime_error("unsupported native value curve");
    }
}

// The catalog entry of an action the game can watch. Host actions (Push to talk) are MAG's own:
// never mapped to a channel, required by a contract or answered to the game.
const MagGameControlsAction* game_action(ActionId action) {
    const auto* entry = mag_game_controls_action(action);
    return entry && !entry->host ? entry : nullptr;
}
bool host_action(ActionId action) {
    const auto* entry = mag_game_controls_action(action);
    return entry && entry->host;
}

bool system_action(ActionId action) {
    const auto* entry = game_action(action);
    return entry && entry->system_channel >= 0;
}
// Situational actions are recognized by their own token only (7.3) and never required (7.4).
bool optional_action(ActionId action) {
    const auto* entry = game_action(action);
    return entry && entry->optional;
}

bool contains(const std::vector<uint32_t>& values, uint32_t value) {
    return std::find(values.begin(), values.end(), value) != values.end();
}

// Handler lifecycle bookkeeping (6.6). Only data; the adapter applies its consequences.
struct Lifecycle {
    static constexpr size_t MaxHandlers = 4096, MaxScopes = 16;
    struct Pending {
        uint64_t lifetime{};
        bool ready{};
    };
    struct Construction {
        uint32_t handler, priority, slot;
        uint64_t lifetime;
        bool tracked;
    };
    struct Addition {
        uint32_t handler, manager;
        uint64_t lifetime;
    };
    struct Refresh {
        uint32_t handler;
        std::optional<Pending> pending;
    };
    std::set<uint32_t> tombstoned, needs_init;
    std::map<uint32_t, uint64_t> lifetimes;
    std::map<uint32_t, Pending> additions;
    std::vector<Construction> constructions;
    std::vector<Addition> adds;
    std::vector<Refresh> refreshes;
    bool exhausted{};

    uint64_t lifetime(uint32_t handler) const {
        const auto it = lifetimes.find(handler);
        return it == lifetimes.end() ? 0 : it->second;
    }
    bool is_tombstoned(uint32_t handler) const { return tombstoned.count(handler) != 0; }
    // False when a new handler would exceed the counter capacity.
    bool advance(uint32_t handler) {
        if (!lifetimes.count(handler) && lifetimes.size() >= MaxHandlers) return false;
        ++lifetimes[handler];
        return true;
    }
    template <class T>
    static void push(std::vector<T>& stack, T value) {
        if (stack.size() >= MaxScopes) throw std::runtime_error("input lifecycle scope too deep");
        stack.push_back(std::move(value));
    }
    template <class T>
    static std::optional<T> pop(std::vector<T>& stack) {
        if (stack.empty()) return {};
        T value = std::move(stack.back());
        stack.pop_back();
        return value;
    }
};

// Controller buttons fed from the capture layer (8.3): codes 0..31 are buttons, 32 and 33 the
// left and right triggers as digital buttons.
struct ControllerFeed {
    static constexpr unsigned LeftTrigger = 32, RightTrigger = 33;
    using Codes = std::bitset<64>;
    bool seen{};
    uint64_t generation{};
    Codes held, blocked;

    Codes current(const MagInputControllerSample& sample) const {
        Codes codes(sample.buttons);
        const auto trigger = [&](unsigned code, double value) {
            codes[code] = value >= 0.55 || (held[code] && value > 0.45);
        };
        trigger(LeftTrigger, sample.left_trigger);
        trigger(RightTrigger, sample.right_trigger);
        return codes;
    }
};

// The controller button (its SDL code) on a system button's channel: the D-pad, Start and Select.
unsigned native_button(int system_channel) {
    return system_channel == 12 ? 6 : system_channel == 13 ? 4 : 11 + unsigned(system_channel);
}

void push_controller(unsigned code, bool down, uint64_t time) {
    mag_controls_push_event({{InputSource::Controller, code}, down, time, 1});
}

// The owner's watched controls that the profile needs (7.4).
struct Contract {
    uint32_t handler{};
    std::vector<MagGuestControl> controls;
    uint32_t mask{}, look_mask{};
};

// What the adapter last published to one control record.
struct HostCache {
    MagGuestOwner owner;
    uint32_t handler{}, token{}, binding{}, tuning{};
    MagGuestTuple tuple{};
};
struct SystemCache {
    uint32_t handler{}, token{}, binding{}, tuning{};
    MagGuestTuple tuple{};
    bool arrow = false;  // A D-pad direction that holds the HUD's tactical menu open (2.3).
};
// Whether the game considers the control pressed: only then does letting go of it release it.
bool held_tuple(const MagGuestTuple& tuple) {
    const uint32_t phase = mag_guest_tuple_phase(tuple);
    return phase >= 2 && phase <= 5 && mag_guest_tuple_value(tuple) > 0.0f;
}
struct RecognitionEntry {
    uint32_t handler{}, token{}, binding{}, tuning{};
    MagGuestTuple tuple{};
    uint64_t id{};
    bool start_blocked{};
    ActionId action{};  // The action the engine recognizes for this record (7.3 step 4).
};

// Fields of a tuning record (2.2) the recognizer uses.
struct Tuning {
    uint32_t curve{};
    float low{}, high{}, epsilon{}, threshold{};
    ControlRecognitionConfig config;
};

struct AssistEntry {
    uint32_t record{}, actor_handle{};
    bool dirty{};
};
struct AssistScope {
    uint32_t camera{}, record{};
};
constexpr size_t MaxAssistEntries = 32, MaxAssistScopes = 16, MaxRecognitionEntries = 1024;
}  // namespace

struct MagGameControlsAdapter::State {
    MagGameControlsGuest guest;
    uint64_t session;
    void (*capture)(bool);
    void (*mouse_capture)(bool);
    bool look_held_by_menu = false, look_held_seen = false;  // applied state; last observed state
    unsigned look_held_streak = 0;
    // Handler updates (about one per frame) a menu's hold on look must last before the lock follows.
    static constexpr unsigned MenuLookStableUpdates = 3;
    ControlsProfile profile;
    std::mutex pending_mutex;
    std::optional<ControlsProfile> pending;
    const char* status = "waiting for input poll";
    std::string error_status;  // status text of the last error (InvalidState and its reason)
    void (*census_sink)(const char*) = nullptr;
    std::set<std::string> census_seen;
    void (*layout_sink)(std::span<const ActionId, 16>) = nullptr;
    std::optional<std::array<ActionId, 16>> layout_told;
    // The poll in which a UI element last read each button from the player's keys on foot (12.6).
    std::array<uint64_t, 16> element_polls{};
    std::optional<uint32_t> census_app_state;

    // Scopes on the owning thread.
    std::optional<uint64_t> thread;
    unsigned outer{}, poll{}, handler_depth{}, actor_depth{}, yaw_rate{}, sprint_pitch_rate{};
    // 7.4: whether gameplay routes were available at the start of the current handler update.
    std::optional<bool> update_gameplay_available;
    bool yaw_rate_observed{}, sprint_pitch_observed{};

    // Poll, sample and frame.
    uint64_t poll_number{}, tick{}, attached_tick{}, seen_generation{};
    bool capture_poll_open{}, poll_sealed{}, sealed{};
    bool keyboard_pad_live{};  // 8.2: the keyboard pad serves the menus this poll
    std::optional<InputFrameKey> sample_key;
    std::optional<HostInputFrame> frame;

    // Owners, routes and the channel contract.
    std::optional<MagGuestOwner> owner, handler_owner, actor_owner;
    std::optional<Contract> contract;
    bool gameplay_eligible{}, mouse_eligible{};
    // 7.5: the mouse drives the right stick this poll, and the deflection it gives (x right, y up).
    bool stick_look{};
    double stick_x{}, stick_y{}, stick_interval{};
    MouseLookDelta stick_motion{};
    // 7.5, retail 2.12. Per axis (x right, y up), the stick-seconds still owed to
    // the seat, the direction the mouse last moved, and this poll's deflection; and the press
    // threshold its look controls last showed.
    struct WeaponAxis {
        double owed{}, deflection{};
        int direction{};
    };
    WeaponAxis weapon_x, weapon_y;
    float weapon_threshold{};
    // Retail v1.0. A target belongs to one gun across consecutive mouse-owned updates.
    struct GunAim {
        MagGunIdentity identity;
        uint32_t state{};
        uint8_t state_id{};
        uint64_t poll{}, gap_ns{};
        MouseLookDelta pending{};
        mag_gun::Target target;
        mag_gun::Stick stick;
        mag_gun::AxisFeedback yaw, pitch;
        mag_gun::PitchDirection direction;
        double older_y{}, interval{};

        // Hold for just one missing sample. Neither a disabled axis nor a pitch
        // contradiction can be confirmed by readings on opposite sides of a gap.
        void hold(MouseLookDelta motion, uint64_t now, double dt) {
            gap_ns = now;
            pending = motion;
            older_y = stick.y;
            interval = dt;
            yaw.missed = pitch.missed = direction.contradicted = false;
            if (!motion.yaw && target.yaw.time_left(now) <= 0) stick.x = 0;
            if (!motion.pitch && target.pitch.time_left(now) <= 0) stick.y = 0;
        }

        bool update(MagGun gun, MouseLookDelta motion, uint64_t now, double dt) {
            yaw.observe(gun.yaw, stick.x, target.yaw);
            pitch.observe(gun.pitch, stick.y, target.pitch);
            const bool corrected = direction.check(gun, pitch.delayed ? older_y : stick.y);
            gun.inverted = direction.observed.value_or(gun.inverted);
            yaw.predict(gun.yaw, -stick.x, interval);
            pitch.predict(gun.pitch, gun.inverted ? stick.y : -stick.y, interval);
            older_y = stick.y;
            interval = dt;
            if (gap_ns) {
                target.move(gun, pending.yaw, pending.pitch, gap_ns);
                gap_ns = 0;
            }
            const auto wanted = target.move(gun, motion.yaw, motion.pitch, now);
            stick = mag_gun::steer(gun, wanted, dt, target.time_left(now));
            return corrected;
        }
    } aim;
#if defined(MAG_RETAIL_V212) && defined(MAG_GUN_MARKER_PROVIDER)
    const std::optional<bool> marker_override = mag_gun_marker_override();
    std::unique_ptr<mag_gun::GunMarker> marker;

    void configure_marker() {
        const bool wanted = marker_override.value_or(profile.mouse.gun_aim_marker);
        if (wanted == bool(marker)) return;
        if (wanted) {
            marker = std::make_unique<mag_gun::GunMarker>();
            mag_picture_marker_set_provider(present_marker, marker.get());
        } else {
            // Unregister waits out the presenting thread before freeing its snapshot.
            mag_picture_marker_set_provider(nullptr, nullptr);
            marker.reset();
        }
    }

    static bool present_marker(void* user, MagPictureMarker* out) noexcept {
        uint64_t now = now_ns();
#ifdef MAG_GAME_CONTROLS_TEST_POLL_TIME
        if (test_poll_ns) now = test_poll_ns;
#endif
        return static_cast<mag_gun::GunMarker*>(user)->present(*out, now);
    }

    void update_marker(uint32_t handler, uint32_t pad) {
        if (!stick_look || !frame->mouse_captured || frame->policy.look_owner != LookOwner::Mouse ||
            !weapon_handlers.count(GunHandler) || !contains(registered_routes, GunHandler)) {
            marker->clear();
            return;
        }
        if (handler != GunHandler) return;
        const auto consumed = guest.reads().u32(uint64_t(pad) + PadConsumed);
        if (!consumed || (*consumed & contract->look_mask & ~seat_consumed) ||
            guest.reads().u32(owner->state) != GunSeatVtable) {
            marker->clear();
            return;
        }
        if (marker->update(guest, *owner, *frame, profile.mouse, poll_number, seal_ns, gun_interval, look_trace.on))
            report_inversion();
        // Never pay a marker move a second time if the next flip fails.
        if (marker->poll() == poll_number) weapon_x = weapon_y = WeaponAxis{};
    }
#endif
    void clear_marker() {
#if defined(MAG_RETAIL_V212) && defined(MAG_GUN_MARKER_PROVIDER)
        if (marker) marker->clear();
#endif
    }

    bool gun_fallback_logged{}, gun_inversion_logged{};
    double gun_interval{};
    uint64_t seal_ns{}, previous_seal_ns{};
    std::optional<InputContext> last_context;
    std::vector<uint32_t> system_routes;
    // 7.2: handlers registered with the input manager other than the player's, and of those the seat
    // handlers of this poll (watching every look channel: a mounted weapon's, a vehicle seat's), the
    // channels seat handlers consumed in this poll, and the open seat handler update.
    std::vector<uint32_t> registered_routes;
    std::set<uint32_t> seat_handlers, drive_handlers, weapon_handlers;
    uint64_t seat_poll{};
    uint32_t seat_consumed{};
    struct SeatScope {
        uint32_t pad{}, before{};
    };
    std::optional<SeatScope> seat_scope;
    std::optional<std::vector<uint32_t>> gameplay_routes;
    std::map<uint32_t, ActionId> channel_actions;

    // Recognition.
    uint32_t recognition_handler{}, current_control{};
    uint64_t next_control_id{};
    std::map<uint32_t, RecognitionEntry> entries;
    std::map<uint32_t, HostCache> host_caches;
    std::map<uint32_t, SystemCache> system_caches;
    // Controls the adapter itself set to neutral, which looks like a new control, until they are next
    // read (at the latest in the next whole poll).
    std::map<uint32_t, SystemCache> given_back;
    std::map<ActionId, ControlOffer> gameplay_receipts, system_receipts;
    // The last press of each action the player's handler, a system button's control or a UI element has read,
    // and the poll that first read it.
    std::map<ActionId, std::pair<uint64_t, uint64_t>> read_presses;
    // What the UI element being updated watches with no menu up: the HUD's tactical menu (2.3), or neither.
    enum class Tactical { None, Closed, Open };
    std::optional<Tactical> tactical;  // Read once per handler update, when first needed.

    MagGameControlsMouseAim latch;
    std::optional<MagMouseAimIdentity> latch_identity;
    bool wake_positive = false;  // sign of the last wake input (7.5); the first one is positive

    // Opt-in diagnostics (MAG_GAME_CONTROLS_TRACE=1): about once a second, how far mouse look got
    // through this adapter, so a camera that does not turn can be traced to the step that stopped it.
    struct LookTrace {
        bool on = [] { const char* v = std::getenv("MAG_GAME_CONTROLS_TRACE"); return v && *v && std::strcmp(v, "0"); }();
        std::chrono::steady_clock::time_point next{};
        unsigned routes{}, eligible{}, look_held{}, held_by_menu{}, mouse_eligible{}, motion_frames{}, prepares{},
            prepare_motion{}, latched{}, consumer_seams{}, consumed{}, unusable{}, capture_on{}, capture_off{}, stick{}, seated{};
        double dx{}, dy{};
        // Per seat handler: what its own look controls were given (2.3, 7.5), so a seat that turns
        // too little can be told apart from one that is not given the stick. Stick-seconds are the
        // deflection summed over the poll intervals, independent of the gun's response.
        struct SeatLook {
            unsigned reads{}, native{}, mouse{}, other{}, down{}, under{};
            double mouse_s{}, other_s{}, peak{};
            Tuning tuning{};
        };
        std::map<uint32_t, SeatLook> seats;
        std::optional<MagGun> gun;
        // The local player's camera at the aim-assist seams (7.6): how often each was asked and denied,
        // and what the game's assist update left in the record: a friction or an adhesion target, and
        // the lowest friction scale (1 is none).
        struct Assist {
            unsigned switches{}, eligibility{}, eligibility_denied{}, adhesion{}, adhesion_denied{}, friction{}, friction_denied{},
                updates{}, clean{}, friction_targets{}, adhesion_targets{};
            float scale_min = 1.0f;
        } assist;
    } look_trace;
    uint64_t last_gun_trace{};
    bool assist_was_allowed = true;  // for the trace's count of policy switches
    void trace_look() {
        auto& t = look_trace;
        if (!t.on) return;
        const auto now = std::chrono::steady_clock::now();
        if (now < t.next) return;
        if (t.routes)
            std::fprintf(stderr,
                         "[game-controls] trace look: routes=%u gameplay=%u look_held=%u held_by_menu=%u mouse_eligible=%u "
                         "motion_frames=%u (dx %.0f dy %.0f) prepared=%u with_motion=%u latched=%u consumer_seams=%u consumed=%u "
                         "unusable=%u mouse lock requests on/off=%u/%u stick_look=%u seated=%u\n",
                         t.routes, t.eligible, t.look_held, t.held_by_menu, t.mouse_eligible, t.motion_frames, t.dx, t.dy,
                         t.prepares, t.prepare_motion, t.latched, t.consumer_seams, t.consumed, t.unusable, t.capture_on,
                         t.capture_off, t.stick, t.seated);
        for (const auto& [handler, seat] : t.seats) {
            uint32_t channels = 0;
            if (const auto controls = guest.watched_controls(handler))
                for (const auto& control : *controls) channels |= 1u << control.channel;
            std::fprintf(stderr,
                         "[game-controls] trace seat look: handler=%08X channels=%08X native=%u reads=%u mouse=%u (%.3f stick-s) "
                         "other=%u (%.3f stick-s) peak=%.2f down=%u below_threshold=%u tuning curve=%u low=%.3f "
                         "high=%.3f threshold=%.3f\n",
                         handler, channels, seat.native, seat.reads, seat.mouse, seat.mouse_s, seat.other, seat.other_s, seat.peak,
                         seat.down, seat.under, seat.tuning.curve, seat.tuning.low, seat.tuning.high,
                         seat.tuning.threshold);
        }
        if (t.routes) {
            const auto policy = mag_controls_current_policy();
            const auto& a = t.assist;
            std::fprintf(stderr,
                         "[game-controls] trace assist: policy=%s mode=%s device=%s look=%s stick_waiting=%u kbm_used=%u switches=%u eligibility denied=%u/%u adhesion denied=%u/%u "
                         "friction neutral=%u/%u updates=%u clean=%u friction_target=%u adhesion_target=%u scale_min=%.2f\n",
                         mag_controls_assist_allowed(policy) ? "allowed" : "denied",
                         policy.mode == InputMode::Auto ? "auto" : policy.mode == InputMode::KBM ? "kbm" : "controller",
                         policy.kbm_in_use ? "kbm" : "controller", policy.look_owner == LookOwner::Mouse ? "mouse" : "stick",
                         unsigned(policy.stick_takeover), unsigned(policy.kbm_used_this_process), a.switches, a.eligibility_denied, a.eligibility, a.adhesion_denied, a.adhesion,
                         a.friction_denied, a.friction, a.updates, a.clean, a.friction_targets, a.adhesion_targets, a.scale_min);
        }
        const bool on = t.on;
        t = LookTrace{};
        t.on = on;
        t.next = now + std::chrono::seconds(1);
    }
    std::map<uint32_t, AssistEntry> assist;
    std::vector<std::optional<AssistScope>> cleanup_scopes;
    Lifecycle lifecycle;
    ControllerFeed controller;

    State(MagGameControlsMemory memory, uint64_t session, const ControlsProfile& profile, void (*capture)(bool),
          void (*mouse_capture)(bool))
        : guest(memory), session(session), capture(capture), mouse_capture(mouse_capture), profile(profile), latch(session) {}

    // ---- Shared helpers ----------------------------------------------------------------------

    bool frame_valid() const {
        return frame && sample_key && mag_controls_frame_valid(*sample_key, frame->capture_generation);
    }
    bool mouse_motion() const { return frame && (frame->mouse_dx != 0 || frame->mouse_dy != 0); }
    bool owner_handler(uint32_t handler) const { return owner && owner->handler == handler; }
    bool removal_known_clear(uint32_t handler) const { return guest.removal_pending(handler) == std::optional<bool>(false); }
    bool registered_once(uint32_t handler) const { return guest.registration_count(handler) == std::optional<unsigned>(1); }
    void clear_receipts() {
        gameplay_receipts.clear();
        system_receipts.clear();
    }
    void latch_cancel() {
        latch.cancel();
        latch_identity.reset();
    }
    void register_shared_native_actions() {
        std::vector<ActionId> shared;
        for (const auto& action : mag_game_controls_actions())
            if (action.system_channel >= 0) shared.push_back(action.id);
        mag_controls_set_shared_native_actions(shared);
    }

    // The 16 bytes at a control record still hold what the adapter wrote, under the same token,
    // binding and tuning.
    bool control_unchanged(uint32_t record, uint32_t token, uint32_t binding, uint32_t tuning, const MagGuestTuple& tuple) const {
        auto r = guest.reads();
        MagGuestTuple current;
        return r.u32(record) == std::optional<uint32_t>(token) && r.u32(uint64_t(record) + RecordBinding) == std::optional<uint32_t>(binding) &&
               r.u32(uint64_t(record) + RecordTuning) == std::optional<uint32_t>(tuning) &&
               r.bytes(uint64_t(record) + RecordTuple, current.data(), current.size()) && current == tuple;
    }
    bool write_neutral(uint32_t record) const {
        const auto neutral = mag_guest_neutral_tuple();
        return guest.reads().write_bytes(uint64_t(record) + RecordTuple, neutral.data(), neutral.size());
    }

    // 6.4: give back every gameplay control the adapter still holds, then forget them all.
    void reset_host_caches() {
        const auto caches = std::exchange(host_caches, {});
        for (const auto& [record, cache] : caches)
            if (guest.owner_matches(cache.owner) && control_unchanged(record, cache.token, cache.binding, cache.tuning, cache.tuple))
                write_neutral(record);
    }
    // 6.5: the same for system buttons, optionally for one handler or without writing.
    void reset_system_caches(std::optional<uint32_t> only = {}, bool discard = false) {
        for (auto it = system_caches.begin(); it != system_caches.end();) {
            const auto& [record, cache] = *it;
            if (only && cache.handler != *only) {
                ++it;
                continue;
            }
            const uint32_t phase = mag_guest_tuple_phase(cache.tuple);
            if (!discard && system_control_unchanged(record, cache)) {
                // Only a release closes the tactical menu, and a neutral control has none to give. A held arrow
                // stays as it is: whoever reads it next, the adapter (7.3 step 8) or the game, releases it.
                if (cache.arrow && held_tuple(cache.tuple)) given_back[record] = cache;
                // One still waiting for a release goes on waiting.
                else if (write_neutral(record) && phase != 6 && phase != 7) given_back[record] = cache;
            }
            it = system_caches.erase(it);
        }
    }
    bool system_control_unchanged(uint32_t record, const SystemCache& cache) const {
        if (!guest.base_update(cache.handler)) return false;
        const auto controls = guest.watched_controls(cache.handler);
        if (!controls) return false;
        const bool listed = std::any_of(controls->begin(), controls->end(), [&](const MagGuestControl& c) {
            return c.record == record && c.token == cache.token && c.binding == cache.binding;
        });
        return listed && control_unchanged(record, cache.token, cache.binding, cache.tuning, cache.tuple);
    }

    void reset_weapon_stick() {
        clear_marker();
        weapon_x = weapon_y = WeaponAxis{};
        weapon_threshold = 0;
        aim = {};
    }

    // 6.2.
    void cancel(const char* reason) {
        status = reason;
        reset_system_caches();
        reset_host_caches();
        last_context.reset();
        latch_cancel();
        actor_owner.reset();
        handler_owner.reset();
        frame.reset();
        contract.reset();
        gameplay_eligible = mouse_eligible = stick_look = false;
        reset_weapon_stick();
        clear_receipts();
        // Releasing engine input discards the sealed sample; it cannot be attached in this poll.
        sealed = false;
        mag_controls_set_supported_context(false);
        mag_controls_release_input(InputResetReason::Context);
        if (mouse_capture) mouse_capture(false);
        if (capture) capture(false);
    }
    // Cancel from an error path; never throws, and always records the reason.
    void cancel_quietly(const char* reason) noexcept {
        try {
            cancel(reason);
        } catch (...) {
            status = reason;
        }
    }

    // 6.3.
    void retire() {
        if (sample_key && !frame_valid()) {
            reset_host_caches();
            clear_receipts();
        }
        latch_cancel();
        stick_look = false;
        frame.reset();
        contract.reset();
        if (sample_key) mag_controls_retire_frame(*sample_key);
        sample_key.reset();
        sealed = false;
    }

    // Section 7: a changed capture generation means the engine let go of held input.
    void check_capture_generation() {
        const uint64_t generation = mag_controls_current_generation();
        if (generation == seen_generation) return;
        seen_generation = generation;
        reset_weapon_stick();
        reset_system_caches();
        reset_host_caches();
        clear_receipts();
        latch_cancel();
    }

    // ---- Handler lifecycle (6.6) -------------------------------------------------------------

    bool tracked(uint32_t handler) const { return owner_handler(handler) || lifecycle.is_tombstoned(handler); }

    void revoke(uint32_t handler, bool reconstruction) {
        if (handler == GunHandler) clear_marker();
        reset_system_caches(handler, reconstruction);
        mag_controls_forget_consumer(handler);
        std::erase_if(entries, [&](const auto& entry) { return entry.second.handler == handler; });
        if (recognition_handler == handler) recognition_handler = 0;
        if (!tracked(handler) || lifecycle.exhausted) return;
        if (owner_handler(handler)) {
            // A reconstructed handler's old control records may already be gone: never write them.
            if (reconstruction) host_caches.clear();
            cancel(reconstruction ? "owned input handler reconstructed" : "owned input handler removed");
        } else {
            std::erase_if(host_caches, [&](const auto& cache) { return cache.second.handler == handler; });
        }
        lifecycle.tombstoned.insert(handler);
        lifecycle.additions.erase(handler);
        if (!lifecycle.advance(handler)) {
            lifecycle.exhausted = true;
            cancel("input lifecycle capacity exhausted");
            return;
        }
        if (reconstruction) lifecycle.needs_init.insert(handler);
    }

    void lifecycle_event(Hook event, const MagGameControlsCpu& cpu) {
        const auto r3 = address(cpu.gpr[3]), r4 = address(cpu.gpr[4]), r5 = address(cpu.gpr[5]);
        switch (event) {
        case Hook::HandlerRemove: if (mag_guest_pointer_like(r4)) revoke(r4, false); break;
        case Hook::HandlerDestroy: if (mag_guest_pointer_like(r3)) revoke(r3, false); break;
        case Hook::HandlerConstruct: construct_enter(r3, r4, r5); break;
        case Hook::HandlerConstructed: construct_exit(); break;
        case Hook::HandlerAdd: add_enter(r3, r4); break;
        case Hook::HandlerAdded: add_exit(r3); break;
        case Hook::HandlerRefresh: refresh_enter(r3); break;
        case Hook::HandlerRefreshed: refresh_exit(); break;
        default: break;
        }
    }
    void construct_enter(uint32_t handler, uint32_t priority, uint32_t slot) {
        if (mag_guest_pointer_like(handler) && tracked(handler)) revoke(handler, true);
        Lifecycle::push(lifecycle.constructions,
                        {handler, priority, slot, lifecycle.lifetime(handler), tracked(handler)});
    }
    void construct_exit() {
        const auto scope = Lifecycle::pop(lifecycle.constructions);
        if (scope && scope->tracked && lifecycle.lifetime(scope->handler) == scope->lifetime &&
            guest.freshly_constructed(scope->handler, scope->priority, scope->slot))
            lifecycle.needs_init.erase(scope->handler);
    }
    void add_enter(uint32_t manager, uint32_t handler) {
        const uint64_t lifetime = lifecycle.lifetime(handler);
        Lifecycle::push(lifecycle.adds, {handler, manager, lifetime});
        if (!lifecycle.exhausted && lifecycle.is_tombstoned(handler) && !lifecycle.needs_init.count(handler) &&
            manager == InputManager && guest.registration_count(handler) == std::optional<unsigned>(0) &&
            removal_known_clear(handler))
            lifecycle.additions[handler] = {lifetime, false};
    }
    void add_exit(uint32_t added) {
        const auto scope = Lifecycle::pop(lifecycle.adds);
        if (!scope) return;
        const auto it = lifecycle.additions.find(scope->handler);
        if (it == lifecycle.additions.end() || it->second.lifetime != scope->lifetime) return;
        if (added == scope->handler && registered_once(scope->handler) && removal_known_clear(scope->handler))
            it->second.ready = true;
        else
            lifecycle.additions.erase(it);
    }
    void refresh_enter(uint32_t handler) {
        const auto it = lifecycle.additions.find(handler);
        const bool found = it != lifecycle.additions.end();
        // A refresh inside the open addition of the same handler (retail 2.12 refreshes before its add
        // returns; v1.0 only after) proves that addition here once the handler is listed.
        if (found && !it->second.ready && !lifecycle.adds.empty()) {
            const auto& add = lifecycle.adds.back();
            if (add.handler == handler && add.manager == InputManager && add.lifetime == it->second.lifetime &&
                registered_once(handler) && removal_known_clear(handler))
                it->second.ready = true;
        }
        if (owner_handler(handler) && !lifecycle.is_tombstoned(handler) && !(found && it->second.ready)) cancel(MapChanged);
        Lifecycle::push(lifecycle.refreshes,
                        {handler, found ? std::optional<Lifecycle::Pending>(it->second) : std::nullopt});
    }
    void refresh_exit() {
        const auto scope = Lifecycle::pop(lifecycle.refreshes);
        if (!scope) return;
        const uint32_t handler = scope->handler;
        const auto it = lifecycle.additions.find(handler);
        if (scope->pending && scope->pending->ready && it != lifecycle.additions.end() && it->second.ready &&
            it->second.lifetime == scope->pending->lifetime && registered_once(handler) && removal_known_clear(handler))
            lifecycle.tombstoned.erase(handler);
        lifecycle.additions.erase(handler);
    }

    // ---- Update tick and poll (7.1, 8.2, 8.3) ------------------------------------------------

    void install_pending_profile() {
        std::optional<ControlsProfile> next;
        {
            std::lock_guard lock(pending_mutex);
            next.swap(pending);
        }
        if (!next) return;
        retire();
        cancel("controls profile changed; release held controls");
        forget_recognition_consumers();
        entries.clear();
        profile = std::move(*next);
#if defined(MAG_RETAIL_V212) && defined(MAG_GUN_MARKER_PROVIDER)
        configure_marker();
#endif
        mag_controls_configure(profile);
        register_shared_native_actions();
        controller = {};
    }
    void forget_recognition_consumers() {
        std::set<uint32_t> consumers(system_routes.begin(), system_routes.end());
        for (const auto& [record, entry] : entries) consumers.insert(entry.handler);
        for (const auto& [record, cache] : system_caches) consumers.insert(cache.handler);
        if (gameplay_routes) consumers.insert(gameplay_routes->begin(), gameplay_routes->end());
        if (owner) consumers.insert(owner->handler);
        for (uint32_t consumer : consumers) mag_controls_forget_consumer(consumer);
    }

    void outer_enter() {
        if (outer++) return;
        install_pending_profile();
        check_capture_generation();
        ++tick;
        retire();
        status = "waiting for input poll";
    }
    void outer_exit() {
        if (!outer || --outer) return;
        abort_capture_poll();
        retire();
        handler_owner.reset();
        actor_owner.reset();
    }
    void abort_capture_poll() {
        if (!capture_poll_open) return;
        capture_poll_open = false;
        mag_input_capture_poll_abort(poll_number);
    }

    void poll_enter() {
        if (++poll != 1) return;
        census_app_state_change();
        update_keyboard_ownership();
        retire();
        poll_number = ++poll_counter;
        poll_sealed = false;
        seat_consumed = 0;
        if (!mag_input_capture_poll_begin(poll_number)) throw std::runtime_error("capture layer refused the input poll");
        capture_poll_open = true;
        tell_element_buttons();
    }
    // A button counts for a few polls after its last read, so one missed update doesn't change the picture.
    void tell_element_buttons() {
        constexpr uint64_t ElementPolls = 8;
        uint32_t channels = 0;
        for (size_t channel = 0; channel < element_polls.size(); ++channel)
            if (element_polls[channel] && poll_number - element_polls[channel] <= ElementPolls) channels |= 1u << channel;
        mag_input_capture_set_element_buttons(channels);
    }
    // 8.2: the replacement owns the keyboard only while the local handler is validly registered,
    // and mutes the legacy keyboard pad only while this poll would attach on foot: in an in-match
    // menu it routes the system buttons alone, so the pad keeps the menu's other buttons.
    void update_keyboard_ownership() {
        bool owned = false, on_foot = false;
        keyboard_pad_live = false;
        try {
            if (const auto local = guest.local_owner()) {
                owned = !lifecycle.exhausted && !lifecycle.is_tombstoned(local->handler) &&
                        removal_known_clear(local->handler) && guest.system_routes().has_value();
                on_foot = owned && local->enabled && !local->pre_spawn && guest.gameplay_routes().has_value() &&
                          build_contract(*local);
            }
        } catch (...) {
            mag_input_capture_set_keyboard_pad_live(0);
            mag_input_capture_set_keyboard_owner(0);
            throw;
        }
        // A menu that holds look on foot (the in-match pause menu, the loadout screen) is served
        // by the pad as well.
        keyboard_pad_live = owned && (!on_foot || look_held_by_menu);
        mag_input_capture_set_keyboard_pad_live(keyboard_pad_live);
        mag_input_capture_set_keyboard_owner(owned);
    }
    void sample_seal() {
        if (!poll || poll_sealed) return;
        poll_sealed = true;
        mag_controls_clear_controller_sample();
        MagInputControllerSample sample{};
        const bool complete = capture_poll_open && mag_input_capture_poll_complete(poll_number, &sample);
        capture_poll_open = false;
        if (complete) feed_controller(sample);
        previous_seal_ns = seal_ns;
        seal_ns = now_ns();
#ifdef MAG_GAME_CONTROLS_TEST_POLL_TIME
        if (test_poll_ns) seal_ns = test_poll_ns;
#endif
        const InputFrameKey key{session, poll_number, 0};
        mag_controls_seal_sample(key);
        sample_key = key;
        sealed = true;
    }
    // 8.3. An incomplete sample (not called) neither releases nor connects.
    void feed_controller(const MagInputControllerSample& sample) {
        mag_controls_set_controller_connection(sample.connected != 0);
        if (!sample.connected) {
            if (controller.seen) mag_controls_release_source(InputSource::Controller);
            controller = {};
            return;
        }
        mag_controls_capture_controller_axes({sample.move_x, sample.move_y, sample.look_x, sample.look_y,
                                              sample.left_trigger, sample.right_trigger});
        const auto held = controller.current(sample);
        // The prompts' device (12.2). Without a player every poll ends in a new generation, and the tracking
        // below then reports no press at all, so a press is told from the last sample alone. In a
        // controller's first sample whatever is down was held since it was connected, unless the backend had
        // already read it at rest: then it took its port because it was used, by a button or a stick (8.3).
        mag_controls_note_controller({sample.move_x, sample.move_y, sample.look_x, sample.look_y,
                                      sample.left_trigger, sample.right_trigger},
                                     controller.seen ? (held & ~controller.held).any() : sample.rested != 0);
        const uint64_t time = now_ns();
        if (!controller.seen || mag_controls_current_generation() != controller.generation) {
            // A new device lifetime: release what was tracked and require every held code to be
            // released before it counts.
            for (unsigned code = 0; code < held.size(); ++code)
                if (controller.held[code]) push_controller(code, false, time);
            controller.blocked = held;
        } else {
            const auto changed = held ^ controller.held;
            for (unsigned code = 0; code < held.size(); ++code) {
                if (!changed[code]) continue;
                if (held[code] && controller.blocked[code]) continue;
                if (!held[code]) controller.blocked[code] = false;
                push_controller(code, held[code], time);
            }
        }
        controller.held = held;
        controller.seen = true;
        controller.generation = mag_controls_current_generation();
    }
    void poll_exit() {
        if (!poll) return;
        if (poll == 1) {
            if (frame_valid()) given_back.clear();
            observe(system_receipts);
            spend_unread_presses();
        }
        if (--poll) return;
#if defined(MAG_RETAIL_V212) && defined(MAG_GUN_MARKER_PROVIDER)
        if (marker && marker->poll() != poll_number) marker->clear();
#endif
        abort_capture_poll();
        if (sealed && !frame) cancel("no supported local gameplay handler");
    }
    // 7.3, end of the poll: the engine offers a press until it is observed, so a press that no
    // handler read in its poll would wait and act much later, wherever an action's control is next
    // read (D-pad Left on foot, which nothing watches there, replayed on the respawn bar; X on foot,
    // bleeding out when the player goes down). Every press no recognition kept as a receipt is spent
    // here, as a pad press nobody reads is gone; a press still held stays held. Gameplay receipts
    // are completed at the end of the actor update (7.5).
    void spend_unread_presses() {
        if (!frame_valid()) return;
        for (const auto& action : mag_game_controls_actions()) {
            if (gameplay_receipts.count(action.id)) continue;
            if (const auto offer = mag_controls_offer(*sample_key, action.id)) mag_controls_observe(*sample_key, action.id, *offer);
        }
    }
    void observe(std::map<ActionId, ControlOffer>& receipts) {
        if (frame_valid())
            for (const auto& [action, offer] : receipts) mag_controls_observe(*sample_key, action, offer);
        receipts.clear();
    }

    // ---- Handler update and attachment (7.2, 7.4) --------------------------------------------

    // Diagnostics only: name each new application state (5.4), where the layout can read it.
    void census_app_state_change() noexcept {
        if (!census_sink) return;
        try {
            const auto state = guest.app_state();
            if (!state || state == census_app_state) return;
            census_app_state = state;
            census_sink(("census app state=" + std::to_string(*state)).c_str());
        } catch (...) {
        }
    }

    // Diagnostics only: describe the handler being updated, once per distinct description.
    void census(uint32_t handler) noexcept {
        if (!census_sink || census_seen.size() >= 2048) return;
        try {
            auto r = guest.reads();
            const char* role = owner_handler(handler) ? "owner"
                : gameplay_routes && contains(*gameplay_routes, handler) ? "gameplay-route"
                : seat_handlers.count(handler) ? "seat"
                : drive_handlers.count(handler) ? "drive"
                : contains(registered_routes, handler) ? "registered"
                : contains(system_routes, handler) ? "system-route" : "other";
            char head[160];
            std::snprintf(head, sizeof head, "census role=%s context=%s enabled=%d state=%u/%08X controls=", role,
                          !frame ? "none" : gameplay_eligible ? "OnFoot" : "Menu",
                          int(r.u8(uint64_t(handler) + HandlerEnabled).value_or(0xFF)), owner ? unsigned(owner->state_id) : 0u,
                          owner ? r.u32(owner->state).value_or(0) : 0u);
            std::string line = head;
            if (const auto controls = guest.watched_controls(handler)) {
                for (const auto& control : *controls) {
                    char item[24];
                    std::snprintf(item, sizeof item, "%08X:%u,", control.token, control.channel);
                    line += item;
                }
            } else {
                line += "unreadable";
            }
            if (census_seen.insert(line).second) census_sink(line.c_str());
        } catch (...) {
        }
    }

    void handler_enter(MagGameControlsCpu& cpu) {
        if (++handler_depth != 1) return;
        update_gameplay_available.reset();
        update_handler(cpu);
        census(address(cpu.gpr[3]));  // as the update leaves it
    }
    void update_handler(MagGameControlsCpu& cpu) {
        recognition_handler = 0;
        seat_scope.reset();
        tactical.reset();
        if (!sample_key || !sealed) return;
        std::vector<uint32_t> registered;
        auto routes = guest.system_routes(&registered);
        if (!routes) {
            cancel("native system input routing contract unavailable");
            return;
        }
        const auto gameplay = guest.gameplay_routes();
        update_gameplay_available = gameplay.has_value();
        if (!frame && !attach(gameplay)) return;
        system_routes = std::move(*routes);
        std::erase_if(registered, [&](uint32_t handler) { return owner_handler(handler); });
        registered_routes = std::move(registered);
        if (!gameplay) revoke_gameplay();
        find_seat_handlers();
        const uint32_t handler = address(cpu.gpr[3]), pad = address(cpu.gpr[4]);
        if constexpr (SteerWeaponSeat) {
            if (!stick_look || frame->policy.look_owner != LookOwner::Mouse || weapon_handlers.empty()) {
                reset_weapon_stick();
                if (look_trace.on && weapon_handlers.count(handler)) {
                    MagGunSkills trace_skills;
                    look_trace.gun = guest.gun(handler, trace_skills);
                }
            } else if (weapon_handlers.count(handler)) {
                update_gun_stick(handler);
            }
        }
#if defined(MAG_RETAIL_V212) && defined(MAG_GUN_MARKER_PROVIDER)
        if (marker) update_marker(handler, pad);
#endif
        // 7.2 step 5: remember what a seat handler's own update consumes.
        if (seat_handlers.count(handler))
            if (const auto before = guest.reads().u32(uint64_t(pad) + PadConsumed)) seat_scope = SeatScope{pad, *before};
        route(handler, pad);
    }
    // Once per poll: the registered handlers that watch every look channel of the player's contract.
    void find_seat_handlers() {
        if (seat_poll == poll_number) return;
        seat_poll = poll_number;
        seat_handlers.clear();
        drive_handlers.clear();
        weapon_handlers.clear();
        // Seats are looked for only outside the soldier's aim states (2.2): on foot the soldier aims.
        if (!contract || !contract->look_mask || !owner || owner->mouse_supported) return;
        // The channels of the driving buttons and of Fire, as the player's handler takes them (7.4).
        uint32_t drive_mask = 0, fire_mask = 0;
        unsigned drive_found = 0;
        for (const auto& [channel, action] : channel_actions) {
            if (std::find(std::begin(DriveActions), std::end(DriveActions), action) != std::end(DriveActions)) {
                drive_mask |= 1u << channel;
                ++drive_found;
            }
            if (action == FireAction) fire_mask |= 1u << channel;
        }
        for (uint32_t handler : registered_routes) {
            const auto controls = guest.watched_controls(handler);
            if (!controls) continue;
            uint32_t channels = 0;
            for (const auto& control : *controls) channels |= 1u << control.channel;
            if ((channels & contract->look_mask) == contract->look_mask) {
                seat_handlers.insert(handler);
                // A seat handler that also watches Fire's button is a weapon seat's (2.3).
                if (channels & fire_mask) weapon_handlers.insert(handler);
            }
            if (drive_found == std::size(DriveActions) && (channels & drive_mask) == drive_mask)
                drive_handlers.insert(handler);
        }
    }
    bool seated() const { return !seat_handlers.empty(); }
    // The HUD's own element on 2.12 (2.4): it watches Start and the D-pad's up, down and right (left for leaders).
    // While the tactical menu is up it also takes L1, R1, L2 and R2, the only buttons that act in it, and once an
    // action prompt was up also Cross and Circle, to swallow them. With anything more (another face button, the
    // sticks), or Cross without those four, it is a menu's, which may stay routed once closed.
    Tactical tactical_menu(uint32_t handler) {
        if (tactical) return *tactical;
        uint32_t channels = 0;
        if (const auto controls = guest.watched_controls(handler))
            for (const auto& control : *controls) channels |= 1u << control.channel;
        constexpr uint32_t Hud = 1u << 0 | 1u << 1 | 1u << 3 | 1u << 12, Cross = 1u << 5;
        constexpr uint32_t Known = Hud | 1u << 2 | Cross | 1u << 7 | ShoulderChannels;
        const bool open = (channels & ShoulderChannels) == ShoulderChannels;
        tactical = (channels & Hud) != Hud || (channels & ~Known) || (!open && (channels & Cross)) ? Tactical::None
                   : open ? Tactical::Open : Tactical::Closed;
        return *tactical;
    }
    // Whether only the mouse wheel can have pressed a D-pad direction: the mouse did, and the wheel is bound to
    // it on foot. A notch zooms the player's scope and is no hold, so it never works the tactical menu.
    bool wheel_press(ActionId action, const ControlOffer& offer) const {
        if (offer.source_mask != 1u << unsigned(InputSource::Mouse)) return false;
        return std::any_of(profile.bindings.begin(), profile.bindings.end(), [&](const auto& b) {
            return b.action == action && b.control.source == InputSource::Mouse && (b.contexts & uint32_t(InputContext::OnFoot)) &&
                   (b.control.code == MouseWheelUp || b.control.code == MouseWheelDown);
        });
    }
    void handler_exit() {
        if (!handler_depth || --handler_depth) return;
        if constexpr (SteerWeaponSeat) {
            if (look_trace.gun) trace_gun();
        }
        if (seat_scope) {
            if (const auto after = guest.reads().u32(uint64_t(seat_scope->pad) + PadConsumed))
                seat_consumed |= *after & ~seat_scope->before;
            seat_scope.reset();
        }
        update_gameplay_available.reset();
        handler_owner.reset();
        recognition_handler = 0;
    }
    void revoke_gameplay() {
        gameplay_eligible = mouse_eligible = stick_look = false;
        gameplay_routes.reset();
        reset_host_caches();
        gameplay_receipts.clear();
        latch_cancel();
    }

    std::optional<Contract> build_contract(const MagGuestOwner& local) const {
        const auto controls = guest.watched_controls(local.handler);
        if (!controls) return {};
        std::set<ActionId> needed;
        for (const auto& binding : profile.bindings)
            if ((binding.contexts & uint32_t(InputContext::OnFoot)) && !system_action(binding.action) &&
                !optional_action(binding.action) && !host_action(binding.action) &&
                (binding.control.source != InputSource::Controller || profile.controller_remap))
                needed.insert(binding.action);
        std::set<uint32_t> tokens;
        std::set<ActionId> bound;
        for (const auto& binding : profile.bindings)
            if (!host_action(binding.action)) bound.insert(binding.action);
        Contract result{local.handler, *controls, 0, 0};
        unsigned looks = 0;
        for (const auto& control : *controls) {
            if (!tokens.insert(control.token).second) return {};
            if (const unsigned bit = mag_game_controls_look_bit(control.token)) {
                looks |= bit;
                result.look_mask |= 1u << control.channel;
                result.mask |= 1u << control.channel;
                continue;
            }
            const ActionId action = mag_game_controls_token_action(control.token);
            if (game_action(action) || bound.count(action)) {
                needed.erase(action);
                result.mask |= 1u << control.channel;
            }
        }
        if (looks != 0xF || !needed.empty() || !result.mask) return {};
        return result;
    }
    // 7.4: the owner's watched list is unchanged and gameplay is still allowed (during a handler
    // update, as read at the start of that update).
    bool contract_current() const {
        if (!contract || !owner) return false;
        const auto controls = guest.watched_controls(contract->handler);
        if (!controls || *controls != contract->controls) return false;
        return update_gameplay_available ? *update_gameplay_available : guest.gameplay_routes().has_value();
    }
    bool map_channels() {
        const auto add = [&](uint32_t channel, ActionId action) {
            const auto [it, inserted] = channel_actions.emplace(channel, action);
            return inserted || it->second == action;
        };
        if (contract)
            for (const auto& control : contract->controls) {
                const bool look = mag_game_controls_look_token(control.token);
                const ActionId action = look ? control.token : mag_game_controls_token_action(control.token);
                if ((look || (game_action(action) && !optional_action(action))) && !add(control.channel, action))
                    return false;
            }
        for (const auto& action : mag_game_controls_actions())
            if (action.system_channel >= 0 && !add(uint32_t(action.system_channel), action.id)) return false;
        return true;
    }

    // 7.5, mouse as the right stick: outside the soldier's aim states the mouse pushes the stick as
    // far as it moves fast. The mouse becomes the look device at once, so the first poll counts.
    void update_stick_look(const MagGuestOwner& local) {
        stick_look = gameplay_eligible && !local.mouse_supported && !look_held_by_menu && profile.mode != InputMode::Controller;
        stick_x = stick_y = 0;
        gun_interval = previous_seal_ns && seal_ns > previous_seal_ns
                           ? double(seal_ns - previous_seal_ns) / 1e9 : FirstStickInterval;
        stick_interval = std::clamp(gun_interval, MinStickInterval, MaxStickInterval);
        const bool motion = stick_look && mouse_motion();
        stick_motion = motion ? mag_controls_mouse_look(frame->mouse_dx, frame->mouse_dy, profile.mouse, AimMode::Hip)
                              : MouseLookDelta{};
        if constexpr (!SteerWeaponSeat) update_weapon_stick(stick_motion, stick_interval);
        if (!motion) return;
        stick_x = std::clamp(stick_motion.yaw / stick_interval / FullStickRate, -1.0, 1.0);
        stick_y = std::clamp(stick_motion.pitch / stick_interval / FullStickRate, -1.0, 1.0);
        mag_controls_accept_mouse(*sample_key);
        frame->policy = mag_controls_current_policy();
    }
    // Only the weapon handler itself can establish that this poll belongs to the local gun.
    void update_gun_stick(uint32_t handler) {
        MagGunIdentity identity;
        MagGunSkills skills;
        const auto gun = guest.gun(handler, skills, &identity);
        const bool same = identity.pointer && identity == aim.identity &&
                          owner->state == aim.state && owner->state_id == aim.state_id;
        if (same && aim.poll == poll_number) return;
        if (!same || aim.poll + 1 != poll_number) aim = {};
        if (!gun) {
            if (aim.poll && !aim.gap_ns) {
                aim.poll = poll_number;
                aim.hold(stick_motion, seal_ns, gun_interval);
                return;
            }
            reset_weapon_stick();
            if (!gun_fallback_logged) {
                gun_fallback_logged = true;
                std::fprintf(stderr, "[game-controls] mounted gun unavailable, using mouse speed for seat look\n");
            }
            return;
        }
        if (look_trace.on) look_trace.gun = gun;
        aim.identity = identity;
        aim.state = owner->state;
        aim.state_id = owner->state_id;
        aim.poll = poll_number;
        const bool corrected = aim.update(*gun, stick_motion, seal_ns, gun_interval);
        if (corrected) report_inversion();
    }
    void report_inversion() {
        if (!gun_inversion_logged) {
            gun_inversion_logged = true;
            std::fprintf(stderr, "[game-controls] mounted gun pitch inversion disagrees with feedback, using observed sign\n");
        }
    }
    // Inspect the final control tuples, including blocks and controller input. At this
    // point the gun angles are still the feedback from the preceding tick.
    void trace_gun() {
        const auto gun = std::exchange(look_trace.gun, std::nullopt);
        if (!gun || last_gun_trace == poll_number) return;
        const auto controls = guest.watched_controls(GunHandler);
        if (!controls) return;
        auto r = guest.reads();
        double x = 0, y = 0;
        for (const auto& control : *controls) {
            const auto mapped = channel_actions.find(control.channel);
            if (mapped == channel_actions.end() || !mag_game_controls_look_token(mapped->second)) continue;
            const auto value = r.f32(uint64_t(control.record) + RecordTuple);
            if (!value) return;
            switch (mag_game_controls_look_bit(mapped->second)) {
            case 1: x -= *value; break;
            case 2: x += *value; break;
            case 4: y += *value; break;
            case 8: y -= *value; break;
            }
        }
        last_gun_trace = poll_number;
        std::fprintf(stderr, "[game-controls] trace seat look: gun poll=%llu push=%.7f,%.7f yaw=%.7f pitch=%.7f "
                     "speed=%.7f,%.7f M=%.7f,%.7f A=%.7f,%.7f dt=%.9f input=%.7f,%.7f invert=%u\n",
                     static_cast<unsigned long long>(poll_number), x, y, gun->yaw.world, gun->pitch.world,
                     gun->yaw.speed, gun->pitch.speed, gun->yaw.top, gun->pitch.top, gun->yaw.ramp, gun->pitch.ramp,
                     gun_interval, gun->yaw.push, gun->pitch.push, unsigned(gun->inverted));
    }

    // 7.5, retail 2.12: the mouse's look is owed to the seat as stick-seconds and
    // paid each poll at up to full stick, so a sweep turns the seat in proportion to its length at
    // the seat's own rate. A payment is never a push below the press threshold: a smaller debt waits
    // until it reaches half a lifted push, and is then paid as one, the difference staying owed.
    void update_weapon_stick(const MouseLookDelta& look, double interval) {
        // The weapon seats found in the previous poll (this poll's are found after attaching).
        if (!stick_look || weapon_handlers.empty()) {
            reset_weapon_stick();
            return;
        }
        const double lift = weapon_threshold > 0 ? std::min(1.0, double(weapon_threshold) + WeaponSeatLiftMargin) : 0.0;
        const auto pay = [&](WeaponAxis& axis, double radians) {
            if (radians != 0) {
                axis.owed = std::clamp(axis.owed + radians * WeaponSeatStickSeconds,
                                       -WeaponSeatMaxCarry, WeaponSeatMaxCarry);
                axis.direction = radians > 0 ? 1 : -1;
            }
            axis.deflection = 0;
            // A small debt against the mouse's last direction is the remainder of a lifted push: it
            // waits for motion that way rather than pushing back.
            if (axis.owed == 0) return;
            if ((axis.owed > 0 ? 1 : -1) != axis.direction && std::abs(axis.owed) <= lift * MaxStickInterval) return;
            double deflection = std::clamp(axis.owed / interval, -1.0, 1.0);
            if (std::abs(deflection) < lift) {
                if (std::abs(axis.owed) <= lift * interval / 2) return;
                deflection = std::copysign(lift, axis.owed);
            }
            axis.owed -= deflection * interval;
            axis.deflection = deflection;
        };
        pay(weapon_x, look.yaw);
        pay(weapon_y, look.pitch);
    }
    // The deflection a look direction reads: turnleft, turnright, aimup, aimdown (look_tokens order).
    static double stick_value(uint32_t look, double x, double y) {
        switch (mag_game_controls_look_bit(look)) {
        case 1: return std::max(0.0, -x);
        case 2: return std::max(0.0, x);
        case 4: return std::max(0.0, y);
        case 8: return std::max(0.0, -y);
        default: return 0.0;
        }
    }
    // Only retail 2.12 lifts small weapon pushes. Other seats always read the mouse's speed.
    double seat_stick_value(uint32_t handler, uint32_t look, const Tuning& tune) {
        if (!weapon_handlers.count(handler)) return stick_value(look, stick_x, stick_y);
        if constexpr (SteerWeaponSeat) {
            if (handler != GunHandler || aim.poll != poll_number) return stick_value(look, stick_x, stick_y);
            return stick_value(look, aim.stick.x, aim.stick.y);
        }
        weapon_threshold = tune.threshold;
#if defined(MAG_RETAIL_V212) && defined(MAG_GUN_MARKER_PROVIDER)
        if (marker && handler == GunHandler && marker->poll() == poll_number) {
            const auto push = marker->stick();
            return stick_value(look, push.x, push.y);
        }
#endif
        const double value = stick_value(look, weapon_x.deflection, weapon_y.deflection);
        return value > 0 && value < tune.threshold
                   ? std::min(1.0, double(tune.threshold) + WeaponSeatLiftMargin)
                   : value;
    }

    // 7.2 step 3: attach the sealed sample for the local owner. False stops the handler update.
    bool attach(const std::optional<std::vector<uint32_t>>& gameplay) {
        const auto local = guest.local_owner();
        if (!local) return false;
        if (lifecycle.exhausted || lifecycle.is_tombstoned(local->handler) || !removal_known_clear(local->handler)) {
            owner = local;
            cancel("input handler awaiting valid registration");
            return false;
        }
        auto built = build_contract(*local);
        if (owner && !mag_guest_same_owner(*owner, *local)) {
            cancel("local input owner changed");
            owner = local;
            return false;
        }
        owner = local;
        gameplay_routes = gameplay;
        contract = std::move(built);
        // Before the first spawn the pre-battle lobby and the first deploy screen are menus: the
        // keyboard pad serves them as it serves every other menu (X Cross, Z Square, Q/E L1/R1...).
        gameplay_eligible = gameplay && contract && local->enabled && !local->pre_spawn;
        channel_actions.clear();
        clear_receipts();
        mouse_eligible = false;
        if (!map_channels()) {
            cancel("ambiguous native action channel");
            return false;
        }
        if (layout_sink && contract) {
            std::array<ActionId, 16> layout{};
            // A system button's picture on foot stands for what the UI's elements do with it: Start opens the
            // pause menu, the D-pad works the tactical menu. Its key is right only where the adapter presses
            // it there (12.6); that the player's own controls respawn on Start and zoom a scope on the
            // D-pad doesn't make it so. Select is the player's own: the command screen.
            constexpr ActionId PadSelect = 0x0A7FD35E;
            // In a seat Aim's key belongs to the seat (step 4 of 7.3) and presses nothing on Aim's own button.
            const ActionId seats_own = seated() ? mag_game_controls_seat_alias(SeatSecondary) : 0;
            const auto pressed = [&](uint32_t channel, ActionId action) {
                if (seats_own && action == seats_own) return false;
                return (mag_input_capture_system_keys(0) >> channel & 1) || mag_game_controls_action(action) == nullptr ||
                       mag_game_controls_action(action)->system_channel < 0 ||
                       (action == PadSelect && std::any_of(contract->controls.begin(), contract->controls.end(),
                                                          [&](const auto& c) { return c.channel == channel; }));
            };
            for (const auto& [channel, action] : channel_actions)
                if (channel < layout.size() && pressed(channel, action)) layout[channel] = action;
            if (layout != layout_told) layout_sink(layout), layout_told = layout;
        }
        mag_controls_set_supported_context(true);
        if (capture && profile.mode != InputMode::Controller) capture(true);
        const auto context = gameplay_eligible ? InputContext::OnFoot : InputContext::Menu;
        const auto neutral = guest.neutral_look(local->handler);
        const uint64_t before = mag_controls_current_generation();
        frame = mag_controls_attach_sample(*sample_key, InputInterpretation{context, neutral});
        // A context change is not a device reset: keep controller tracking across it.
        if (last_context && *last_context != context && controller.generation == before)
            controller.generation = frame->capture_generation;
        last_context = context;
        seen_generation = frame->capture_generation;
        update_stick_look(*local);
        if (!gameplay_eligible) {
            reset_host_caches();
            gameplay_receipts.clear();
        }
        // The same request as each handler update makes (route): attaching happens every poll, and
        // asking for the lock here while a menu holds look would take it back every poll for the
        // handler update to release again, so the lock flapped for as long as the menu stayed.
        if (mouse_capture) mouse_capture(gameplay_eligible && !look_held_by_menu && profile.mode != InputMode::Controller);
        attached_tick = tick;
        status = gameplay_eligible                    ? "on-foot Rust input attached"
                 : !gameplay && guest.round_results() ? "native menu buttons attached; the round's results are up"
                                                      : "native menu buttons attached";
        return true;
    }

    // 7.2 step 5: make the handler a recognition consumer and, for the owner's handler, refresh
    // mouse eligibility from the pad record.
    void route(uint32_t handler, uint32_t pad) {
        if (!owner || !frame_valid()) return;
        // Without UI routes the UI's elements cannot be listed, but the game is updating this one: it is a
        // system route for this update (5.5). The pause menu's opens on Start, so Escape must reach it.
        if (!MAG_GAME_CONTROLS_UI_ROUTES && !contains(system_routes, handler) && guest.base_update(handler))
            system_routes.push_back(handler);
        if (contains(system_routes, handler)) recognition_handler = handler;
        if (!owner_handler(handler)) return;
        const auto current = guest.resolve_owner(handler, true);
        if (!current || !mag_guest_same_owner(*current, *owner)) {
            cancel("native input owner changed");
            return;
        }
        owner = current;
        if (gameplay_eligible) handler_owner = current;
        const auto consumed = guest.reads().u32(uint64_t(pad) + PadConsumed);
        if (!consumed) throw std::runtime_error("pad record unreadable");
        // A menu or other UI that takes the look channels before the player's handler holds the
        // mouse: release the lock (the cursor is free) until look comes back.
        // Look channels a seat handler consumed in its own update are the seat's, not a menu's.
        const bool look_held = contract && (*consumed & contract->look_mask & ~seat_consumed);
        mouse_eligible = gameplay_eligible && current->mouse_supported && contract && !look_held;
        if (look_held) {
            stick_look = false;
            if constexpr (SteerWeaponSeat) reset_weapon_stick();
            else clear_marker();
        }
        // Mouse look stops at once, but the lock follows the menu only once its hold on look has been
        // stable for a few handler updates: menus flicker the look channels while they animate, and
        // each flicker would otherwise release and re-take the lock.
        if (look_held == look_held_seen) {
            if (look_held_streak < MenuLookStableUpdates) ++look_held_streak;
        } else {
            look_held_seen = look_held;
            look_held_streak = 1;
        }
        if (look_held_seen != look_held_by_menu && look_held_streak >= MenuLookStableUpdates) {
            look_held_by_menu = look_held_seen;
            if (gameplay_eligible)
                status = look_held_by_menu ? "on-foot input attached; a menu holds look" : "on-foot Rust input attached";
        }
        const bool capture_mouse = gameplay_eligible && !look_held_by_menu && profile.mode != InputMode::Controller;
        if (mouse_capture) mouse_capture(capture_mouse);
        if (mouse_eligible && mouse_motion()) mag_controls_accept_mouse(*sample_key);
        if (look_trace.on) {
            auto& t = look_trace;
            ++t.routes; t.eligible += gameplay_eligible; t.look_held += look_held; t.held_by_menu += look_held_by_menu;
            t.mouse_eligible += mouse_eligible; t.stick += stick_look; t.seated += seated();
            const bool allowed = mag_controls_assist_allowed(mag_controls_current_policy());
            t.assist.switches += allowed != assist_was_allowed;
            assist_was_allowed = allowed;
            (capture_mouse ? t.capture_on : t.capture_off)++;
            if (mouse_motion()) { ++t.motion_frames; t.dx += frame->mouse_dx; t.dy += frame->mouse_dy; }
            trace_look();
        }
        frame->policy = mag_controls_current_policy();
    }

    // ---- Recognition (7.3) -------------------------------------------------------------------

    Tuning read_tuning(uint32_t tuning) const {
        auto r = guest.reads();
        const uint64_t t = tuning;
        const auto curve = r.u32(t + TuningCurve);
        const auto low = r.f32(t + TuningLow), high = r.f32(t + TuningHigh), epsilon = r.f32(t + TuningEpsilon),
                   threshold = r.f32(t + TuningThreshold);
        const auto press = r.f32(t + TuningPress), gap = r.f32(t + TuningGap), repeat = r.f32(t + TuningRepeat),
                   interval = r.f32(t + TuningInterval), refocus = r.f32(t + TuningRefocus);
        if (!curve || !low || !high || !epsilon || !threshold || !press || !gap || !repeat || !interval || !refocus)
            throw std::runtime_error("tuning record unreadable");
        if (!(*low < *high) || !(*threshold >= 0.0f && *threshold <= 1.0f) || !(*epsilon >= 0.0f))
            throw std::runtime_error("invalid tuning record");
        Tuning result{*curve, *low, *high, *epsilon, *threshold, {}};
        result.config = {duration_ns(*press), duration_ns(*gap), duration_ns(*repeat), duration_ns(*interval),
                         duration_ns(*refocus), double(*threshold), double(*epsilon)};
        return result;
    }
    // The game's own reading of the raw channel value, as a recognizer input in [0, 1].
    static double native_value(const Tuning& tuning, double raw) {
        const float normalized = std::clamp((float(raw) - tuning.low) / (tuning.high - tuning.low), 0.0f, 1.0f);
        return value_curve(tuning.curve, std::isnan(normalized) ? 0.0f : normalized);
    }

    bool recognize(MagGameControlsCpu& cpu) {
        // Step 1.
        const uint32_t handler = address(cpu.gpr[23]);
        if (!recognition_handler || recognition_handler != handler || handler_depth != 1 || !owner || !frame_valid())
            return false;
        if (!guest.owner_matches(*owner)) {
            cancel("native input routing changed");
            return false;
        }
        // Step 2.
        const uint32_t n = address(cpu.gpr[29]);
        if (!n || n > 0xFFFFFFE3 || cpu.gpr[31] != uint64_t(n) + 8 || cpu.gpr[3] != uint64_t(n) + 8) return false;
        auto r = guest.reads();
        const auto token = r.u32(n), binding = r.u32(uint64_t(n) + RecordBinding), tuning = r.u32(uint64_t(n) + RecordTuning);
        if (!token || !binding || !tuning || !*binding || *binding > 0xFFFFFFF3 || !*tuning || *tuning > 0xFFFFFFD7) return false;
        const auto channel = r.u32(uint64_t(*binding) + 8);
        if (!channel || *channel >= 32) return false;
        // A watched token that names a catalog action is that action wherever it is watched; any
        // other token takes the action of its channel.
        const ActionId named = mag_game_controls_token_action(*token);
        ActionId action = game_action(named) ? named : 0;
        if (!action) {
            const auto mapped = channel_actions.find(*channel);
            if (mapped == channel_actions.end()) return false;
            action = mapped->second;
        }

        // Step 3.
        const auto* catalog = game_action(action);
        const bool system = catalog && catalog->system_channel >= 0;
        const bool gameplay = owner_handler(handler);
        const bool registered = !gameplay && contains(registered_routes, handler);
        // A UI element that only its own update made a route (route): the adapter adds the player's keys to
        // it and never takes the game's own reading away.
        const bool element = !MAG_GAME_CONTROLS_UI_ROUTES && !gameplay && !registered;
        bool menu_button = false;
        if (system) {
            if (!contains(system_routes, handler)) {
                cancel("native system route changed");
                return false;
            }
            // With no menu up it is a HUD's, or a closed menu's: Start reaches it, to open the pause menu, and
            // the D-pad's keys, not the mouse wheel, reach the HUD's own tactical menu. The rest is the game's.
            if (element && !mag_game_controls_element_button(action, keyboard_pad_live, MAG_GAME_CONTROLS_UI_ROUTES)) return false;
            if (element && !keyboard_pad_live && catalog->system_channel != 12) {
                if (tactical_menu(handler) == Tactical::None) return false;
                if (const auto offer = mag_controls_offer(*sample_key, action); offer && wheel_press(action, *offer)) return false;
            }
        } else {
            // Confirm and Back are menu buttons (2.3). Menus read them from the keyboard pad (8.2); on
            // foot the only handlers watching them are closed menus that stay routed (the pause menu's),
            // which must not see them: X on foot opened the player card in the hidden pause menu.
            if (catalog && catalog->menu_prompt) return false;
            if (!gameplay_eligible) return false;
            // Only the tactical menu, while it is up, takes more: the keys on L1, R1, L2 and R2 (2.3).
            if (element && (!(ShoulderChannels & 1u << *channel) || keyboard_pad_live ||
                            tactical_menu(handler) != Tactical::Open)) return false;
            if (!contract_current()) {
                gameplay_eligible = mouse_eligible = false;
                return false;
            }
            // While a menu holds look on foot the pad serves every handler but the player's (8.2), except
            // that Melee's keys still press R3 there (the pause menu's Kill Self), beside the pad's own key.
            menu_button = !gameplay && look_held_by_menu && mag_game_controls_menu_button(action);
            if (!gameplay && look_held_by_menu && !menu_button) return false;
            // Situational actions may be watched by any system route (a vehicle's or a menu's own
            // handler); other actions only by the owner, a gameplay route or a handler registered
            // with the input manager (a mounted weapon's or a seat's, the pad-button reader), which
            // gets what the player's handler takes on that channel, as a controller's button
            // presses both.
            if (gameplay ? mag_game_controls_token_action(*token) != action
                         : !(gameplay_routes && contains(*gameplay_routes, handler)) && !registered && !element &&
                               !(optional_action(action) && contains(system_routes, handler)))
                return false;
            // In a seat the right mouse button belongs to the seat (its R2, step 4): Aim's own
            // controls, the player's and any other handler's, are left to the game.
            if (seated() && action == mag_game_controls_seat_alias(SeatSecondary)) return false;
        }

        // A system button that reaches this point on a handler neither the player's nor registered with the
        // input manager is one the adapter presses on a menu's element: from here on the prompts may name the
        // player's own key for it, in a menu or on foot as now (12.6).
        if (system && !gameplay && !registered) {
            const int in_menu = !mag_input_capture_keyboard_pad_muted();
            mag_input_capture_set_system_keys(in_menu, mag_input_capture_system_keys(in_menu) | 1u << catalog->system_channel);
        }
        // Any other button there is read from the keys of the action that the layout puts on it. That holds
        // only while the element is served, so it is told as it happens.
        if (!system && !game_action(named) && !gameplay && !registered && *channel < element_polls.size()) {
            element_polls[*channel] = poll_number;
            tell_element_buttons();
        }

        // Step 4. While the player is downed, the player's own Bleed out also reads Confirm's keys
        // (2.3). One action per press: its own keys first, then the alias's, otherwise the action the
        // record last used, so a press finishes on the action it began on.
        // While seated (where the layout allows it), the player's own Change seats also reads Crouch's
        // keys, as the console's Triangle presses both. A driver's handler reads Move forward's and Move
        // backward's keys (W, S) on its triggers; a seat handler's control on R2 also reads Aim's keys
        // (the right mouse button).
        const ActionId alias = gameplay && owner->downed                           ? mag_game_controls_downed_alias(action)
                             : SeatChangeOnStance && gameplay && seated()         ? mag_game_controls_seated_alias(action)
                             : registered && drive_handlers.count(handler) && !system ? mag_game_controls_drive_alias(action)
                             : registered && seat_handlers.count(handler) && !system ? mag_game_controls_seat_alias(action)
                                                                                    : 0;
        if (alias)
            if (!mag_controls_offer(*sample_key, action)) {
                const auto prior = entries.find(n);
                if (mag_controls_offer(*sample_key, alias) || (prior != entries.end() && prior->second.action == alias))
                    action = alias;
            }
        const bool mouse_look = gameplay && mag_game_controls_look_token(action) && mouse_eligible &&
                                frame->policy.look_owner == LookOwner::Mouse;
        // 7.5: outside the soldier's aim states the mouse is the right stick.
        const bool stick = stick_look && !system && mag_game_controls_look_token(action) &&
                           frame->policy.look_owner == LookOwner::Mouse;
        const auto offer = mag_controls_offer(*sample_key, action);
        std::optional<SystemCache> ours;
        if (auto given = given_back.extract(n); given && given.mapped().handler == handler && given.mapped().token == *token &&
                                                given.mapped().binding == *binding && given.mapped().tuning == *tuning)
            ours = given.mapped();
        const bool kbm = profile.mode == InputMode::KBM;
        const bool remapped = profile.controller_remap && catalog && catalog->digital_controller;
        const bool deny_native = (((gameplay || system) && kbm) || remapped) && !element;
        auto existing = entries.find(n);
        if (!offer && existing == entries.end() && !mouse_look && !stick && !deny_native) {
            if (look_trace.on && registered && seat_handlers.count(handler) && mag_game_controls_look_token(action))
                ++look_trace.seats[handler].native;
            return false;
        }

        // Steps 5 to 7.
        const Tuning tune = read_tuning(*tuning);
        // On a menu's button that Melee's keys also press, the pad's own press (the keyboard pad's key for
        // R3, or a controller's) still counts. So does the pad's own system button while the pad serves the
        // menus (Return beside Escape), unless a connected controller holds that button: the channel does not
        // say which of the two pressed it, and the mode or the remapping may leave the controller's out.
        const bool pad_button = system && keyboard_pad_live && !controller.held[native_button(catalog->system_channel)];
        const bool preserve = (!remapped && !kbm && frame->policy.controller_connected) || menu_button || pad_button || element;
        double value = preserve && !mouse_look && !stick ? native_value(tune, cpu.fpr[1]) : 0.0;
        const bool native_contribution = preserve && value > 0;
        if (offer && offer->down && !mouse_look) value = 1.0;
        if (mouse_look) value = 0.0;
        if (stick) value = seat_stick_value(handler, action, tune);

        // Step 8.
        MagGuestTuple current;
        if (!r.bytes(uint64_t(n) + RecordTuple, current.data(), current.size())) return false;
        // An arrow the adapter let go of while it held the tactical menu open (6.5): this read releases it, once,
        // also when the key is still down, which then counts for nothing until it is pressed again.
        const bool let_go = ours && ours->arrow && held_tuple(current) && current == ours->tuple && !native_contribution;
        if (let_go) {
            value = 0.0;
            entries.erase(n);  // The engine may have forgotten the hold: adopt it again from the control.
        }
        RecognitionEntry& entry = renew_entry(n, handler, *token, *binding, *tuning, current, system || element, preserve, action, tune, value, offer, ours);

        // Step 9.
        const bool blocked = cpu.gpr[5] != 0 || entry.start_blocked;
        entry.start_blocked = false;
        const auto recognized = mag_controls_recognize(*sample_key, handler, entry.id, action, value, blocked, tune.config,
                                                       native_contribution);
        if (!recognized) {
            // Another thread withdrew the frame (a focus or mouse-capture change began a new capture
            // generation): the game recognizes this control, and the entry starts afresh next time.
            entries.erase(n);
            return false;
        }
        const auto& result = *recognized;
        if (look_trace.on && registered && seat_handlers.count(handler) && mag_game_controls_look_token(action)) {
            auto& seat = look_trace.seats[handler];
            ++seat.reads;
            seat.tuning = tune;
            if (value > 0) {
                (stick ? seat.mouse : seat.other)++;
                (stick ? seat.mouse_s : seat.other_s) += value * stick_interval;
                seat.peak = std::max(seat.peak, value);
                const auto phase = uint32_t(result.phase);
                (phase >= uint32_t(ControlPhase::Down) && phase <= uint32_t(ControlPhase::SecondPressed) ? seat.down
                                                                                                         : seat.under)++;
            }
        }

        // Step 10.
        const uint32_t bits = game_event_bits(result.events);
        const auto tuple = mag_guest_tuple(float(result.value), float(double(result.elapsed_ns) / 1e9),
                                           uint32_t(result.phase), bits);
        if (!r.write_bytes(uint64_t(n) + RecordTuple, tuple.data(), tuple.size()))
            throw std::runtime_error("cannot publish the control tuple");
        entry.tuple = tuple;
        current_control = n;

        // Steps 11 and 12. A system button the game also reads natively is not the adapter's to give
        // back. On a gameplay route handler other than the owner's, the tuple is the only effect.
        // A seat's or a driver's own handler acts on some keys alone (its R2 on the right mouse button).
        const bool seat_key = !system && (seat_handlers.count(handler) || drive_handlers.count(handler));
        const bool accept = offer && (gameplay || seat_key) && gameplay_eligible && !blocked && result.value > 0;
        if ((system || gameplay || element) && offer && offer->down && !blocked && read_presses[action].first != offer->pulse_id)
            read_presses[action] = {offer->pulse_id, poll_number};
        if (system) {
            if (native_contribution) system_caches.erase(n);
            else system_caches[n] = {handler, *token, *binding, *tuning, tuple,
                                     element && !keyboard_pad_live && catalog->system_channel <= 3};
            if (offer) system_receipts[action] = *offer;
        } else if (gameplay) {
            host_caches[n] = {*owner, handler, *token, *binding, *tuning, tuple};
            if (offer) gameplay_receipts[action] = *offer;
        } else if (optional_action(action) || registered || element) {
            // Given back like a system button when the adapter lets go (6.5). A press a registered
            // handler used is completed with the player's, at the end of the actor update (7.5),
            // so it never waits to act later on foot.
            system_caches[n] = {handler, *token, *binding, *tuning, tuple};
            if ((registered || element) && offer) gameplay_receipts[action] = *offer;
        }
        if (accept) mag_controls_accept_action(*sample_key, action, *offer);
        if (let_go) entries.erase(n);

        // Registers last, so an error above leaves the game's own recognition untouched.
        cpu.gpr[3] = bits;
        cpu.gpr[11] = 0;
        return true;
    }

    // 7.3 step 8: a fresh engine control for a record the adapter has not seen in this exact form.
    RecognitionEntry& renew_entry(uint32_t n, uint32_t handler, uint32_t token, uint32_t binding, uint32_t tuning,
                                  const MagGuestTuple& current, bool once, bool preserve, ActionId action,
                                  const Tuning& tune, double value, const std::optional<ControlOffer>& offer,
                                  const std::optional<SystemCache>& ours) {
        auto it = entries.find(n);
        if (it != entries.end() && it->second.handler == handler && it->second.token == token &&
            it->second.binding == binding && it->second.tuning == tuning && it->second.tuple == current &&
            it->second.action == action)
            return it->second;
        if (it == entries.end() && entries.size() >= MaxRecognitionEntries)
            throw std::runtime_error("recognition entry capacity exhausted");
        RecognitionEntry entry{handler, token, binding, tuning, current, ++next_control_id, false, action};
        const uint32_t phase = mag_guest_tuple_phase(current);
        const float held = mag_guest_tuple_value(current), seconds = mag_guest_tuple_seconds(current);
        // `once` (a system button, or a UI element's control): one press never acts on two controls in turn.
        // A button the game still considers held must be released before it acts, and so must one
        // held while its control is new (the game starts those in phase 7): the press that opened a menu
        // never acts on the controls the menu then maps.
        // A control the adapter itself set to neutral (`ours`: the mouse lock changed, say) is not new. A key
        // counts there, unless an earlier poll read it (below), and so does the pad's own button when the
        // control was at rest.
        const bool renewed = ours && ((offer && offer->down) || mag_guest_tuple_value(ours->tuple) == 0.0f);
        entry.start_blocked = once && !renewed && (phase == 6 || phase == 7) && (held > 0.0f || value > 0.0);
        // Nor does a press some control read in an earlier poll act again on one that starts afresh, whatever
        // the game made of the control in between (it reads the pad alone when a frame is withdrawn).
        if (const auto read = read_presses.find(action); once && offer && offer->down && read != read_presses.end() &&
                                                         read->second.first == offer->pulse_id && read->second.second != poll_number)
            entry.start_blocked = true;
        // Adopt a hold the game already recognised from the controller, without new events.
        if (preserve && phase >= 2 && phase <= 5 && std::isfinite(held) && held > 0.0f && held <= 1.0f &&
            held >= tune.threshold && std::isfinite(seconds) && seconds >= 0.0f)
            entry.start_blocked = !mag_controls_seed_recognizer(*sample_key, handler, entry.id, action,
                                                                {held, duration_ns(seconds), ControlPhase(phase), 0}, tune.config) &&
                                  entry.start_blocked;
        return entries[n] = entry;
    }

    void control_callback(MagGameControlsCpu& cpu) {
        const uint32_t n = address(cpu.gpr[29]);
        if (!current_control || n != current_control || frame_valid()) return;
        // An arrow's release goes through, and one still held is left for the next read to release (6.5).
        if (const auto given = given_back.find(n); given != given_back.end() && given->second.arrow) {
            const auto now = guest.reads().u32(uint64_t(n) + RecordTuple);
            if (now == std::optional<uint32_t>(0)) return;
        } else if (!write_neutral(n)) throw std::runtime_error("cannot release the control tuple");
        host_caches.erase(n);
        cpu.gpr[0] = 0;
        current_control = 0;
    }

    // ---- Actor update and mouse look (7.5) ---------------------------------------------------

    void actor_enter(const MagGameControlsCpu& cpu) {
        if (++actor_depth != 1) return;
        if (!owner || address(cpu.gpr[3]) != owner->logic) return;
        if (!frame || attached_tick != tick) {
            cancel("local actor has no current input poll");
            return;
        }
        if (!gameplay_eligible) return;
        if (!contract_current()) {
            cancel(MapChanged);
            return;
        }
        const auto current = guest.resolve_owner(owner->handler, true);
        if (!current || !mag_guest_same_owner(*current, *owner)) {
            cancel("unsupported or changed local input context");
            return;
        }
        actor_owner = current;
    }
    void actor_exit() {
        if (!actor_depth || --actor_depth) return;
        if (actor_owner && frame_valid() && guest.owner_matches(*actor_owner)) observe(gameplay_receipts);
        gameplay_receipts.clear();
        latch_cancel();
        actor_owner.reset();
    }

    void prepare(const MagGameControlsCpu& cpu) {
        if (!actor_owner || actor_depth != 1 || !frame_valid() || address(cpu.gpr[30]) != actor_owner->logic) return;
        if (!contract_current()) {
            cancel(MapChanged);
            return;
        }
        const auto current = guest.resolve_owner(actor_owner->handler, true);
        if (!current || !mag_guest_same_owner(*current, *actor_owner) || current->state != address(cpu.gpr[31])) {
            cancel("local state changed before mouse preparation");
            return;
        }
        owner = actor_owner = current;
        if (!mouse_eligible || !current->mouse_supported) {
            latch_cancel();
            return;
        }
        if (mouse_motion()) mag_controls_accept_mouse(*sample_key);
        ++look_trace.prepares;
        if (mouse_motion()) ++look_trace.prepare_motion;
        const auto look = mag_controls_mouse_look(frame->mouse_dx, frame->mouse_dy, profile.mouse, AimMode::Hip);
        const MagMouseAimIdentity identity{session, poll_number, tick, frame->capture_generation, current->handle(),
                                           current->actor, current->logic, current->controller, current->state, current->aim};
        // Screen-right motion turns the game's yaw the other way.
        if (!latch.prepare(identity, -look.yaw, look.pitch, cpu.fpr[31], true, frame->policy.look_owner == LookOwner::Mouse)) {
            latch_identity.reset();
            return;
        }
        latch_identity = identity;
        ++look_trace.latched;
        // 7.5: the wake input keeps a soldier at rest running the look consumer while the mouse moves.
        float yaw_input = 0.0f;
        if (look.yaw != 0 || look.pitch != 0) {
            wake_positive = !wake_positive;
            yaw_input = wake_positive ? MouseWakeYawInput : -MouseWakeYawInput;
        }
        auto r = guest.reads();
        if (!r.write_f32(uint64_t(current->actor) + ActorYawInput, yaw_input) || !r.write_f32(uint64_t(current->actor) + ActorPitchInput, 0.0f))
            throw std::runtime_error("cannot write the stick look rates");
        status = "on-foot mouse prepared";
    }

    void yaw_rate_enter(const MagGameControlsCpu& cpu) {
        if (++yaw_rate != 1) return;
        const uint64_t caller = actor_owner && actor_owner->aim == MagMouseAimState::Sprint ? SprintYawCaller : BasicYawCaller;
        yaw_rate_observed = actor_owner && address(cpu.gpr[3]) == actor_owner->actor && cpu.lr == caller;
    }
    void sprint_pitch_rate_enter(const MagGameControlsCpu& cpu) {
        if (++sprint_pitch_rate != 1) return;
        sprint_pitch_observed = actor_owner && actor_owner->aim == MagMouseAimState::Sprint &&
                                address(cpu.gpr[3]) == actor_owner->actor && cpu.lr == SprintPitchCaller;
    }
    static void scope_exit(unsigned& depth, bool& observed) {
        if (depth && !--depth) observed = false;
    }
    bool modifier_ready() const { return latch_identity && actor_owner && guest.owner_matches(*actor_owner); }
    void yaw_damage(const MagGameControlsCpu& cpu) {
        if (yaw_rate_observed && modifier_ready())
            latch.observe_modifier(*latch_identity, MagMouseModifierSite::YawRateDamage, cpu.fpr[1]);
    }
    void sprint_pitch_damage(const MagGameControlsCpu& cpu) {
        // The layout names the register that holds the actor here; without one, the observed scope's
        // actor (r3 at SprintPitchRateEnter) is the only one this point can belong to.
        if (sprint_pitch_observed && modifier_ready() &&
            (SprintPitchDamageActor < 0 || address(cpu.gpr[SprintPitchDamageActor]) == actor_owner->actor))
            latch.observe_modifier(*latch_identity, MagMouseModifierSite::SprintPitchDamage, cpu.fpr[1]);
    }

    // BasicYaw, BasicPitch, SprintYaw, SprintPitch: add the latched displacement once.
    void consume(Hook event, MagGameControlsCpu& cpu) {
        ++look_trace.consumer_seams;
        if (!latch_identity || !actor_owner || !frame_valid()) return;
        const auto current = guest.resolve_owner(actor_owner->handler, true);
        if (!current || *current != *actor_owner) return;
        if (!contract_current()) {
            cancel(MapChanged);
            return;
        }
        const auto site = event == Hook::BasicYaw ? MagMouseAimSite::BasicYaw
                        : event == Hook::BasicPitch ? MagMouseAimSite::BasicPitch
                        : event == Hook::SprintYaw ? MagMouseAimSite::SprintYaw : MagMouseAimSite::SprintPitch;
        const unsigned actor_register = event == Hook::BasicPitch ? 31 : 3;
        if (address(cpu.gpr[actor_register]) != actor_owner->actor) return;
        const auto delta = latch.consume(*latch_identity, site, event == Hook::BasicPitch ? cpu.fpr[1] : 1.0);
        if (!delta) return;
        if (*delta != 0) ++look_trace.consumed;
        // The game's own value the displacement is added to. One that is no plausible angle or
        // rate (not finite, or beyond MaxLookBase) is left exactly as the game has it: the
        // adapter never writes a value it cannot bound, and never cancels for the game's state.
        std::optional<float> yaw;
        uint64_t request = 0;
        if (event == Hook::BasicYaw) {
            request = uint64_t(actor_owner->actor) + ActorYawRequest;
            yaw = guest.reads().f32(request);
            if (!yaw) throw std::runtime_error("cannot read the yaw request");
        }
        double& target = event == Hook::BasicPitch ? cpu.fpr[31] : cpu.fpr[1];
        const double base = event == Hook::BasicYaw ? double(*yaw) : target;
        if (!std::isfinite(base) || std::abs(base) > MaxLookBase) {
            unusable_look(site, base, *delta);
            return;
        }
        if (event == Hook::BasicYaw) {
            if (!guest.reads().write_f32(request, float(single_sum(base, *delta))))
                throw std::runtime_error("cannot update the yaw request");
        } else {
            target = single_sum(base, *delta);
        }
    }
    // Once per site and session: the consumer's value the mouse could not be added to.
    std::bitset<4> unusable_reported;
    void unusable_look(MagMouseAimSite site, double base, double delta) {
        ++look_trace.unusable;
        const auto index = size_t(site);
        if (unusable_reported[index]) return;
        unusable_reported[index] = true;
        static constexpr const char* names[] = {"basic yaw", "basic pitch", "sprint yaw", "sprint pitch"};
        std::fprintf(stderr, "[game-controls] mouse look left the %s value alone: the game holds %g there, no angle "
                             "the mouse can turn (displacement %g dropped)\n", names[index], base, delta);
    }

    // ---- Aim assist (7.6) --------------------------------------------------------------------

    static constexpr uint32_t LastCamera = 0xFFFFFFFFu - CameraTarget;  // the target's address must not wrap
    bool associated(uint32_t camera, std::optional<uint32_t> record) const {
        if (!mag_guest_pointer_like(camera) || camera > LastCamera) return false;
        auto r = guest.reads();
        const auto vtable = r.u32(camera);
        if (!vtable || std::find(std::begin(AssistCameraVtables), std::end(AssistCameraVtables), *vtable) ==
                           std::end(AssistCameraVtables))
            return false;
        if (!owner || !guest.owner_matches(*owner)) return false;
        const auto target = r.u32(uint64_t(camera) + CameraTarget);
        return target && *target == owner->actor && (!record || *record == camera + CameraAssistRecord);
    }
    bool owns_actor(uint32_t actor) {
        if (owner && guest.owner_matches(*owner)) return actor == owner->actor;
        const auto found = guest.owner_of_actor(actor);
        if (!found) return false;
        owner = found;
        return true;
    }
    AssistEntry& assist_entry(uint32_t camera, bool& created) {
        created = false;
        if (const auto it = assist.find(camera); it != assist.end()) return it->second;
        if (assist.size() >= MaxAssistEntries) {
            const auto victim = std::find_if(assist.begin(), assist.end(), [&](const auto& entry) {
                return std::none_of(cleanup_scopes.begin(), cleanup_scopes.end(),
                                    [&](const auto& scope) { return scope && scope->camera == entry.first; });
            });
            if (victim == assist.end()) throw std::runtime_error("aim assist tracking capacity exhausted");
            assist.erase(victim);
        }
        created = true;
        return assist[camera];
    }
    // Whether assist stays off for this camera; remembers a denial until a clean cleanup, which the
    // first assist update after the policy allows assist again brings (a denied update resets the record).
    bool denied(uint32_t camera, std::optional<uint32_t> record) {
        if (!associated(camera, record)) return false;
        bool created;
        AssistEntry& entry = assist_entry(camera, created);
        const uint32_t own_record = camera + CameraAssistRecord, handle = owner->handle();
        const auto policy = mag_controls_current_policy();
        if (created || entry.record != own_record || entry.actor_handle != handle)
            entry = {own_record, handle, false};
        if (!mag_controls_assist_allowed(policy)) entry.dirty = true;
        return entry.dirty;
    }
    bool assist_early_result(Hook event, MagGameControlsCpu& cpu) {
        const uint32_t record = address(cpu.gpr[3]), actor = address(cpu.gpr[4]);
        if (!owns_actor(actor) || record <= CameraAssistRecord) return false;
        const bool deny = denied(record - CameraAssistRecord, record);
        if (look_trace.on) {
            auto& t = look_trace.assist;
            ++(event == Hook::AssistAdhesion ? t.adhesion : t.eligibility);
            if (deny) ++(event == Hook::AssistAdhesion ? t.adhesion_denied : t.eligibility_denied);
        }
        if (!deny) return false;
        if (event == Hook::AssistAdhesion) {
            auto r = guest.reads();
            if (!r.write_f32(address(cpu.gpr[6]), 0.0f) || !r.write_f32(address(cpu.gpr[7]), 0.0f))
                throw std::runtime_error("cannot clear assist adhesion outputs");
        }
        cpu.gpr[3] = 0;
        return true;
    }
    void assist_cleanup_enter(const MagGameControlsCpu& cpu) {
        if (cleanup_scopes.size() >= MaxAssistScopes) throw std::runtime_error("aim assist cleanup scope too deep");
        const uint32_t record = address(cpu.gpr[3]), camera = address(cpu.gpr[4]);
        std::optional<AssistScope> scope;
        if (mag_guest_pointer_like(camera) && camera <= LastCamera) {
            const auto target = guest.reads().u32(uint64_t(camera) + CameraTarget);
            if (target && owns_actor(*target) && associated(camera, record)) {
                denied(camera, record);
                scope = AssistScope{camera, record};
            }
        }
        cleanup_scopes.push_back(scope);
    }
    void assist_cleanup_exit() {
        if (cleanup_scopes.empty()) return;
        const auto scope = cleanup_scopes.back();
        cleanup_scopes.pop_back();
        if (!scope || !associated(scope->camera, scope->record)) return;
        const bool clean = guest.clean_assist_record(scope->record);
        if (look_trace.on) {
            auto& t = look_trace.assist;
            auto r = guest.reads();
            const uint64_t record = scope->record;
            ++t.updates;
            t.clean += clean;
            t.friction_targets += r.u32(record + AssistFrictionTarget).value_or(0) != 0;
            t.adhesion_targets += r.u32(record + AssistAdhesionTarget).value_or(0) != 0;
            t.scale_min = std::min(t.scale_min, r.f32(record + AssistScale).value_or(1.0f));
        }
        if (!clean) return;
        if (const auto it = assist.find(scope->camera); it != assist.end()) it->second.dirty = false;
    }
    void assist_friction(MagGameControlsCpu& cpu) {
        const uint32_t camera = address(cpu.gpr[3]);
        const bool deny = denied(camera, std::nullopt);
        if (look_trace.on && associated(camera, std::nullopt)) {
            ++look_trace.assist.friction;
            look_trace.assist.friction_denied += deny;
        }
        if (deny) cpu.fpr[1] = 1.0;
    }

    // ---- Dispatch ----------------------------------------------------------------------------

    static bool lifecycle_hook(Hook event) {
        switch (event) {
        case Hook::HandlerRemove: case Hook::HandlerRemoveExit: case Hook::HandlerDestroy: case Hook::HandlerDestroyed:
        case Hook::HandlerConstruct: case Hook::HandlerConstructed: case Hook::HandlerAdd: case Hook::HandlerAdded:
        case Hook::HandlerRefresh: case Hook::HandlerRefreshed:
            return true;
        default:
            return false;
        }
    }

    bool dispatch(Hook event, MagGameControlsCpu& cpu) {
        // The first thread to start an update tick owns the session; others are ignored entirely.
        if (event == Hook::OuterEnter && !thread) thread = cpu.thread;
        if (!thread || cpu.thread != *thread) return false;
        if (lifecycle_hook(event)) {
            lifecycle_event(event, cpu);
            return false;
        }
        if (event == Hook::OuterEnter) {
            outer_enter();
            return false;
        }
        if (!outer) return false;
        check_capture_generation();
        switch (event) {
        case Hook::OuterExit: outer_exit(); break;
        case Hook::PollEnter: poll_enter(); break;
        case Hook::PollExit: poll_exit(); break;
        case Hook::SampleSeal: sample_seal(); break;
        case Hook::HandlerEnter: handler_enter(cpu); break;
        case Hook::HandlerExit: handler_exit(); break;
        case Hook::ControlLoop: current_control = 0; break;
        case Hook::ControlRecognize: return recognize(cpu);
        case Hook::ControlCallback: control_callback(cpu); break;
        case Hook::ActorEnter: actor_enter(cpu); break;
        case Hook::ActorExit: actor_exit(); break;
        case Hook::Prepare: prepare(cpu); break;
        case Hook::YawRateEnter: yaw_rate_enter(cpu); break;
        case Hook::YawRateExit: scope_exit(yaw_rate, yaw_rate_observed); break;
        case Hook::YawDamage: yaw_damage(cpu); break;
        case Hook::SprintPitchRateEnter: sprint_pitch_rate_enter(cpu); break;
        case Hook::SprintPitchRateExit: scope_exit(sprint_pitch_rate, sprint_pitch_observed); break;
        case Hook::SprintPitchDamage: sprint_pitch_damage(cpu); break;
        case Hook::BasicYaw: case Hook::BasicPitch: case Hook::SprintYaw: case Hook::SprintPitch: consume(event, cpu); break;
        case Hook::AssistEligibility: case Hook::AssistAdhesion: return assist_early_result(event, cpu);
        case Hook::AssistCleanupEnter: assist_cleanup_enter(cpu); break;
        case Hook::AssistCleanupExit: assist_cleanup_exit(); break;
        case Hook::AssistFrictionYaw: case Hook::AssistFrictionPitch: assist_friction(cpu); break;
        default: break;
        }
        return false;
    }
};

MagGameControlsAdapter::MagGameControlsAdapter(MagGameControlsMemory memory, uint64_t session, const ControlsProfile& profile,
                                               void (*capture)(bool), void (*mouse_capture)(bool)) {
    mag_game_controls_validate_profile(profile);
    if (!session) throw std::invalid_argument("game controls need a session");
    if (!memory.read || !memory.write) throw std::invalid_argument("game controls need guest memory access");
    state_ = std::make_unique<State>(memory, session, profile, capture, mouse_capture);
    mag_controls_configure(profile);
    mag_controls_set_supported_context(false);
    state_->seen_generation = mag_controls_current_generation();
    state_->register_shared_native_actions();
    // With UI routes every menu element is one of the adapter's (5.5); without, only a control it takes
    // there can tell.
    for (const int in_menu : {0, 1}) mag_input_capture_set_system_keys(in_menu, MAG_GAME_CONTROLS_UI_ROUTES ? ~0u : 0);
    mag_input_capture_set_element_buttons(0);
#if defined(MAG_RETAIL_V212) && defined(MAG_GUN_MARKER_PROVIDER)
    state_->configure_marker();
#endif
}

MagGameControlsAdapter::~MagGameControlsAdapter() {
    auto& s = *state_;
#if defined(MAG_RETAIL_V212) && defined(MAG_GUN_MARKER_PROVIDER)
    if (s.marker) mag_picture_marker_set_provider(nullptr, nullptr);
#endif
    try {
        mag_input_capture_set_keyboard_owner(0);
    } catch (...) {
    }
    try {
        s.abort_capture_poll();
        s.retire();
    } catch (...) {
    }
    s.cancel_quietly("stopped");
}

bool MagGameControlsAdapter::dispatch(MagControlsHook event, MagGameControlsCpu cpu) noexcept {
    auto& s = *state_;
    try {
        return s.dispatch(event, cpu);
    } catch (const std::exception& error) {
        // Name the reason, so a log shows which guest record or engine rule refused.
        try {
            s.error_status = std::string(InvalidState) + ": " + error.what();
            s.cancel_quietly(s.error_status.c_str());
        } catch (...) {
            s.cancel_quietly(InvalidState);
        }
    } catch (...) {
        s.cancel_quietly(InvalidState);
    }
    return false;
}

const char* MagGameControlsAdapter::status() const noexcept { return state_->status; }

void MagGameControlsAdapter::set_census(void (*sink)(const char*)) {
    state_->census_sink = sink;
    state_->census_seen.clear();
}

void MagGameControlsAdapter::set_layout_sink(void (*sink)(std::span<const ActionId, 16>)) {
    state_->layout_sink = sink;
    state_->layout_told.reset();
}

void MagGameControlsAdapter::request_profile(const ControlsProfile& profile) {
    mag_game_controls_validate_profile(profile);
    std::lock_guard lock(state_->pending_mutex);
    state_->pending = profile;
}
