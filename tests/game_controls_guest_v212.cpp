// Synthetic checks of the game controls guest readers built with the retail 2.12 layout table
// (MAG_RETAIL_V212; docs/native-controls.md, 2.4). The guest is a fake big-endian memory holding
// only the records the readers use; no game file or lifted code is used.
#include "mag_game_controls_guest.h"
#include "player_controls.h"
#include <cstring>
#include <iostream>
#include <map>
#include <stdexcept>
#include <vector>

#if !defined(MAG_RETAIL_V212) || MAG_GAME_CONTROLS_UI_ROUTES
#error "build this fixture with MAG_RETAIL_V212"
#endif

// The catalog links the engine's profile check; the readers never call it.
namespace mag {
void mag_controls_validate_profile(const ControlsProfile&) {}
}  // namespace mag

using namespace mag_guest;
namespace {
void require(bool ok, const char* why) {
    if (!ok) throw std::runtime_error(why);
}

struct Memory {
    std::map<uint32_t, uint8_t> bytes;
    void map(uint32_t address, uint32_t size) {
        for (uint32_t i = 0; i < size; ++i) bytes.try_emplace(address + i, 0);
    }
    void put32(uint32_t address, uint32_t value) {
        for (int i = 0; i < 4; ++i) bytes[address + i] = uint8_t(value >> (24 - 8 * i));
    }
    void put8(uint32_t address, uint8_t value) { bytes[address] = value; }
    static bool read(void* user, uint32_t address, void* output, size_t size) {
        auto& m = *static_cast<Memory*>(user);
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

// Synthetic heap objects (the 2.12 fixed objects, vtables and descriptors come from the table).
constexpr uint32_t Pool = 0x10100000, Actor = 0x10200000, Controller = 0x10300000, Handler = Controller + 12,
                   Logic = 0x10400000, State = 0x10500000, UiHandlerObject = 0x10600000,
                   Registered = 0x10700000, BaseDescriptor = 0x10800000, Other = 0x10900000;
constexpr uint32_t ActorVtable = 0x01560CB0, ControllerVtable = 0x01560948, LogicVtable212 = 0x01560B30,
                   SprintVtable = 0x01561CC0, InitVtable = 0x01562DD0, UiVtable = 0x0154B758;
constexpr uint16_t Index = 3, Generation = 7;

void handler_base(Memory& m, uint32_t handler, uint32_t vtable) {
    m.map(handler, 0x4C);
    m.put32(handler, vtable);
    m.link(handler + HandlerList, {});
    m.put8(handler + HandlerEnabled, 1);
}

Memory world(bool ui_registered = true) {
    Memory m;
    m.map(ObjectManager + ObjectManagerLocalActor, 4);
    m.put32(ObjectManager + ObjectManagerLocalActor, uint32_t(Index) << 16 | Generation);
    m.map(ActorPoolPointer, 4);
    m.put32(ActorPoolPointer, Pool);
    m.map(Pool, ActorPoolSlots + 4 * 8);
    m.put32(Pool + ActorPoolSlots + 4 * Index, Actor);
    m.map(Actor, 0x700);
    m.put32(Actor, ActorVtable);
    m.put32(Actor + 4, uint32_t(Index) << 16 | Generation);
    m.put32(Actor + ActorController, Controller);
    m.put32(Actor + ActorLogic, Logic);
    m.put32(Actor + ActorState, State);
    m.map(Controller, 12);
    m.put32(Controller, ControllerVtable);
    m.put32(Controller + 4, Actor);
    m.map(Logic, 8);
    m.put32(Logic, LogicVtable212);
    m.put32(Logic + 4, Actor);
    m.map(State, 0x14);
    m.put32(State, SprintVtable);
    m.put32(State + 4, Actor);
    m.put8(State + StateId, 0x42);  // Any id: the 2.12 table names states by vtable.
    // The base handler vtable's update descriptor sits at its fourth slot on 2.12.
    m.map(BaseHandlerVtable, 0x14);
    m.put32(BaseHandlerVtable + HandlerUpdateSlot, BaseDescriptor);
    m.map(BaseDescriptor, 8);
    m.put32(BaseDescriptor, BaseUpdateEntry);
    m.put32(BaseDescriptor + 4, SharedToc);
    handler_base(m, Handler, BaseHandlerVtable);
    // The UI handler: known by its vtable and its update descriptor.
    handler_base(m, UiHandlerObject, UiVtable);
    m.map(UiVtable, 0x14);
    m.put32(UiVtable + HandlerUpdateSlot, 0x015AD828);
    m.map(0x015AD828, 8);
    m.put32(0x015AD828, 0x00CDE9F4);
    m.put32(0x015AD828 + 4, SharedToc);
    m.map(InputManager + InputManagerHandlers, 8);
    m.map(Registered, 0x30);
    m.put32(Registered + 8, Handler);
    m.put32(Registered + 0x18, UiHandlerObject);
    m.put32(Registered + 0x28, UiHandlerObject);
    m.link(InputManager + InputManagerHandlers,
           ui_registered ? std::vector<uint32_t>{Registered, Registered + 0x10} : std::vector<uint32_t>{Registered});
    m.map(PauseState + PauseStatePaused, 4);
    m.map(ProcessingState + ProcessingCurrent, 8);
    return m;
}

void owner_resolves_by_the_2_12_layout() {
    auto m = world();
    MagGameControlsGuest guest(m.view());
    const auto owner = guest.resolve_owner(Handler, false);
    require(owner.has_value(), "the local player resolves");
    require(owner->actor == Actor && owner->logic == Logic && owner->state == State, "owner records");
    require(owner->mouse_supported && owner->aim == MagMouseAimState::Sprint, "the sprint state by vtable alone");
    require(guest.local_owner().has_value(), "the local owner resolves");
    // The remote flag is at +0x6B8 on 2.12 (v1.0: +0x6B4).
    m.put32(Actor + 0x6B4, 1);
    require(MagGameControlsGuest(m.view()).resolve_owner(Handler, false).has_value(), "+0x6B4 is not the remote flag");
    m.put32(Actor + ActorRemote, 1);
    require(!MagGameControlsGuest(m.view()).resolve_owner(Handler, false), "a remote actor is refused");
}

void spawn_screens_are_menus_by_vtable() {
    auto m = world();
    m.put32(State, InitVtable);
    const auto owner = MagGameControlsGuest(m.view()).resolve_owner(Handler, true);
    require(owner && owner->pre_spawn && !owner->mouse_supported, "the pre-spawn state is a menu");
}

void gameplay_needs_only_no_pause() {
    auto m = world();
    MagGameControlsGuest guest(m.view());
    const auto routes = guest.gameplay_routes();
    require(routes && routes->empty(), "unpaused: gameplay allowed with no UI routes");
    m.put32(PauseState + 0x9C0, 1);
    require(MagGameControlsGuest(m.view()).gameplay_routes().has_value(), "+0x9C0 is not the 2.12 pause field");
    m.put32(PauseState + PauseStatePaused, 1);
    require(!MagGameControlsGuest(m.view()).gameplay_routes(), "paused: no gameplay");
}

void round_results_stop_gameplay() {
    constexpr uint32_t Machine = 0x10B00000;
    auto m = world();
    const auto allowed = [&] { return MagGameControlsGuest(m.view()).gameplay_routes().has_value(); };
    const auto results = [&] { return MagGameControlsGuest(m.view()).round_results(); };
    require(allowed() && !results(), "an unreadable state machine changes nothing");
    m.map(0x0171CA80, 4);
    require(allowed() && !results(), "no state machine yet changes nothing");
    m.map(Machine, 0x50);
    m.put32(0x0171CA80, Machine);
    m.put32(Machine, 0x01557828);
    // Loading, in a round, on the tactical map, leaving: none of them is the results screen.
    for (uint32_t state : {0xFFFFFFFFu, 5u, 6u, 7u, 8u, 1007u, 1008u}) {
        m.put32(Machine + 4, state);
        require(allowed() && !results(), "another application state stopped gameplay");
        require(MagGameControlsGuest(m.view()).app_state() == state, "the state id is read");
    }
    // On the way to the results the round's state is still current: not up yet.
    m.put32(Machine + 4, 7);
    m.put32(Machine + 0x0C, 9);
    m.put32(Machine + 0x10, 9);
    require(allowed() && !results(), "a requested state counted as the current one");
    m.put32(Machine + 4, 9);
    require(!allowed() && results(), "the results screen allowed gameplay");
    // The menu's own reads are unaffected: the system buttons keep their routes.
    require(MagGameControlsGuest(m.view()).system_routes().has_value(), "the results screen lost the system routes");
    // The same words in an object of another class are not the state machine.
    m.put32(Machine, 0x01557880);
    require(allowed() && !results() && !MagGameControlsGuest(m.view()).app_state(), "an unknown object was believed");
    m.put32(Machine, 0x01557828);
    m.put32(0x0171CA80, Machine + 2);
    require(allowed() && !results(), "an address that is not an object's was followed");
}

void system_routes_know_the_ui_handler_by_vtable() {
    {
        auto m = world();
        std::vector<uint32_t> registered;
        const auto routes = MagGameControlsGuest(m.view()).system_routes(&registered);
        require(routes && *routes == std::vector<uint32_t>{Handler} && registered == *routes,
                "the UI handler is not listed; the player's handler is");
    }
    {
        auto m = world(false);
        require(MagGameControlsGuest(m.view()).system_routes().has_value(), "an unregistered UI handler is fine");
    }
    {
        auto m = world();
        m.link(InputManager + InputManagerHandlers, {Registered, Registered + 0x10, Registered + 0x20});
        require(!MagGameControlsGuest(m.view()).system_routes(), "a UI handler registered twice fails");
    }
    {
        auto m = world();
        m.put32(0x015AD828, 0x00CDE9EC);
        require(!MagGameControlsGuest(m.view()).system_routes(), "a different UI update entry fails");
    }
    {
        // The v1.0 descriptor slot (+8) does not count on 2.12.
        auto m = world();
        handler_base(m, Other, 0x10A00000);
        m.map(0x10A00000, 0x14);
        m.put32(0x10A00000 + 8, BaseDescriptor);
        m.put32(Registered + 0x18, Other);
        m.link(InputManager + InputManagerHandlers, {Registered, Registered + 0x10});
        require(!MagGameControlsGuest(m.view()).system_routes(), "an update descriptor at +8 is not the base one");
    }
}

void removal_pending_reads_the_2_12_processing_fields() {
    auto m = world();
    m.put32(ProcessingState + 0x368, Handler);
    m.put8(ProcessingState + 0x36C, 1);
    const auto pending = MagGameControlsGuest(m.view()).removal_pending(Handler);
    require(pending && *pending, "deferred removal of the processed handler");
}
}  // namespace

int main() {
    try {
        owner_resolves_by_the_2_12_layout();
        spawn_screens_are_menus_by_vtable();
        gameplay_needs_only_no_pause();
        round_results_stop_gameplay();
        system_routes_know_the_ui_handler_by_vtable();
        removal_pending_reads_the_2_12_processing_fields();
    } catch (const std::exception& error) {
        std::cerr << "FAIL: " << error.what() << "\n";
        return 1;
    }
    std::cout << "ok\n";
    return 0;
}
