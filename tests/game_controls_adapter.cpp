// Synthetic checks of the game controls adapter (docs/native-controls.md) against the real Rust
// input engine. The guest is a fake big-endian memory holding only the records of section 2; no
// game file or lifted code is used. Each scenario runs in its own process (the engine is global).
#include "mag_game_controls_adapter.h"
#include "mag_game_controls_catalog.h"
#include "mag_game_controls_guest.h"
#include "player_controls_rust.h"
#include "player_input_capture.h"
#include "player_desktop_capture_core.h"
#include <array>
#include <bit>
#include <chrono>
#include <cmath>
#include <cstring>
#include <iostream>
#include <limits>
#include <map>
#include <numbers>
#include <optional>
#include <stdexcept>
#include <string>
#include <thread>
#include <tuple>
#include <vector>
using namespace mag;
using Hook = MagControlsHook;

// Nonzero only for scenarios that pace sample seals independently of the host clock.
uint64_t test_poll_ns{};

namespace {
void require(bool ok, const char* why) {
    if (!ok) throw std::runtime_error(why);
}
uint64_t time_ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

// ---- Fake guest memory ------------------------------------------------------------------------

struct Memory {
    std::map<uint32_t, uint8_t> bytes;  // Mapped bytes only; anything else is unreadable.
    unsigned reads = 0;
    void (*on_read)(uint32_t address) = nullptr;  // Lets a test act "from another thread" mid-event.
    void map(uint32_t address, uint32_t size) {
        for (uint32_t i = 0; i < size; ++i) bytes.try_emplace(address + i, 0);
    }
    void put32(uint32_t address, uint32_t value) {
        for (int i = 0; i < 4; ++i) bytes[address + i] = uint8_t(value >> (24 - 8 * i));
    }
    void putf(uint32_t address, float value) { put32(address, std::bit_cast<uint32_t>(value)); }
    void put8(uint32_t address, uint8_t value) { bytes[address] = value; }
    uint32_t get32(uint32_t address) const {
        uint32_t value = 0;
        for (int i = 0; i < 4; ++i) value = value << 8 | bytes.at(address + i);
        return value;
    }
    float getf(uint32_t address) const { return std::bit_cast<float>(get32(address)); }
    static bool read(void* user, uint32_t address, void* output, size_t size) {
        auto& m = *static_cast<Memory*>(user);
        ++m.reads;
        if (m.on_read) m.on_read(address);
        for (size_t i = 0; i < size; ++i) {
            const auto it = m.bytes.find(uint32_t(address + i));
            if (it == m.bytes.end()) return false;
            static_cast<uint8_t*>(output)[i] = it->second;
        }
        return true;
    }
    static bool write(void* user, uint32_t address, const void* input, size_t size) {
        auto& m = *static_cast<Memory*>(user);
        for (size_t i = 0; i < size; ++i)
            if (!m.bytes.count(uint32_t(address + i))) return false;
        for (size_t i = 0; i < size; ++i) m.bytes[uint32_t(address + i)] = static_cast<const uint8_t*>(input)[i];
        return true;
    }
    MagGameControlsMemory view() { return {this, read, write}; }
    // A doubly linked list at `head` through `nodes` (each node: next +0, prev +4).
    void link(uint32_t head, const std::vector<uint32_t>& nodes) {
        uint32_t previous = head;
        for (uint32_t node : nodes) {
            put32(previous, node);
            put32(node + 4, previous);
            previous = node;
        }
        put32(previous, head);
        put32(head + 4, previous);
    }
};

// ---- The synthetic world (section 2) ---------------------------------------------------------

#if defined(MAG_RETAIL_V212)
// The same world by the retail 2.12 table (2.4), for the scenarios that need no UI route.
constexpr uint32_t ObjectManager = 0x01784290, PoolPointer = 0x01680370, InputManager = 0x01789360,
                   UiManager = 0x10A00000, UiHandler = UiManager + 0x28, Pause = 0x0171F110, Processing = 0x01705F20;
constexpr uint32_t BaseVtable = 0x0154A5B0, ActorVtable = 0x01560CB0, ControllerVtable = 0x01560948,
                   LogicVtable = 0x01560B30, BasicStateVtable = 0x01563D68, CameraVtable = 0x01559B38;
constexpr uint32_t UiHandlerVtable = 0x0154B758, UiUpdateDescriptor = 0x015AD828, UiUpdateEntry = 0x00CDE9F4,
                   BaseUpdateEntry = 0x00325268, SharedToc = 0x015FC994;
constexpr uint32_t UpdateSlot = 0x0C, ChannelValues = 0x7F0, RemoteFlag = 0x6B8, PausedField = 0xBD0,
                   ProcessedHandler = 0x368, CameraTargetField = 0x2A0, AssistRecord = 0x200;
#else
constexpr uint32_t ObjectManager = 0x01FB3D90, PoolPointer = 0x01D39078, InputManager = 0x01FB8E60,
                   UiManager = 0x01FB82C0, UiHandler = UiManager + 0x28, Pause = 0x01DC8100, Processing = 0x01DB3B18;
constexpr uint32_t BaseVtable = 0x01A57350, ActorVtable = 0x01A48888, ControllerVtable = 0x01A6AC30,
                   LogicVtable = 0x01A6AE18, BasicStateVtable = 0x01A6DD28, CameraVtable = 0x01A644E0;
constexpr uint32_t UiHandlerVtable = 0x01A4EAB8, UiUpdateDescriptor = 0x01AE1868, UiUpdateEntry = 0x00F15B14,
                   BaseUpdateEntry = 0x003A2C84, SharedToc = 0x01B35B20;
constexpr uint32_t UpdateSlot = 8, ChannelValues = 0x7E0, RemoteFlag = 0x6B4, PausedField = 0x9C0,
                   ProcessedHandler = 0x2F0, CameraTargetField = 0x22C, AssistRecord = 0x1A0;
#endif
constexpr uint32_t Index = 3, Generation = 7, Handle = Index << 16 | Generation;
constexpr uint32_t Pool = 0x10000000, Actor = 0x10001000, Controller = 0x10002000, Handler = Controller + 12,
                   Logic = 0x10003000, State = 0x10004000, BaseDescriptor = 0x10005000, Registered = 0x10006000,
                   Watched = 0x10010000, Bindings = 0x10020000, Tuning = 0x10030000, Pad = 0x10040000,
                   Camera = 0x10050000, OtherCamera = 0x10051000, OtherActor = 0x10052000, Packages = 0x10060000,
                   Elements = 0x10070000, Outputs = 0x10080000;
constexpr uint32_t Record = 0x8;  // Control record within a watched node.

constexpr uint32_t Forward = 0xB164D156, Backward = 0x93115EC5, Left = 0x44533986, Right = 0xF3468EB5,
                   Fire = 0x58DE09CF, Aim = 0xC07AA75A, Jump = 0xA7B30616, Sprint = 0xEF8055B7, Reload = 0xA2B8CE55,
                   Interact = 0x47CC8C92, Stance = 0x541512ED, CycleWeapons = 0x2C4380C4,
                   CycleEquipment = 0xCB535315, Melee = 0xDB59E9A9, Start = 0x163AAB24;
constexpr uint32_t AimAlias = 0x68C3570D;  // Watched token standing for Aim.
constexpr uint32_t LookTokens[] = {0xC8A3E21D, 0x941734A2, 0x661CB595, 0xC34F3A66};

// Owner controls: gameplay actions on channels 4..11 and 14..19, look axes on 20..23, Start on its
// system channel 12. Channels 0..3 and 12..13 belong to the system buttons.
struct Control {
    uint32_t token, channel;
};
const std::vector<Control> OwnerControls = {
    {Forward, 4}, {Backward, 5}, {Left, 6}, {Right, 7}, {Fire, 8}, {AimAlias, 9},
    {Jump, 10}, {Sprint, 11}, {Reload, 14}, {Interact, 15}, {Stance, 16}, {CycleWeapons, 17},
    {CycleEquipment, 18}, {Melee, 19}, {LookTokens[0], 20}, {LookTokens[1], 21}, {LookTokens[2], 22},
    {LookTokens[3], 23}, {Start, 12}};

uint32_t node_of(size_t i) { return Watched + uint32_t(i) * 0x40; }
uint32_t record_of(uint32_t token) {
    for (size_t i = 0; i < OwnerControls.size(); ++i)
        if (OwnerControls[i].token == token) return node_of(i) + Record;
    throw std::runtime_error("unknown token");
}

void handler_base(Memory& m, uint32_t handler, uint32_t vtable, bool enabled) {
    m.map(handler, 0x4C);
    m.put32(handler, vtable);
    m.link(handler + 4, {});
    m.put8(handler + 0x40, enabled);
}

void build_world(Memory& m) {
    m.map(ObjectManager + 0x44, 4);
    m.put32(ObjectManager + 0x44, Handle);
    m.put32(PoolPointer, Pool);
    m.map(Pool, 0x100);
    m.put32(Pool + 0x28 + 4 * Index, Actor);
    // Actor, controller, logic, movement state.
    m.map(Actor, 0x700);
    m.put32(Actor, ActorVtable);
    m.put32(Actor + 4, Handle);
    m.put32(Actor + 0x590, Controller);
    m.put32(Actor + 0x594, Logic);
    m.put32(Actor + 0x670, State);
    m.map(Controller, 12);
    m.put32(Controller, ControllerVtable);
    m.put32(Controller + 4, Actor);
    m.map(Logic, 8);
    m.put32(Logic, LogicVtable);
    m.put32(Logic + 4, Actor);
    m.map(State, 0x14);
    m.put32(State, BasicStateVtable);
    m.put32(State + 4, Actor);
    m.put8(State + 0x10, 1);
    // Base handler vtable and its update descriptor.
    m.put32(BaseVtable + UpdateSlot, BaseDescriptor);
    m.put32(BaseDescriptor, BaseUpdateEntry);
    m.put32(BaseDescriptor + 4, SharedToc);
    // The owner's handler with its watched controls.
    handler_base(m, Handler, BaseVtable, true);
    m.putf(Tuning + 4, 0);
    m.map(Tuning, 0x2C);
    m.putf(Tuning + 0x0C, 1.0f);
    m.putf(Tuning + 0x14, 0.5f);
    std::vector<uint32_t> nodes;
    for (size_t i = 0; i < OwnerControls.size(); ++i) {
        const uint32_t node = node_of(i), binding = Bindings + uint32_t(i) * 0x10;
        m.map(node, 0x24);
        m.put32(node + Record, OwnerControls[i].token);
        m.put32(node + Record + 4, binding);
        m.put32(node + Record + 8, Tuning);
        m.map(binding, 0x0C);
        m.put32(binding + 8, OwnerControls[i].channel);
        nodes.push_back(node);
    }
    m.link(Handler + 4, nodes);
    // Input manager: registered handlers (the UI manager's and the owner's), channel values.
    m.map(InputManager + 0x2C, 8);
    m.map(Registered, 0x20);
    m.put32(Registered + 8, UiHandler);
    m.put32(Registered + 0x18, Handler);
    m.link(InputManager + 0x2C, {Registered, Registered + 0x10});
    m.map(InputManager + ChannelValues, 0x80);
    // UI manager: its embedded handler and an empty package vector.
    handler_base(m, UiHandler, UiHandlerVtable, true);
    m.put32(UiHandlerVtable + UpdateSlot, UiUpdateDescriptor);
    m.put32(UiUpdateDescriptor, UiUpdateEntry);
    m.put32(UiUpdateDescriptor + 4, SharedToc);
    m.put32(UiManager + 0x88, 0);
    m.put32(UiManager + 0x8C, 0);
    m.map(Pause + PausedField, 4);
    m.map(Processing + ProcessedHandler, 8);
    m.map(Pad, 0x84);
    // Cameras with clean assist records: one following the player, one following another actor.
    for (uint32_t camera : {Camera, OtherCamera}) {
        m.map(camera, CameraTargetField + 4);
        m.put32(camera, CameraVtable);
        m.put32(camera + CameraTargetField, camera == Camera ? Actor : OtherActor);
        m.putf(camera + AssistRecord + 8, 1.0f);
        m.putf(camera + AssistRecord + 0x3C, 1.0f);
#if defined(MAG_RETAIL_V212)
        m.putf(camera + AssistRecord + 0x0C, 1.0f);
        m.putf(camera + AssistRecord + 0x10, 1.0f);
#endif
    }
    m.map(Outputs, 8);
    m.putf(Outputs, 5.0f);
    m.putf(Outputs + 4, 5.0f);
}

// ---- Seam driver -----------------------------------------------------------------------------

struct Cpu {
    std::array<uint64_t, 32> gpr{};
    std::array<double, 32> fpr{};
    uint64_t lr = 0, thread = 1;
    MagGameControlsCpu view() { return {std::span<uint64_t, 32>(gpr), std::span<double, 32>(fpr), lr, thread}; }
};

int capture_requests = 0, mouse_requests = 0, mouse_lock_requests = 0;
bool capture_on = false, mouse_on = false;
void on_capture(bool on) {
    ++capture_requests;
    capture_on = on;
}
void on_mouse(bool on) {
    ++mouse_requests;
    mouse_lock_requests += on;
    mouse_on = on;
}

struct Harness {
    Memory m;
    Cpu cpu;
    std::unique_ptr<MagGameControlsAdapter> adapter;
    uint64_t polls = 0;
    explicit Harness(ControlsProfile profile = mag_game_controls_default_profile()) {
        build_world(m);
        adapter = std::make_unique<MagGameControlsAdapter>(m.view(), 1, profile, on_capture, on_mouse);
    }
    bool fire(Hook event) { return adapter->dispatch(event, cpu.view()); }
    std::string status() const { return adapter->status(); }
    void begin_tick() {
        fire(Hook::OuterEnter);
        fire(Hook::PollEnter);
        ++polls;
        fire(Hook::SampleSeal);
    }
    void enter_handler(uint32_t handler = Handler) {
        cpu.gpr[3] = handler;
        cpu.gpr[4] = Pad;
        fire(Hook::HandlerEnter);
    }
    bool recognize(uint32_t token, uint32_t handler = Handler, double raw = 0) {
        return recognize_record(record_of(token), handler, raw);
    }
    bool recognize_record(uint32_t record, uint32_t handler, double raw = 0) {
        fire(Hook::ControlLoop);
        cpu.gpr[23] = handler;
        cpu.gpr[29] = record;
        cpu.gpr[3] = cpu.gpr[31] = record + 8;
        cpu.gpr[5] = 0;
        cpu.gpr[11] = 0xDEAD;
        cpu.fpr[1] = raw;
        return fire(Hook::ControlRecognize);
    }
    void end_poll() {
        fire(Hook::HandlerExit);
        fire(Hook::PollExit);
    }
    void enter_actor() {
        cpu.gpr[3] = Logic;
        fire(Hook::ActorEnter);
    }
    void end_tick() {
        fire(Hook::ActorExit);
        fire(Hook::OuterExit);
    }
    // One tick that attaches the sample and does nothing else; returns the status after the
    // handler update (the actor update may report its own state afterwards).
    std::string idle_tick() {
        begin_tick();
        enter_handler();
        const std::string attached = status();
        end_poll();
        enter_actor();
        end_tick();
        return attached;
    }
    InputFrameKey key() const { return {1, polls, 0}; }
    MagGuestTuple tuple_at(uint32_t record) const {
        MagGuestTuple t;
        for (size_t i = 0; i < t.size(); ++i) t[i] = m.bytes.at(record + 0x0C + uint32_t(i));
        return t;
    }
    MagGuestTuple tuple(uint32_t token) const { return tuple_at(record_of(token)); }
};
constexpr const char* Attached = "on-foot Rust input attached";
constexpr const char* Invalid = "rejected unavailable or invalid state";

// ---- Scenarios -------------------------------------------------------------------------------

void owner_resolution() {
    Memory base;
    build_world(base);
    const auto check = [&](const char* why, bool expected, auto change, bool allow_disabled = false) {
        Memory m = base;
        change(m);
        const auto owner = MagGameControlsGuest(m.view()).resolve_owner(Handler, allow_disabled);
        if (owner.has_value() != expected) throw std::runtime_error(why);
    };
    const auto none = [](Memory&) {};
    check("well-formed owner rejected", true, none);
    {
        const auto owner = MagGameControlsGuest(base.view()).resolve_owner(Handler, false);
        require(owner->actor == Actor && owner->logic == Logic && owner->state == State && owner->index == Index &&
                    owner->generation == Generation && owner->mouse_supported && owner->aim == MagMouseAimState::Basic,
                "owner record fields");
        const auto local = MagGameControlsGuest(base.view()).local_owner();
        require(local && *local == *owner, "local owner differs from the handler's owner");
    }
    check("wrong actor vtable accepted", false, [](Memory& m) { m.put32(Actor, 0x01A00000); });
    check("wrong controller vtable accepted", false, [](Memory& m) { m.put32(Controller, 0x01A00000); });
    check("wrong handler vtable accepted", false, [](Memory& m) { m.put32(Handler, 0x01A00000); });
    check("unregistered handler accepted", false, [](Memory& m) { m.link(InputManager + 0x2C, {Registered}); });
    check("doubly registered handler accepted", false, [](Memory& m) {
        m.map(Registered + 0x20, 0x10);
        m.put32(Registered + 0x28, Handler);
        m.link(InputManager + 0x2C, {Registered, Registered + 0x10, Registered + 0x20});
    });
    check("bad controller back pointer accepted", false, [](Memory& m) { m.put32(Controller + 4, Logic); });
    check("bad logic back pointer accepted", false, [](Memory& m) { m.put32(Logic + 4, Controller); });
    check("remote actor accepted", false, [](Memory& m) { m.put32(Actor + RemoteFlag, 1); });
    check("stale generation accepted", false, [](Memory& m) { m.put32(Actor + 4, Handle + 1); });
    check("nonzero slot accepted", false, [](Memory& m) { m.put32(Handler + 0x3C, 1); });
    check("disabled handler accepted", false, [](Memory& m) { m.put8(Handler + 0x40, 0); });
    check("allowed disabled handler rejected", true, [](Memory& m) { m.put8(Handler + 0x40, 0); }, true);
    {
        Memory m = base;
        m.put32(State, 0x01A6BDF8);  // Sprint vtable with a basic state id: owned, unsupported.
        const auto owner = MagGameControlsGuest(m.view()).resolve_owner(Handler, false);
        require(owner && !owner->mouse_supported, "mismatched state pair kept mouse support");
        m.put8(State + 0x10, 23);
        require(MagGameControlsGuest(m.view()).resolve_owner(Handler, false)->aim == MagMouseAimState::Sprint, "sprint state");
    }
    {
        Memory m = base;
        MagGameControlsGuest guest(m.view());
        const auto owner = *guest.resolve_owner(Handler, false);
        require(guest.owner_matches(owner), "owner no longer matches");
        m.put32(Actor + 0x594, State);
        require(!guest.owner_matches(owner), "broken logic link still matches");
    }
}

void malformed_lists() {
    Memory base;
    build_world(base);
    {
        Memory m = base;
        const auto controls = MagGameControlsGuest(m.view()).watched_controls(Handler);
        require(controls && controls->size() == OwnerControls.size(), "well-formed watched list unreadable");
        require((*controls)[6].token == Jump && (*controls)[6].channel == 10 && (*controls)[6].record == record_of(Jump),
                "watched control fields");
    }
    {
        Memory m = base;  // Third node points back at the first: a cycle that never reaches the head.
        m.put32(node_of(2), node_of(0));
        require(!MagGameControlsGuest(m.view()).watched_controls(Handler), "cyclic list read as a list");
        require(!MagGameControlsGuest(m.view()).neutral_look(Handler), "cyclic list gave a look answer");
    }
    {
        Memory m = base;
        m.put32(node_of(3) + 4, node_of(1));
        require(!MagGameControlsGuest(m.view()).watched_controls(Handler), "bad prev link read as a list");
    }
    {
        Memory m = base;
        m.put32(Handler + 8, node_of(0));  // Head's prev must be the last node.
        require(!MagGameControlsGuest(m.view()).watched_controls(Handler), "bad head prev read as a list");
    }
    {
        Memory m = base;
        m.link(Handler + 4, {});
        const auto controls = MagGameControlsGuest(m.view()).watched_controls(Handler);
        require(controls && controls->empty(), "empty list not empty");
    }
    {
        Memory m = base;  // A node whose binding is zero is skipped, a non-pointer binding fails.
        m.put32(record_of(Jump) + 4, 0);
        require(MagGameControlsGuest(m.view()).watched_controls(Handler)->size() == OwnerControls.size() - 1, "unmapped node kept");
        m.put32(record_of(Jump) + 4, 0x1234);
        require(!MagGameControlsGuest(m.view()).watched_controls(Handler), "non-pointer binding accepted");
    }
    {
        Memory m = base;  // 257 nodes exceed the walk limit.
        std::vector<uint32_t> nodes;
        for (uint32_t i = 0; i < 257; ++i) {
            m.map(0x11000000 + i * 0x10, 0x10);
            nodes.push_back(0x11000000 + i * 0x10);
        }
        m.link(Handler + 4, nodes);
        require(!MagGameControlsGuest(m.view()).watched_controls(Handler), "overlong list accepted");
        nodes.pop_back();
        m.link(Handler + 4, nodes);
        require(MagGameControlsGuest(m.view()).watched_controls(Handler).has_value(), "256-node list rejected");
    }
    {
        Memory m = base;
        m.put32(Registered + 0x10 + 4, Registered + 0x10);
        require(!MagGameControlsGuest(m.view()).registration_count(Handler), "malformed registered list counted");
        require(!MagGameControlsGuest(m.view()).resolve_owner(Handler, true), "owner resolved over a malformed list");
    }
    {
        Memory m = base;  // Removal pending: only for the handler being processed; unreadable is unknown.
        MagGameControlsGuest guest(m.view());
        require(guest.removal_pending(Handler) == std::optional<bool>(false), "idle handler pending");
        m.put32(Processing + 0x2F0, Handler);
        m.put8(Processing + 0x2F4, 1);
        require(guest.removal_pending(Handler) == std::optional<bool>(true), "deferred removal not seen");
        m.bytes.erase(Processing + 0x2F4);
        require(!guest.removal_pending(Handler), "unreadable deferral known");
    }
    {
        Memory m = base;  // Neutral look reads all four channels.
        MagGameControlsGuest guest(m.view());
        require(guest.neutral_look(Handler) == std::optional<bool>(true), "neutral look");
        m.putf(InputManager + 0x7E0 + 4 * 21, 0.25f);
        require(guest.neutral_look(Handler) == std::optional<bool>(false), "deflected look");
        m.put32(record_of(LookTokens[3]) + 4, 0);
        require(!guest.neutral_look(Handler), "three look channels answered");
    }
}

// One UI package (flags at +0x40, element records from +4 to +8) in the UI manager's package
// vector, holding `count` empty element records.
constexpr uint32_t PackageVector = 0x10068000;
void ui_package(Memory& m, uint32_t count, bool active) {
    m.map(Packages, 0x44);
    m.put32(Packages + 4, Elements);
    m.put32(Packages + 8, Elements + count * 0x28);
    m.put32(Packages + 0x40, active ? 2 : 0);
    m.put32(PackageVector, Packages);
    m.put32(UiManager + 0x88, PackageVector);
    m.put32(UiManager + 0x8C, PackageVector + 4);
    m.map(Elements, count * 0x28);
}
// Element `i` of package 0: a UI element with the given vtable pair and an embedded handler.
uint32_t ui_element(Memory& m, uint32_t i, uint32_t primary, uint32_t secondary, bool enabled) {
    const uint32_t element = 0x10090000 + i * 0x100, properties = element + 0x80;
    m.put32(Elements + i * 0x28 + 0x24, element);
    m.map(element, 0xC4);
    m.put32(element, primary);
    m.put32(element + 4, secondary);
    m.link(element + 8, {});
    m.put8(element + 4 + 0x40, enabled);
    m.put32(element + 0x50, properties);
    m.put32(properties + 0x40, 2);
    m.put32(secondary + 8, BaseDescriptor);
    return element;
}

void routes() {
    Memory base;
    build_world(base);
    {
        MagGameControlsGuest guest(base.view());
        const auto gameplay = guest.gameplay_routes();
        require(gameplay && gameplay->empty(), "no UI must allow gameplay without routes");
        const auto system = guest.system_routes();
        require(system && *system == std::vector<uint32_t>{Handler}, "system routes must list the owner's handler only");
    }
    {
        Memory m = base;
        m.put32(Pause + 0x9C0, 1);
        require(!MagGameControlsGuest(m.view()).gameplay_routes(), "paused game allowed gameplay");
        m.bytes.erase(Pause + 0x9C0);
        require(!MagGameControlsGuest(m.view()).gameplay_routes(), "unreadable pause allowed gameplay");
    }
    Memory ui = base;
    ui_package(ui, 2, true);
    {
        Memory m = ui;
        ui_element(m, 0, 0x01A00000, 0x01A00040, true);
        require(!MagGameControlsGuest(m.view()).gameplay_routes(), "unknown element type allowed gameplay");
    }
    {
        Memory m = ui;  // Unknown type behind an inactive package is not examined.
        ui_element(m, 0, 0x01A00000, 0x01A00040, true);
        m.put32(Packages + 0x40, 0);
        require(MagGameControlsGuest(m.view()).gameplay_routes().has_value(), "inactive package examined");
    }
    {
        Memory m = ui;
        const uint32_t element = ui_element(m, 0, 0x01A4FCB8, 0x01A4FCF8, true);
        m.put32(0x01A4FCF8 + 12, 0x01AE28D8);
        m.put32(0x01AE28D8, 0x00F2AD8C);
        m.put32(0x01AE28D8 + 4, 0x01B35B20);
        const auto gameplay = MagGameControlsGuest(m.view()).gameplay_routes();
        require(gameplay && *gameplay == std::vector<uint32_t>{element + 4}, "scripted element did not route");
        const auto system = MagGameControlsGuest(m.view()).system_routes();
        require(system && system->size() == 2 && (*system)[1] == element + 4, "scripted element missing from system routes");
        m.put32(0x01AE28D8, 0x00F2AD90);
        require(!MagGameControlsGuest(m.view()).gameplay_routes(), "scripted element with a foreign callback routed");
    }
    {
        Memory m = ui;
        const uint32_t element = ui_element(m, 0, 0x01A49828, 0x01A49864, true);
        require(MagGameControlsGuest(m.view()).gameplay_routes()->empty(), "idle plain element blocked gameplay");
        m.map(0x100A0000, 8);
        m.link(element + 8, {0x100A0000});
        require(!MagGameControlsGuest(m.view()).gameplay_routes(), "plain element with watched controls allowed gameplay");
        m.link(element + 8, {});
        m.put32(element + 4 + 0x48, 1);
        require(!MagGameControlsGuest(m.view()).gameplay_routes(), "plain element with a mapped mask allowed gameplay");
        m.put8(element + 4 + 0x40, 0);
        require(MagGameControlsGuest(m.view()).gameplay_routes()->empty(), "disabled plain element blocked gameplay");
    }
    {
        Memory m = base;  // The UI manager's handler must be registered exactly once.
        m.link(InputManager + 0x2C, {Registered + 0x10});
        require(!MagGameControlsGuest(m.view()).system_routes(), "unregistered UI handler accepted");
    }
    {
        Memory m = base;  // An enabled handler listed twice fails.
        m.map(Registered + 0x20, 0x10);
        m.put32(Registered + 0x28, Handler);
        m.link(InputManager + 0x2C, {Registered, Registered + 0x10, Registered + 0x20});
        require(!MagGameControlsGuest(m.view()).system_routes(), "doubly listed handler accepted");
    }
}

void full_tick() {
    Harness h;
    h.idle_tick();
    require(h.status() == Attached, "first tick did not attach on foot");
    require(capture_on && mouse_on, "desktop and mouse capture not requested");
    mag_controls_push_event({{InputSource::Keyboard, 44}, true, time_ns()});  // Space: Jump.
    mag_controls_push_event({{InputSource::Mouse, 1}, true, time_ns()});      // Right button: Aim.

    h.begin_tick();
    h.enter_handler();
    require(h.recognize(Jump), "Jump recognition stayed native");
    const auto tuple = h.tuple(Jump);
    const uint32_t bits = uint32_t(tuple[12]) << 24 | uint32_t(tuple[13]) << 16 | uint32_t(tuple[14]) << 8 | tuple[15];
    require(mag_guest_tuple_value(tuple) == 1.0f, "published value");
    // With no press delay a held key is Pressed at once: Down and Press in the same update.
    require(mag_guest_tuple_phase(tuple) == 4, "published phase is not Pressed");
    require((bits & 0x0002) && (bits & 0x0080), "published events lack Down and Press");
    require(!(bits & ~0x3FFFu), "published events outside the game's bits");
    require(h.cpu.gpr[3] == bits && h.cpu.gpr[11] == 0, "registers do not carry the published events");
    // The watched alias token is recognized as Aim.
    require(mag_game_controls_token_action(AimAlias) == Aim, "alias table");
    require(h.recognize(AimAlias) && mag_guest_tuple_value(h.tuple(AimAlias)) == 1.0f, "Aim alias not recognized");
    // Native path: nothing offered, no entry, Auto mode, no remap.
    const auto reload_before = h.tuple(Reload);
    require(!h.recognize(Reload), "unoffered Reload replaced");
    require(h.tuple(Reload) == reload_before, "native path wrote a tuple");
    require(h.cpu.gpr[11] == 0xDEAD, "native path wrote registers");
    // A system button on the owner's handler also stays native without an offer.
    require(!h.recognize(Start), "unoffered Start replaced");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    require(!mag_controls_assist_allowed(mag_controls_current_policy()), "accepted KBM action left aim assist on");

    // Release: Up is published, and the observed release is not offered again.
    mag_controls_push_event({{InputSource::Keyboard, 44}, false, time_ns()});
    h.begin_tick();
    h.enter_handler();
    require(h.recognize(Jump), "Jump release stayed native");
    require(mag_guest_tuple_value(h.tuple(Jump)) == 0.0f && (h.cpu.gpr[3] & 0x0004), "release not published as Up");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    h.begin_tick();
    h.enter_handler();
    require(!mag_controls_offer(h.key(), Jump), "observed Jump release was offered again");
    require(h.recognize(Jump), "known Jump entry no longer recognized");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    require(h.status() == Attached, "status after ticks");
}

// A scripted UI element routed during gameplay, watching Jump's channel. Returns its handler.
uint32_t route_handler(Memory& m, uint32_t& record) {
    ui_package(m, 1, true);
    const uint32_t element = ui_element(m, 0, 0x01A4FCB8, 0x01A4FCF8, true);
    m.put32(0x01A4FCF8 + 12, 0x01AE28D8);
    m.put32(0x01AE28D8, 0x00F2AD8C);
    m.put32(0x01AE28D8 + 4, 0x01B35B20);
    const uint32_t node = 0x100B0000, binding = 0x100B0100;
    m.map(node, 0x24);
    m.map(binding, 0x0C);
    m.put32(binding + 8, 10);
    record = node + Record;
    m.put32(record, 0x12345678);
    m.put32(record + 4, binding);
    m.put32(record + 8, Tuning);
    m.link(element + 8, {node});
    return element + 4;
}

void route_recognition() {
    Harness h;
    uint32_t record = 0;
    const uint32_t route = route_handler(h.m, record);
    require(h.idle_tick() == Attached, "UI route blocked gameplay attachment");
    mag_controls_push_event({{InputSource::Keyboard, 44}, true, time_ns()});
    h.begin_tick();
    h.enter_handler();
    h.fire(Hook::HandlerExit);
    h.enter_handler(route);
    require(h.recognize_record(record, route), "route handler recognition stayed native");
    const auto published = h.tuple_at(record);
    require(mag_guest_tuple_value(published) == 1.0f && mag_guest_tuple_phase(published) == 4, "route tuple");
    h.fire(Hook::HandlerExit);
    require(mag_controls_assist_allowed(mag_controls_current_policy()), "route recognition accepted gameplay input");
    // The owner's own Jump is held by the adapter; the route's control is not.
    h.enter_handler();
    require(h.recognize(Jump), "owner Jump stayed native");
    h.fire(Hook::HandlerExit);
    h.cpu.gpr[3] = Handler;
    h.fire(Hook::HandlerRefresh);  // Native map change: cancel and give back held controls.
    h.fire(Hook::HandlerRefreshed);
    require(h.status() == std::string("native control map changed; waiting for fresh input"), "refresh did not cancel");
    require(h.tuple(Jump) == mag_guest_neutral_tuple(), "cancel kept the owner's Jump");
    require(h.tuple_at(record) == published, "cancel neutralised a route control the adapter never held");
    h.fire(Hook::PollExit);
    h.enter_actor();
    h.end_tick();
}

void mouse_look() {
    Harness h;
    h.idle_tick();
    mag_controls_set_window_capture(true, true);
    mag_controls_push_relative_mouse(100, 0);
    h.m.putf(Actor + 0x184, 0.7f);
    h.m.putf(Actor + 0x18C, -0.4f);
    h.m.putf(Actor + 0x188, 0.25f);

    h.begin_tick();
    h.enter_handler();
    h.end_poll();
    h.enter_actor();
    h.cpu.gpr[30] = Logic;
    h.cpu.gpr[31] = State;
    h.cpu.fpr[31] = 1.0 / 30;
    h.fire(Hook::Prepare);
    require(h.status() == std::string("on-foot mouse prepared"), "mouse not prepared");
    // Mouse motion: the stick's look rates are replaced, yaw by the wake input (first one positive).
    require(h.m.getf(Actor + 0x184) == 0.001f && h.m.getf(Actor + 0x18C) == 0.0f, "look-rate inputs not replaced");
    h.cpu.gpr[3] = Actor;
    h.cpu.lr = 0x0061E7B4;
    h.fire(Hook::YawRateEnter);
    h.cpu.fpr[1] = 1.0;
    h.fire(Hook::YawDamage);
    h.fire(Hook::YawRateExit);
    h.cpu.gpr[3] = Actor;
    h.fire(Hook::BasicYaw);
    const float expected = float(0.25f + -(100 * MouseLookSettings{}.radians_per_count));
    require(h.m.getf(Actor + 0x188) == expected, "yaw request did not receive the flipped mouse yaw");
    h.fire(Hook::BasicYaw);
    require(h.m.getf(Actor + 0x188) == expected, "mouse yaw consumed twice");
    // No vertical motion: basic pitch is left alone.
    h.cpu.gpr[31] = Actor;
    h.cpu.fpr[31] = 0.5;
    h.fire(Hook::BasicPitch);
    require(h.cpu.fpr[31] == 0.5, "pitch changed without vertical motion");
    h.end_tick();
    // Without new motion the latch is gone after the tick.
    h.m.putf(Actor + 0x188, 0.25f);
    h.begin_tick();
    h.enter_handler();
    h.end_poll();
    h.enter_actor();
    h.cpu.gpr[3] = Actor;
    h.fire(Hook::BasicYaw);
    require(h.m.getf(Actor + 0x188) == 0.25f, "stale mouse sample reused");
    h.end_tick();

    // The wake input flips sign at every prepared frame with motion (vertical motion too), so the
    // turn it adds cancels; a prepared frame without motion writes zero and keeps the sign.
    const auto prepared = [&](double dx, double dy) {
        if (dx || dy) mag_controls_push_relative_mouse(dx, dy);
        h.m.putf(Actor + 0x184, 0.7f);
        h.m.putf(Actor + 0x18C, -0.4f);
        h.begin_tick();
        h.enter_handler();
        h.end_poll();
        h.enter_actor();
        h.cpu.gpr[30] = Logic;
        h.cpu.gpr[31] = State;
        h.cpu.fpr[31] = 1.0 / 30;
        h.fire(Hook::Prepare);
        require(h.status() == std::string("on-foot mouse prepared"), "mouse not prepared");
        require(h.m.getf(Actor + 0x18C) == 0.0f, "pitch look-rate input not cleared");
        const float yaw = h.m.getf(Actor + 0x184);
        h.end_tick();
        return yaw;
    };
    require(prepared(0, 40) == -0.001f, "vertical motion did not wake with the flipped sign");
    require(prepared(0, 0) == 0.0f, "a frame without motion wrote a wake input");
    require(prepared(-30, 0) == 0.001f, "the wake sign did not keep alternating");
}

// The mouse never writes a value it cannot bound into the game (7.5): a consumer value that is no
// angle is left exactly as the game holds it, without cancelling, a damage modifier that is no
// fraction is refused, and one sample's step is clamped to half a turn.
void mouse_look_bounds() {
    Harness h;
    h.idle_tick();
    mag_controls_set_window_capture(true, true);
    const auto tick = [&](double dx, double dy, float request) {
        mag_controls_push_relative_mouse(dx, dy);
        h.m.putf(Actor + 0x188, request);
        h.begin_tick();
        h.enter_handler();
        h.end_poll();
        h.enter_actor();
        h.cpu.gpr[30] = Logic;
        h.cpu.gpr[31] = State;
        h.cpu.fpr[31] = 1.0 / 30;
        h.fire(Hook::Prepare);
        require(h.status() == std::string("on-foot mouse prepared"), "mouse not prepared");
        h.cpu.gpr[3] = Actor;
        h.cpu.lr = 0x0061E7B4;
        h.fire(Hook::YawRateEnter);
        h.cpu.fpr[1] = 1.0;
        h.fire(Hook::YawDamage);
        h.fire(Hook::YawRateExit);
        h.cpu.gpr[3] = Actor;
        h.fire(Hook::BasicYaw);
        h.cpu.gpr[31] = Actor;
    };
    const float nan = std::numeric_limits<float>::quiet_NaN();
    tick(100, 40, nan);
    require(std::isnan(h.m.getf(Actor + 0x188)), "a yaw request that is no angle was changed");
    h.cpu.fpr[31] = std::numeric_limits<double>::infinity();
    h.cpu.fpr[1] = 1.0;
    require(!h.fire(Hook::BasicPitch) && std::isinf(h.cpu.fpr[31]), "a pitch that is no angle was changed");
    require(h.status() == std::string("on-foot mouse prepared"), "the game's own value cancelled the adapter");
    h.end_tick();
    tick(100, 40, 3.0e7f);
    require(h.m.getf(Actor + 0x188) == 3.0e7f, "a yaw request beyond any angle was changed");
    h.cpu.fpr[31] = 0.5;
    h.cpu.fpr[1] = 1.0e30;  // No damage modifier: the register did not hold one.
    h.fire(Hook::BasicPitch);
    require(h.cpu.fpr[31] == 0.5, "pitch scaled by a modifier that is no fraction");
    h.end_tick();
    // A flick far beyond half a turn in one sample turns half a turn.
    tick(1.0e9, 0, 0.25f);
    require(h.m.getf(Actor + 0x188) == float(0.25 - 3.14159265358979323846), "one sample turned more than half a turn");
    h.end_tick();
}

// The aim-assist seams as the game reaches them: r3 the record or the camera, r4 the actor or the camera.
struct Assist {
    Harness& h;
    uint32_t target(uint32_t camera) { return h.m.get32(camera + CameraTargetField); }
    bool eligibility(uint32_t camera = Camera) {
        h.cpu.gpr[3] = camera + AssistRecord;
        h.cpu.gpr[4] = target(camera);
        const bool answered = h.fire(Hook::AssistEligibility);
        require(h.cpu.gpr[3] == (answered ? 0 : camera + AssistRecord), "eligibility result register");
        return answered;
    }
    bool adhesion(uint32_t camera = Camera) {
        h.m.putf(Outputs, 5.0f);
        h.m.putf(Outputs + 4, 5.0f);
        h.cpu.gpr[3] = camera + AssistRecord;
        h.cpu.gpr[4] = target(camera);
        h.cpu.gpr[6] = Outputs;
        h.cpu.gpr[7] = Outputs + 4;
        const bool answered = h.fire(Hook::AssistAdhesion);
        require(h.cpu.gpr[3] == (answered ? 0 : camera + AssistRecord), "adhesion result register");
        const float expected = answered ? 0.0f : 5.0f;
        require(h.m.getf(Outputs) == expected && h.m.getf(Outputs + 4) == expected, "adhesion outputs");
        return answered;
    }
    double friction(Hook event, uint32_t camera = Camera) {
        h.cpu.gpr[3] = camera;
        h.cpu.fpr[1] = 0.3;
        h.fire(event);
        return h.cpu.fpr[1];
    }
    void cleanup(uint32_t camera = Camera) {
        h.cpu.gpr[3] = camera + AssistRecord;
        h.cpu.gpr[4] = camera;
        h.fire(Hook::AssistCleanupEnter);
        h.fire(Hook::AssistCleanupExit);
    }
    void all(bool denied, uint32_t camera, const char* why) {
        const double scale = denied ? 1.0 : 0.3;
        if (eligibility(camera) != denied || adhesion(camera) != denied ||
            friction(Hook::AssistFrictionYaw, camera) != scale || friction(Hook::AssistFrictionPitch, camera) != scale)
            throw std::runtime_error(why);
    }
};

void aim_assist() {
    Harness h;
    Assist a{h};
    h.idle_tick();
    mag_controls_push_event({{InputSource::Keyboard, 44}, true, time_ns()});
    h.begin_tick();
    h.enter_handler();
    require(h.recognize(Jump), "Jump not recognized");
    h.end_poll();
    h.enter_actor();
    a.all(true, Camera, "KBM use left assist on");
    a.all(false, OtherCamera, "a foreign camera was denied");
    // Another actor's query against the player's own record is not the player's either.
    h.cpu.gpr[3] = Camera + AssistRecord;
    h.cpu.gpr[4] = OtherActor;
    require(!h.fire(Hook::AssistEligibility), "another actor's query was denied");
    h.end_tick();

    // Controller mode allows assist at once, but the remembered denial lasts until a clean cleanup.
    auto profile = mag_game_controls_default_profile();
    profile.mode = InputMode::Controller;
    h.adapter->request_profile(profile);
    h.begin_tick();
    require(h.status() != std::string(Attached), "profile change did not cancel");
    h.enter_handler();
    h.end_poll();
    h.enter_actor();
    require(mag_controls_assist_allowed(mag_controls_current_policy()), "controller mode denies assist");
    a.all(true, Camera, "remembered denial dropped before cleanup");
    // Every field the game's own reset writes keeps the denial while it holds assist motion.
    std::vector<std::pair<uint32_t, float>> fields = {{0, 0}, {4, 0}, {8, 1}, {0x30, 0}, {0x34, 0}, {0x38, 0}, {0x3C, 1}};
#if defined(MAG_RETAIL_V212)
    fields.insert(fields.end(), {{0x0C, 1}, {0x10, 1}, {0x40, 0}, {0x44, 0}});
#endif
    for (const auto& [offset, clean] : fields) {
        h.m.putf(Camera + AssistRecord + offset, 0.5f);
        a.cleanup();
        require(a.eligibility(), "unclean cleanup cleared the denial");
        h.m.putf(Camera + AssistRecord + offset, clean);
    }
    // Words the reset leaves alone do not.
#if defined(MAG_RETAIL_V212)
    h.m.putf(Camera + AssistRecord + 0x14, 0.5f);
    h.m.putf(Camera + AssistRecord + 0x18, 0.5f);
#else
    h.m.putf(Camera + AssistRecord + 0x0C, 0.5f);
#endif
    a.cleanup();
    a.all(false, Camera, "clean cleanup kept the denial");
    h.end_tick();
}

// A session that only ever used the controller keeps the game's assist, in Auto and in Controller mode.
void aim_assist_controller() {
    for (InputMode mode : {InputMode::Auto, InputMode::Controller}) {
        auto profile = mag_game_controls_default_profile();
        profile.mode = mode;
        Harness h(profile);
        Assist a{h};
        h.idle_tick();
        h.begin_tick();
        h.enter_handler();
        h.end_poll();
        h.enter_actor();
        h.m.putf(Camera + AssistRecord + 8, 0.25f);  // The game's own friction on a target.
        h.m.put32(Camera + AssistRecord, 0x00050006);
        const auto before = h.m.bytes;
        a.cleanup();
        require(h.m.bytes == before, "the assist update seam wrote guest memory");
        a.all(false, Camera, "a controller player lost native assist");
        a.all(false, OtherCamera, "a foreign camera lost native assist");
        h.end_tick();
    }
}

// A player with a controller beside the keyboard and mouse: the physical look stick, as the host layer
// and the game's own look channels report it, and whole ticks that ask every assist seam. The camera's
// update answers a refused eligibility with the clean record, as the game's does.
struct AssistPlayer {
    Harness h;
    Assist a{h};
    int device = 0;
    double stick = 0;
    bool connected = true;
    bool asked_late = false;  // a friction seam also runs after the camera's update
    uint32_t camera = Camera;  // the active one: only it is updated and asked
    explicit AssistPlayer(ControlsProfile profile = mag_game_controls_default_profile()) : h(profile) {
        h.idle_tick();
        mag_controls_set_window_capture(true, true);
        mag_input_capture_controller_open(&device, 0);
    }
    void sample() {
        mag_input_capture_backend_begin();
        mag_input_capture_controller_attached(&device, connected);
        for (unsigned axis = 0; connected && axis < 6; ++axis)
            mag_input_capture_controller_axis(&device, axis, axis == MAG_INPUT_LOOK_X ? int32_t(stick * 32767) : 0);
        for (unsigned button = 0; connected && button < 32; ++button) mag_input_capture_controller_button(&device, button, 0);
        h.m.putf(InputManager + ChannelValues + 4 * 21, float(std::max(0.0, connected ? stick : 0.0)));  // turnright
    }
    // One tick; `read` runs the handlers' recognitions. Returns whether the friction seam, asked before
    // the camera's update as the game does, left assist on.
    template <typename Read>
    bool tick(Read&& read) {
        h.fire(Hook::OuterEnter);
        h.fire(Hook::PollEnter);
        ++h.polls;
        sample();
        h.fire(Hook::SampleSeal);
        read();
        h.end_poll();
        h.enter_actor();
        const bool on = a.friction(Hook::AssistFrictionYaw, camera) == 0.3;
        h.cpu.gpr[3] = camera + AssistRecord;
        h.cpu.gpr[4] = camera;
        h.fire(Hook::AssistCleanupEnter);
        const bool denied = a.eligibility(camera);
        require(denied == !on, "friction and eligibility disagree within a tick");
        h.m.put32(camera + AssistRecord, denied ? 0 : 0x00050006);  // the game's own target
        h.m.putf(camera + AssistRecord + 8, denied ? 1.0f : 0.25f);
        h.cpu.gpr[3] = 0xDEAD;
        h.fire(Hook::AssistCleanupExit);
        if (asked_late) a.friction(Hook::AssistFrictionYaw, camera);
        h.end_tick();
        return on;
    }
    bool tick() {
        return tick([&] {
            h.enter_handler();
            h.recognize(Jump);
            h.recognize(Fire);
        });
    }
    static void settle() { std::this_thread::sleep_for(std::chrono::nanoseconds(MagControlsKbmSettleNs) + std::chrono::milliseconds(20)); }
    static bool allowed() { return mag_controls_assist_allowed(mag_controls_current_policy()); }
};
// The prompts' device says nothing to aim assist: while the mouse aims, a controller at rest, drifting or
// with a button pressed gives no assist back. Only its stick pushed anew does, as ever.
void aim_assist_ignores_prompt_device() {
    AssistPlayer p;
    require(p.tick() && p.tick(), "a controller session lost native assist");
    mag_controls_push_relative_mouse(40, 0);
    mag_controls_push_event({{InputSource::Mouse, 0}, true, time_ns()});
    mag_controls_push_event({{InputSource::Mouse, 0}, false, time_ns()});
    require(!p.tick(), "mouse look kept assist");
    AssistPlayer::settle();
    for (int i = 0; i < 10; ++i) require(!p.tick() && !AssistPlayer::allowed(), "a controller at rest gave assist back");
    require(mag_controls_last_device() == InputDevice::KeyboardMouse, "a controller at rest took over the prompts");
    mag_controls_note_controller({}, true);
    require(mag_controls_last_device() == InputDevice::Controller, "a press is the controller, for the prompts");
    for (int i = 0; i < 10; ++i) require(!p.tick() && !AssistPlayer::allowed(), "the prompts' device gave assist back");
    p.stick = 0.7;
    require(p.tick() && AssistPlayer::allowed(), "a fresh stick did not restore assist");
}
void aim_assist_handback() {
    AssistPlayer p;
    require(p.tick() && p.tick(), "a controller session lost native assist");
    // The mouse turns it off in the tick that carries its motion, with the game's motion in progress.
    mag_controls_push_relative_mouse(40, 0);
    require(!p.tick(), "mouse look kept assist");
    require(!p.tick(), "assist came back by itself");
    // The stick, after the settle time: back in the tick that carries it, as the last denied update
    // left a clean record.
    AssistPlayer::settle();
    p.stick = 0.7;
    require(p.tick() && AssistPlayer::allowed(), "a fresh stick did not restore assist in its own tick");
    require(p.tick(), "assist did not stay with the stick");
    // A seam asked again after the denied update remembers the denial for one more assist update.
    p.stick = 0;
    mag_controls_push_relative_mouse(1, 0);
    require(!p.tick(), "the mouse did not revoke assist");
    AssistPlayer::settle();
    p.asked_late = true;
    require(!p.tick(), "the denial ended by itself");
    p.asked_late = false;
    p.stick = 0.7;
    require(!p.tick() && AssistPlayer::allowed(), "a remembered denial was dropped before a clean update");
    require(p.tick(), "assist took more than one assist update to return");
    // Mouse again, stick still pushed: off in the same tick, and the held stick does not win it back.
    mag_controls_push_relative_mouse(1, 0);
    require(!p.tick(), "the mouse did not revoke assist at once");
    AssistPlayer::settle();
    require(!p.tick() && !p.tick() && !AssistPlayer::allowed(), "a stick held since the mouse moved restored assist");
    // A key held with fresh pushes stays denied; after its release the stick must be pushed again.
    mag_controls_push_event({{InputSource::Keyboard, 44}, true, time_ns()});
    p.stick = 0;
    require(!p.tick(), "a key left assist on");
    AssistPlayer::settle();
    p.stick = 0.7;
    require(!p.tick() && !AssistPlayer::allowed(), "a held key and a fresh stick had assist");
    mag_controls_push_event({{InputSource::Keyboard, 44}, false, time_ns()});
    AssistPlayer::settle();
    require(!p.tick() && !p.tick(), "the key's release restored assist");
    // Pushed again straight after a key: waits for the settle time, then returns without another push.
    p.stick = 0;
    mag_controls_push_event({{InputSource::Keyboard, 44}, true, time_ns()});
    p.tick();
    mag_controls_push_event({{InputSource::Keyboard, 44}, false, time_ns()});
    p.tick();
    p.stick = 0.7;
    require(!p.tick() && !AssistPlayer::allowed(), "assist came back inside the settle time");
    AssistPlayer::settle();
    require(p.tick(), "the waiting stick did not restore assist");
    // Focus loss and return: nothing changes by itself, and KBM stays the device in use.
    mag_controls_push_relative_mouse(1, 0);
    require(!p.tick(), "the mouse did not revoke assist");
    mag_controls_set_window_capture(false, false);
    p.tick();
    mag_controls_set_window_capture(true, true);
    AssistPlayer::settle();
    require(!p.tick() && !p.tick(), "a stick held through a focus change restored assist");
    // Unplugged: no grant while it is gone, nor from a stick that is already pushed when it returns.
    p.connected = false;
    require(!p.tick() && !p.tick() && !AssistPlayer::allowed(), "a disconnect granted assist");
    p.stick = 0;
    p.connected = true;
    require(!p.tick(), "a reconnect granted assist");
    p.stick = 0.7;
    require(p.tick(), "the reconnected stick did not restore assist");
}
// The camera classes: each listed one is denied after the mouse and native for the controller; another
// player's camera of the same class and a class that is not listed are left alone either way. On v1.0
// only the character camera is listed, so the 2.12 vtables are unlisted ones there.
void aim_assist_cameras() {
    constexpr uint32_t Derived[] = {0x015596F0, 0x01559448, 0x01559530, 0x01559610};  // far, sprint, rope, ladder
    constexpr uint32_t Turret = 0x015584B8, Vehicle = 0x01558C90, Unknown = 0x01000000;
    std::vector<uint32_t> listed = {CameraVtable}, unlisted = {Turret, Vehicle, Unknown};
#if defined(MAG_RETAIL_V212)
    listed.insert(listed.end(), std::begin(Derived), std::end(Derived));
#else
    unlisted.insert(unlisted.end(), std::begin(Derived), std::end(Derived));
#endif
    for (const bool kbm : {false, true}) {
        Harness h;
        Assist a{h};
        h.idle_tick();
        mag_controls_set_window_capture(true, true);
        if (kbm) mag_controls_push_relative_mouse(40, 0);
        h.begin_tick();
        h.enter_handler();
        h.end_poll();
        h.enter_actor();
        require(mag_controls_assist_allowed(mag_controls_current_policy()) == !kbm, "the policy ignored the device");
        const auto check = [&](uint32_t vtable, bool denied) {
            h.m.put32(Camera, vtable);
            h.m.put32(OtherCamera, vtable);
            a.all(denied, Camera, denied ? "a listed camera kept assist after the mouse" : "a camera lost native assist");
            a.all(false, OtherCamera, "another player's camera was denied");
            a.cleanup();
        };
        for (const uint32_t vtable : listed) check(vtable, kbm);
        for (const uint32_t vtable : unlisted) check(vtable, false);
        h.end_tick();
    }
}

#if defined(MAG_RETAIL_V212)
// Walk, sprint, walk: the denial is kept per camera, so each camera hands assist back on its own.
void aim_assist_camera_change() {
    AssistPlayer p;
    constexpr uint32_t Walk = Camera, Run = OtherCamera;
    p.h.m.put32(Run, 0x01559448);
    p.h.m.put32(Run + CameraTargetField, Actor);
    require(p.tick(), "a controller session lost native assist");
    p.camera = Run;
    require(p.tick(), "the sprint camera lost native assist");
    // Denied on both cameras, and on the one that was not active when the mouse moved.
    mag_controls_push_relative_mouse(40, 0);
    require(!p.tick(), "the mouse left assist on in the sprint camera");
    p.camera = Walk;
    require(!p.tick(), "the denial did not follow the change to the walk camera");
    // Asked again after its update, the walk camera remembers the denial; the player then sprints.
    p.asked_late = true;
    require(!p.tick(), "the denial ended by itself");
    p.asked_late = false;
    p.camera = Run;
    AssistPlayer::settle();
    p.stick = 0.7;
    require(p.tick() && AssistPlayer::allowed(), "the walk camera's denial held the sprint camera back");
    require(p.tick(), "assist did not stay with the stick in the sprint camera");
    // Back to walking: at most the one update that resets the walk camera's record.
    p.camera = Walk;
    require(!p.tick(), "the walk camera's denial was dropped before a clean update");
    require(p.tick(), "assist took more than one assist update to return");
    p.camera = Run;
    require(p.tick(), "assist was lost on the next sprint");
    mag_controls_push_relative_mouse(1, 0);
    require(!p.tick(), "the mouse did not revoke assist");
}
#endif

// KBM mode denies from the first query, before any key was used, on every camera class that runs the update.
void aim_assist_kbm_mode() {
    auto profile = mag_game_controls_default_profile();
    profile.mode = InputMode::KBM;
    Harness h(profile);
    Assist a{h};
    h.idle_tick();
    h.begin_tick();
    h.enter_handler();
    h.end_poll();
    h.enter_actor();
    a.all(true, Camera, "KBM mode left assist on");
    a.cleanup();
    a.all(true, Camera, "a clean cleanup allowed assist in KBM mode");
    h.m.put32(OtherCamera + CameraTargetField, Actor);  // A second camera of the player.
    h.cpu.gpr[3] = OtherCamera;
    h.cpu.fpr[1] = 0.3;
    h.fire(Hook::AssistFrictionYaw);
    require(h.cpu.fpr[1] == 1.0, "the player's second camera kept friction");
#if defined(MAG_RETAIL_V212)
    h.m.put32(Camera, 0x015596F0);
    a.all(true, Camera, "the far character camera kept assist");
#endif
    h.m.put32(Camera, 0x01000000);
    a.all(false, Camera, "an unknown camera class was denied");
    h.m.put32(Camera, CameraVtable);
    // Handler updates more than a second apart print the trace line, when the trace is on.
    h.end_tick();
    std::this_thread::sleep_for(std::chrono::milliseconds(1100));
    h.idle_tick();
}

void lifecycle() {
    Harness h;
    h.idle_tick();
    require(h.status() == Attached, "first tick did not attach");
    // Removal of the owner's handler cancels and tombstones it.
    h.cpu.gpr[4] = Handler;
    h.fire(Hook::HandlerRemove);
    h.fire(Hook::HandlerRemoveExit);
    require(h.status() == std::string("owned input handler removed"), "removal did not cancel");
    require(h.idle_tick() == "input handler awaiting valid registration", "tombstoned handler attached");
    require(h.status() == std::string("local actor has no current input poll"), "actor update without a frame");
    // Re-registration that proves a single registration lifts the tombstone.
    const auto add = [&]() {
        h.m.link(InputManager + 0x2C, {Registered});
        h.cpu.gpr[3] = InputManager;
        h.cpu.gpr[4] = Handler;
        h.fire(Hook::HandlerAdd);
        h.m.link(InputManager + 0x2C, {Registered, Registered + 0x10});
        h.cpu.gpr[3] = Handler;
        h.fire(Hook::HandlerAdded);
        h.cpu.gpr[3] = Handler;
        h.fire(Hook::HandlerRefresh);
        h.fire(Hook::HandlerRefreshed);
    };
    add();
    h.idle_tick();
    require(h.status() == Attached, "proven registration did not lift the tombstone");
    // An addition while another handler is being removed (deferred) is not proof.
    h.cpu.gpr[4] = Handler;
    h.fire(Hook::HandlerRemove);
    h.m.put32(Processing + 0x2F0, Handler);
    h.m.put8(Processing + 0x2F4, 1);
    add();
    h.m.put32(Processing + 0x2F0, 0);
    h.m.put8(Processing + 0x2F4, 0);
    require(h.idle_tick() == "input handler awaiting valid registration", "pending removal lifted the tombstone");
    add();
    h.idle_tick();
    require(h.status() == Attached, "second proven registration did not attach");
    // Reconstruction: the handler must read as freshly constructed before re-registration counts.
    h.cpu.gpr[3] = Handler;
    h.cpu.gpr[4] = 0;
    h.cpu.gpr[5] = 0;
    h.fire(Hook::HandlerConstruct);
    require(h.status() == std::string("owned input handler reconstructed"), "reconstruction did not cancel");
    h.fire(Hook::HandlerConstructed);  // Still holds its old watched list: not fresh.
    add();
    require(h.idle_tick() == "input handler awaiting valid registration", "unfresh construction lifted the tombstone");
    const uint32_t first = h.m.get32(Handler + 4), last = h.m.get32(Handler + 8);
    h.cpu.gpr[3] = Handler;
    h.cpu.gpr[4] = 0;  // Priority and slot of the new construction.
    h.cpu.gpr[5] = 0;
    h.fire(Hook::HandlerConstruct);
    h.m.link(Handler + 4, {});
    h.fire(Hook::HandlerConstructed);
    h.m.put32(Handler + 4, first);
    h.m.put32(Handler + 8, last);
    h.m.put32(first + 4, Handler + 4);
    h.m.put32(last, Handler + 4);
    add();
    require(h.idle_tick() == Attached, "fresh construction and registration did not attach");
    // Removal of an untracked handler changes nothing.
    h.cpu.gpr[4] = 0x10123450;
    h.fire(Hook::HandlerRemove);
    require(h.status() == Attached, "foreign handler removal cancelled");
    // A refresh of the owner's handler without a pending addition cancels.
    h.cpu.gpr[3] = Handler;
    h.fire(Hook::HandlerRefresh);
    h.fire(Hook::HandlerRefreshed);
    require(h.status() == std::string("native control map changed; waiting for fresh input"), "refresh did not cancel");
}

// Leaving a match and joining others without a restart. Each new world builds the local handler
// afresh at the same address the last world's handler had. Retail 2.12's add refreshes the
// handler before it returns; v1.0's refreshes it only after. With either order, the adapter attaches
// again on the next spawn, however many joins failed in between.
void rejoin_scenario(bool refresh_inside_add) {
    Harness h;
    require(h.idle_tick() == Attached, "the first world did not attach");
    const uint32_t first = h.m.get32(Handler + 4), last = h.m.get32(Handler + 8);
    uint32_t generation = Generation;
    // The world ends: the handler leaves the input manager and is destroyed, and the local actor goes.
    const auto teardown = [&] {
        h.cpu.gpr[4] = Handler;
        h.fire(Hook::HandlerRemove);
        h.m.link(InputManager + 0x2C, {Registered});
        h.fire(Hook::HandlerRemoveExit);
        h.cpu.gpr[3] = Handler;
        h.fire(Hook::HandlerDestroy);
        h.fire(Hook::HandlerDestroyed);
        h.m.put32(ObjectManager + 0x44, 0);
    };
    // A new world: a new local actor generation, and the handler constructed fresh at the same
    // address, given its controls, then added to the input manager and refreshed.
    const auto build = [&](bool removal_pending = false) {
        const uint32_t handle = Index << 16 | ++generation;
        h.m.put32(ObjectManager + 0x44, handle);
        h.m.put32(Actor + 4, handle);
        h.cpu.gpr[3] = Handler;
        h.cpu.gpr[4] = 0;
        h.cpu.gpr[5] = 0;
        h.fire(Hook::HandlerConstruct);
        h.m.link(Handler + 4, {});
        h.fire(Hook::HandlerConstructed);
        h.m.put32(Handler + 4, first);
        h.m.put32(Handler + 8, last);
        h.m.put32(first + 4, Handler + 4);
        h.m.put32(last, Handler + 4);
        if (removal_pending) {
            h.m.put32(Processing + 0x2F0, Handler);
            h.m.put8(Processing + 0x2F4, 1);
        }
        h.cpu.gpr[3] = InputManager;
        h.cpu.gpr[4] = Handler;
        h.fire(Hook::HandlerAdd);
        h.m.link(InputManager + 0x2C, {Registered, Registered + 0x10});
        const auto refresh = [&] {
            h.cpu.gpr[3] = Handler;
            h.fire(Hook::HandlerRefresh);
            h.fire(Hook::HandlerRefreshed);
        };
        if (refresh_inside_add) {
            refresh();
            h.cpu.gpr[3] = 0;  // What the refresh left in r3, not the handler.
            h.fire(Hook::HandlerAdded);
        } else {
            h.cpu.gpr[3] = Handler;
            h.fire(Hook::HandlerAdded);
            refresh();
        }
        h.m.put32(Processing + 0x2F0, 0);
        h.m.put8(Processing + 0x2F4, 0);
    };
    const auto attaches = [&](const char* why) {
        // The first tick of a new world finds a new local owner and starts over; the next attaches,
        // and the actor update keeps it.
        for (int tick = 0; tick < 2 && h.status() != std::string(Attached); ++tick) h.idle_tick();
        require(h.status() == Attached, why);
    };

    teardown();
    require(h.status() == std::string("owned input handler removed"), "teardown did not cancel");
    require(h.idle_tick() != Attached && h.status() != std::string(Attached), "attached with no local actor");
    // A join that reached the pre-battle lobby, then dropped.
    build();
    require(h.status() == std::string("owned input handler reconstructed"), "reconstruction did not cancel");
    attaches("the pre-battle world did not attach");
    teardown();
    // A join closed while loading: built and torn down without a tick.
    build();
    teardown();
    // A join whose add happened while the game was still removing the handler is not proof.
    build(true);
    require(h.idle_tick() == "input handler awaiting valid registration", "pending removal lifted the tombstone");
    teardown();
    // The join that spawns.
    build();
    attaches("the spawned world did not attach again");
    require(h.idle_tick() == Attached && h.status() == std::string(Attached), "the spawned world lost its attachment");
}
void rejoin() { rejoin_scenario(true); }
void rejoin_refresh_after_add() { rejoin_scenario(false); }

void threads_and_errors() {
    Harness h;
    // Nothing happens before the first update tick or from another thread.
    h.enter_handler();
    require(h.status() == std::string("waiting for input poll"), "event before the first tick handled");
    h.cpu.thread = 1;
    h.fire(Hook::OuterEnter);
    h.cpu.thread = 2;
    h.fire(Hook::OuterEnter);
    h.fire(Hook::PollEnter);
    h.fire(Hook::SampleSeal);
    h.enter_handler();
    require(h.status() == std::string("waiting for input poll"), "second thread attached the frame");
    h.cpu.thread = 1;
    h.fire(Hook::OuterExit);
    // Outside an update tick the owning thread is ignored too.
    h.fire(Hook::PollEnter);
    h.fire(Hook::SampleSeal);
    h.enter_handler();
    require(h.status() == std::string("waiting for input poll"), "event outside a tick handled");
    h.fire(Hook::HandlerExit);
    h.fire(Hook::PollExit);
    // A normal tick, then an invalid tuning record (low >= high) is an error: cancel and native.
    h.idle_tick();
    require(h.status() == Attached, "owner thread did not attach");
    h.m.putf(Tuning + 8, 1.0f);
    mag_controls_push_event({{InputSource::Keyboard, 44}, true, time_ns()});
    h.begin_tick();
    h.enter_handler();
    const auto before = h.tuple(Jump);
    require(!h.recognize(Jump), "invalid tuning replaced recognition");
    require(h.status() == std::string(Invalid) + ": invalid tuning record", "invalid tuning did not cancel with its reason");
    require(h.cpu.gpr[11] == 0xDEAD && h.tuple(Jump) == before, "failed recognition changed state");
    require(!capture_on && !mouse_on, "cancel kept desktop capture");
    // After the cancel the rest of the tick is inert.
    require(!h.recognize(Jump), "cancelled frame recognized");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    // Removing the guest's readability of the local actor stops attachment without an error.
    h.m.putf(Tuning + 8, 0.0f);
    h.m.bytes.erase(ObjectManager + 0x44);
    h.begin_tick();
    h.enter_handler();
    h.end_poll();
    require(h.status() == std::string("no supported local gameplay handler"), "missing owner not reported");
    h.end_tick();
    // Destroying the adapter stops it.
    h.adapter.reset();
}
}  // namespace


// A menu that takes the look channels before the player's handler releases the mouse lock while
// keyboard capture stays, once its hold has lasted three handler updates; look coming back locks
// the mouse again the same way. A one- or two-update flicker (a menu animating) changes nothing.
void menu_holds_look() {
    Harness h;
    h.idle_tick();
    auto update = [&](uint32_t consumed) {
        h.m.put32(Pad + 0x80, consumed);
        h.begin_tick();
        h.enter_handler();
        h.fire(Hook::HandlerExit);
        h.end_poll();
        h.end_tick();
    };
    constexpr uint32_t Look = 0xFu << 20;  // the look axes, channels 20..23
    update(0);
    require(capture_on && mouse_on, "gameplay locks the mouse");
    update(Look);
    update(Look);
    update(0);  // a flicker while the menu animates
    require(mouse_on, "a two-update flicker released the mouse lock");
    update(Look);
    update(Look);
    require(mouse_on, "the lock followed the menu before its hold was stable");
    update(Look);
    require(capture_on && !mouse_on, "a stable menu hold on look did not release the mouse lock");
    require(h.status() == std::string("on-foot input attached; a menu holds look"), "menu status not reported");
    // Each poll attaches again before the handler update: while the hold lasts nothing may ask for
    // the lock back, or the cursor would be captured and released once per frame.
    const int locks = mouse_lock_requests;
    update(Look);
    update(Look);
    require(!mouse_on && mouse_lock_requests == locks, "a held menu asked for the mouse lock again");
    update(0);
    update(Look);  // flicker on the way out
    update(0);
    update(0);
    require(!mouse_on, "the lock came back before look was stably free");
    update(0);
    require(capture_on && mouse_on, "look returning did not lock the mouse again");
    require(h.status() == std::string("on-foot Rust input attached"), "status did not return to gameplay");
}

// A menu that holds look while the player stays on foot (the in-match pause menu, the loadout
// screen) is served by the keyboard pad like any menu: the pad goes live once the hold is stable,
// the adapter takes over nothing on the menu's own handlers (their controls read the pad), the
// player's handler keeps its keys, and the pad is muted again once look returns.
void menu_holding_look_gets_the_pad() {
    Harness h;
    uint32_t record = 0;
    const uint32_t menu = route_handler(h.m, record);  // a scripted menu element on Jump's channel
    require(h.idle_tick() == Attached, "first tick did not attach on foot");
    const auto muted = [] { return mag_input_capture_keyboard_pad_muted() != 0; };
    require(muted(), "on foot the pad is muted");
    constexpr uint32_t Look = 0xFu << 20;
    auto update = [&](uint32_t consumed) {
        h.m.put32(Pad + 0x80, consumed);
        h.begin_tick();
        h.enter_handler();
        h.fire(Hook::HandlerExit);
        h.end_poll();
        h.end_tick();
    };
    update(Look);
    update(Look);
    update(Look);
    require(h.status() == std::string("on-foot input attached; a menu holds look"), "the menu hold was not taken");
    mag_controls_push_event({{InputSource::Keyboard, 44}, true, time_ns()});  // Space: Jump.
    h.begin_tick();  // the poll after the hold became stable
    require(!muted() && mag_input_capture_keyboard_owned(), "a menu holding look on foot did not get the pad");
    h.m.put32(Pad + 0x80, Look);
    h.enter_handler();
    require(h.recognize(Jump), "the player's handler lost its keys under the menu");
    h.fire(Hook::HandlerExit);
    h.enter_handler(menu);
    const auto before = h.tuple_at(record);
    require(!h.recognize_record(record, menu) && h.tuple_at(record) == before, "the adapter took over the menu's control");
    h.fire(Hook::HandlerExit);
    h.end_poll();
    h.end_tick();
    mag_controls_push_event({{InputSource::Keyboard, 44}, false, time_ns()});
    update(0);
    update(0);
    update(0);
    h.begin_tick();
    require(muted(), "look returning did not mute the pad again");
    h.end_poll();
    h.end_tick();
}

uint32_t watch(Memory& m, uint32_t handler, uint32_t slot, uint32_t token, uint32_t channel);

// Prompts name the player's own key for a system button only where that key works: what the adapter tells
// them (12.6), for each button on foot and in a menu, is what a menu element sees. An image without UI
// routes may or may not serve its elements.
void system_keys_told() {
    constexpr struct { uint32_t channel, key; } buttons[] = {{12, 41}, {13, 43}, {0, 82}, {1, 81}, {2, 80}, {3, 79}};
    for (const auto& button : buttons) {
        Harness h;
#if MAG_GAME_CONTROLS_UI_ROUTES
        uint32_t unused = 0;
        const uint32_t element = route_handler(h.m, unused);
        require(mag_input_capture_system_keys(0) == ~0u && mag_input_capture_system_keys(1) == ~0u, "listed elements are the adapter's");
#else
        // An element as the game updates it: the base update, registered with neither manager.
        const uint32_t element = 0x100E0000, vtable = 0x100E1000;
        handler_base(h.m, element, vtable, true);
        h.m.put32(vtable + UpdateSlot, BaseDescriptor);
        require(!mag_input_capture_system_keys(0) && !mag_input_capture_system_keys(1), "nothing is known of the elements yet");
#endif
        const uint32_t record = watch(h.m, element, 1, 0x2E8DE676, button.channel);
        // The player's own control says nothing about a menu's.
        const uint32_t own = watch(h.m, Handler, 2, 0xE88EB86F, 12);
        for (const int in_menu : {0, 1}) {
            if (in_menu) {
                h.m.put32(State, mag_guest::AwaitingSpawnStateVtable);
                h.m.put8(State + 0x10, mag_guest::AwaitingSpawnStateId);
            }
            h.idle_tick();
            require(mag_input_capture_keyboard_pad_muted() == !in_menu, "the pad serves the menu alone");
            const uint32_t before = mag_input_capture_system_keys(in_menu), other = mag_input_capture_system_keys(!in_menu);
            mag_controls_push_event({{InputSource::Keyboard, button.key}, true, time_ns()});
            h.begin_tick();
            h.enter_handler();
            h.recognize_record(own, Handler);
            require(mag_input_capture_system_keys(in_menu) == before, "the player's own control changed what is told");
            h.fire(Hook::HandlerExit);
            h.enter_handler(element);
            const bool pressed = h.recognize_record(record, element) && mag_guest_tuple_value(h.tuple_at(record)) == 1.0f;
            const uint32_t told = mag_input_capture_system_keys(in_menu);
            require(pressed == ((told >> button.channel & 1) != 0), "the key is told to work exactly where it does");
            require((told & ~(1u << button.channel)) == (before & ~(1u << button.channel)) && mag_input_capture_system_keys(!in_menu) == other,
                    "one button in one place tells nothing of another");
            if (MAG_GAME_CONTROLS_UI_ROUTES) require(pressed, "a listed element's button was not pressed");
            h.end_poll();
            h.end_tick();
            mag_controls_push_event({{InputSource::Keyboard, button.key}, false, time_ns()});
            h.idle_tick();
        }
    }
}

// The in-match pause menu holds look on foot and binds R3 to Kill Self on its own handler. Melee's keys (F,
// the player's R3 on keyboard and mouse) press that R3 too, while the pad's own R3 (G on the keyboard pad,
// or a controller's) keeps reaching it; the menu's other buttons still read the pad alone.
void menu_r3_kill_self() {
    Harness h;
    uint32_t jump_record = 0;
    const uint32_t menu = route_handler(h.m, jump_record);  // a menu element: Jump's channel ...
    const uint32_t r3 = watch(h.m, menu, 7, 0x516D9E2A, 19);  // ... and R3 (Melee's channel), as padr3
    require(h.idle_tick() == Attached, "first tick did not attach on foot");
    constexpr uint32_t Look = 0xFu << 20;
    const auto poll = [&](uint32_t consumed, double r3_raw, bool* r3_taken = nullptr, bool* jump_taken = nullptr) {
        h.m.put32(Pad + 0x80, consumed);
        h.begin_tick();
        h.enter_handler();
        h.fire(Hook::HandlerExit);
        h.enter_handler(menu);
        const bool taken = h.recognize_record(r3, menu, r3_raw);
        const bool jump = h.recognize_record(jump_record, menu);
        if (r3_taken) *r3_taken = taken;
        if (jump_taken) *jump_taken = jump;
        h.fire(Hook::HandlerExit);
        h.end_poll();
        h.end_tick();
    };
    const auto value = [&] { return mag_guest_tuple_value(h.tuple_at(r3)); };
    for (int i = 0; i < 3; ++i) poll(Look, 0);
    require(h.status() == std::string("on-foot input attached; a menu holds look"), "the menu hold was not taken");

    // F (Melee) presses the menu's R3.
    mag_controls_push_event({{InputSource::Keyboard, 9}, true, time_ns()});
    mag_controls_push_event({{InputSource::Keyboard, 44}, true, time_ns()});  // Space: Jump, a pad button there
    bool taken = false, jump = false;
    poll(Look, 0, &taken, &jump);
    require(taken && value() == 1.0f, "Melee's key did not press R3 in a menu holding look");
    require(!jump, "the adapter took over a menu button other than R3");
    mag_controls_push_event({{InputSource::Keyboard, 9}, false, time_ns()});
    mag_controls_push_event({{InputSource::Keyboard, 44}, false, time_ns()});
    poll(Look, 0);
    require(value() == 0.0f, "R3 stayed pressed after Melee's key was released");

    // The pad's own R3 still reaches the menu (the game reads it, or the adapter passes it on).
    poll(Look, 1.0, &taken);
    require(!taken || value() == 1.0f, "the pad's R3 no longer reached the menu");
    poll(Look, 0, &taken);
    require(!taken || value() == 0.0f, "the pad's R3 stayed pressed after its release");
}

// The legacy keyboard pad (the SDK's fixed key layout: Cross on X, ...) is muted only while a poll
// attaches on foot. In an in-match menu with a local player (paused, the player's handler disabled
// as after death, a UI element that blocks gameplay) the adapter routes the system buttons alone,
// so the pad stays live for the menu's other buttons while the adapter keeps the keyboard (Escape).
void menu_keyboard_pad() {
    Harness h;
    const auto pad_muted = [] { return mag_input_capture_keyboard_pad_muted() != 0; };
    const auto owned = [] { return mag_input_capture_keyboard_owned() != 0; };
    require(!owned() && !pad_muted(), "nothing owned before the first poll");
    require(h.idle_tick() == Attached, "first tick did not attach on foot");
    require(owned() && pad_muted(), "on foot the adapter owns the keyboard and mutes the legacy pad");

    // Paused (the in-match options menu): menu buttons, keyboard still owned, pad live.
    h.m.put32(Pause + 0x9C0, 1);
    require(h.idle_tick() == "native menu buttons attached", "a paused game attached on foot");
    require(owned() && !pad_muted(), "an in-match menu muted the legacy keyboard pad");
    require(capture_on && !mouse_on, "an in-match menu keeps keyboard capture without the mouse lock");
    // The adapter still routes Escape (Start) to the menu's handler: system buttons keep working.
    mag_controls_push_event({{InputSource::Keyboard, 41}, true, time_ns()});
    h.begin_tick();
    h.enter_handler();
    require(h.recognize(Start) && mag_guest_tuple_value(h.tuple(Start)) == 1.0f, "Escape did not press Start in the menu");
    require(!h.recognize(Jump), "a gameplay control was replaced in a menu");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Keyboard, 41}, false, time_ns()});
    h.m.put32(Pause + 0x9C0, 0);
    require(h.idle_tick() == Attached && pad_muted(), "unpausing did not mute the pad again");

    // The player's handler disabled (a dead player waiting to deploy): the same.
    h.m.put8(Handler + 0x40, 0);
    require(h.idle_tick() == "native menu buttons attached", "a disabled handler attached on foot");
    require(owned() && !pad_muted(), "a disabled handler muted the legacy keyboard pad");
    h.m.put8(Handler + 0x40, 1);
    require(h.idle_tick() == Attached && pad_muted(), "re-enabling did not mute the pad again");

    // Before the first spawn (the pre-battle lobby and the first deploy screen) the player's
    // movement state is the pre-spawn one: those screens are menus too, so X is the pad's Cross
    // there and Q/E, Z, V and the rest are the pad's buttons, not gameplay keys by channel (the
    // left mouse button pressing R1, R pressing Square...).
    h.m.put32(State, 0x01A6CE38);
    h.m.put8(State + 0x10, 0);
    require(h.idle_tick() == "native menu buttons attached", "the pre-battle lobby attached on foot");
    require(owned() && !pad_muted(), "the pre-battle lobby muted the legacy keyboard pad");
    require(capture_on && !mouse_on, "the pre-battle lobby took the mouse lock");
    mag_controls_push_event({{InputSource::Mouse, 0}, true, time_ns()});  // Fire's button.
    h.begin_tick();
    h.enter_handler();
    require(!h.recognize(Fire) && !h.recognize(Jump), "a gameplay key pressed a button in the pre-battle lobby");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Mouse, 0}, false, time_ns()});
    // Only that exact state: id 0 under another vtable is not the pre-spawn state.
    h.m.put32(State, BasicStateVtable);
    require(h.idle_tick() == Attached && pad_muted(), "id 0 of another state was taken for the pre-battle lobby");
    // Spawning (a basic movement state) attaches on foot and mutes the pad again.
    h.m.put8(State + 0x10, 1);
    require(h.idle_tick() == Attached && pad_muted(), "spawning did not attach on foot");

    // After a death the player waits on the respawn screens (the respawn bar, the spawn map, the
    // loadout picker) in the awaiting-spawn movement state. They are menus too: X is the pad's Cross,
    // and nothing the player presses on Cross's channel is taken over (a controller's Cross, or the
    // pad's, reaches the respawn bar natively), even though the bar leaves gameplay routes and look.
    h.m.put32(State, 0x01A6C2F8);
    h.m.put8(State + 0x10, 20);
    require(h.idle_tick() == "native menu buttons attached", "the respawn screen attached on foot");
    require(owned() && !pad_muted(), "the respawn screen muted the legacy keyboard pad");
    require(capture_on && !mouse_on, "the respawn screen took the mouse lock");
    mag_controls_push_event({{InputSource::Keyboard, 44}, true, time_ns()});  // Space: Jump, on Cross's channel.
    h.begin_tick();
    h.enter_handler();
    require(!h.recognize(Jump), "a gameplay key was taken over on the respawn screen");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Keyboard, 44}, false, time_ns()});
    // Escape still presses Start there (system buttons stay with the adapter).
    mag_controls_push_event({{InputSource::Keyboard, 41}, true, time_ns()});
    h.begin_tick();
    h.enter_handler();
    require(h.recognize(Start), "Escape did not press Start on the respawn screen");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Keyboard, 41}, false, time_ns()});
    // Only that exact state: id 20 under another vtable is not the awaiting-spawn state.
    h.m.put32(State, BasicStateVtable);
    require(h.idle_tick() == Attached && pad_muted(), "id 20 of another state was taken for the respawn screen");
    // Respawning (a basic movement state) attaches on foot and mutes the pad again.
    h.m.put8(State + 0x10, 1);
    require(h.idle_tick() == Attached && pad_muted(), "respawning did not attach on foot");

    // A UI element of unknown type blocks gameplay: the same.
    ui_package(h.m, 1, true);
    ui_element(h.m, 0, 0x01A00000, 0x01A00040, true);
    require(h.idle_tick() == "native menu buttons attached", "an unknown UI element attached on foot");
    require(owned() && !pad_muted(), "an unknown UI element muted the legacy keyboard pad");
    h.m.put32(Packages + 0x40, 0);
    require(h.idle_tick() == Attached && pad_muted(), "closing the UI did not mute the pad again");

    // Without a local player nothing is owned and nothing muted (the front end's own menus).
    h.m.bytes.erase(ObjectManager + 0x44);
    h.begin_tick();
    require(!owned() && !pad_muted(), "no local player kept the keyboard");
    h.enter_handler();
    h.end_poll();
    h.end_tick();
    // Destroying the adapter releases everything.
    h.m.put32(ObjectManager + 0x44, Handle);
    h.idle_tick();
    require(owned() && pad_muted(), "the restored player was not owned");
    h.adapter.reset();
    require(!owned() && !pad_muted(), "destroying the adapter kept the keyboard");
}

// The end of a round (retail 2.12): the results screen comes up while the player's handler is still
// registered, enabled and in an on-foot movement state, and nothing is paused. It is a menu: the pad
// is live (Return is its Start, Q and E its L1 and R1) and the mouse is free. The world is then torn
// down, and the next round is on foot again. Built without the rule (v1.0) the same words are not read.
std::vector<std::string> census_lines_seen;
void round_results_screen() {
#if defined(MAG_GAME_CONTROLS_TEST_ROUND_RESULTS)
    constexpr bool Rule = true;
#else
    constexpr bool Rule = false;
#endif
    constexpr uint32_t Pointer = 0x10090000, MachineVtable = 0x10091000, Machine = 0x10092000;
    constexpr uint32_t Playing = 7, Results = 9, Unloading = 1008, Staging = 6;
    constexpr const char* ResultsUp = "native menu buttons attached; the round's results are up";
    Harness h;
    h.adapter->set_census([](const char* line) { census_lines_seen.push_back(line); });
    h.m.map(Machine, 0x50);
    h.m.put32(Pointer, Machine);
    h.m.put32(Machine, MachineVtable);
    const auto app = [&](uint32_t state) { h.m.put32(Machine + 4, state); };
    const auto muted = [] { return mag_input_capture_keyboard_pad_muted() != 0; };
    const auto owned = [] { return mag_input_capture_keyboard_owned() != 0; };
    const auto on_foot = [&](const char* why) {
        require(h.idle_tick() == Attached && muted() && owned() && capture_on && mouse_on, why);
    };

    // In the round nothing changes, alive, downed or on the respawn map.
    app(Playing);
    on_foot("the round did not attach on foot");
    h.m.put32(State, 0x01A6D5B8);
    h.m.put8(State + 0x10, 7);
    require(h.idle_tick() == Attached && muted(), "a downed player lost the on-foot controls");
    h.m.put32(State, 0x01A6C2F8);
    h.m.put8(State + 0x10, 20);
    require(h.idle_tick() == "native menu buttons attached" && !muted(), "the respawn map changed");
    h.m.put32(State, BasicStateVtable);
    h.m.put8(State + 0x10, 1);
    on_foot("respawning did not attach on foot");

    // The results come up while Fire's button and W are held.
    mag_controls_push_event({{InputSource::Mouse, 0}, true, time_ns()});
    mag_controls_push_event({{InputSource::Keyboard, 26}, true, time_ns()});
    h.begin_tick();
    h.enter_handler();
    require(h.recognize(Fire) && mag_guest_tuple_value(h.tuple(Fire)) == 1.0f, "Fire did not fire in the round");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    app(Results);
    if (!Rule) {
        on_foot("a build without the rule read the application state");
        for (const auto& line : census_lines_seen)
            require(line.find("app state") == std::string::npos, "a build without the rule traced the application state");
        return;
    }
    h.begin_tick();
    require(!muted() && owned(), "the results screen did not get the keyboard pad in its first poll");
    h.enter_handler();
    require(h.status() == ResultsUp, "the results screen attached on foot");
    require(capture_on && !mouse_on, "the results screen kept the mouse lock");
    require(mag_guest_tuple_value(h.tuple(Fire)) == 0.0f, "Fire stayed held under the results screen");
    require(!h.recognize(Fire) && !h.recognize(Forward), "a gameplay key was taken over on the results screen");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Mouse, 0}, false, time_ns()});
    mag_controls_push_event({{InputSource::Keyboard, 26}, false, time_ns()});
    const int locks = mouse_lock_requests;
    for (int i = 0; i < 5; ++i) require(h.idle_tick() == ResultsUp && !muted(), "the results screen did not stay a menu");
    require(mouse_lock_requests == locks, "the results screen asked for the mouse lock");

    // Continue: the state leaves the results as the world is torn down, with no local player.
    app(Unloading);
    h.m.put32(ObjectManager + 0x44, 0);
    h.idle_tick();
    require(!owned() && !muted(), "no local player kept the keyboard");

    // The next match: a new local player in the lobby, then the round.
    app(Staging);
    h.m.put32(ObjectManager + 0x44, Handle);
    h.m.put32(State, 0x01A6CE38);
    h.m.put8(State + 0x10, 0);
    require(h.idle_tick() == "native menu buttons attached" && !muted(), "the next lobby is not a menu");
    app(Playing);
    h.m.put32(State, BasicStateVtable);
    h.m.put8(State + 0x10, 1);
    on_foot("the next round did not attach on foot");
    mag_controls_push_event({{InputSource::Mouse, 0}, true, time_ns()});
    h.begin_tick();
    h.enter_handler();
    require(h.recognize(Fire) && mag_guest_tuple_value(h.tuple(Fire)) == 1.0f, "Fire did not fire in the next round");
    h.end_poll();
    h.enter_actor();
    h.end_tick();

    // The trace names each application state once as it changes.
    std::string states;
    for (const auto& line : census_lines_seen)
        if (line.rfind("census app state=", 0) == 0) states += line.substr(17) + " ";
    require(states == "7 9 1008 6 7 ", "the trace did not name the application states");
}

// A watched control on `handler`'s list (appended), with its own binding to `channel`.
uint32_t watch(Memory& m, uint32_t handler, uint32_t slot, uint32_t token, uint32_t channel) {
    const uint32_t node = 0x100C0000 + slot * 0x100, binding = node + 0x80;
    m.map(node, 0x24);
    m.map(binding, 0x0C);
    m.put32(binding + 8, channel);
    m.put32(node + Record, token);
    m.put32(node + Record + 4, binding);
    m.put32(node + Record + 8, Tuning);
    std::vector<uint32_t> nodes;
    for (uint32_t n = m.get32(handler + 4); n != handler + 4; n = m.get32(n)) nodes.push_back(n);
    nodes.push_back(node);
    m.link(handler + 4, nodes);
    return node + Record;
}
constexpr uint32_t Bleedout = 0x40FEEC35, Confirm = 0x33E32A99, SeatNext = 0x74700E10;

// Situational actions (catalog revision 2) are bound by default but never required: the player's
// handler attaches on foot without them. Watched by their own token, they are recognized from their
// own keys, even on a channel another action uses, wherever the game watches them: the player's
// handler, a gameplay route or another registered handler.
void situational_actions() {
    Harness h;
    require(h.idle_tick() == Attached, "a default profile with situational actions did not attach on foot");
    // Downed: the player's handler also watches Bleedout, on Reload's channel (14).
    const uint32_t bleed = watch(h.m, Handler, 0, Bleedout, 14);
    require(h.idle_tick() == Attached, "a situational token sharing a channel blocked attachment");
    mag_controls_push_event({{InputSource::Keyboard, 40}, true, time_ns()});  // Return: Bleed out.
    h.begin_tick();
    h.enter_handler();
    require(h.recognize_record(bleed, Handler), "Bleedout stayed native");
    require(mag_guest_tuple_value(h.tuple_at(bleed)) == 1.0f, "Bleedout not pressed by Return");
    require(!h.recognize(Reload), "Return pressed Reload, which shares the channel");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Keyboard, 40}, false, time_ns()});
    h.idle_tick();

    // A UI handler (a gameplay route) watching Confirm on Jump's channel on foot: neither Space (Jump)
    // nor X presses it. Confirm is a menu button, read from the keyboard pad in menus.
    uint32_t record = 0;
    const uint32_t route = route_handler(h.m, record);
    h.m.put32(record, Confirm);
    require(h.idle_tick() == Attached, "a prompt route blocked attachment");
    mag_controls_push_event({{InputSource::Keyboard, 44}, true, time_ns()});
    h.begin_tick();
    h.enter_handler();
    h.fire(Hook::HandlerExit);
    h.enter_handler(route);
    const auto before = h.tuple_at(record);
    require(!h.recognize_record(record, route) && h.tuple_at(record) == before, "Space pressed the prompt's Confirm");
    h.fire(Hook::HandlerExit);
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Keyboard, 44}, false, time_ns()});
    mag_controls_push_event({{InputSource::Keyboard, 27}, true, time_ns()});  // X.
    h.begin_tick();
    h.enter_handler();
    h.fire(Hook::HandlerExit);
    h.enter_handler(route);
    require(!h.recognize_record(record, route) && h.tuple_at(record) == before, "X pressed Confirm on foot");
    h.fire(Hook::HandlerExit);
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Keyboard, 27}, false, time_ns()});

    // The command screen is watched on the Select button (13): Tab presses it, as the controller's
    // Select does.
    const uint32_t command = watch(h.m, Handler, 2, 0xC6DCD89F, 13);
    require(h.idle_tick() == Attached, "the command screen token blocked attachment");
    mag_controls_push_event({{InputSource::Keyboard, 43}, true, time_ns()});  // Tab.
    h.begin_tick();
    h.enter_handler();
    require(h.recognize_record(command, Handler) && mag_guest_tuple_value(h.tuple_at(command)) == 1.0f,
            "Tab did not press the command screen");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Keyboard, 43}, false, time_ns()});

    // Respawn is watched on the Start button (12) and scope zoom on the D-pad (0): Escape and Up
    // press them, as the controller's Start and D-pad do.
    const uint32_t respawn = watch(h.m, Handler, 3, 0xE88EB86F, 12), zoom = watch(h.m, Handler, 4, 0xF280DD78, 0);
    require(h.idle_tick() == Attached, "respawn and scope zoom tokens blocked attachment");
    mag_controls_push_event({{InputSource::Keyboard, 41}, true, time_ns()});  // Escape.
    mag_controls_push_event({{InputSource::Keyboard, 82}, true, time_ns()});  // Up.
    h.begin_tick();
    h.enter_handler();
    require(h.recognize_record(respawn, Handler) && mag_guest_tuple_value(h.tuple_at(respawn)) == 1.0f,
            "Escape did not press respawn");
    require(h.recognize_record(zoom, Handler) && mag_guest_tuple_value(h.tuple_at(zoom)) == 1.0f,
            "Up did not press scope zoom");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Keyboard, 41}, false, time_ns()});
    mag_controls_push_event({{InputSource::Keyboard, 82}, false, time_ns()});

    // Another registered handler (a vehicle's, say) watching Change seats: V presses it while the
    // player is on foot, and the adapter gives it back when it lets go.
    const uint32_t vehicle = 0x100D0000;
    handler_base(h.m, vehicle, BaseVtable, true);
    const uint32_t seat = watch(h.m, vehicle, 1, SeatNext, 3);
    h.m.map(Registered + 0x20, 0x10);
    h.m.put32(Registered + 0x28, vehicle);
    h.m.link(InputManager + 0x2C, {Registered, Registered + 0x10, Registered + 0x20});
    require(h.idle_tick() == Attached, "a registered vehicle handler blocked attachment");
    mag_controls_push_event({{InputSource::Keyboard, 25}, true, time_ns()});  // V.
    h.begin_tick();
    h.enter_handler();
    h.fire(Hook::HandlerExit);
    h.enter_handler(vehicle);
    require(h.recognize_record(seat, vehicle) && mag_guest_tuple_value(h.tuple_at(seat)) == 1.0f,
            "V did not change seats");
    h.cpu.gpr[3] = Handler;
    h.fire(Hook::HandlerRefresh);  // Cancel: the held seat change is given back.
    h.fire(Hook::HandlerRefreshed);
    require(h.tuple_at(seat) == mag_guest_neutral_tuple(), "cancel kept the vehicle's seat change");
    h.fire(Hook::HandlerExit);
    h.fire(Hook::PollExit);
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Keyboard, 25}, false, time_ns()});
    // In a menu a situational action is not taken over (the keyboard pad serves the menu).
    h.m.put32(Pause + 0x9C0, 1);
    require(h.idle_tick() == "native menu buttons attached", "paused game attached on foot");
    mag_controls_push_event({{InputSource::Keyboard, 25}, true, time_ns()});
    h.begin_tick();
    h.enter_handler(vehicle);
    require(!h.recognize_record(seat, vehicle), "a menu took over a situational action");
    h.fire(Hook::HandlerExit);
    h.fire(Hook::PollExit);
    h.end_tick();
}

// After a death the player is downed (movement state 7) until the respawn screens start, and the
// player's handler reads Bleed out on Cross's channel. On the console Cross bleeds out there; the
// keyboard's X is the key a player presses for Cross, but it is bound to Confirm, which the adapter
// never takes over, and the legacy pad is muted on foot: X did nothing, and players pressed X until
// the downed time ran out. While downed, Confirm's keys also press the player's own Bleed out;
// Return still does, and X presses nothing else (no closed menu's Confirm, no Jump).
void downed_x_bleeds_out() {
    Harness h;
    const auto pad_muted = [] { return mag_input_capture_keyboard_pad_muted() != 0; };
    const uint32_t bleed = watch(h.m, Handler, 0, Bleedout, 10);  // Cross's channel, with Jump.
    uint32_t record = 0;
    const uint32_t menu = route_handler(h.m, record);
    h.m.put32(record, Confirm);  // The closed pause menu's Confirm, still routed on foot.
    require(h.idle_tick() == Attached, "first tick did not attach on foot");
    const auto press = [&](uint32_t key, bool down) { mag_controls_push_event({{InputSource::Keyboard, key}, down, time_ns()}); };
    // One tick reading the player's Bleed out, Jump and the closed menu's Confirm.
    const auto tick = [&](const char* when) {
        h.begin_tick();
        h.enter_handler(menu);
        const auto before = h.tuple_at(record);
        require(!h.recognize_record(record, menu) && h.tuple_at(record) == before,
                (std::string("X pressed a closed menu's Confirm ") + when).c_str());
        h.fire(Hook::HandlerExit);
        h.enter_handler();
        require(!h.recognize(Jump), (std::string("X pressed Jump ") + when).c_str());
        const bool taken = h.recognize_record(bleed, Handler);
        const float value = mag_guest_tuple_value(h.tuple_at(bleed));
        h.end_poll();
        h.enter_actor();
        h.end_tick();
        return taken ? value : -1.0f;
    };

    // Alive (a basic movement state), X does not bleed out: Bleed out stays the game's.
    press(27, true);
    require(tick("alive") <= 0.0f, "X pressed Bleed out while alive");
    press(27, false);
    h.idle_tick();

    // Presses of X while alive are spent, never kept for later: going down does not bleed out.
    for (int i = 0; i < 3; ++i) {
        press(27, true);
        tick("alive, repeated");
        press(27, false);
        tick("alive, repeated, released");
    }
    // Downed: the player is still on foot (the pad stays muted), and X bleeds out.
    h.m.put32(State, 0x01A6D5B8);
    h.m.put8(State + 0x10, 7);
    require(h.idle_tick() == Attached && pad_muted(), "the downed state did not attach on foot");
    require(tick("downed, nothing pressed") <= 0.0f, "an X pressed while alive bled out when the player went down");
    press(27, true);
    require(tick("downed") == 1.0f, "X did not bleed out while downed");
    require(tick("downed, held") == 1.0f, "a held X let go of Bleed out");
    press(27, false);
    require(tick("downed, released") == 0.0f, "releasing X did not release Bleed out");
    h.idle_tick();
    // Return still bleeds out there.
    press(40, true);
    require(tick("downed, Return") == 1.0f, "Return did not bleed out while downed");
    press(40, false);
    require(tick("downed, Return released") == 0.0f, "releasing Return did not release Bleed out");
    h.idle_tick();
    // X again after Return: the alias takes the record back.
    press(27, true);
    require(tick("downed, X after Return") == 1.0f, "X did not bleed out after Return");
    press(27, false);
    tick("downed, X after Return released");
    h.idle_tick();

    // Only that exact state: id 7 under another vtable is not the downed state.
    h.m.put32(State, BasicStateVtable);
    h.idle_tick();
    press(27, true);
    require(tick("in id 7 of another state") <= 0.0f, "X bled out in id 7 of another state");
    press(27, false);
    h.idle_tick();
}

std::vector<std::string> census_lines;
// The closed pause menu stays routed on foot: its controller element watches Start (which opens it),
// Confirm and Back. X on foot pressed its Confirm, so the menu opened with the player card already
// open, and Kill Self did nothing until the card was closed. Confirm and Back are menu buttons: the
// adapter never takes them over, on foot or in a menu that holds look; menus read X and C from the
// keyboard pad. Escape still presses that element's Start.
// Retail 2.12's player handler also watches its gear tokens (the medkit's), usegear on Fire's channel and
// altusegear on Aim's, as the game's button layouts put them. On foot the keyboard pad is muted, so the
// left and right mouse buttons must press them, as a controller's R1 and L1 do; otherwise the medkit
// cannot be used from the mouse.
void gear_tokens() {
    Harness h;
    constexpr uint32_t UseGear = 0xD5582B27, AltUseGear = 0x07D61EBB;
    const uint32_t fire_channel = 8, aim_channel = 9;  // Fire's and the Aim alias's channels in OwnerControls.
    const uint32_t use = watch(h.m, Handler, 0, UseGear, fire_channel);
    const uint32_t alt = watch(h.m, Handler, 1, AltUseGear, aim_channel);
    require(h.idle_tick() == Attached, "gear tokens blocked attachment");
    mag_controls_push_event({{InputSource::Mouse, 0}, true, time_ns()});  // Left button: Fire.
    h.begin_tick();
    h.enter_handler();
    require(h.recognize(Fire) && mag_guest_tuple_value(h.tuple(Fire)) == 1.0f, "the left button did not fire");
    require(h.recognize_record(use, Handler), "usegear stayed native");
    require(mag_guest_tuple_value(h.tuple_at(use)) == 1.0f, "the left button did not use gear");
    const auto alt_before = h.tuple_at(alt);
    require(!h.recognize_record(alt, Handler) && h.tuple_at(alt) == alt_before, "the left button pressed altusegear");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Mouse, 0}, false, time_ns()});
    h.idle_tick();
    mag_controls_push_event({{InputSource::Mouse, 1}, true, time_ns()});  // Right button: Aim.
    h.begin_tick();
    h.enter_handler();
    require(h.recognize_record(alt, Handler), "altusegear stayed native");
    require(mag_guest_tuple_value(h.tuple_at(alt)) == 1.0f, "the right button did not press altusegear");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Mouse, 1}, false, time_ns()});
    require(mag_game_controls_token_action(UseGear) == Fire && mag_game_controls_token_action(AltUseGear) == Aim,
            "gear tokens do not stand for Fire and Aim");
}

void closed_menu_never_sees_confirm() {
    Harness h;
    uint32_t record = 0;
    const uint32_t menu = route_handler(h.m, record);
    h.m.put32(record, Confirm);
    const uint32_t back = watch(h.m, menu, 1, 0x75453127, 7);  // os_cancel
    const uint32_t start = watch(h.m, menu, 2, 0x2E8DE676, 12);  // the menu's Start
    require(h.idle_tick() == Attached, "first tick did not attach on foot");
    const auto confirm_before = h.tuple_at(record), back_before = h.tuple_at(back);
    mag_controls_push_event({{InputSource::Keyboard, 27}, true, time_ns()});  // X.
    mag_controls_push_event({{InputSource::Keyboard, 42}, true, time_ns()});  // Backspace.
    h.begin_tick();
    h.enter_handler(menu);
    require(!h.recognize_record(record, menu) && h.tuple_at(record) == confirm_before,
            "X on foot pressed a closed menu's Confirm");
    require(!h.recognize_record(back, menu) && h.tuple_at(back) == back_before,
            "Backspace on foot pressed a closed menu's Back");
    h.fire(Hook::HandlerExit);
    h.enter_handler();
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Keyboard, 27}, false, time_ns()});
    mag_controls_push_event({{InputSource::Keyboard, 42}, false, time_ns()});
    h.idle_tick();
    mag_controls_push_event({{InputSource::Keyboard, 41}, true, time_ns()});  // Escape.
    h.begin_tick();
    h.enter_handler(menu);
    require(h.recognize_record(start, menu) && mag_guest_tuple_value(h.tuple_at(start)) == 1.0f,
            "Escape did not press the menu's Start");
    h.fire(Hook::HandlerExit);
    h.enter_handler();
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Keyboard, 41}, false, time_ns()});
}

// The input engine offers a press until it is observed. A press no handler read in its poll is
// spent at the end of that poll, as a pad press nobody reads is gone: on foot nothing watches D-pad
// Left, and Left presses made there used to wait and act together much later, when the respawn bar
// started reading D-pad Left, flipping its tabs on their own. A press still held stays held.
void unread_presses_are_spent() {
    Harness h;
    uint32_t record = 0;
    const uint32_t bar = route_handler(h.m, record);  // a routed UI element, as the respawn bar is
    require(h.idle_tick() == Attached, "first tick did not attach on foot");
    const auto press = [&](uint32_t key, bool down) { mag_controls_push_event({{InputSource::Keyboard, key}, down, time_ns()}); };
    // Three taps of Left (the arrow key) while nothing reads D-pad Left.
    for (int i = 0; i < 3; ++i) {
        press(80, true);
        h.idle_tick();
        press(80, false);
        h.idle_tick();
    }
    // The element starts reading D-pad Left: none of those taps reaches it.
    const uint32_t left = watch(h.m, bar, 1, 0x853D3A53, 2);
    const auto tick = [&](const char* why) {
        h.begin_tick();
        h.enter_handler(bar);
        const bool taken = h.recognize_record(left, bar);
        const float value = mag_guest_tuple_value(h.tuple_at(left));
        h.fire(Hook::HandlerExit);
        h.enter_handler();
        h.end_poll();
        h.enter_actor();
        h.end_tick();
        (void)why;
        return taken ? value : -1.0f;
    };
    for (int i = 0; i < 6; ++i) require(tick("old taps") <= 0.0f, "a Left tap made while nothing read it acted later");
    // A fresh tap acts, once.
    press(80, true);
    require(tick("fresh tap") == 1.0f, "a fresh Left tap did not press D-pad Left");
    press(80, false);
    require(tick("fresh tap released") == 0.0f, "releasing Left did not release D-pad Left");
    for (int i = 0; i < 3; ++i) require(tick("after the fresh tap") <= 0.0f, "a Left tap acted twice");
    // A press held while nothing reads it reads as held once something does.
    press(80, true);
    h.idle_tick();
    h.idle_tick();
    require(tick("held") == 1.0f, "a held Left was dropped while nothing read it");
    press(80, false);
    require(tick("held released") == 0.0f, "releasing a held Left did not release D-pad Left");
}

// The same on a menu screen. The respawn bar's spawn map reads Up and Down but not Left or Right;
// arrows pressed there must not act on the bar when the map closes (a Windows lab trace showed
// Right, Right, Left made in the map moving the bar to its loadout tab by themselves once the map
// closed, when presses on menus were kept waiting for a reader).
void menu_unread_presses_are_spent() {
    Harness h;
    uint32_t record = 0;
    const uint32_t bar = route_handler(h.m, record);  // a routed UI element, as the respawn bar is
    require(h.idle_tick() == Attached, "first tick did not attach on foot");
    // The player waits on the respawn screen (the awaiting-spawn state), a menu.
    h.m.put32(State, 0x01A6C2F8);
    h.m.put8(State + 0x10, 20);
    require(h.idle_tick() == "native menu buttons attached", "the respawn screen attached on foot");
    const auto press = [&](uint32_t key, bool down) { mag_controls_push_event({{InputSource::Keyboard, key}, down, time_ns()}); };
    // Right, Right and Left while nothing reads D-pad Left or Right (the spawn map is open).
    for (const uint32_t key : {79u, 79u, 80u}) {
        press(key, true);
        h.idle_tick();
        press(key, false);
        h.idle_tick();
    }
    // The map closes and the bar reads D-pad Left and Right again: none of those presses reaches it.
    const uint32_t left = watch(h.m, bar, 1, 0x853D3A53, 2), right = watch(h.m, bar, 2, 0x053EC6ED, 3);
    const auto read = [&](uint32_t control) {
        const bool taken = h.recognize_record(control, bar);
        return taken ? mag_guest_tuple_value(h.tuple_at(control)) : -1.0f;
    };
    const auto tick = [&] {
        h.begin_tick();
        h.enter_handler(bar);
        const std::pair<float, float> pad{read(left), read(right)};
        h.fire(Hook::HandlerExit);
        h.enter_handler();
        h.end_poll();
        h.enter_actor();
        h.end_tick();
        return pad;
    };
    for (int i = 0; i < 4; ++i) {
        const auto [l, r] = tick();
        require(l <= 0.0f && r <= 0.0f, "an arrow pressed while nothing on the menu read it acted later");
    }
    // A fresh Right on the bar acts, once.
    press(79, true);
    require(tick().second == 1.0f, "a fresh Right on the respawn bar did not press D-pad Right");
    press(79, false);
    require(tick().second == 0.0f, "releasing Right did not release D-pad Right");
    for (int i = 0; i < 2; ++i) require(tick().second <= 0.0f, "a Right tap acted twice");
}

void census_line(const char* line) { census_lines.push_back(line); }

// The census describes each distinct handler update once, and changes nothing.
void census() {
    Harness h;
    h.adapter->set_census(census_line);
    h.idle_tick();
    h.idle_tick();
    require(h.status() == Attached, "the census changed attachment");
    require(census_lines.size() == 1, "each distinct handler description is reported once");
    require(census_lines[0].find("census role=owner context=OnFoot enabled=1 state=1/01A6DD28 controls=B164D156:4,93115EC5:5,") == 0,
            "owner description");
    require(census_lines[0].find("C34F3A66:23,163AAB24:12,") != std::string::npos, "every watched token is listed");
    h.m.put32(Pause + 0x9C0, 1);
    h.idle_tick();
    require(census_lines.size() == 2 && census_lines[1].find("role=owner context=Menu") != std::string::npos,
            "a new context is a new description");
    h.m.put32(Pause + 0x9C0, 0);
    h.adapter->set_census(nullptr);
    h.m.put8(Handler + 0x40, 0);
    h.idle_tick();
    require(census_lines.size() == 2, "a removed sink still reported");
}

// A movie's shoulder button is named on foot only while a HUD element reads it from the player's keys: what
// the adapter tells is what the element sees, and it stops soon after the element does.
void element_buttons_told() {
    for (const uint32_t channel : {8u, 9u, 10u, 11u}) {
        Harness h;
#if MAG_GAME_CONTROLS_UI_ROUTES
        uint32_t unused = 0;
        const uint32_t element = route_handler(h.m, unused);
        h.m.link(element + 4, {});
#else
        // The HUD's tactical menu while it is up, as the game updates it.
        const uint32_t element = 0x100E0000, vtable = 0x100E1000;
        handler_base(h.m, element, vtable, true);
        h.m.put32(vtable + UpdateSlot, BaseDescriptor);
#endif
        std::map<uint32_t, uint32_t> records;
        for (const uint32_t c : {12u, 0u, 1u, 3u, 8u, 9u, 10u, 11u}) records[c] = watch(h.m, element, 30 + c, 0x2E8DE676 + c, c);
        // The harness's layout, and the default key of each action.
        const auto [action, key] = channel == 8    ? std::pair{Fire, PhysicalControl{InputSource::Mouse, 0}}
                                   : channel == 9  ? std::pair{Aim, PhysicalControl{InputSource::Mouse, 1}}
                                   : channel == 10 ? std::pair{Jump, PhysicalControl{InputSource::Keyboard, 44}}
                                                   : std::pair{Sprint, PhysicalControl{InputSource::Keyboard, 225}};
        h.idle_tick();
        require(!mag_input_capture_element_buttons(), "nothing before an element is updated");
        // The player's own button says nothing of an element's.
        h.begin_tick();
        h.enter_handler();
        h.recognize(action == Aim ? AimAlias : action);
        h.fire(Hook::HandlerExit);
        h.end_poll();
        h.end_tick();
        require(!mag_input_capture_element_buttons(), "the player's own control");
        const auto element_tick = [&] {
            h.begin_tick();
            h.enter_handler(element);
            const bool taken = h.recognize_record(records[channel], element) && mag_guest_tuple_value(h.tuple_at(records[channel])) == 1.0f;
            h.fire(Hook::HandlerExit);
            h.end_poll();
            h.end_tick();
            return taken;
        };
        element_tick();
        const uint32_t told = mag_input_capture_element_buttons();
        mag_controls_push_event({key, true, time_ns()});
        const bool pressed = element_tick();
        mag_controls_push_event({key, false, time_ns()});
        require(pressed == (told != 0), "the button is told to work exactly where its key does");
        require(!(told & ~(1u << channel)), "one button tells nothing of another");
        require(!MAG_GAME_CONTROLS_UI_ROUTES || told, "a listed HUD element is served");
        if (told) {
            h.idle_tick();
            require(mag_input_capture_element_buttons() == told, "one missed update changes nothing");
            for (int i = 0; i < 10; ++i) h.idle_tick();
            require(!mag_input_capture_element_buttons(), "the element is no longer updated");
        }
    }
}

// The picture prompts learn which action the game's active controller layout puts on each button.
std::vector<std::array<ActionId, 16>> layouts;
void layout_report() {
    Harness h;
    h.adapter->set_layout_sink([](std::span<const ActionId, 16> actions) {
        std::copy(actions.begin(), actions.end(), layouts.emplace_back().begin());
    });
    h.idle_tick();
    h.idle_tick();
    require(layouts.size() == 1, "the layout is reported once while it stays the same");
    require(layouts[0][8] == Fire && layouts[0][10] == Jump && layouts[0][15] == Interact, "each channel's action");
    // The system buttons' keys count where the adapter presses them on the UI's elements.
    const bool elements = mag_input_capture_system_keys(0) != 0;
    for (const uint32_t channel : {0u, 1u, 2u, 3u, 12u, 13u})
        require((layouts[0][channel] != 0) == elements, "a system button is reported as far as the adapter presses it");
    // Another of the game's layouts: Fire and Jump trade buttons.
    h.m.put32(h.m.get32(record_of(Fire) + 4) + 8, 10);
    h.m.put32(h.m.get32(record_of(Jump) + 4) + 8, 8);
    h.idle_tick();
    require(layouts.size() == 2 && layouts[1][8] == Jump && layouts[1][10] == Fire, "a changed layout is reported");
    // The player's own handler zooms a scope on the D-pad's up, respawns on Start and opens the command
    // screen on Select. Only the last is what the button's picture stands for: up belongs to the tactical menu.
    watch(h.m, Handler, 2, 0xF280DD78, 0);
    watch(h.m, Handler, 3, 0xE88EB86F, 12);
    watch(h.m, Handler, 4, 0xC6DCD89F, 13);
    h.idle_tick();
    require((layouts.back()[0] != 0) == elements && (layouts.back()[12] != 0) == elements && layouts.back()[13] != 0,
            "the player's own Select counts, not the scope's D-pad or the respawn's Start");
    // Each is reported once the adapter serves it on foot; what it serves in a menu says nothing.
    mag_input_capture_set_system_keys(1, ~0u);
    mag_input_capture_set_system_keys(0, 1u << 3);
    h.idle_tick();
    require(layouts.back()[3] && !layouts.back()[2] && !layouts.back()[12], "one system button by itself");
    mag_input_capture_set_system_keys(0, ~0u);
    h.idle_tick();
    require(layouts.back()[12] == Start && layouts.back()[13] && layouts.back()[2] && layouts.back()[3], "every system button");
}

// The query API for on-screen prompts: bindings by action and context, the last device used and
// the profile revision.
void prompt_queries() {
    Harness h;
    const uint64_t revision = mag_controls_profile_revision();
    const auto bleed = mag_controls_action_bindings(Bleedout, InputContext::OnFoot);
    require(bleed.size() == 1 && bleed[0].control == PhysicalControl{InputSource::Keyboard, 40}, "Bleed out is Return");
    require(mag_controls_action_bindings(Bleedout, InputContext::Menu).empty(), "Bleed out bound in menus");
    const auto start = mag_controls_action_bindings(Start, InputContext::Menu);
    require(start.size() == 1 && start[0].control.code == 41, "controller bindings listed without a remap");
    require(!mag_controls_controller_remapped(), "default profile remaps the controller");
    auto remap = mag_game_controls_default_profile();
    remap.controller_remap = true;
    mag_controls_configure(remap);
    require(mag_controls_profile_revision() > revision, "configure did not advance the revision");
    require(mag_controls_action_bindings(Start, InputContext::Menu).size() == 2 && mag_controls_controller_remapped(),
            "remapped controller bindings not listed");
    require(mag_controls_last_device() == InputDevice::None, "a device before any press");
    mag_controls_push_event({{InputSource::Mouse, 0}, true, time_ns()});
    require(mag_controls_last_device() == InputDevice::KeyboardMouse, "a click is keyboard and mouse");
    mag_controls_push_event({{InputSource::Mouse, 0}, false, time_ns()});
    mag_controls_push_event({{InputSource::Controller, 0}, true, time_ns(), 1});
    require(mag_controls_last_device() == InputDevice::Controller, "a button press is the controller");
    mag_controls_push_event({{InputSource::Keyboard, 4}, false, time_ns()});
    require(mag_controls_last_device() == InputDevice::Controller, "a release changed the device");
}

// 12.2: the front end has no player, so every poll ends in a cancel; a controller used there is still the
// device in use, and a key takes over again.
void device_in_menus() {
    for (const bool player : {false, true}) {
        Harness h;
        int device = 0;
        mag_controls_set_window_capture(true, true);
        mag_input_capture_controller_open(&device, 0);
        if (!player) h.m.bytes.erase(ObjectManager + 0x44);
        const auto tick = [&](uint32_t buttons, double stick = 0, double trigger = 0) {
            h.fire(Hook::OuterEnter);
            h.fire(Hook::PollEnter);
            ++h.polls;
            mag_input_capture_backend_begin();
            mag_input_capture_controller_attached(&device, 1);
            for (unsigned axis = 0; axis < 6; ++axis)
                mag_input_capture_controller_axis(&device, axis, int32_t(32767 * (axis == MAG_INPUT_MOVE_Y ? stick : axis == MAG_INPUT_LEFT_TRIGGER ? trigger : 0)));
            for (unsigned button = 0; button < 32; ++button) mag_input_capture_controller_button(&device, button, buttons >> button & 1);
            h.fire(Hook::SampleSeal);
            h.enter_handler();
            h.end_poll();
            h.end_tick();
            return mag_controls_last_device();
        };
        const auto key = [] {
            mag_controls_push_event({{InputSource::Keyboard, 27}, true, time_ns()});
            mag_controls_push_event({{InputSource::Keyboard, 27}, false, time_ns()});
        };
        key();
        require(tick(1) == InputDevice::KeyboardMouse && tick(1) == InputDevice::KeyboardMouse, "a button held since connecting is no press");
        for (int i = 0; i < 40; ++i)
            require(tick(0, i % 2 ? 0.45 : -0.45, i % 3 ? 0.5 : 0) == InputDevice::KeyboardMouse, "a drifting stick or trigger is not in use");
        require(tick(1u << 11) == InputDevice::Controller, "a button is the controller");
        key();
        require(tick(1u << 11) == InputDevice::KeyboardMouse && tick(0) == InputDevice::KeyboardMouse,
                "a key takes over; a button still held or let go does not take it back");
        require(tick(0, 0, 0.9) == InputDevice::Controller, "a trigger is the controller");
        key();
        require(tick(0, 0, 0.9) == InputDevice::KeyboardMouse, "a trigger still held is no press");
        require(tick(0, 0.9) == InputDevice::Controller, "a stick is the controller");
        mag_controls_push_event({{InputSource::Mouse, 0}, true, time_ns()});
        require(mag_controls_last_device() == InputDevice::KeyboardMouse, "one click takes over at once");
        mag_controls_push_event({{InputSource::Mouse, 0}, false, time_ns()});
        for (int i = 0; i < 40; ++i)
            require(tick(0, i % 2 ? 0.9 : 0.48) == InputDevice::KeyboardMouse, "a stick stuck past half way took over again");
        require(tick(0) == InputDevice::KeyboardMouse, "and keeps it");
        require(tick(0, 0.9) == InputDevice::Controller, "a stick is the controller");
        mag_input_capture_controller_close(&device);
    }
}

// The front end as it runs: no player, so the adapter cancels every poll and asks for no desktop capture.
// Keys act through the SDK's keyboard pad, the capture core takes none of them, and only the window's own
// hook sees them. On Windows the controller takes its port with its first press.
struct FrontEndWindow final : DesktopCapturePlatform {
    bool window_attached() override { return true; }
    bool window_focused() override { return true; }
    bool input_blocked() override { return false; }
    bool raw_mouse_available() override { return true; }
    bool set_relative(bool) override { return true; }
    DesktopPressedState pressed() override { return {}; }
    uint64_t now_ns() override { return time_ns(); }
};
void front_end_devices() {
    Harness h;
    h.m.bytes.erase(ObjectManager + 0x44);
    FrontEndWindow window;
    DesktopCaptureEngineSink sink;
    DesktopCaptureCore core{window, sink};
    int device = 0;
    bool attached = false;
    const auto tick = [&](uint32_t buttons = 0, double stick = 0) {
        h.fire(Hook::OuterEnter);
        h.fire(Hook::PollEnter);
        ++h.polls;
        mag_input_capture_backend_begin();
        if (attached) {
            mag_input_capture_controller_attached(&device, 1);
            for (unsigned axis = 0; axis < 6; ++axis)
                mag_input_capture_controller_axis(&device, axis, axis == MAG_INPUT_LOOK_X ? int32_t(32767 * stick) : 0);
            for (unsigned button = 0; button < 32; ++button) mag_input_capture_controller_button(&device, button, buttons >> button & 1);
        }
        h.fire(Hook::SampleSeal);
        h.enter_handler();
        h.end_poll();
        h.end_tick();
        core.request_enabled(capture_on);
        core.refresh();
        return mag_controls_last_device();
    };
    const auto key = [&](uint32_t usage) {
        for (const bool down : {true, false}) {
            core.key(usage, down, time_ns(), core.stamp());
            if (down) core.press_seen();
            tick();
        }
        return mag_controls_last_device();
    };
    require(tick() == InputDevice::None && !core.installed(), "no capture without a player");
    // Its first press gives the controller its port, and counts.
    attached = true;
    mag_input_capture_controller_open(&device, 0);
    mag_input_capture_controller_rested(&device);
    require(tick(1) == InputDevice::Controller, "the controller's first press did not count");
    require(tick(1) == InputDevice::Controller && tick() == InputDevice::Controller, "and stays");
    // Keyboard and mouse only from here, beside the connected, idle controller.
    require(key(80) == InputDevice::KeyboardMouse && !core.installed(), "one key press did not take over in the front end");
    for (int i = 0; i < 100; ++i) require(tick() == InputDevice::KeyboardMouse, "an idle controller took over again");
    for (const uint32_t usage : {6u, 79u, 27u}) require(key(usage) == InputDevice::KeyboardMouse, "a further key");
    require(tick(1u << 13) == InputDevice::Controller && tick() == InputDevice::Controller, "the controller again");
    core.press_seen();
    require(tick() == InputDevice::KeyboardMouse, "one click did not take over");
    // A controller plugged in with a button held.
    mag_input_capture_controller_close(&device);
    attached = false;
    tick();
    attached = true;
    mag_input_capture_controller_open(&device, 0);
    require(tick(1) == InputDevice::KeyboardMouse && tick(1) == InputDevice::KeyboardMouse && tick() == InputDevice::KeyboardMouse,
            "a button held while connecting counted");
    require(tick(1) == InputDevice::Controller, "its next press");
    // The same with a stick: out while connecting is nothing, but one that brought the port counts.
    for (const bool rested : {false, true}) {
        require(key(80) == InputDevice::KeyboardMouse, "a key");
        mag_input_capture_controller_close(&device);
        attached = false;
        tick();
        attached = true;
        mag_input_capture_controller_open(&device, 0);
        if (rested) mag_input_capture_controller_rested(&device);
        const auto expected = rested ? InputDevice::Controller : InputDevice::KeyboardMouse;
        require(tick(0, 0.9) == expected && tick(0, 0.9) == expected, "a stick in the controller's first sample");
        core.press_seen();
        for (int i = 0; i < 40; ++i) require(tick(0, 0.9) == InputDevice::KeyboardMouse, "a stuck stick took over in the front end");
        require(tick() == InputDevice::KeyboardMouse && tick(0, 0.9) == InputDevice::Controller, "its next push");
    }
    mag_input_capture_controller_close(&device);
}

// 7.4: during a handler update, gameplay availability is the one read when the update began; a
// pause that starts inside the update is seen at the next handler update, and outside handler
// updates (the actor update) it is read anew.
void update_snapshot() {
    Harness h;
    h.idle_tick();
    mag_controls_push_event({{InputSource::Keyboard, 44}, true, time_ns()});
    h.begin_tick();
    h.enter_handler();
    h.m.put32(Pause + 0x9C0, 1);  // the game pauses while the owner's handler updates
    require(h.recognize(Jump), "a pause inside the update revoked gameplay before the next update");
    h.fire(Hook::HandlerExit);
    h.enter_handler();
    require(!h.recognize(Jump), "the next handler update kept gameplay while paused");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    // Gameplay again; a pause after the poll is caught by the actor update itself.
    h.m.put32(Pause + 0x9C0, 0);
    h.idle_tick();
    h.begin_tick();
    h.enter_handler();
    h.end_poll();
    h.m.put32(Pause + 0x9C0, 1);
    h.enter_actor();
    require(h.status() == std::string("native control map changed; waiting for fresh input"),
            "the actor update used a handler update's gameplay snapshot");
    h.end_tick();
}

// Another thread (the window's) may withdraw the attached frame at any moment: a focus or mouse
// capture change starts a new capture generation. Mid-recognition that is not an error: the game
// recognizes the control, nothing is published, and the next poll attaches as usual.
void withdrawn_frame() {
    Harness h;
    require(h.idle_tick() == Attached, "first tick did not attach on foot");
    mag_controls_push_event({{InputSource::Keyboard, 44}, true, time_ns()});  // Space: Jump.
    h.begin_tick();
    h.enter_handler();
    const auto before = h.tuple(Jump);
    static bool withdrawn;
    withdrawn = false;
    h.m.on_read = [](uint32_t address) {
        // While the adapter reads the tuning record (after its frame check), the window loses focus.
        if (!withdrawn && address == Tuning + 0x18) {
            withdrawn = true;
            mag_controls_set_window_capture(false, false);
        }
    };
    require(!h.recognize(Jump), "a withdrawn frame was published");
    require(withdrawn, "the withdrawal did not happen mid-recognition");
    h.m.on_read = nullptr;
    require(h.status().find("rejected") == std::string::npos, "a withdrawn frame was treated as an error");
    require(h.tuple(Jump) == before && h.cpu.gpr[11] == 0xDEAD, "a withdrawn frame changed the control or registers");
    require(!h.recognize(Jump), "the rest of the poll was not left to the game");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_set_window_capture(true, false);
    require(h.idle_tick() == Attached, "the next poll did not attach");
    require(capture_on, "desktop capture was dropped");
}

// A mounted weapon (a bunker turret) has its own handler, registered with the input manager like the
// player's: it watches the right stick's four look channels and the fire buttons with its own tokens,
// and the game updates it before the player's handler, so it consumes the look channels first. The
// soldier's look consumers do not run in the seat's movement state. Players found that in a bunker
// turret the mouse did not aim and the left button did not fire on keyboard and mouse: the adapter
// left the turret's controls native and read the turret's hold on look as a menu's.
#if defined(MAG_RETAIL_V212)
constexpr uint32_t SeatState = 0x01562890;
#else
constexpr uint32_t SeatState = 0x01A6C938;
#endif
struct Seat {
    uint32_t handler, fire, rockets, left, right, up, down;
};
// A registered seat handler with tokens of its own: fire on Fire's button (8), rockets on Cycle weapons'
// (17, R2 in this world) and the four look directions on the look channels.
Seat add_seat(Memory& m, uint32_t handler = 0x100D0000) {
    const uint32_t vtable = 0x01A70000;
    handler_base(m, handler, vtable, true);
    m.put32(vtable + UpdateSlot, BaseDescriptor);
    Seat seat{handler, watch(m, handler, 1, 0x0B00F001, 8), watch(m, handler, 2, 0x0B00F002, 17),
              watch(m, handler, 3, 0x0B00F003, 20), watch(m, handler, 4, 0x0B00F004, 21),
              watch(m, handler, 5, 0x0B00F005, 22), watch(m, handler, 6, 0x0B00F006, 23)};
    m.map(Registered + 0x20, 0x10);
    m.put32(Registered + 0x28, handler);
    m.link(InputManager + 0x2C, {Registered, Registered + 0x10, Registered + 0x20});
    return seat;
}
void seat_state(Memory& m) {
    m.put32(State, SeatState);
    m.put8(State + 0x10, 14);
}

// In a seat Aim's key is the seat's (its R2), and Aim's own button has none: a picture of it, as in the HUD's
// tactical menu, keeps the game's. Every other button's key is as on foot.
void seat_layout_report() {
    Harness h;
    h.adapter->set_layout_sink([](std::span<const ActionId, 16> actions) {
        std::copy(actions.begin(), actions.end(), layouts.emplace_back().begin());
    });
    h.idle_tick();
    h.idle_tick();
    auto on_foot = layouts.back();
    const auto aim = std::find(on_foot.begin(), on_foot.end(), Aim);
    require(aim != on_foot.end(), "Aim's button on foot");
    const Seat seat = add_seat(h.m);
    seat_state(h.m);
    h.idle_tick();
    h.begin_tick(), h.enter_handler(seat.handler), h.fire(Hook::HandlerExit), h.enter_handler(), h.end_poll(), h.enter_actor(), h.end_tick();
    h.idle_tick();
    *aim = 0;
    require(layouts.back() == on_foot, "in a seat Aim's button has no key, and only Aim's");
}
constexpr uint32_t Look = 0xFu << 20;  // the look channels, 20..23, as the pad record's consumed mask

void mounted_weapon() {
    test_poll_ns = 1;
    Harness h;
    const Seat seat = add_seat(h.m);
    seat_state(h.m);
    require(h.idle_tick() == Attached, "a seat did not attach on foot");
    mag_controls_set_window_capture(true, true);
    const auto value = [&](uint32_t record) { return mag_guest_tuple_value(h.tuple_at(record)); };
    struct Read {
        bool fire_taken, aim_taken;
        float fire, rockets, left, right, up, down, owner_fire;
    };
    // One poll as the game runs it: the seat's handler first (it consumes the look channels), then
    // the player's.
    const auto poll = [&]() {
        test_poll_ns += 100'000'000;
        Read out{};
        h.m.put32(Pad + 0x80, 0);
        h.begin_tick();
        h.enter_handler(seat.handler);
        out.fire_taken = h.recognize_record(seat.fire, seat.handler);
        h.recognize_record(seat.rockets, seat.handler);
        for (uint32_t record : {seat.left, seat.right, seat.up, seat.down}) h.recognize_record(record, seat.handler);
        h.m.put32(Pad + 0x80, Look);
        h.fire(Hook::HandlerExit);
        h.enter_handler();
        h.recognize(Fire);
        out.aim_taken = h.recognize(AimAlias);
        out.fire = value(seat.fire), out.rockets = value(seat.rockets), out.left = value(seat.left);
        out.right = value(seat.right), out.up = value(seat.up), out.down = value(seat.down);
        out.owner_fire = mag_guest_tuple_value(h.tuple(Fire));
        h.end_poll();
        h.enter_actor();
        h.end_tick();
        return out;
    };

    // The left mouse button fires the seat's own weapon (and the player's Fire, as R1 would).
    mag_controls_push_event({{InputSource::Mouse, 0}, true, time_ns()});
    auto read = poll();
    require(read.fire_taken && read.fire == 1.0f, "the left mouse button did not fire the turret");
    require(read.owner_fire == 1.0f, "the player's Fire stopped following the left mouse button");
    mag_controls_push_event({{InputSource::Mouse, 0}, false, time_ns()});
    read = poll();
    require(read.fire == 0.0f, "the turret kept firing after the release");
    // Its hold on the look channels is the seat's, not a menu's: the mouse stays locked.
    for (int i = 0; i < 4; ++i) read = poll();
    require(capture_on && mouse_on, "the seat's look channels released the mouse lock");
    require(h.status() == std::string(Attached), "the seat was reported as a menu holding look");

    // The mouse drives the right stick: fast to the right pushes it fully, slowly up part way.
    mag_controls_push_relative_mouse(1000, 0);
    read = poll();
    require(read.right == 1.0f && read.left == 0.0f && read.up == 0.0f && read.down == 0.0f,
            "fast mouse motion to the right did not push the turret's stick right");
    mag_controls_push_relative_mouse(0, -5);  // counts are down-positive
    read = poll();
    require(read.up > 0.0f && read.up < 1.0f && read.down == 0.0f && read.right == 1.0f,
            "slow upward motion did not push the turret's stick part way up");
    for (int i = 0; i < 2; ++i) read = poll();
    require(read.up == 0.0f && read.right == 0.0f, "a mouse at rest did not centre the stick");
    mag_controls_push_relative_mouse(-1000, 0);
    read = poll();
    require(read.left == 1.0f && read.right == 0.0f, "leftward motion did not push the stick left");

    // The right mouse button fires the secondary weapon (R2) and is no Aim press in the seat; the
    // key bound to R2's action fires it too.
    mag_controls_push_event({{InputSource::Mouse, 1}, true, time_ns()});
    read = poll();
    require(read.rockets == 1.0f, "the right mouse button did not fire the turret's secondary weapon");
    require(!read.aim_taken, "the right mouse button pressed the player's Aim in a seat");
    mag_controls_push_event({{InputSource::Mouse, 1}, false, time_ns()});
    read = poll();
    require(read.rockets == 0.0f, "the secondary weapon kept firing after the release");
    mag_controls_push_event({{InputSource::Keyboard, 20}, true, time_ns()});  // Q: Cycle weapons
    read = poll();
    require(read.rockets == 1.0f, "Cycle weapons' key did not fire the secondary weapon");
    mag_controls_push_event({{InputSource::Keyboard, 20}, false, time_ns()});
    poll();
    mag_controls_push_event({{InputSource::Keyboard, 26}, true, time_ns()});  // W: no throttle on a turret
    read = poll();
    require(read.rockets == 0.0f, "W fired the turret's secondary weapon");
    mag_controls_push_event({{InputSource::Keyboard, 26}, false, time_ns()});
    poll();

    // A cancel gives the held stick and buttons back.
    mag_controls_push_relative_mouse(1000, 0);
    h.m.put32(Pad + 0x80, 0);
    h.begin_tick();
    h.enter_handler(seat.handler);
    h.recognize_record(seat.right, seat.handler);
    require(value(seat.right) == 1.0f, "stick not pushed before the cancel");
    h.cpu.gpr[3] = Handler;
    h.fire(Hook::HandlerRefresh);
    h.fire(Hook::HandlerRefreshed);
    require(h.tuple_at(seat.right) == mag_guest_neutral_tuple(), "a cancel kept the turret's stick pushed");
    h.fire(Hook::HandlerExit);
    h.fire(Hook::PollExit);
    h.end_tick();

    // A menu that takes the look channels before the seat still holds look: the seat consumed
    // nothing of its own, so the lock follows the menu.
    for (int i = 0; i < 4; ++i) {
        h.m.put32(Pad + 0x80, Look);
        h.begin_tick();
        h.enter_handler(seat.handler);
        h.fire(Hook::HandlerExit);
        h.enter_handler();
        h.end_poll();
        h.enter_actor();
        h.end_tick();
    }
    require(capture_on && !mouse_on, "a menu holding look before the seat did not release the mouse");
    // A paused game is a menu: nothing is taken over.
    h.m.put32(Pad + 0x80, 0);
    h.m.put32(Pause + 0x9C0, 1);
    require(h.idle_tick() == "native menu buttons attached", "paused game attached on foot");
    mag_controls_push_event({{InputSource::Mouse, 0}, true, time_ns()});
    h.begin_tick();
    h.enter_handler(seat.handler);
    require(!h.recognize_record(seat.fire, seat.handler), "a menu let the left mouse button fire the turret");
    h.fire(Hook::HandlerExit);
    h.fire(Hook::PollExit);
    h.end_tick();
    mag_controls_push_event({{InputSource::Mouse, 0}, false, time_ns()});
}

// On foot (a soldier aim state) the mouse aims the soldier and the right button aims: no stick, and
// a registered handler reading the fire buttons gets the left button as R1 would press it.
void registered_handler_on_foot() {
    Harness h;
    const Seat seat = add_seat(h.m);
    require(h.idle_tick() == Attached, "a registered handler blocked attachment");
    mag_controls_set_window_capture(true, true);
    mag_controls_push_event({{InputSource::Mouse, 0}, true, time_ns()});
    mag_controls_push_event({{InputSource::Mouse, 1}, true, time_ns()});
    mag_controls_push_relative_mouse(1000, 0);
    h.begin_tick();
    h.enter_handler(seat.handler);
    require(h.recognize_record(seat.fire, seat.handler) && mag_guest_tuple_value(h.tuple_at(seat.fire)) == 1.0f,
            "the left mouse button did not press a registered handler's R1");
    require(!h.recognize_record(seat.right, seat.handler), "the mouse pushed the stick in a soldier aim state");
    h.fire(Hook::HandlerExit);
    h.enter_handler();
    require(h.recognize(AimAlias) && mag_guest_tuple_value(h.tuple(AimAlias)) == 1.0f, "the right button stopped aiming on foot");
    h.end_poll();
    h.enter_actor();
    h.end_tick();
    mag_controls_push_event({{InputSource::Mouse, 0}, false, time_ns()});
    mag_controls_push_event({{InputSource::Mouse, 1}, false, time_ns()});
}

// A vehicle driver's own handler (registered, updated before the player's) watches the triggers for
// throttle and brake (R2 accelerates, L2 brakes and reverses) and the left stick's horizontal for
// steering, with tokens of its own. On keyboard and mouse W and S drive it, as do the triggers' own keys.
void vehicle_driver() {
    Harness h;
    const uint32_t driver = 0x100D8000, vtable = 0x01A70100;
    handler_base(h.m, driver, vtable, true);
    h.m.put32(vtable + 8, BaseDescriptor);
    // In this world Cycle weapons is on 17 (R2), Cycle equipment on 18 (L2), Strafe left and right on 6, 7.
    const uint32_t throttle = watch(h.m, driver, 1, 0x0D00F001, 17), brake = watch(h.m, driver, 2, 0x0D00F002, 18),
                   left = watch(h.m, driver, 3, 0x0D00F003, 6), right = watch(h.m, driver, 4, 0x0D00F004, 7),
                   smoke = watch(h.m, driver, 5, 0xE3DD5118, 8);  // vsmoke on R1
    h.m.map(Registered + 0x20, 0x10);
    h.m.put32(Registered + 0x28, driver);
    h.m.link(InputManager + 0x2C, {Registered, Registered + 0x10, Registered + 0x20});
    const auto value = [&](uint32_t record) { return mag_guest_tuple_value(h.tuple_at(record)); };
    const auto poll = [&](std::initializer_list<uint32_t> keys, bool down) {
        for (uint32_t key : keys) mag_controls_push_event({{InputSource::Keyboard, key}, down, time_ns()});
        h.begin_tick();
        h.enter_handler(driver);
        for (uint32_t record : {throttle, brake, left, right, smoke}) h.recognize_record(record, driver);
        h.fire(Hook::HandlerExit);
        // The player's handler reads its own movement and trigger controls too, as the game runs it.
        h.enter_handler();
        for (uint32_t token : {Forward, Backward, Left, Right, CycleWeapons, CycleEquipment}) h.recognize(token);
        h.end_poll();
        h.enter_actor();
        h.end_tick();
    };
    // On foot W is no throttle: the registered handler's R2 reads only Cycle weapons' key there.
    require(h.idle_tick() == Attached, "a registered driver handler blocked attachment");
    poll({26}, true);
    require(value(throttle) == 0.0f, "W pressed a registered handler's R2 on foot");
    poll({26}, false);

    seat_state(h.m);
    require(h.idle_tick() == Attached, "the driver's seat did not attach on foot");
    poll({26}, true);  // W
    require(value(throttle) == 1.0f && value(brake) == 0.0f, "W did not accelerate");
    poll({26}, false);
    require(value(throttle) == 0.0f, "the throttle stayed open after W was released");
    poll({22}, true);  // S
    require(value(brake) == 1.0f && value(throttle) == 0.0f, "S did not brake");
    poll({22}, false);
    poll({4}, true);  // A
    require(value(left) == 1.0f && value(right) == 0.0f, "A did not steer left");
    poll({4}, false);
    poll({7}, true);  // D
    require(value(right) == 1.0f, "D did not steer right");
    poll({7}, false);
    poll({20}, true);  // Q, Cycle weapons' own key, still accelerates
    require(value(throttle) == 1.0f, "R2's own key stopped accelerating");
    poll({20}, false);
    // The right mouse button is a seat's R2 alias on a turret, never a driver's throttle.
    mag_controls_push_event({{InputSource::Mouse, 1}, true, time_ns()});
    poll({}, true);
    require(value(throttle) == 0.0f, "the right mouse button opened the throttle");
    mag_controls_push_event({{InputSource::Mouse, 1}, false, time_ns()});
    poll({}, false);
    poll({5}, true);  // B: smoke screen, by its own token
    require(value(smoke) == 1.0f, "B did not fire the smoke screen");
    poll({5}, false);
    // W and S together: each trigger reads its own key.
    poll({26, 22}, true);
    require(value(throttle) == 1.0f && value(brake) == 1.0f, "W and S together did not press both triggers");
    poll({26, 22}, false);
}

// A seat's context (2.3). A player spawned seated in a field hospital on retail 2.12 saw the seat's
// prompts "[E] EXIT" and "[C] CHANGE SEATS" (the Circle and Triangle pictures, named by Interact's and
// Crouch's keys, 12.5), but C sent no seat change: the player's handler watches Change seats on the
// Triangle's channel beside Crouch, and only V pressed it. The player attaches on foot, mounts (the seat
// state and the seat's handler appear), changes seats, and dismounts back on foot:
// - on foot, C crouches and changes no seat;
// - seated, E presses the player's Interact (exit), V changes seats, the mouse turns the seat (its
//   right stick) with the lock kept, and where the layout allows it (SeatChangeOnStance, retail 2.12)
//   C changes seats too, as the console's Triangle does; elsewhere C changes no seat;
// - dismounted, the player is on foot again and C only crouches.
void seat_context() {
    test_poll_ns = 1;
    Harness h;
    // Change seats on the player's handler, on Crouch's channel (16 in this world, the Triangle).
    const uint32_t seat_next = watch(h.m, Handler, 7, SeatNext, 16);
    require(h.idle_tick() == Attached, "first tick did not attach on foot");
    mag_controls_set_window_capture(true, true);
    const auto value = [&](uint32_t record) { return mag_guest_tuple_value(h.tuple_at(record)); };
    const auto press = [&](uint32_t key, bool down) { mag_controls_push_event({{InputSource::Keyboard, key}, down, time_ns()}); };
    struct Read {
        float stance, seat_next, interact, stick_right;
    };
    std::optional<Seat> mounted;
    // One poll as the game runs it: the seat's handler first (when mounted), then the player's.
    const auto poll = [&]() {
        test_poll_ns += 100'000'000;
        Read out{};
        h.m.put32(Pad + 0x80, 0);
        h.begin_tick();
        if (mounted) {
            h.enter_handler(mounted->handler);
            for (uint32_t record : {mounted->left, mounted->right, mounted->up, mounted->down})
                h.recognize_record(record, mounted->handler);
            out.stick_right = value(mounted->right);
            h.m.put32(Pad + 0x80, Look);
            h.fire(Hook::HandlerExit);
        }
        h.enter_handler();
        h.recognize(Stance);
        h.recognize_record(seat_next, Handler);
        h.recognize(Interact);
        out.stance = mag_guest_tuple_value(h.tuple(Stance));
        out.seat_next = value(seat_next);
        out.interact = mag_guest_tuple_value(h.tuple(Interact));
        h.end_poll();
        h.enter_actor();
        h.end_tick();
        return out;
    };

    // On foot: C crouches and changes no seat.
    press(6, true);
    auto read = poll();
    require(read.stance == 1.0f, "C did not crouch on foot");
    require(read.seat_next == 0.0f, "C changed seats on foot");
    press(6, false);
    poll();
    poll();

    // Mount: the seat state and the seat's own handler (the look channels) appear.
    mounted = add_seat(h.m);
    seat_state(h.m);
    require(h.idle_tick() == Attached, "a seat did not attach");
    for (int i = 0; i < 4; ++i) read = poll();
    require(capture_on && mouse_on, "the seat released the mouse lock");
    require(h.status() == std::string(Attached), "the seat was reported as a menu holding look");

    // E presses the player's own Interact (exit the seat), as the Circle does.
    press(8, true);
    read = poll();
    require(read.interact == 1.0f, "E did not press Interact (exit) in a seat");
    press(8, false);
    read = poll();
    require(read.interact == 0.0f, "Interact stayed pressed after E was released");
    poll();

    // V changes seats.
    press(25, true);
    read = poll();
    require(read.seat_next == 1.0f, "V did not change seats");
    press(25, false);
    read = poll();
    require(read.seat_next == 0.0f, "Change seats stayed pressed after V was released");
    poll();

    // C, the key the Triangle picture shows, still presses Crouch (the Triangle presses both), and
    // changes seats where the layout allows it.
    press(6, true);
    read = poll();
    if constexpr (mag_guest::SeatChangeOnStance)
        require(read.seat_next == 1.0f, "C did not change seats in a seat");
    else
        require(read.seat_next == 0.0f, "C changed seats where the layout does not allow it");
    require(read.stance == 1.0f, "C stopped pressing Crouch in a seat");
    read = poll();
    if constexpr (mag_guest::SeatChangeOnStance) require(read.seat_next == 1.0f, "a held C let go of Change seats");
    press(6, false);
    read = poll();
    require(read.seat_next == 0.0f && read.stance == 0.0f, "releasing C did not release Change seats and Crouch");
    poll();

    // A small movement that the gun can finish in one poll centres immediately afterwards.
    mag_controls_push_relative_mouse(10, 0);
    read = poll();
    require(read.stick_right > 0 && read.stick_right < 1, "the mouse did not turn the seat part way");
    read = poll();
    require(read.stick_right == 0.0f, "a mouse at rest did not centre the seat's stick");

    // Dismount: the seat's handler goes away and the player is back in a soldier state.
    h.m.link(InputManager + 0x2C, {Registered, Registered + 0x10});
    h.m.put32(State, BasicStateVtable);
    h.m.put8(State + 0x10, 1);
    mounted.reset();
    require(h.idle_tick() == Attached, "dismounting did not attach on foot again");
    poll();
    require(capture_on && mouse_on, "the mouse lock was not kept on foot");
    press(6, true);
    read = poll();
    require(read.stance == 1.0f, "C did not crouch after dismounting");
    require(read.seat_next == 0.0f, "C changed seats after dismounting");
    press(6, false);
    read = poll();
    require(read.stance == 0.0f, "Crouch stayed pressed after C was released");
}

// A gunner's seat (2.3). On retail 2.12 (Windows, hosted Domination, 2026-11-30) a player in a field
// hospital's passenger seat changed seats to its gunner's seat (seat 0: a minigun and rockets with a
// gunsight view). The census showed two seat handlers in that state: the passenger seat's free look
// (its own tokens on the look channels and two on L3) and the turret's (its own tokens on the look
// channels and one each on R1 and R2), the same pair of handlers v1.0's seats use. In both seats
// mouse look (7.5) is off by design, as the seat's state is outside the mouse look table; the mouse
// drives the right stick of every seat handler instead. The player rides the passenger seat, changes
// to the gunner's (both handlers, then the turret's alone), changes back, and dismounts:
// - in the gunner's seat the mouse turns the turret (fast fully, slow part way, at rest centred), the
//   left button fires its R1 and the right button its R2, with the mouse lock kept;
// - back in the passenger seat the mouse turns the free look again, as before;
// - dismounted, the mouse aims the soldier again and pushes no seat's stick.
struct FreeLook {
    uint32_t handler, l3, left, right, up, down;
};
FreeLook add_free_look(Memory& m) {
    const uint32_t handler = 0x100E0000, vtable = 0x01A70200;
    handler_base(m, handler, vtable, true);
    m.put32(vtable + UpdateSlot, BaseDescriptor);
    // L3 is Sprint's channel (11) in this world; watch slots 8..12 are this handler's.
    return {handler, watch(m, handler, 8, 0x0E00F001, 11), watch(m, handler, 9, 0x0E00F002, 20),
            watch(m, handler, 10, 0x0E00F003, 21), watch(m, handler, 11, 0x0E00F004, 22),
            watch(m, handler, 12, 0x0E00F005, 23)};
}
// Registers the given handlers with the input manager after the UI's and the player's.
void register_handlers(Memory& m, const std::vector<uint32_t>& handlers) {
    std::vector<uint32_t> nodes = {Registered, Registered + 0x10};
    uint32_t node = Registered + 0x20;
    for (uint32_t handler : handlers) {
        m.map(node, 0x10);
        m.put32(node + 8, handler);
        nodes.push_back(node);
        node += 0x10;
    }
    m.link(InputManager + 0x2C, nodes);
}

struct GunnerSeat {
    Harness h;
    const FreeLook free_look = add_free_look(h.m);
    Seat turret = add_seat(h.m);
    bool free_look_on = false, turret_on = false;
    struct Read {
        float fire, rockets, turret_right, turret_up, turret_left, turret_down, look_right;
        bool turret_taken, look_taken;
    };
    explicit GunnerSeat(ControlsProfile profile = mag_game_controls_default_profile()) : h(profile) {
        test_poll_ns = 1;
        register_handlers(h.m, {});
    }
    float value(uint32_t record) const { return mag_guest_tuple_value(h.tuple_at(record)); }
    // Seats the player: the passenger seat's free look and the gunner's turret as asked, or on foot.
    void seat(bool passenger, bool gunner) {
        free_look_on = passenger;
        turret_on = gunner;
        std::vector<uint32_t> handlers;
        if (gunner) handlers.push_back(turret.handler);
        if (passenger) handlers.push_back(free_look.handler);
        register_handlers(h.m, handlers);
        if (handlers.empty()) {
            h.m.put32(State, BasicStateVtable);
            h.m.put8(State + 0x10, 1);
        } else {
            seat_state(h.m);
        }
    }
    void mount(bool passenger, bool gunner, const char* why) {
        seat(passenger, gunner);
        require(h.idle_tick() == Attached, why);
    }
    // One poll as the game runs it: the seat handlers first (each consumes the look channels), then
    // the player's; the actor update prepares mouse look where the state allows it.
    Read poll(uint64_t elapsed_ns = 100'000'000) {
        test_poll_ns += elapsed_ns;
        Read out{};
        h.m.put32(Pad + 0x80, 0);
        h.begin_tick();
        if (turret_on) {
            h.enter_handler(turret.handler);
            h.recognize_record(turret.fire, turret.handler);
            h.recognize_record(turret.rockets, turret.handler);
            for (uint32_t record : {turret.left, turret.right, turret.up, turret.down})
                out.turret_taken |= h.recognize_record(record, turret.handler);
            h.m.put32(Pad + 0x80, Look);
            h.fire(Hook::HandlerExit);
        }
        if (free_look_on) {
            h.enter_handler(free_look.handler);
            h.recognize_record(free_look.l3, free_look.handler);
            for (uint32_t record : {free_look.left, free_look.right, free_look.up, free_look.down})
                out.look_taken |= h.recognize_record(record, free_look.handler);
            h.m.put32(Pad + 0x80, Look);
            h.fire(Hook::HandlerExit);
        }
        h.enter_handler();
        h.recognize(Fire);
        h.recognize(AimAlias);
        out.fire = value(turret.fire), out.rockets = value(turret.rockets);
        out.turret_right = value(turret.right), out.turret_up = value(turret.up), out.turret_left = value(turret.left);
        out.turret_down = value(turret.down);
        out.look_right = value(free_look.right);
        h.end_poll();
        h.enter_actor();
        h.m.putf(Actor + 0x184, 0.7f);
        h.m.putf(Actor + 0x18C, -0.4f);
        h.cpu.gpr[30] = Logic;
        h.cpu.gpr[31] = State;
        h.cpu.fpr[31] = 1.0 / 30;
        h.fire(Hook::Prepare);
        h.end_tick();
        return out;
    }
};

void gunner_seat() {
    GunnerSeat g;
    auto& h = g.h;
    require(h.idle_tick() == Attached, "first tick did not attach on foot");
    mag_controls_set_window_capture(true, true);
    const auto button = [](uint32_t which, bool down) {
        mag_controls_push_event({{InputSource::Mouse, which}, down, time_ns()});
    };

    // The passenger seat: the mouse turns the free look.
    g.mount(true, false, "the passenger seat did not attach");
    mag_controls_push_relative_mouse(1000, 0);
    auto read = g.poll();
    require(read.look_taken && read.look_right == 1.0f, "the mouse did not turn the passenger seat's free look");
    read = g.poll();
    require(read.look_right == 0.0f, "a mouse at rest did not centre the free look");

    // Change to the gunner's seat: the census showed the free look and the turret both registered,
    // and the turret alone is checked too.
    for (const bool with_free_look : {true, false}) {
        g.mount(with_free_look, true, "the gunner's seat did not attach");
        for (int i = 0; i < 4; ++i) read = g.poll();
        require(capture_on && mouse_on, "the gunner's seat released the mouse lock");
        require(h.status() == std::string(Attached), "the gunner's seat was reported as a menu or as mouse look");
        // The mouse turns the turret: fast to the right fully, slowly up part way, at rest centred.
        mag_controls_push_relative_mouse(1000, 0);
        read = g.poll();
        require(read.turret_taken && read.turret_right == 1.0f && read.turret_left == 0.0f && read.turret_up == 0.0f,
                "fast mouse motion did not push the turret's stick right");
        require(h.status() == std::string(Attached), "the soldier's mouse look ran in the gunner's seat");
        if (with_free_look) require(read.look_right == 1.0f, "the free look beside the turret lost the mouse");
        mag_controls_push_relative_mouse(0, -5);  // counts are down-positive
        read = g.poll();
        require(read.turret_up > 0.0f && read.turret_up < 1.0f && read.turret_right == 1.0f,
                "slow upward motion did not push the turret's stick part way up");
        for (int i = 0; i < 2; ++i) read = g.poll();
        require(read.turret_up == 0.0f && read.turret_right == 0.0f, "a mouse at rest did not centre the turret");
        mag_controls_push_relative_mouse(-1000, 0);
        read = g.poll();
        require(read.turret_left == 1.0f && read.turret_right == 0.0f, "leftward motion did not push the turret left");
        g.poll();
        // The left button fires the minigun (R1), the right button the rockets (R2).
        button(0, true);
        read = g.poll();
        require(read.fire == 1.0f, "the left mouse button did not fire the turret");
        button(0, false);
        read = g.poll();
        require(read.fire == 0.0f, "the turret kept firing after the release");
        button(1, true);
        read = g.poll();
        require(read.rockets == 1.0f, "the right mouse button did not fire the turret's rockets");
        button(1, false);
        read = g.poll();
        require(read.rockets == 0.0f, "the rockets kept firing after the release");
    }

    // Back to the passenger seat: the turret's handler is gone and the mouse turns the free look.
    g.mount(true, false, "changing back to the passenger seat did not attach");
    mag_controls_push_relative_mouse(1000, 0);
    read = g.poll();
    require(read.look_right == 1.0f, "the mouse did not turn the free look after leaving the gunner's seat");
    require(h.status() == std::string(Attached), "the soldier's mouse look ran in the passenger seat");
    g.poll();

    // Dismount: on foot the mouse aims the soldier again and no seat's stick moves.
    g.mount(false, false, "dismounting did not attach on foot");
    mag_controls_push_relative_mouse(1000, 0);
    read = g.poll();
    require(h.status() == std::string("on-foot mouse prepared"), "the mouse did not aim the soldier after dismounting");
    require(read.look_right == 0.0f && read.turret_right == 0.0f, "a seat's stick moved on foot");
}

// The gunner's seat under MAG_GAME_CONTROLS_TRACE: the per-seat look line (checked on stderr by the
// test) says what the turret's own look controls were given.
void gunner_seat_trace() {
    GunnerSeat g;
    require(g.h.idle_tick() == Attached, "first tick did not attach on foot");
    mag_controls_set_window_capture(true, true);
    g.mount(false, true, "the gunner's seat did not attach");
    mag_controls_push_relative_mouse(1000, 0);
    g.poll();
    mag_controls_push_relative_mouse(0, -5);
    g.poll();
    std::this_thread::sleep_for(std::chrono::milliseconds(1100));
    g.poll(1'100'000'000);
}

// Mouse travel in a weapon seat (7.5). On retail 2.12 a field hospital's turret turns about 40
// degrees per second at full stick, and a slow mouse sweep pushed its stick only below its press
// threshold (0.30 there): 400 counts turned it 1 or 2 degrees, 800 counts 3 or 4. Where the layout
// sets WeaponSeatMouseTravel, the mouse's look is owed to a weapon seat (a seat handler that also
// watches Fire's button) as stick-seconds and paid at up to full stick, each push lifted just above
// the control's press threshold (0.5 in this world, so 0.52):
// - a slow sweep pays in lifted pushes, never one below the threshold, and in total what it owed;
// - a fast sweep pushes fully for as long as it owes, after the mouse has stopped, but owes at most
//   0.25 stick-seconds, so the seat stops turning within 0.25 s;
// - turning back first pays what is still owed;
// - the passenger seat's free look keeps the speed stick.
// Synthetic polls use the maximum interval of 0.1 s.
void weapon_seat_travel() {
    GunnerSeat g;
    require(g.h.idle_tick() == Attached, "first tick did not attach on foot");
    mag_controls_set_window_capture(true, true);
    constexpr double Interval = 0.1, Lift = 0.52, PerRadian = 0.9, MaxCarry = 0.25;
    const auto paced = [&](double dx) {
        if (dx) mag_controls_push_relative_mouse(dx, 0);
        return g.poll();
    };
    // The free look reads the mouse's speed in either build: 3 counts in 0.1 s push it 0.01.
    g.mount(true, false, "the passenger seat did not attach");
    paced(0);
    auto read = paced(3);
    require(std::abs(read.look_right - 0.01f) < 1e-4f, "the passenger seat's free look lost the speed stick");

    g.mount(false, true, "the gunner's seat did not attach");
    paced(0);
    paced(0);
    // A slow sweep: 30 counts (0.03 rad) a poll for ten polls.
    double paid = 0;
    unsigned pushes = 0;
    for (int i = 0; i < 10; ++i) {
        read = paced(30);
        const double right = read.turret_right;
        require(read.turret_left == 0.0f, "a slow sweep right pushed the turret left");
        require(right == 0.0 || std::abs(right - Lift) < 1e-6, "a slow sweep pushed the turret below its press threshold");
        pushes += right > 0;
        paid += right * Interval;
    }
    const double owed = 10 * 0.03 * PerRadian;
    require(pushes >= 4 && pushes <= 6, "a slow sweep was not paid in lifted pushes");
    require(std::abs(paid - owed) <= Lift * Interval / 2 + 1e-9, "a slow sweep did not pay what it owed");
    // At rest nothing more is paid (what remains is less than half a lifted push).
    for (int i = 0; i < 3; ++i) {
        read = paced(0);
        require(read.turret_right == 0.0f && read.turret_left == 0.0f, "a turret at rest kept turning");
    }

    // A fast sweep: 1000 counts (1 rad, 0.9 stick-seconds) in one poll, then the mouse stops. Only
    // the cap is owed: the turret is pushed fully for 0.25 s and then stops.
    read = paced(1000);
    paid = read.turret_right * Interval;
    require(read.turret_right == 1.0f, "a fast sweep did not push the turret fully");
    unsigned full = 1, after = 0;
    for (int i = 0; i < 8; ++i) {
        read = paced(0);
        require(read.turret_left == 0.0f, "a fast sweep pushed the turret back");
        require(read.turret_right == 0.0f || read.turret_right >= 0.5f, "a fast sweep's tail was below the threshold");
        full += read.turret_right == 1.0f;
        after += read.turret_right > 0;
        paid += read.turret_right * Interval;
    }
    require(full >= 2, "a fast sweep did not keep the turret pushed after the mouse stopped");
    require(after * Interval <= MaxCarry + 1e-9, "a fast sweep kept the turret turning too long");
    require(std::abs(paid - MaxCarry) <= Lift * Interval, "a fast sweep did not pay up to the cap");

    // Turning back first pays what is still owed: 400 counts right, then 100 left.
    auto first = paced(400), second = paced(-100);
    paid = (first.turret_right + second.turret_right) * Interval;
    double back = (first.turret_left + second.turret_left) * Interval;
    for (int i = 0; i < 6; ++i) {
        read = paced(0);
        paid += read.turret_right * Interval;
        back += read.turret_left * Interval;
    }
    require(back == 0.0, "turning back pushed the turret left while it still owed a turn right");
    // The 400 counts owe only up to the cap.
    require(std::abs(paid - (std::min(0.4 * PerRadian, MaxCarry) - 0.1 * PerRadian)) <= Lift * Interval,
            "turning back did not pay the net turn");

    // Changing back to the passenger seat and dismounting leave nothing owed behind.
    g.mount(true, false, "changing back to the passenger seat did not attach");
    paced(60);
    g.mount(false, true, "the gunner's seat did not attach again");
    paced(0);
    read = paced(0);
    require(read.turret_right == 0.0f, "a sweep in the passenger seat was paid to the turret");
}

// Independent forward model of the v1.0 gun (2.3). Sample speed at 1 ms midpoints during
// one continuous push. The fitted rise time is an estimate, not a measured game parameter.
double gun_turn(double push, double top, int start_ms, int duration_ms) {
    double degrees = 0;
    for (int i = 0; i < duration_ms; ++i)
        degrees += top * push * push * (1 - std::exp(-(start_ms + i + 0.5) / 110)) / 1000;
    return degrees;
}

void gun_angles() {
    for (auto [ms, degrees] : {std::pair{80, 1.2}, {120, 2.6}, {280, 10.0}, {530, 24.0}})
        require(std::abs(gun_turn(1, 57, 0, ms) - degrees) < 0.2, "model missed a timed full push");

    GunnerSeat g;
    require(g.h.idle_tick() == Attached, "first tick did not attach on foot");
    mag_controls_set_window_capture(true, true);
    g.mount(true, true, "the gunner's seat did not attach");
    g.h.m.putf(Tuning + 8, 0.10f);
    g.h.m.putf(Tuning + 0x0C, 0.90f);
    g.h.m.putf(Tuning + 0x14, 0.30f);

    // Feed real adapter tuples to the model. The only limits on a sweep from rest are
    // travel at hip sensitivity and how far a full push can turn before the deadline.
    const auto sweep = [&](int dx, int dy, int ms, double target, int step = 10) {
        const double top = dx ? 57 : 36;
        const double expected = std::min(std::abs(target), gun_turn(1, top, 0, ms + 250));
        double degrees = 0;
        int pushed = 0;
        for (int t = 0; t < ms + 300; t += step) {
            if (t < ms) mag_controls_push_relative_mouse(double(dx * step) / ms, double(dy * step) / ms);
            const auto read = g.poll(step * 1'000'000);
            const double x = read.turret_right - read.turret_left, y = read.turret_up - read.turret_down;
            const double push = (dx ? x : y) * (target < 0 ? -1 : 1);
            require(read.turret_taken && (dx ? y : x) == 0 && push >= 0 && push <= 1, "wrong axis or sign");
            require(t >= ms || push > 0, "a continuous sweep was broken into separate pushes");
            if (push > 0) {
                require(t == pushed && t + step <= ms + 250, "gun restarted or pushed past the stop deadline");
                degrees += gun_turn(push, top, t, step);
                pushed += step;
            }
            require(degrees <= std::abs(target) * std::min(1.0, double(t + step) / ms) + 0.01, "gun overshot");
            if (dx == 80 && t >= 500 && t < ms)
                require(push > 0.28 && push < 0.30, "slow sweep did not hold an even sub-threshold push");
        }
        std::cout << dx << "," << dy << " in " << ms << " ms: " << degrees << " deg, tail " << pushed - ms << " ms\n";
        require(std::abs(degrees - expected) < 0.01, "gun missed the attainable angle");
        return degrees;
    };
    constexpr double PerCount = 0.001 * 180 / std::numbers::pi;
    const double slow = sweep(400, 0, 1000, 400 * PerCount);
    sweep(800, 0, 130, 800 * PerCount);
    const double longer = sweep(800, 0, 2000, 800 * PerCount);
    sweep(1600, 0, 2000, 1600 * PerCount);
    sweep(2400, 0, 2000, 2400 * PerCount);
    sweep(0, -4000, 1000, 4000 * PerCount);
    require(std::abs(slow - sweep(400, 0, 300, 400 * PerCount)) < 0.01, "400 counts changed with speed");
    require(std::abs(longer - sweep(800, 0, 800, 800 * PerCount)) < 0.01, "800 counts changed with speed");
    sweep(80, 0, 1000, 80 * PerCount, 50);
    sweep(400, 0, 1000, 400 * PerCount, 25);
    sweep(0, -400, 1000, 400 * PerCount);
    sweep(0, 400, 1000, -400 * PerCount);

    auto profile = mag_game_controls_default_profile();
    profile.mouse.radians_per_count = 0.002;
    profile.mouse.x_gain = 0.75;
    profile.mouse.y_gain = 0.625;
    profile.mouse.invert_y = true;
    g.h.adapter->request_profile(profile);
    g.poll();
    mag_controls_set_window_capture(true, true);
    g.poll();
    sweep(-200, 0, 1000, -300 * PerCount);
    sweep(0, -200, 1000, -250 * PerCount);
}

void gun_handoff() {
    GunnerSeat g;
    require(g.h.idle_tick() == Attached, "first tick did not attach on foot");
    mag_controls_set_window_capture(true, true);
    const auto start = [&] {
        g.seat(true, true);
        mag_controls_push_relative_mouse(1000, -1000);
        const auto read = g.poll(20'000'000);
        require(read.turret_right == 1 && read.turret_up == 1, "lost the first motion on mounting");
    };
    const auto stopped = [&](const char* why) {
        const auto read = g.poll(20'000'000);
        require(!read.turret_right && !read.turret_up && !read.turret_left && !read.turret_down, why);
    };
    for (bool passenger : {true, false}) {
        start();
        g.seat(passenger, false);
        mag_controls_push_relative_mouse(6, 0);
        const auto read = g.poll(20'000'000);
        if (passenger) require(std::abs(read.look_right - 0.1) < 1e-5, "passenger lost the speed stick");
        else require(g.h.status() == "on-foot mouse prepared", "dismount lost on-foot look");
        g.seat(true, true);
        stopped("remount kept the old gun's travel");
    }
    start();
    mag_controls_set_window_capture(true, false);
    mag_controls_set_window_capture(true, true);
    stopped("losing mouse lock kept the gun moving");
    start();
    g.turret = add_seat(g.h.m, 0x100D8000);
    stopped("a different weapon handler inherited the old turn");
    start();
    mag_controls_push_relative_mouse(-10, 0);
    const auto reversed = g.poll(20'000'000);
    require(reversed.turret_left > 0 && !reversed.turret_right && reversed.turret_up == 1,
            "reversal fought the mouse or interrupted the other axis");
    const auto expired = g.poll(300'000'000);
    require(!expired.turret_left && !expired.turret_up, "a long poll paid expired travel");
}

// A focus loss can be followed by recapture before the next game poll. A weapon's bounded
// mouse travel belongs to the old capture and must not turn the turret after that reset.
void weapon_seat_capture_reset() {
    GunnerSeat g;
    require(g.h.idle_tick() == Attached, "first tick did not attach on foot");
    mag_controls_set_window_capture(true, true);
    g.mount(false, true, "the gunner's seat did not attach");
    g.poll();
    g.poll();
    mag_controls_push_relative_mouse(1000, 0);
    auto read = g.poll();
    require(read.turret_right == 1.0f, "a fast sweep did not start turning the turret");
    mag_controls_set_window_capture(false, false);
    mag_controls_set_window_capture(true, true);
    read = g.poll();
    require(read.turret_right == 0.0f && read.turret_left == 0.0f,
            "old weapon mouse travel survived a capture reset");
    mag_controls_push_relative_mouse(-1000, 0);
    read = g.poll();
    require(read.turret_left == 1.0f && read.turret_right == 0.0f,
            "fresh mouse motion after recapture did not turn the turret left");
}

// In a seat the mouse pushes the stick: that push is never the controller's. The seat's own keys count.
void aim_assist_seat() {
    test_poll_ns = 1;
    AssistPlayer p;
    const Seat seat = add_seat(p.h.m);
    seat_state(p.h.m);
    float right = 0;
    const auto tick = [&] {
        test_poll_ns += 20'000'000;
        p.h.m.put32(Pad + 0x80, 0);
        return p.tick([&] {
            p.h.enter_handler(seat.handler);
            for (uint32_t record : {seat.fire, seat.rockets, seat.left, seat.right, seat.up, seat.down})
                p.h.recognize_record(record, seat.handler, record == seat.right ? p.stick : 0);
            right = mag_guest_tuple_value(p.h.tuple_at(seat.right));
            p.h.m.put32(Pad + 0x80, Look);
            p.h.fire(Hook::HandlerExit);
            p.h.enter_handler();
            p.h.recognize(Fire);
        });
    };
    require(tick() && tick(), "a controller player lost assist in a seat");
    // The right mouse button is the seat's R2 alone; the player's own handler never reads it there.
    mag_controls_push_event({{InputSource::Mouse, 1}, true, time_ns()});
    require(!tick(), "a seat's mouse button left assist on");
    mag_controls_push_event({{InputSource::Mouse, 1}, false, time_ns()});
    for (int sweep = 0; sweep < 4; ++sweep) {
        AssistPlayer::settle();
        require(!tick() && !AssistPlayer::allowed(), "a pause between sweeps restored assist");
        mag_controls_push_relative_mouse(1000, 0);
        const bool on = tick();
        require(right > 0, "the mouse did not push the seat's stick");
        require(!on && !AssistPlayer::allowed(), "a stick pushed by the mouse restored assist");
    }
    AssistPlayer::settle();
    p.stick = 0.7;
    require(tick(), "the controller's own stick did not restore assist in a seat");
    require(std::abs(right - 0.7) < 1e-5, "mouse travel overrode or rescaled a controller push");
    // Advance the device policy's real settle clock above, but keep synthetic gun polls close
    // together. A takeover must discard even travel which has not reached its deadline yet.
    mag_controls_push_relative_mouse(0, -1000);
    require(!tick(), "the mouse did not revoke assist in a seat");
    if constexpr (mag_guest::WeaponSeatMouseTravel.square_law())
        require(right == 0 && mag_guest_tuple_value(p.h.tuple_at(seat.up)) == 1,
                "returning to the mouse replayed old yaw or ignored fresh pitch");
}

// Controller mode leaves a seat to the controller: the mouse pushes no stick.
void mounted_weapon_controller_mode() {
    ControlsProfile profile = mag_game_controls_default_profile();
    profile.mode = InputMode::Controller;
    Harness h(profile);
    const Seat seat = add_seat(h.m);
    seat_state(h.m);
    require(h.idle_tick() == Attached, "a seat did not attach on foot");
    mag_controls_set_window_capture(true, true);
    mag_controls_push_relative_mouse(1000, 0);
    h.begin_tick();
    h.enter_handler(seat.handler);
    require(!h.recognize_record(seat.right, seat.handler), "Controller mode let the mouse push the stick");
    h.fire(Hook::HandlerExit);
    h.end_poll();
    h.enter_actor();
    h.end_tick();
}

// The in-match pause menu opens on Start, which its own UI handler watches with the D-pad: a closed menu
// on foot, in a seat, while downed and on the spawn screens. Retail 2.12's UI elements cannot be listed
// (no UI routes, 2.4), and its adapter left them native: the player's Escape reached nothing there, and
// the pad's Return is muted on foot, so a player without a controller could not pause or leave a match.
uint32_t pause_menu(Memory& m) {
#if defined(MAG_RETAIL_V212)
    // An element as the game updates it: the base update, registered with neither manager.
    const uint32_t menu = 0x100E0000, vtable = 0x100E1000;
    handler_base(m, menu, vtable, true);
    m.put32(vtable + UpdateSlot, BaseDescriptor);
#else
    uint32_t unused = 0;
    const uint32_t menu = route_handler(m, unused);
    m.link(menu + 4, {});
#endif
    return menu;
}
struct PauseMenu {
    static constexpr uint32_t PadStart = 0x2E8DE676, PadUp = 0xF1F918C7, PadCross = 0x33E32A99;
    static constexpr uint32_t Escape = 41, Return = 40;
    Harness h;
    uint32_t menu, start, up, confirm, other, seats;
    uint32_t consumed = 0;  // look channels another menu took first
    float value = 0;
    bool taken = false;
    unsigned downs = 0;  // Down events the menu's Start saw since the last clear
    bool connected = false, pad_start = false;  // a controller, and its own Start
    int device = 0;
    explicit PauseMenu(ControlsProfile profile = mag_game_controls_default_profile())
        : h(profile), menu(pause_menu(h.m)), start(watch(h.m, menu, 1, PadStart, 12)), up(watch(h.m, menu, 2, PadUp, 0)),
          confirm(watch(h.m, menu, 3, PadCross, 5)), other(watch(h.m, menu, 4, 0x12345678, 8)),
          seats(watch(h.m, menu, 5, SeatNext, 3)) {}
    static void key(uint32_t code, bool down) { mag_controls_push_event({{InputSource::Keyboard, code}, down, time_ns()}); }
    void connect() {
        mag_input_capture_controller_open(&device, 0);
        connected = true;
    }
    void begin() {
        h.m.put32(Pad + 0x80, 0);
        if (!connected) return h.begin_tick();
        h.fire(Hook::OuterEnter);
        h.fire(Hook::PollEnter);
        ++h.polls;
        mag_input_capture_backend_begin();
        mag_input_capture_controller_attached(&device, 1);
        for (unsigned axis = 0; axis < 6; ++axis) mag_input_capture_controller_axis(&device, axis, 0);
        mag_input_capture_controller_button(&device, 6, pad_start);
        h.fire(Hook::SampleSeal);
    }
    // One tick: the menu's handler, then the player's. `raw` is Start as the pad gives it: Return's, or the
    // controller's own. `drop` lets go of the mouse lock before Start is read, as the window's thread may.
    std::string tick(double raw = 0, bool drop = false) {
        if (pad_start) raw = 1.0;
        begin();
        h.enter_handler(menu);
        const std::string attached = h.status();
        if (drop) mag_controls_set_window_capture(true, false);
        taken = h.recognize_record(start, menu, raw);
        value = taken ? mag_guest_tuple_value(h.tuple_at(start)) : float(raw);
        downs += taken && (h.cpu.gpr[3] & 0x0002);
        h.fire(Hook::HandlerExit);
        h.m.put32(Pad + 0x80, consumed);
        h.enter_handler();
        h.end_poll();
        h.enter_actor();
        h.end_tick();
        return attached;
    }
    // Escape held for three polls presses Start once.
    void press(const char* where) {
        downs = 0;
        key(Escape, true);
        for (int i = 0; i < 3; ++i) {
            tick();
            require(taken && value == 1.0f, (std::string("Escape did not press the pause menu's Start ") + where).c_str());
        }
        key(Escape, false);
        tick();
        require(value == 0.0f && downs == 1, (std::string("one Escape press was not one Start press ") + where).c_str());
        tick();
        require(value == 0.0f && downs == 1, (std::string("Escape acted again after its release ") + where).c_str());
    }
};
void pause_menu_contexts() {
    PauseMenu p;
    auto& m = p.h.m;
    const auto state = [&](uint32_t vtable, uint8_t id) {
        m.put32(State, vtable);
        m.put8(State + 0x10, id);
    };
    require(p.tick() == Attached, "first tick did not attach on foot");
    require(!p.taken, "nothing pressed: Start was not left to the game");
    p.press("on foot");
    state(0x100F0000, 14);  // a seat's movement state: no soldier aim
    require(p.tick() == Attached, "a seat did not attach on foot");
    p.press("in a seat");
    state(mag_guest::DownedStateVtable, mag_guest::DownedStateId);
    require(p.tick() == Attached, "the downed state did not attach on foot");
    p.press("while downed");
    for (const auto& [vtable, id] : {std::pair{mag_guest::PreSpawnStateVtable, mag_guest::PreSpawnStateId},
                                     {mag_guest::AwaitingSpawnStateVtable, mag_guest::AwaitingSpawnStateId}}) {
        state(vtable, id);
        require(p.tick() == "native menu buttons attached", "a spawn screen attached on foot");
        p.press("on a spawn screen");
    }
    state(BasicStateVtable, 1);
    m.put32(Pause + PausedField, 1);
    require(p.tick() == "native menu buttons attached", "a paused game attached on foot");
    p.press("in a paused game");
    m.put32(Pause + PausedField, 0);
    p.tick();
    p.press("on foot again");

    // The menu open: it holds look, and Escape closes it as Start does.
    p.consumed = 0xFu << 20;
    for (int i = 0; i < 4; ++i) p.tick();
    require(!mag_input_capture_keyboard_pad_muted(), "the open menu did not get the pad");
    p.press("in the open menu");
}
// What a UI element gets from the adapter: system buttons alone. X, Space and the left button press nothing of
// it, and 2.12 leaves a situational action (V) to the game too. With no menu up 2.12 gives it Start alone: it
// watches Cross, so it is a menu's and not the HUD's (tactical_menu). In every menu it gets all six.
// mag_game_controls_element_button is the rule for the HUD's element, so it also names the D-pad on foot.
void pause_menu_other_controls() {
    PauseMenu p;
    auto& m = p.h.m;
    struct Button { uint32_t key, token, channel, record; };
    std::vector<Button> buttons{{41, p.PadStart, 12, p.start}, {43, 0x0CC1F3C8, 13, 0}, {82, p.PadUp, 0, p.up},
                                {81, 0x0F4B3C11, 1, 0}, {80, 0x853D3A53, 2, 0}, {79, 0x053EC6ED, 3, 0}};
    for (uint32_t i = 0; i < buttons.size(); ++i)
        if (!buttons[i].record) buttons[i].record = watch(m, p.menu, 6 + i, buttons[i].token, buttons[i].channel);
    const uint32_t zoom = watch(m, Handler, 14, 0xF280DD78, 0);  // the player's scope zoom
    p.tick();
    const auto context = [&](const char* where, bool menu) {
        const auto say = [&](const char* what) { return std::string(what) + " " + where; };
        for (int i = 0; i < 5; ++i) p.tick();
        require(mag_input_capture_keyboard_pad_muted() == !menu, say("the keyboard pad was wrong").c_str());
        for (const auto& button : buttons) {
            const bool wanted = menu || MAG_GAME_CONTROLS_UI_ROUTES || button.channel == 12;
            for (const auto& action : mag_game_controls_actions())
                if (action.system_channel == int(button.channel))
                    require(mag_game_controls_element_button(action.id, menu, MAG_GAME_CONTROLS_UI_ROUTES) ==
                                (wanted || button.channel != 13),
                            say("the rule for prompts was wrong").c_str());
            for (const bool down : {true, false}) {
                p.key(button.key, down);
                p.begin();
                p.h.enter_handler(p.menu);
                const auto before = p.h.tuple_at(button.record);
                const bool taken = p.h.recognize_record(button.record, p.menu);
                const auto after = p.h.tuple_at(button.record);
                if (wanted) require(taken && mag_guest_tuple_value(after) == float(down), say("a system button did not follow its key").c_str());
                else require(!taken && after == before, say("a system button was not left to the game").c_str());
                p.h.fire(Hook::HandlerExit);
                m.put32(Pad + 0x80, p.consumed);
                p.h.enter_handler();
                p.h.end_poll();
                p.h.end_tick();
            }
        }
        for (uint32_t code : {27u, 44u, 25u}) p.key(code, true);
        mag_controls_push_event({{InputSource::Mouse, 0}, true, time_ns()});
        p.begin();
        p.h.enter_handler(p.menu);
        require(!p.h.recognize_record(p.confirm, p.menu), say("a key pressed the menu's Confirm").c_str());
        if (!MAG_GAME_CONTROLS_UI_ROUTES) {
            require(!p.h.recognize_record(p.other, p.menu), say("the left button pressed the menu's R1").c_str());
            require(!p.h.recognize_record(p.seats, p.menu), say("V was taken over on the menu").c_str());
        }
        p.h.end_poll();
        p.h.end_tick();
        for (uint32_t code : {27u, 44u, 25u}) p.key(code, false);
        mag_controls_push_event({{InputSource::Mouse, 0}, false, time_ns()});
    };
    const auto state = [&](uint32_t vtable, uint8_t id) {
        m.put32(State, vtable);
        m.put8(State + 0x10, id);
    };
    context("on foot", false);
    // A wheel notch zooms the player's scope and presses nothing else.
    mag_controls_push_event({{InputSource::Mouse, MouseWheelUp}, true, time_ns()});
    p.begin();
    p.h.enter_handler(p.menu);
    require(p.h.recognize_record(p.up, p.menu) == bool(MAG_GAME_CONTROLS_UI_ROUTES), "a wheel notch reached the menu");
    p.h.fire(Hook::HandlerExit);
    p.h.enter_handler();
    require(p.h.recognize_record(zoom, Handler) && mag_guest_tuple_value(p.h.tuple_at(zoom)) == 1.0f, "a wheel notch did not zoom");
    p.h.end_poll();
    p.h.end_tick();
    mag_controls_push_event({{InputSource::Mouse, MouseWheelUp}, false, time_ns()});
    state(0x100F0000, 14);
    context("in a seat", false);
    state(mag_guest::DownedStateVtable, mag_guest::DownedStateId);
    context("while downed", false);
    state(mag_guest::PreSpawnStateVtable, mag_guest::PreSpawnStateId);
    context("on the deploy screen", true);
    state(mag_guest::AwaitingSpawnStateVtable, mag_guest::AwaitingSpawnStateId);
    context("on the spawn bar", true);
    state(BasicStateVtable, 1);
    p.consumed = 0xFu << 20;
    context("in the open menu", true);
    p.consumed = 0;
#if defined(MAG_RETAIL_V212)
    constexpr uint32_t Machine = 0x10092000;
    m.map(Machine, 0x50);
    m.put32(mag_guest::AppStatePointer, Machine);
    m.put32(Machine, mag_guest::AppStateMachineVtable);
    m.put32(Machine + mag_guest::AppStateCurrent, mag_guest::AppStatePostgame);
    context("in the round's results", true);
#endif
}
// Opening a menu maps its controls afresh while Escape is still held. The game starts such a control in
// phase 7 and gives it nothing until the button is let go, so one press never opens and closes the menu.
void pause_menu_no_double_toggle() {
    PauseMenu p;
    p.tick();
    p.downs = 0;
    p.key(p.Escape, true);
    p.tick();
    require(p.downs == 1, "Escape did not open the menu");
    const auto fresh = mag_guest_neutral_tuple();
    require(Memory::write(&p.h.m, p.start + 0x0C, fresh.data(), fresh.size()), "fresh control");
    for (int i = 0; i < 3; ++i) p.tick();
    require(p.downs == 1 && p.value == 0.0f, "the press that opened the menu closed it again");
    p.key(p.Escape, false);
    p.tick();
    p.tick();
    p.press("after the menu opened");
}
// Rebinding: the chosen key opens the menu and Escape no longer does.
void pause_menu_rebound() {
    auto profile = mag_game_controls_default_profile();
    for (auto& binding : profile.bindings)
        if (binding.action == Start && binding.control.source == InputSource::Keyboard) binding.control.code = 19;  // P
    PauseMenu p(profile);
    p.tick();
    p.key(p.Escape, true);
    p.tick();
    require(p.value == 0.0f, "Escape still pressed Start after rebinding it");
    p.key(p.Escape, false);
    p.key(19, true);
    p.tick();
    require(p.taken && p.value == 1.0f, "the rebound key did not press Start");
    p.key(19, false);
    p.tick();
    require(p.value == 0.0f, "the rebound key stayed pressed");
}
// The keyboard pad's Return is Start in an open menu too, and stays so after Escape was used there,
// in Automatic and in Keyboard & Mouse mode.
void pause_menu_keeps_return(InputMode mode) {
    auto profile = mag_game_controls_default_profile();
    profile.mode = mode;
    PauseMenu p(profile);
    p.consumed = 0xFu << 20;
    for (int i = 0; i < 4; ++i) p.tick();
    p.tick(1.0);
    require(p.value == 1.0f, "Return did not press Start in the open menu");
    p.tick();
    p.press("in the open menu");
    p.downs = 0;
    for (int i = 0; i < 2; ++i) {
        p.tick(1.0);
        require(p.value == 1.0f, "Return stopped pressing Start once Escape had been used");
    }
    require(p.downs == 1, "Return was not one press");
    p.tick();
    require(p.value == 0.0f, "Return stayed pressed");
    // Back on foot the pad is muted, and its value is no key of the player's.
    p.consumed = 0;
    for (int i = 0; i < 4; ++i) p.tick();
    require(mag_input_capture_keyboard_pad_muted(), "the pad was not muted on foot");
}
// A controller's own Start is the game's in every context, before and after Escape was used.
void pause_menu_controller() {
    PauseMenu p;
    p.connect();
    const auto tick = [&](bool down) {
        p.pad_start = down;
        p.tick();
    };
    for (int i = 0; i < 2; ++i) tick(false);
    require(!p.taken, "an idle controller's Start was taken over");
    for (int round = 0; round < 2; ++round) {
        tick(true);
        require(p.value == 1.0f, "the controller's Start did not press Start");
        tick(false);
        require(p.value == 0.0f, "the controller's Start stayed pressed");
        p.key(p.Escape, true);
        tick(false);
        require(p.taken && p.value == 1.0f, "Escape did not press Start with a controller connected");
        p.key(p.Escape, false);
        tick(false);
        require(p.value == 0.0f, "Escape stayed pressed with a controller connected");
    }
    require(mag_controls_assist_allowed(mag_controls_current_policy()), "Escape turned aim assist off");
}
// A connected controller nobody touches takes no key away: wherever the keyboard pad serves a menu its Return
// is Start, in Keyboard & Mouse mode and with the controller remapped too. The controller's own Start there is
// what the mode and the profile say on v1.0; on 2.12 the adapter only adds keys to the game's elements, so it
// stays Start, bound or not.
void pause_menu_idle_controller(bool remap) {
    auto profile = mag_game_controls_default_profile();
    if (remap) {
        profile.controller_remap = true;
        std::erase_if(profile.bindings, [](const auto& b) { return b.action == Start && b.control.source == InputSource::Controller; });
    } else {
        profile.mode = InputMode::KBM;
    }
    PauseMenu p(profile);
    p.connect();
    p.tick();
    const auto start_of_the_controller = [&](const char* where) {
        p.pad_start = true;
        p.downs = 0;
        const float expected = MAG_GAME_CONTROLS_UI_ROUTES ? 0.0f : 1.0f;
        for (int i = 0; i < 2; ++i) {
            p.tick();
            require(p.value == expected, (std::string("the controller's Start changed ") + where).c_str());
        }
        p.pad_start = false;
        p.tick();
        require(p.value == 0.0f, "the controller's Start stayed pressed");
    };
    const auto keys = [&](const char* where) {
        for (int round = 0; round < 2; ++round) {  // before and after Escape was used
            p.tick();
            p.downs = 0;
            for (int i = 0; i < 2; ++i) {
                p.tick(1.0);
                require(p.value == 1.0f, (std::string("an idle controller took Return away ") + where).c_str());
            }
            require(p.downs == (p.taken ? 1u : 0u), (std::string("Return was not one press ") + where).c_str());
            p.tick();
            require(p.value == 0.0f, (std::string("Return stayed pressed ") + where).c_str());
            p.press(where);
        }
    };
    start_of_the_controller("on foot");
    require(MAG_GAME_CONTROLS_UI_ROUTES || !p.taken, "Start was not left to the game before a key was used");
    p.press("on foot");
    start_of_the_controller("on foot after Escape");
    p.consumed = 0xFu << 20;
    for (int i = 0; i < 4; ++i) p.tick();
    keys("in the open menu");
    start_of_the_controller("in the open menu");
    p.consumed = 0;
    for (const auto& [vtable, id] : {std::pair{mag_guest::PreSpawnStateVtable, mag_guest::PreSpawnStateId},
                                     {mag_guest::AwaitingSpawnStateVtable, mag_guest::AwaitingSpawnStateId}}) {
        p.h.m.put32(State, vtable);
        p.h.m.put8(State + 0x10, id);
        for (int i = 0; i < 2; ++i) p.tick();
        keys("on a spawn screen");
        start_of_the_controller("on a spawn screen");
    }
}
// The mouse lock may also change just before Start is first read. The adapter gives its controls back then,
// neutral as the game maps new ones, but this one is not new: the press acts, once, whichever way it was made.
void pause_menu_lock_changes_first() {
    PauseMenu p;
    mag_controls_set_window_capture(true, true);
    p.tick();
    p.press("before the mouse lock changed");
    for (int i = 0; i < 4; ++i) {
        mag_controls_set_window_capture(true, i % 2);
        p.press("just after the mouse lock changed");
        // The same while the key goes down first and the lock changes before the poll.
        p.downs = 0;
        p.key(p.Escape, true);
        mag_controls_set_window_capture(true, !(i % 2));
        p.tick();
        require(p.taken && p.value == 1.0f && p.downs == 1, "Escape was lost as the mouse lock changed");
        // Held through more changes it stays one press, and let go and pressed again it is another.
        for (int j = 0; j < 4; ++j) {
            mag_controls_set_window_capture(true, j % 2);
            p.tick();
        }
        require(p.downs == 1, "one held Escape pressed Start again as the mouse lock changed");
        p.key(p.Escape, false);
        mag_controls_set_window_capture(true, true);
        p.key(p.Escape, true);
        for (int j = 0; j < 3; ++j) p.tick();
        p.key(p.Escape, false);
        p.tick();
        require(p.downs == 2, "a second Escape was lost as the mouse lock changed");
        p.tick();
    }
    // A control the game did map afresh gives a held Escape nothing, also when the lock changes meanwhile.
    p.key(p.Escape, true);
    p.tick();
    p.downs = 0;
    const auto fresh = mag_guest_neutral_tuple();
    require(Memory::write(&p.h.m, p.start + 0x0C, fresh.data(), fresh.size()), "fresh control");
    for (int i = 0; i < 6; ++i) {
        p.tick();
        mag_controls_set_window_capture(true, i % 2);
    }
    require(p.downs == 0, "the Escape that opened a menu closed it as the mouse lock changed");
    p.key(p.Escape, false);
    p.tick();
    p.tick();
    p.press("after the menu opened");
    // Nor does one that was already held when the control was mapped, which nothing has read.
    require(Memory::write(&p.h.m, p.start + 0x0C, fresh.data(), fresh.size()), "fresh control");
    p.downs = 0;
    p.key(p.Escape, true);
    for (int i = 0; i < 6; ++i) {
        p.tick();
        mag_controls_set_window_capture(true, i % 2);
    }
    require(p.downs == 0, "an Escape a new control was waiting on acted as the mouse lock changed");
    p.key(p.Escape, false);
    p.tick();
    p.tick();
    // Return and a controller's Start, new in the poll after the change.
    p.consumed = 0xFu << 20;
    for (int i = 0; i < 4; ++i) p.tick();
    p.press("in the open menu");
    p.tick(1.0);
    p.downs = 0;
    require(Memory::write(&p.h.m, p.start + 0x0C, fresh.data(), fresh.size()), "fresh control");
    for (int i = 0; i < 6; ++i) {
        p.tick(1.0);
        mag_controls_set_window_capture(true, i % 2);
    }
    require(p.downs == 0, "the Return that opened a menu closed it as the mouse lock changed");
    for (int i = 0; i < 3; ++i) p.tick();
    for (const bool pad : {false, true}) {
        if (pad) {
            p.connect();
            for (int i = 0; i < 2; ++i) p.tick();
            p.press("with a controller");
        }
        mag_controls_set_window_capture(true, true);
        p.tick();
        p.downs = 0;
        mag_controls_set_window_capture(true, false);
        p.pad_start = pad;
        for (int i = 0; i < 3; ++i) {
            p.tick(1.0);
            require(p.value == 1.0f, "the pad's Start was lost as the mouse lock changed");
        }
        require(p.downs == 1, "the pad's Start was not one press as the mouse lock changed");
        p.pad_start = false;
        p.tick();
        p.tick();
    }
}
// The window may let go of the mouse lock in the middle of a poll, before the menu's Start is read (a menu
// opening does that). The game reads the control itself in that poll and finds nothing pressed, so it is no
// longer new; the Escape still held from before must not press it a second time.
void pause_menu_lock_drops() {
    PauseMenu p;
    const auto lock = [&] {
        mag_controls_set_window_capture(true, true);
        p.tick();
    };
    // The game's own reading of an idle pad: neither held nor new.
    const auto idle = [&] {
        if (p.taken) return;
        const std::array<uint8_t, 16> rest{};
        require(Memory::write(&p.h.m, p.start + 0x0C, rest.data(), rest.size()), "idle control");
    };
    for (const int drop_at : {0, 1, 2}) {
        lock();
        p.downs = 0;
        p.key(p.Escape, true);
        for (int i = 0; i < 5; ++i) {
            p.tick(0, i == drop_at);
            require(i != drop_at || !p.taken, "a withdrawn frame was read");
            idle();
        }
        // A press the drop hid from every control still acts, once.
        require(p.downs == 1, "one held Escape was not one press when the mouse lock dropped");
        p.key(p.Escape, false);
        p.tick();
        idle();
        p.press("after the mouse lock dropped");
    }
    // Between polls the lock may change too, and Return is held just the same.
    p.consumed = 0xFu << 20;
    for (int i = 0; i < 4; ++i) p.tick();
    p.press("in the open menu");
    p.downs = 0;
    for (int i = 0; i < 6; ++i) {
        if (i == 2) mag_controls_set_window_capture(true, true);
        if (i == 4) mag_controls_set_window_capture(true, false);
        p.tick(1.0);
        require(p.value == 1.0f, "Return let go when the mouse lock changed");
    }
    require(p.downs == 1, "one held Return was not one press when the mouse lock changed");
}

// The HUD's tactical menu: holding a D-pad direction on foot opens it, letting go closes it. Its element
// watches Start, Up, Down and Right (and Left for leaders), and L1, R1, L2 and R2 while the menu is up; it never
// watches Cross. Its keys are the arrows, and those of Fire, Aim and the weapon buttons, as on v1.0.
void tactical_menu_keys() {
#if defined(MAG_RETAIL_V212)
    auto profile = mag_game_controls_default_profile();
    for (auto& binding : profile.bindings)
        if (binding.action == mag_game_controls_token_action(0x3D898BBF) && binding.control.source == InputSource::Keyboard)
            binding.control.code = 23;  // D-pad right on T
    Harness h(profile);
    auto& m = h.m;
    const uint32_t hud = pause_menu(m);
    const uint32_t start = watch(m, hud, 1, 0x2E8DE676, 12), down = watch(m, hud, 2, 0xE3A54D00, 1),
                   up = watch(m, hud, 3, 0xF1F918C7, 0), right = watch(m, hud, 4, 0x053EC6ED, 3),
                   left = watch(m, hud, 5, 0x853D3A53, 2);
    const uint32_t zoom = watch(m, Handler, 14, 0xF280DD78, 0);
    const auto key = [](uint32_t code, bool is_down) { mag_controls_push_event({{InputSource::Keyboard, code}, is_down, time_ns()}); };
    const auto mouse = [](uint32_t code, bool is_down) { mag_controls_push_event({{InputSource::Mouse, code}, is_down, time_ns()}); };
    struct Read { bool taken; float value; bool pressed; };
    std::map<uint32_t, Read> read;
    std::vector<uint32_t> hud_records{start, down, up, right, left};
    float fired = 0, zoomed = 0;
    const auto rest = [&](uint32_t record) {
        const std::array<uint8_t, 16> idle{};
        require(Memory::write(&m, record + 0x0C, idle.data(), idle.size()), "idle control");
    };
    const auto tick = [&](std::map<uint32_t, double> raw = {}) {
        h.begin_tick();
        h.enter_handler(hud);
        for (const uint32_t record : hud_records) {
            const bool taken = h.recognize_record(record, hud, raw[record]);
            if (!taken) rest(record);  // as the game reads an idle pad
            read[record] = {taken, taken ? mag_guest_tuple_value(h.tuple_at(record)) : float(raw[record]), taken && (h.cpu.gpr[3] & 2)};
        }
        h.fire(Hook::HandlerExit);
        h.enter_handler();
        fired = h.recognize(Fire) ? mag_guest_tuple_value(h.tuple(Fire)) : 0.0f;
        zoomed = h.recognize_record(zoom, Handler) ? mag_guest_tuple_value(h.tuple_at(zoom)) : 0.0f;
        h.end_poll();
        h.enter_actor();
        h.end_tick();
    };
    tick();
    require(h.status() == Attached, "first tick did not attach on foot");
    // Each direction follows its key for as long as it is held, and the rebound key stands for Right.
    for (const auto& [code, record] : {std::pair{81u, down}, {82u, up}, {80u, left}, {23u, right}}) {
        key(code, true);
        for (int i = 0; i < 3; ++i) {
            tick();
            require(read[record].value == 1.0f && read[record].pressed == (i == 0), "an arrow did not hold the tactical menu open");
            for (const uint32_t other : hud_records) require(other == record || read[other].value == 0.0f, "an arrow pressed another control");
        }
        key(code, false);
        tick();
        require(read[record].value == 0.0f, "letting go of an arrow did not close the tactical menu");
        tick();
    }
    key(79, true);
    tick();
    require(read[right].value == 0.0f, "the arrow still pressed Right after rebinding it");
    key(79, false);
    // An arrow pressed just as the mouse lock drops counts too, once.
    for (int n = 0; n < 2; ++n) {
        mag_controls_set_window_capture(true, true);
        tick();
        key(82, true);
        mag_controls_set_window_capture(true, false);
        for (int i = 0; i < 3; ++i) {
            tick();
            require(read[up].value == 1.0f && read[up].pressed == (i == 0), "an arrow was lost as the mouse lock dropped");
        }
        key(82, false);
        for (int i = 0; i < 3; ++i) tick();
    }
    // A wheel notch zooms the player's scope and opens nothing; an arrow held with it still counts.
    mouse(MouseWheelUp, true);
    tick();
    require(!read[up].taken && zoomed == 1.0f, "a wheel notch reached the tactical menu");
    mouse(MouseWheelUp, false);
    tick();
    tick();
    mouse(MouseWheelDown, true);
    tick();
    require(!read[down].taken, "a wheel notch down reached the tactical menu");
    mouse(MouseWheelDown, false);
    tick();
    tick();
    // With the menu closed the element gets no other key, even one the game has it watch for a moment.
    // (The harness's own layout puts Fire, Aim, Jump and Sprint on the four buttons' channels; the keys follow
    // the layout, whichever it is.)
    const uint32_t fire_button = watch(m, hud, 6, 0x6B22C0D9, 8);
    hud_records.push_back(fire_button);
    mouse(0, true);
    tick();
    require(!read[fire_button].taken && fired == 1.0f, "Fire pressed the HUD with no tactical menu up");
    // The menu opens while Fire is held: that press chooses nothing.
    const uint32_t aim_button = watch(m, hud, 7, 0xF22B9163, 9), jump_button = watch(m, hud, 8, 0xBF63FF06, 10),
                   sprint_button = watch(m, hud, 9, 0x266AAEBC, 11);
    hud_records.insert(hud_records.end(), {aim_button, jump_button, sprint_button});
    key(23, true);
    for (int i = 0; i < 3; ++i) {
        tick();
        require(read[right].value == 1.0f && read[fire_button].value == 0.0f, "a shot already being fired chose in the tactical menu");
    }
    mouse(0, false);
    tick();
    // Then each key presses its button once.
    const auto press = [&](auto push, uint32_t code, uint32_t record) {
        push(code, true);
        tick();
        require(read[record].value == 1.0f && read[record].pressed, "a key did not press its button in the tactical menu");
        tick();
        require(read[record].value == 1.0f && !read[record].pressed, "a key pressed its button twice in the tactical menu");
        push(code, false);
        tick();
        require(read[record].value == 0.0f && read[right].value == 1.0f, "a key stayed pressed in the tactical menu");
        tick();
    };
    press(mouse, 0, fire_button);
    press(mouse, 1, aim_button);
    press(key, 44, jump_button);
    press(key, 225, sprint_button);
    // A controller's own buttons stay the game's.
    tick({{right, 1.0}, {fire_button, 1.0}});
    require(read[fire_button].value == 1.0f, "a controller's button was taken away from the tactical menu");
    tick();
    // Once an action prompt was up, the open menu also watches Cross and Circle, to swallow them. It is
    // the tactical menu all the same: the arrow stays held and the buttons still choose.
    mouse(0, false);
    tick();
    tick();
    const uint32_t enter = watch(m, hud, 10, 0x33E32A99, 5), cancel_button = watch(m, hud, 11, 0x75453127, 7);
    for (int i = 0; i < 3; ++i) {
        tick();
        require(read[right].value == 1.0f && !read[right].pressed, "the tactical menu let go of a held arrow when it took Cross");
    }
    press(mouse, 0, fire_button);
    press(key, 44, jump_button);
    hud_records.insert(hud_records.end(), {enter, cancel_button});
    tick();
    require(!read[enter].taken && !read[cancel_button].taken, "the tactical menu's idle buttons were taken from the game");
    hud_records.resize(hud_records.size() - 2);
    // An element that also watches a stick is a menu's, which may be closed: neither the arrows nor Fire reach it.
    watch(m, hud, 12, 0x10BAEE17, 4);
    key(23, false);
    tick();
    key(23, true);
    mouse(0, true);
    tick();
    require(!read[right].taken && !read[fire_button].taken, "a key pressed a menu's element on foot");
    // Nor does an arrow reach one that watches Cross without the tactical menu's four buttons.
    const uint32_t closed = pause_menu(m);
    const uint32_t closed_right = watch(m, closed, 4, 0x053EC6ED, 3);
    for (const auto& [index, token, channel] : {std::tuple{1u, 0x2E8DE676u, 12u}, {2u, 0xE3A54D00u, 1u}, {3u, 0xF1F918C7u, 0u}, {5u, 0x33E32A99u, 5u}})
        watch(m, closed, index, token, channel);
    h.begin_tick();
    h.enter_handler(closed);
    require(!h.recognize_record(closed_right, closed), "an arrow pressed a closed menu's element on foot");
#endif
}

// The tactical menu stays up for half a second after its arrow is let go, and its buttons still work: each of
// their keys presses its button there, and the player's own control on that channel, which the game marks as
// taken by the menu, gets nothing, not even when the menu goes with the key still down. The order in which the
// element watches its controls does not matter: every order the lab traces show, and its reverse.
void tactical_menu_closing() {
#if defined(MAG_RETAIL_V212)
    using Watched = std::vector<std::pair<uint32_t, uint32_t>>;
    const Watched controller{{0xF22B9163, 9}, {0x6B22C0D9, 8}, {0x266AAEBC, 11}, {0xBF63FF06, 10}, {0x75453127, 7},
                             {0x33E32A99, 5}, {0x2E8DE676, 12}, {0xE3A54D00, 1}, {0xF1F918C7, 0}, {0x053EC6ED, 3}};
    const Watched keyboard{{0xF22B9163, 9}, {0x6B22C0D9, 8}, {0x266AAEBC, 11}, {0xBF63FF06, 10}, {0x75453127, 7},
                           {0x33E32A99, 5}, {0xE3A54D00, 1}, {0xF1F918C7, 0}, {0x053EC6ED, 3}, {0x2E8DE676, 12}};
    const Watched backwards(controller.rbegin(), controller.rend());
    for (const Watched& watched : {controller, keyboard, backwards}) {
        mag_controls_set_window_capture(true, true);
        Harness h;
        auto& m = h.m;
        const uint32_t hud = pause_menu(m);
        std::map<uint32_t, uint32_t> records;  // by channel
        for (const auto& [token, channel] : watched) records[channel] = watch(m, hud, uint32_t(records.size()) + 1, token, channel);
        const auto push = [](InputSource source, uint32_t code, bool is_down) {
            mag_controls_push_event({{source, code}, is_down, time_ns()});
        };
        bool open = true;
        std::map<uint32_t, unsigned> downs, ups;
        unsigned player_downs = 0;
        const auto tick = [&] {
            h.begin_tick();
            if (open) {
                h.enter_handler(hud);
                for (const auto& [channel, record] : records) {
                    const bool held = mag_guest_tuple_value(h.tuple_at(record)) > 0.0f;
                    if (h.recognize_record(record, hud)) {
                        downs[channel] += (h.cpu.gpr[3] & 2) != 0;
                        ups[channel] += (h.cpu.gpr[3] & 4) != 0;
                    } else {
                        ups[channel] += held;
                        const std::array<uint8_t, 16> idle{};
                        require(Memory::write(&m, record + 0x0C, idle.data(), idle.size()), "idle control");
                    }
                }
                h.fire(Hook::HandlerExit);
            }
            h.enter_handler();
            for (const auto& control : OwnerControls)
                if (control.channel >= 8 && control.channel <= 11) {
                    h.fire(Hook::ControlLoop);
                    const uint32_t record = record_of(control.token);
                    h.cpu.gpr[23] = Handler;
                    h.cpu.gpr[29] = record;
                    h.cpu.gpr[3] = h.cpu.gpr[31] = record + 8;
                    h.cpu.gpr[5] = open;  // taken by the handler before it
                    h.cpu.fpr[1] = 0;
                    if (h.fire(Hook::ControlRecognize)) player_downs += (h.cpu.gpr[3] & 2) != 0 || (open && mag_guest_tuple_value(h.tuple_at(record)) > 0);
                }
            h.end_poll();
            h.enter_actor();
            h.end_tick();
        };
        for (int i = 0; i < 3; ++i) tick();
        push(InputSource::Keyboard, 79, true);
        for (int i = 0; i < 4; ++i) tick();
        push(InputSource::Keyboard, 79, false);
        tick();
        require(downs[3] == 1 && ups[3] == 1, "the arrow did not open and let go of the tactical menu");
        const std::array<std::tuple<InputSource, uint32_t, uint32_t>, 4> keys{
            {{InputSource::Mouse, 0, 8}, {InputSource::Mouse, 1, 9}, {InputSource::Keyboard, 44, 10}, {InputSource::Keyboard, 225, 11}}};
        for (const auto& [source, code, channel] : keys) {
            push(source, code, true);
            tick();
            tick();
            require(downs[channel] == 1 && !ups[channel], "a key did not press its button once while the tactical menu closed");
            push(source, code, false);
            tick();
            require(downs[channel] == 1 && ups[channel] == 1, "a button stayed pressed while the tactical menu closed");
        }
        require(!player_downs, "a key acted for the player while the tactical menu closed");
        // Pressed in it and still down when it is gone: nothing for the player until it is pressed again.
        for (const auto& [source, code, channel] : keys) push(source, code, true);
        tick();
        open = false;
        for (int i = 0; i < 4; ++i) tick();
        require(!player_downs, "a key pressed in the tactical menu acted for the player once it was gone");
        for (const auto& [source, code, channel] : keys) push(source, code, false);
        for (int i = 0; i < 3; ++i) tick();
        require(!player_downs, "letting go of a key pressed in the tactical menu acted for the player");
        push(InputSource::Mouse, 0, true);
        tick();
        require(player_downs == 1, "Fire did not work after the tactical menu was gone");
        push(InputSource::Mouse, 0, false);
        tick();
    }
#endif
}

// The mouse lock or the window's focus goes while an arrow holds the tactical menu open. Only a release closes
// the menu, so the element gets one, and nothing else: no button in it is pressed, and the arrow still held
// does not open it again.
void tactical_menu_lets_go() {
#if defined(MAG_RETAIL_V212)
    enum class Loses { Lock, LockAndBack, Focus, FocusAndBack };
    enum class At { BetweenPolls, BeforeRead, BeforeEvents };
    for (const Loses loses : {Loses::Lock, Loses::LockAndBack, Loses::Focus, Loses::FocusAndBack})
        for (const At at : {At::BetweenPolls, At::BeforeRead, At::BeforeEvents})
            for (const int poll : {1, 4, 6}) {  // just opened, held, and the poll that reads the key's release
                mag_controls_set_window_capture(true, true);
                Harness h;
                auto& m = h.m;
                const uint32_t hud = pause_menu(m);
                const uint32_t start = watch(m, hud, 1, 0x2E8DE676, 12), right = watch(m, hud, 2, 0x053EC6ED, 3),
                               down = watch(m, hud, 3, 0xE3A54D00, 1), up = watch(m, hud, 4, 0xF1F918C7, 0),
                               fire_button = watch(m, hud, 5, 0x6B22C0D9, 8), aim_button = watch(m, hud, 6, 0xF22B9163, 9),
                               jump_button = watch(m, hud, 7, 0xBF63FF06, 10), sprint_button = watch(m, hud, 8, 0x266AAEBC, 11);
                const auto key = [](uint32_t code, bool is_down) {
                    mag_controls_push_event({{InputSource::Keyboard, code}, is_down, time_ns()});
                };
                const auto lose = [&] { mag_controls_set_window_capture(loses == Loses::Lock || loses == Loses::LockAndBack, false); };
                std::map<uint32_t, unsigned> downs, ups;
                double pad_right = 0;  // a controller's own D-pad
                const auto tick = [&](std::optional<At> lost = {}) {
                    if (lost == At::BetweenPolls) lose();
                    h.begin_tick();
                    h.enter_handler(hud);
                    if (lost == At::BeforeRead) lose();
                    for (const uint32_t record : {start, down, up, right, fire_button, aim_button, jump_button, sprint_button}) {
                        const bool held = mag_guest_tuple_value(h.tuple_at(record)) > 0.0f;
                        if (h.recognize_record(record, hud, record == right ? pad_right : 0.0)) {
                            h.cpu.gpr[0] = h.cpu.gpr[3];
                            if (lost == At::BeforeEvents && record == right) lose();
                            h.fire(Hook::ControlCallback);
                            downs[record] += (h.cpu.gpr[0] & 2) != 0;
                            ups[record] += (h.cpu.gpr[0] & 4) != 0;
                        } else {  // as the game reads an idle pad: what was held is released
                            ups[record] += held;
                            const std::array<uint8_t, 16> idle{};
                            require(Memory::write(&m, record + 0x0C, idle.data(), idle.size()), "idle control");
                        }
                    }
                    h.fire(Hook::HandlerExit);
                    h.enter_handler();
                    h.end_poll();
                    h.enter_actor();
                    h.end_tick();
                };
                for (int i = 0; i < 3; ++i) tick();
                key(79, true);
                for (int i = 0; i < poll; ++i) tick();
                require(downs[right] == 1 && !ups[right], "an arrow did not hold the tactical menu open");
                if (poll == 6) key(79, false);
                tick(at);
                if (loses == Loses::LockAndBack || loses == Loses::FocusAndBack) mag_controls_set_window_capture(true, true);
                for (int i = 0; i < 6; ++i) tick();
                require(downs[right] == 1 && ups[right] == 1, "the arrow was not released once when the mouse lock or focus went");
                key(79, false);
                mag_controls_set_window_capture(true, true);
                for (int i = 0; i < 3; ++i) tick();
                require(downs[right] == 1 && ups[right] == 1, "letting go of the key acted again after the mouse lock or focus went");
                for (const uint32_t other : {start, down, up, fire_button, aim_button, jump_button, sprint_button})
                    require(!downs[other], "a button was pressed as the mouse lock or focus went");
                // The next press opens the menu again and closes it as ever.
                key(79, true);
                for (int i = 0; i < 3; ++i) tick();
                require(downs[right] == 2 && ups[right] == 1, "the arrow did not work after the mouse lock or focus came back");
                key(79, false);
                for (int i = 0; i < 3; ++i) tick();
                require(downs[right] == 2 && ups[right] == 2, "the tactical menu stayed open after the mouse lock or focus came back");
                if (loses != Loses::Lock || at != At::BetweenPolls || poll != 4) continue;
                // Let go and pressed again as the lock goes: the first press is released, the second still acts.
                key(79, true);
                for (int i = 0; i < 3; ++i) tick();
                key(79, false);
                key(79, true);
                tick(at);
                require(downs[right] == 3 && ups[right] == 3, "the first of two presses was not released as the mouse lock went");
                for (int i = 0; i < 3; ++i) tick();
                require(downs[right] == 4 && ups[right] == 3, "the second of two presses was lost as the mouse lock went");
                // A controller that holds the same direction by then keeps the menu open.
                mag_controls_set_window_capture(true, true);
                tick();
                pad_right = 1.0;
                tick(at);
                tick();
                require(downs[right] == 4 && ups[right] == 3, "a controller's arrow was released as the mouse lock went");
                pad_right = 0;
                key(79, false);
                for (int i = 0; i < 3; ++i) tick();
                require(ups[right] == 4, "the controller's arrow was not released");
            }
#endif
}

int main(int argc, char** argv) {
    const std::map<std::string, void (*)()> scenarios = {
        {"owner", owner_resolution}, {"lists", malformed_lists}, {"routes", routes}, {"tick", full_tick},
        {"route", route_recognition},
        {"mouse", mouse_look},       {"mouse-bounds", mouse_look_bounds}, {"assist", aim_assist},
        {"assist-controller", aim_assist_controller}, {"assist-kbm-mode", aim_assist_kbm_mode},
        {"assist-handback", aim_assist_handback}, {"assist-seat", aim_assist_seat},
        {"assist-cameras", aim_assist_cameras},
#if defined(MAG_RETAIL_V212)
        {"assist-camera-change", aim_assist_camera_change},
#endif
        {"lifecycle", lifecycle},
        {"rejoin", rejoin}, {"rejoin-refresh-after-add", rejoin_refresh_after_add},
        {"assist-prompt-device", aim_assist_ignores_prompt_device}, {"menu-device", device_in_menus}, {"front-end-devices", front_end_devices},
        {"threads", threads_and_errors}, {"snapshot", update_snapshot}, {"menu", menu_holds_look},
        {"withdrawn", withdrawn_frame},
        {"menu-pad", menu_keyboard_pad}, {"system-keys", system_keys_told}, {"element-buttons", element_buttons_told}, {"round-results", round_results_screen}, {"menu-look-pad", menu_holding_look_gets_the_pad}, {"menu-r3", menu_r3_kill_self}, {"situational", situational_actions}, {"gear-tokens", gear_tokens}, {"closed-menu-confirm", closed_menu_never_sees_confirm}, {"downed-x", downed_x_bleeds_out}, {"unread-presses", unread_presses_are_spent}, {"menu-unread-presses", menu_unread_presses_are_spent}, {"census", census}, {"layout-report", layout_report}, {"seat-layout-report", seat_layout_report},
        {"prompt-queries", prompt_queries}, {"mounted", mounted_weapon},
        {"registered-on-foot", registered_handler_on_foot}, {"mounted-controller-mode", mounted_weapon_controller_mode},
        {"vehicle-driver", vehicle_driver}, {"seat-context", seat_context}, {"gunner-seat", gunner_seat},
        {"gunner-seat-trace", gunner_seat_trace},
        {"gun-angles", gun_angles}, {"gun-handoff", gun_handoff},
        {"weapon-seat-travel", weapon_seat_travel},
        {"weapon-seat-capture-reset", weapon_seat_capture_reset},
        {"pause-menu", pause_menu_contexts}, {"pause-menu-controls", pause_menu_other_controls},
        {"pause-menu-once", pause_menu_no_double_toggle}, {"pause-menu-rebound", pause_menu_rebound},
        {"pause-menu-return", [] { pause_menu_keeps_return(InputMode::Auto); }},
        {"pause-menu-return-kbm", [] { pause_menu_keeps_return(InputMode::KBM); }}, {"pause-menu-controller", pause_menu_controller},
        {"pause-menu-idle-kbm", [] { pause_menu_idle_controller(false); }},
        {"pause-menu-idle-remap", [] { pause_menu_idle_controller(true); }}, {"pause-menu-lock", pause_menu_lock_drops},
        {"tactical-menu", tactical_menu_keys},
        {"tactical-menu-closing", tactical_menu_closing},
        {"tactical-menu-lets-go", tactical_menu_lets_go},
        {"pause-menu-lock-first", pause_menu_lock_changes_first}};
    try {
        if (argc != 2 || !scenarios.count(argv[1])) throw std::runtime_error("usage: game_controls_adapter <scenario>");
        scenarios.at(argv[1])();
        return 0;
    } catch (const std::exception& error) {
        std::cerr << argv[0] << ": " << error.what() << '\n';
        return 1;
    }
}
